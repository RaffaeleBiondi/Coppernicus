"""The MCP server: Coppernicus as tools for AI agents (Claude Code, Claude Desktop, any MCP
client), over stdio. Started by ``coppernicus mcp``.

Thin wrappers over :class:`coppernicus.service.Session`, built on the official ``mcp`` SDK
(v2, ``MCPServer``). Every tool returns the session's JSON (units in every key name, with
``assumptions`` and ``warnings``); a failure comes back as a tool error whose text is
``{"error": {"code", "message", "hint"}}``. ``render_map`` also returns the PNG as an image.

stdio hygiene: stdout is the protocol. Nothing here prints; logging (including the engine's
``kipi`` logger and Python warnings) goes to stderr or to ``--log-file``.

No ``from __future__ import annotations`` here: the SDK reads the tools' type hints, and
the parameter models must be real classes at definition time.
"""

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

import anyio.from_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Context, Image
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from coppernicus import __version__
from coppernicus.service import ServiceError, Session
from coppernicus.service import errors as E
from coppernicus.triangle_standin import TriangleNotInstalled

log = logging.getLogger("coppernicus.mcp")

INSTRUCTIONS = """\
Coppernicus: DC power-integrity analysis (IR drop, current density) of KiCad PCBs.
Typical flow: open_board(path) -> list_nets -> net_parts(net) to choose the source (the
regulator output or supply connector, voltage_v) and the loads (ref, current_a) ->
solve_rail -> get_problems / render_map / probe / cut_current -> change settings
(via_plating_um, copper_temp_c; copper_thickness_mm one standard weight from the design at
most) and solve again -> compare_results.
From a project file: solve_project (rails one by one, with maps) or solve_tree (the whole
power tree at once, ground return included; the board temperature with thermal). solve_tree
returns tree_id "t1" and a result_id per group ("t1:GND"): probe (with relative_to for the
voltage between two points, across groups too), render_map and cut_current take a group's
id, report the tree's; the tools for one rail result (get_problems, copper_step,
compare_results, compare_revisions, propose_fields) refuse them. solve_tree's reference
({ground_of: "U1"} or {pads: [...]}) only shows the voltages from another 0 V: drops, rises
and verdicts stay from the solve's 0 V. The tree's split of each drop (segments, net_split) is
shown, never judged.
Also from a project file: solve_ac for the PDN impedance |Z|(f) at the project's probes;
solve_noise for a switcher's ripple and the noise it couples into victim nets, judged only
against the user's noise margins (ripple and radiated estimate never judged); solve_tolerance
for each load's tolerance stack-up (DC drop + accuracy, ripple + transient), judged only
against the tolerances the user set and only when every part is known (KiPI's transient
estimate shown, never judged); solve_thermal_transient for the board's temperature over time (the
project's thermal: transient: load states, in sequence), judged only against the limits the user
set there: board temperature, never the die's (hotter and faster than the board under it); give its
time-step error and the parts without heat capacity with the result. All four are heavy: read the
estimate, and ask the user before confirm_large. Set up a project for the user with
write_project (read_project to see one); describe it as KiCad fields with propose_fields (the
user pastes them; KiCad files are never written). Before/after a change in KiCad:
compare_revisions. One standard copper weight up or down on a layer: copper_step.
Signal integrity (lines): si_propose_channel (nothing in it is confirmed: show it; the
user confirms each series value, reference net, driver and receiver, saved with write_project's
si; nothing unconfirmed is simulated) -> si_extract
(Z0 and delay per section, each with its estimated extraction error) -> si_solve (waveforms,
measurements, verdicts) -> si_sweep (one channel solved per value of the project's sweeps: corners,
series_r_ohm, buffers, c_load_f, si.stackup_variants; one kind at a time around the nominal, each
IBIS run over its corners, compared run by run) -> si_export_spice (the built channel as an ngspice
netlist, never run by Coppernicus).
Coupled lines (0.7; si.crosstalk and si.pairs in the project): si_crosstalk (the noise neighbouring
lines couple into a victim) and si_pair (a differential pair's Zdiff, Zcm, skew and waveforms);
heavy, and confirm_large as below; full, quick or super_quick, no target_pct. Here not_judged
also means: a neighbour's drive is assumed (no confirmed channel), a result is within its errors of
a limit, or there is no threshold or limit; it is never a pass. si_propose_channel names the other
net of a likely pair: nothing is a pair until the user confirms it.
IBIS models come from the user's IBIS library only:
si_ibis_import copies a file the user gave into it (nothing else is written), si_ibis_list shows
the library, si_ibis_inspect what Coppernicus reads and uses of a file; vendor files are often
confidential: never quote their contents. A channel whose model file is not in the library is not
solved (si_ibis_not_in_library); its hint says to import the file. si_solve, si_sweep and
si_export_spice are heavy: each makes its estimate first and puts it in the result; over this
machine's memory or the run budget's steps the call is refused (solve_too_large): tell the user the
estimate and ask before confirm_large, never confirm on your own. Receivers are judged only against
the IBIS model's Vinh/Vinl and [Model Spec] limits, a JESD8 preset the user chose, or thresholds
and limits the user set, each verdict citing its source: never invent a threshold or a limit, nor
write one into the project the user did not give. not_judged is an answer, never a pass: report
each item with its reason and what would judge it. Accuracy (the extraction error, timestep_err_v,
the unmodelled-loss warning) is reported, never a fail. si_extract, si_solve and si_sweep take quick
(opt-in): two coarse solves per cut and a pessimistic estimate per section, judged against the
project's si.options.quick_error_pct (default 5 %); a section above it is a warning only, and near a
limit quick leaves more not judged: use the full level (the default) there. extraction_mode in each
result says which ran. They also take super_quick (opt-in, not with quick): an 8h and a 4h solve
per cut at a fixed window, indicative values only and no verdict (every item not judged, never a
fail): never base a decision on it; say it is a super quick result and pass on its disclaimer.
They and si_export_spice take target_pct (5, opt-in, not with quick or super_quick; default the
project's si.options.target_pct): rise-time cells of at most a tenth of the channel's edge (a single
piece may be longer), each Z0 judged as its average +- its stated error (faster than quick cold,
seconds warm; at the target's cells a piece without a reliable estimate is not judged whatever its
length, its cell is split around it); what the cells change in the waveforms is stated by si_solve
only (segmentation_err_pct_of_swing, with the driver's reflections), si_extract's
waveform_bound_pct_of_swing counts one passage of one edge; a channel with no edge time runs the
quick level and says so (its target.fallback), but si_extract stops with si_ibis_not_in_library,
before any solve, when the driver's model file is not in the library (si_ibis_invalid when it cannot
be used): show the user the hint's ways out. Never invent an edge time.
target_pct 0 runs the full level (the reference) even when the project sets si.options.target_pct.
Change quick_error_pct, merge_tolerance_pct or target_pct only when the user asks.
Units are in every key name (_v, _mv, _a, _a_mm2, _mm, _w, _pct). Coordinates are mm in
KiCad's frame (y down); layer names as in KiCad. Board files are only read.
Verdicts (pass/fail) only against the limits the user gives; without limits results are
ranked: do not invent thresholds. Coppernicus's documented current-density default (60 A/mm²
at 1 oz, scaled with each layer's copper thickness) raises attention items (severity
"attention"), never a verdict: report them as such, never as a fail; a max_current_density
the user sets replaces it. Read 'assumptions' and 'warnings' in every result. Errors come
back as {"error": {code, message, hint}}; the hint says what to do.
The mesher: rust by default (Coppernicus's own); the solve tools take mesher ("triangle" is
KiPI's own mesher; it wins over the project's settings.mesher); change it only when the user
asks. Where rust is not installed, a solve that names no mesher meshes with Triangle and says
so in warnings. Each result records it in mesher; compare_results and compare_revisions warn
when two results were meshed differently. The AC mesh edge (the project's ac: max_edge_mm),
when not set, is the mesher's default (rust finer than Triangle's 1.0 mm); AC, noise and
tolerance results give the edge used in ac (max_edge_mm_used, max_edge_mm_from).
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITES_FILE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                              open_world_hint=False)
# Writes a project file; with overwrite: true it replaces one (its comments are not kept).
OVERWRITES_FILE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=False)


class SourceSpec(BaseModel):
    ref: str = Field(description="Part reference, e.g. a regulator 'U3' or a connector 'J1'.")
    voltage_v: float = Field(description="Voltage held at its pins, V.")
    pins: Optional[list[str]] = Field(None, description="Pad numbers or globs such as 'A*'; omit "
                                                        "for every pin of the part on the net.")
    name: str = Field("", description="Optional label.")


class LoadSpec(BaseModel):
    ref: str = Field(description="Part reference, e.g. 'U1'.")
    current_a: float = Field(ge=0, description="Total current drawn, A, split equally across its pins.")
    pins: Optional[list[str]] = Field(None, description="Pad numbers or globs such as 'A*'; omit "
                                                        "for every pin of the part on the net.")
    name: str = Field("", description="Optional label (default: the reference).")


class ThermalSpec(BaseModel):
    """Overrides of the project's ``thermal:`` block for one solve_tree (not saved)."""
    model_config = ConfigDict(extra="forbid")
    ambient_c: Optional[float] = Field(None, description="Ambient temperature, °C (default 25).")
    iterations: Optional[int] = Field(None, ge=1, description="Electro-thermal passes (default 3).")
    airflow_m_s: Optional[float] = Field(None, ge=0, description="Air speed over the board, m/s.")
    grid_mm: Optional[float] = Field(None, ge=0, description="Thermal cell size, mm; 0 = automatic. "
                                     "Coarser cells lower the cost.")
    load_heat: Optional[bool] = Field(None, description="Also the loads' own power as heat.")
    regulator_heat: Optional[Literal["output_pads", "part_pads"]] = Field(None, description=(
        "Where each regulator's conversion loss heats the board: output_pads (KiPI's, at its output "
        "pins) or part_pads (every pad of its own part, the one with its input pins: an "
        "external-inductor buck's IC, not its inductor)."))
    output_part_heat_pct: Optional[dict[str, float]] = Field(None, description=(
        "With part_pads: regulator name (as in the power tree) -> the % of its loss on the pads of "
        "the part its output is held at, when that is another part (an external-inductor buck's "
        "inductor); the rest stays on its own part. Only a share the user gives (from the parts' "
        "data): never estimate one."))
    dissipation_w: Optional[dict[str, float]] = Field(None, description=(
        "Part reference -> the watts it dissipates by itself, as heat on that part's pads, added to "
        "the heat of the copper, links, regulators and loads (replaces the project's whole list). Only "
        "figures the user gives: never estimate or guess one."))
    max_temp_c: Optional[float] = Field(None, description=(
        "Limit on the hottest solved copper, °C. With dissipation_w, or regulator_heat part_pads, it is "
        "not judged, never passed, while any cell of the board is over it (the same for max_rise_c)."))
    max_rise_c: Optional[float] = Field(None, description="Limit on its rise above the ambient, °C.")


class TreeReferenceSpec(BaseModel):
    """Where solve_tree shows the voltages from (a display shift; not saved): one of the two."""
    model_config = ConfigDict(extra="forbid")
    ground_of: Optional[str] = Field(None, description="A part's ground pins as 0 V (e.g. 'U1': a "
                                     "source's, regulator's or load's own ground pins; their mean).")
    pads: Optional[list[str]] = Field(None, description="Pads as 0 V, REF.PAD (glob on the pad: "
                                      "'NT1.*'); their mean. A bare net is refused: not one potential.")


class LimitsSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_drop_pct: Optional[float] = Field(None, gt=0, description="Largest allowed load drop, % "
                                                                  "of the source voltage.")
    max_current_density_a_mm2: Optional[float] = Field(None, gt=0, description="Largest allowed "
                                                       "current density (mean |J| of a spot), "
                                                       "A/mm². Replaces Coppernicus's "
                                                       "current-density default (attention only).")
    max_via_current_a: Optional[float] = Field(None, gt=0, description="Largest allowed current "
                                                                       "per via, A.")
    max_ground_rise_mv: Optional[float] = Field(None, gt=0, description="For a net at 0 V (a ground "
                                                "solved on its own: a 0 V source, its return pins "
                                                "as loads): largest allowed rise of its copper "
                                                "above 0 V, mV. On a supply rail it is not judged "
                                                "(listed in not_judged).")


class ReferenceSpec(BaseModel):
    """The point a probe's delta_v is measured from: a point (layer, x_mm, y_mm) or a pad."""
    model_config = ConfigDict(extra="forbid")
    result_id: Optional[str] = Field(None, description="Where the point is: a rail result or a tree "
                                     "group of the SAME solve (default: the probed one). With pad, "
                                     "the tree id ('t1') or any of its groups: the pad's group is "
                                     "found from its net.")
    layer: Optional[str] = Field(None, description="Copper layer of the point.")
    x_mm: Optional[float] = None
    y_mm: Optional[float] = None
    x: Optional[float] = Field(None, description="Same as x_mm.")
    y: Optional[float] = Field(None, description="Same as y_mm.")
    pad: Optional[str] = Field(None, description="Instead of a point: a pad as REF.PAD (e.g. 'U3.2'), "
                               "its voltage at its centre.")


class PinRefSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    net: str = Field(description="The net of these pins.")
    pins: Optional[list[str]] = Field(None, description="Pad numbers or globs; omit for every pin "
                                                        "of the part on the net.")
    ref: Optional[str] = Field(None, description="Another part (default: the terminal's own).")


class ProjectSourceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str
    voltage_v: float
    pins: Optional[list[str]] = None
    name: Optional[str] = None
    kind: Optional[Literal["source", "ldo", "smps"]] = Field(None, description="source (ideal, the "
                                                             "default), ldo or smps.")
    efficiency: Optional[float] = Field(None, description="A switcher's efficiency, a fraction 0-1.")
    quiescent_a: Optional[float] = Field(None, description="A regulator's quiescent current, A.")
    current_limit_a: Optional[float] = Field(None, gt=0, description="Its rated output current, A "
                                             "(shown next to I_out; in the power tree an I_out "
                                             "above it fails).")
    fsw_hz: Optional[float] = Field(None, gt=0, description="A switcher's switching frequency, Hz: "
                                    "used by a noise aggressor on this source that gives no "
                                    "fsw_hz of its own.")
    extra_pins: Optional[list[str]] = Field(None, description="More pads held at the same voltage on "
                                            "other parts, as REF.PAD (BT5.1, BT5.* for all its pads "
                                            "on the rail): one terminal, e.g. cell holders in "
                                            "parallel.")
    input: Optional[PinRefSpec] = Field(None, description="A regulator's input pins.")
    ground: Optional[PinRefSpec] = None
    extra_ground_pins: Optional[list[str]] = Field(None, description="More pads of its ground "
                                                   "terminal on other parts of the ground net, as "
                                                   "REF.PAD (BT8.1, BT8.* for all its pads there): "
                                                   "with ground, one terminal held at 0 V in the "
                                                   "power tree, e.g. a battery's negative pole on "
                                                   "several cell holders. kind source only.")
    sense: Optional[PinRefSpec] = None
    ground_sense: Optional[PinRefSpec] = None


class ProjectLoadSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str
    current_a: float = Field(ge=0)
    pins: Optional[list[str]] = None
    name: Optional[str] = None
    ground: Optional[PinRefSpec] = Field(None, description="The pins its current returns through.")


class RailSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    net: str
    sources: list[ProjectSourceSpec] = []
    loads: list[ProjectLoadSpec] = []
    limits: Optional["LimitsSpec"] = None
    follow_net_ties: Optional[bool] = None
    override_board_fields: Optional[bool] = Field(None, description="Use this rail even where the "
                                                  "board's KiCad fields define the net.")


class LinkSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    ref: str
    a: PinRefSpec
    b: PinRefSpec
    resistance_ohm: float = Field(ge=0)


class SettingsSpec(BaseModel):
    max_edge_mm: Optional[float] = Field(None, gt=0, description="Largest mesh edge on planes, mm "
                                                                 "(default 0.5).")
    via_plating_um: Optional[float] = Field(None, gt=0, description="Plating of every plated hole, "
                                            "µm (default: the engine's table by hole type).")
    copper_temp_c: Optional[float] = Field(None, description="Copper temperature for ρ(T), °C "
                                                             "(default 20).")
    copper_thickness_mm: Optional[dict[str, float]] = Field(
        None, description="What-if copper thickness by layer name, mm, e.g. {\"B.Cu\": 0.07}. "
                          "Only a standard weight (0.5/1/2/3 oz = 0.0175/0.035/0.070/0.105 mm) "
                          "at most one step from the design's thickness on that layer; anything "
                          "else is refused (real changes are made in KiCad). copper_step does "
                          "the same from a result. The board file is not changed.")
    min_edge_mm: Optional[float] = Field(None, gt=0, description="Advanced: the smallest mesh "
                                         "element, at a plated hole's wall, mm (default: KiPI's "
                                         "0.02). A smaller max_edge_mm does not refine there; this "
                                         "does, to check a small spot at a via.")
    grading: Optional[float] = Field(None, ge=0, le=2, description="Advanced: how fast mesh "
                                     "elements grow away from a plated hole, mm of edge per mm "
                                     "of distance, 0 (off) to 2 (default: KiPI's 0.2).")


Mesher = Annotated[Optional[str], Field(
    description="The mesher: 'rust' (the default) or 'triangle' (KiPI's own); only when the user "
                "asks. Wins over the project's settings.mesher. Named and unavailable here: "
                "mesher_unavailable, with a hint.")]


def _error_result(err: dict) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps({"error": err},
                                                                         ensure_ascii=False))],
                          structured_content={"error": err}, is_error=True)


def _call(name: str, fn, *args, **kwargs):
    """Run a session method; a ServiceError (or a bug) becomes a structured tool error."""
    try:
        return fn(*args, **kwargs)
    except ServiceError as e:
        log.info("%s: %s: %s", name, e.code, e.message)
        return _error_result(e.to_dict())
    except TriangleNotInstalled as e:           # KiPI's own mesher, and only the stand-in here
        log.info("%s: %s: %s", name, e.code, e.message)
        return _error_result(e.to_dict())
    except Exception as e:      # a bug: say so, keep the traceback in the log
        log.exception("%s failed", name)
        return _error_result({"code": E.INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}",
                              "hint": "this is a bug in Coppernicus; the server log has the traceback"})


class _Bridge:
    """Engine progress -> MCP progress notifications, and MCP cancellation -> the engine's
    cancel check. Used from the worker thread a plain ``def`` tool runs in."""

    def __init__(self, ctx: Context):
        self.ctx, self.n = ctx, 0

    def progress(self, text: str) -> None:
        self.n += 1                         # progress must increase with every report
        log.debug("progress: %s", text)
        try:
            anyio.from_thread.run(self.ctx.report_progress, self.n, None, text)
        except Exception:                   # no client listening, or the call is over
            pass

    def cancelled(self) -> bool:
        try:
            anyio.from_thread.check_cancelled()
        except RuntimeError:                # not in an anyio worker thread: never cancelled
            return False
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:               # the backend's cancellation exception
            return True
        return False


def _dump(model: Optional[BaseModel]) -> Optional[dict]:
    return None if model is None else model.model_dump(exclude_none=True)


# ------------------------------------------------- si ibis (Task 3.5: the user's IBIS library, D15, D17)

def _register_si_ibis_tools(mcp: MCPServer) -> None:
    """si_ibis_import (WRITES_FILE: it copies into the user's IBIS library only, D17), si_ibis_list and
    si_ibis_inspect (READ_ONLY; Task 3.4), over :mod:`coppernicus.service.ibis`."""

    @mcp.tool(annotations=WRITES_FILE)
    def si_ibis_import(path: Annotated[str, Field(
            description="Absolute path of the .ibs or .pkg file the user gave (only read).")]
                       ) -> dict[str, Any]:
        """Copy an IBIS (.ibs) file, with the .pkg file next to it that its [Package Model] names, or a
        .pkg file, into the user's IBIS library (a folder outside every project, by default
        Coppernicus/IBIS in the user's Documents, made on this first need; the path is returned).
        Nothing else is written: not the project, not the original. The file is read first: one that
        does not parse is refused (ibis_invalid). Re-importing the same bytes changes nothing. Returns
        each file's reference {library, sha256} (what a project's si.models entry names) and
        project_models, one si.models entry per component, checked by the project loader. Vendor
        IBIS files are often confidential: never quote their contents."""
        if not Path(path).is_absolute():
            return _error_result({"code": E.INVALID_INPUT, "message": f"{path!r} is not an absolute path",
                                  "hint": "give the absolute path of the .ibs or .pkg file"})
        from coppernicus.service import ibis as service
        return _call("si_ibis_import", service.import_ibis, path)

    @mcp.tool(annotations=READ_ONLY)
    def si_ibis_list() -> dict[str, Any]:
        """The user's IBIS library: its folder (library_status "not created yet" until the first
        import), where the folder comes from (library_source: environment, setting or default) and
        each file's name, sha256, size_bytes, components, models and package models; intact false:
        the file changed since it was imported, and projects that use it are refused until it is
        imported again. Nothing is written."""
        from coppernicus.service import ibis as service
        return _call("si_ibis_list", service.list_ibis)

    @mcp.tool(annotations=READ_ONLY)
    def si_ibis_inspect(
            file: Annotated[str, Field(description=(
                "Absolute path of a .ibs or .pkg file the user gave (only read), or the bare name of a file "
                "in the user's IBIS library (as si_ibis_list shows it)."))],
            sha256: Annotated[Optional[str], Field(description=(
                "The sha256 of the library file, when the library holds several files of that name "
                "(si_ibis_list shows them); looks in the library only."))] = None) -> dict[str, Any]:
        """What Coppernicus reads and uses of one IBIS (.ibs) or package (.pkg) file: every keyword of
        the file listed used or ignored, with the reason (informational, unsupported in 0.6, out of
        scope, not read where it stands, unknown: never dropped; the lines that start with '[' and are
        not keyword lines: one ignored entry, malformed, with a warning); each model's status (unsupported
        and why, reduced accuracy with one waveform or [Ramp] only, [Ramp] inconsistent with the
        waveforms, with the numbers) and [Model Spec] (units in the keys); each [Pin] row's package at
        each corner and where it comes from; the package models (mutual terms: the diagonal is used);
        the reader's diagnostics and the limits hit. For a .ibs, the .pkg files that define its
        [Package Model]s are read too (next to it, or in the library). Nothing is written. Vendor IBIS
        files are often confidential: never quote their contents."""
        from coppernicus.service import ibis as service
        if Path(file).is_absolute():
            return _call("si_ibis_inspect", service.ibis_inspect, file, sha256=sha256)
        if Path(file).name != file:
            return _error_result({"code": E.INVALID_INPUT, "message": f"{file!r} is not an absolute path nor "
                                  "a library file name",
                                  "hint": "give the absolute path of the .ibs or .pkg file, or the name of a "
                                          "file in the IBIS library (si_ibis_list)"})
        return _call("si_ibis_inspect", service.ibis_inspect, file, sha256=sha256, library_only=True)


# ------------------------------------------------------------- si (Task 2.6: propose, extract, solve)

def _register_si_tools(mcp: MCPServer, session: Session) -> None:
    """si_propose_channel (READ_ONLY: it reads the board), si_extract, si_solve and si_sweep (WRITES_FILE, as
    the PDN solve tools: they read the board and the project and write their CSV, PNG and summary files
    into this server's output folder) and si_export_spice (WRITES_FILE: the netlist), over
    :mod:`coppernicus.service.si`, the path the CLI takes (A1)."""
    from coppernicus.service import si as service

    @mcp.tool(annotations=READ_ONLY)
    def si_propose_channel(board_path: Annotated[str, Field(
                               description="Absolute path to the board file (.kicad_pcb, ...).")],
                           net: Annotated[Optional[str], Field(
                               description="The channel's start net (or give driver).")] = None,
                           driver: Annotated[Optional[str], Field(
                               description="The driver pin 'REF.PIN' (e.g. 'U1.1'): its net starts the "
                                           "channel.")] = None,
                           window_mm: Annotated[Optional[float], Field(
                               description="How far from the channel's copper reference candidates are "
                                           "looked for, mm (default: 30 x the nearest dielectric).")] = None,
                           ) -> dict[str, Any]:
        """An SI channel proposal, as `coppernicus si propose --json`: the nets from the driver through
        series parts (values read from their KiCad Value), shunt parts, end points, the driver
        candidates and receivers, the reference nets per layer with their overlap, issues, and the
        si: channels: entry to save. NOTHING in it is confirmed: show it to the user, who confirms
        each series value and reference net (write_project with si) before si_extract or si_solve.
        When a net of the channel looks like half of a differential pair by its name, `pair` gives the
        other net and a suggested si: pairs: entry with confirmed: false."""
        return _call("si_propose_channel", service.si_propose_channel, board_path, net=net, driver=driver,
                     window_mm=window_mm, session=session)

    @mcp.tool(annotations=WRITES_FILE)
    def si_extract(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                  "*.coppernicus.yml project file.")],
                   ctx: Context,
                   channels: Annotated[Optional[list[str]], Field(
                       description="Channels to extract (default: every one).")] = None,
                   quick: Annotated[bool, Field(
                       description="The quick level (opt-in): a 4h and a 2h solve per section, no "
                                   "extrapolation, box check or skin factor; each Z0 and delay estimated "
                                   "from its 4h -> 2h change, within the target when at most the "
                                   "project's si.options.quick_error_pct (default 5 %, at most 10); each "
                                   "section flagged quick, one warning per channel.")] = False,
                   super_quick: Annotated[bool, Field(
                       description="The super quick level (opt-in, not with quick): an 8h and a 4h solve per "
                                   "section at a fixed window, no material ranges; indicative values only, "
                                   "no verdict (every item not judged); each section flagged super_quick, "
                                   "the disclaimer in the result. Never for a decision: use quick or the "
                                   "full level.")] = False,
                   target_pct: Annotated[Optional[float], Field(
                       description="The accuracy target (opt-in, 5; not with quick or super_quick): "
                                   "rise-time cells of at most a tenth of the channel's edge t_r (its "
                                   "driver's or stimulus'; a single piece may be longer), each Z0 judged "
                                   "as its average +- its stated error, its pieces' extremes shown, not "
                                   "judged; a channel with no edge "
                                   "time runs the quick level and says so. Default: the project's "
                                   "si.options.target_pct, else the full level; 0: the full level even "
                                   "when the project sets si.options.target_pct.")] = None,
                   ) -> dict[str, Any]:
        """The line constants of the project's SI channels, as `coppernicus si extract --json`: per
        channel its routes and sections (Z0, delay, R, L, C, G per length) with each one's estimated
        extraction error, the discontinuities, and each section's Z0 band judged against the
        channel's limits z0_min_ohm / z0_max_ohm (inside passes, outside fails, across a limit not
        judged; without limits nothing is judged). The accuracy is reported, never a fail. A channel
        with an unconfirmed reference net or series value is blocked (its entry gives the error),
        the others run. Each channel's `estimate` counts what it solves: the cuts, the relevance
        distance's cuts and the material ranges' 2h solves, less those cached (not refused: memory
        per cut is small). Files go to this server's output folder."""
        bridge = _Bridge(ctx)
        return _call("si_extract", service.si_extract, project_path, channels, progress=bridge.progress,
                     cancelled=bridge.cancelled, session=session, quick=quick, super_quick=super_quick,
                     target_pct=target_pct)

    @mcp.tool(annotations=WRITES_FILE)
    def si_solve(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                "*.coppernicus.yml project file.")],
                 ctx: Context,
                 channels: Annotated[Optional[list[str]], Field(
                     description="Channels to solve (default: every one).")] = None,
                 confirm_large: Annotated[bool, Field(
                     description="Solve even when the estimate exceeds this machine's memory or the run "
                                 "budget's steps (otherwise refused with the estimate: solve_too_large). Ask "
                                 "the user first.")] = False,
                 quick: Annotated[bool, Field(
                     description="The quick level (opt-in): a 4h and a 2h solve per section, no "
                                 "extrapolation, box check or skin factor; each Z0 and delay estimated from "
                                 "its 4h -> 2h change, within the target when at most the project's "
                                 "si.options.quick_error_pct (default 5 %, at most 10); each section "
                                 "flagged quick, one warning per channel.")] = False,
                 super_quick: Annotated[bool, Field(
                     description="The super quick level (opt-in, not with quick): an 8h and a 4h solve per "
                                 "section at a fixed window, no material ranges; indicative values only, "
                                 "no verdict (every item not judged); each section flagged super_quick, the "
                                 "disclaimer in the result. Never for a decision: use quick or the full "
                                 "level.")] = False,
                 target_pct: Annotated[Optional[float], Field(
                     description="The accuracy target (opt-in, 5; not with quick or super_quick): rise-time "
                                 "cells of at most a tenth of the channel's edge t_r (its driver's or "
                                 "stimulus'; a single piece may be longer), each Z0 judged as its average "
                                 "+- its stated error, its pieces' extremes shown, not judged; a channel "
                                 "with no edge time runs the quick "
                                 "level and says so. Default: the project's si.options.target_pct, else the "
                                 "full level; 0: the full level even when the project sets "
                                 "si.options.target_pct.")] = None,
                 ) -> dict[str, Any]:
        """The SI channels' transient, as `coppernicus si solve --json`: each channel extracted, built
        and solved at an accepted time step per corner (simple models: one corner, nominal; a channel
        with an IBIS end: its driver's corners, typ, min and max by default, the model resolved in the
        user's IBIS library, a model not there leaving its channel not judged), every probe measured
        (levels, overshoot, rise and fall, settling, ringback, noise margins) and the delays pad to
        pad; the receivers judged against their thresholds and the channel's limits, with the source
        of each limit (D8); its Z0 sections as si_extract judges them. Each
        corner gives its accuracy (timestep_err_v, the extraction's error): reported, never a fail.
        Without thresholds or limits nothing is judged (do not invent them: ask the user, or a
        JESD8 preset the user chooses). Heavy: the estimate (extraction cuts and time, transient
        steps, memory and time) is in the result; over this machine's memory or the run budget's
        steps nothing is solved and the call is refused (solve_too_large) unless confirm_large; a
        channel over the budget while it runs is that channel's error, the others kept. Progress
        reports each stage and the transient's percent. Waveform CSV and PNG and the Z0 PNG go to
        this server's output folder (paths in the result)."""
        bridge = _Bridge(ctx)
        return _call("si_solve", service.solve_si, project_path, channels, confirm_large=confirm_large,
                     progress=bridge.progress, cancelled=bridge.cancelled, session=session, quick=quick,
                     super_quick=super_quick, target_pct=target_pct)

    @mcp.tool(annotations=WRITES_FILE)
    def si_export_spice(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                       "*.coppernicus.yml project file.")],
                        ctx: Context,
                        channel: Annotated[Optional[str], Field(
                            description="The channel (needed when the project has several).")] = None,
                        path: Annotated[Optional[str], Field(
                            description="Absolute path of the netlist to write (.cir, .sp or .spice; "
                                        "replaced if it exists); default: this server's output "
                                        "folder.")] = None,
                        corner: Annotated[Optional[str], Field(
                            description="The corner (simple models: nominal; IBIS: typ, min or max); "
                                        "default: typ for a channel with an IBIS end, nominal "
                                        "otherwise.")] = None,
                        confirm_large: Annotated[bool, Field(
                            description="Solve even when the estimate exceeds this machine's memory or the "
                                        "run budget's steps. Ask the user first.")] = False,
                        target_pct: Annotated[Optional[float], Field(
                            description="The accuracy target (opt-in, 5), as si_solve's. Default: the "
                                        "project's si.options.target_pct, else the full level; 0: the "
                                        "full level even when the project sets it.")] = None,
                        group: Annotated[Optional[str], Field(
                            description="A crosstalk group instead of a channel: its coupled "
                                        "circuit, in the run with the largest noise.")] = None,
                        pair: Annotated[Optional[str], Field(
                            description="A differential pair of si: pairs: instead of a channel: "
                                        "its coupled circuit.")] = None,
                        ) -> dict[str, Any]:
        """One SI channel's built circuit as an ngspice netlist, as `coppernicus si export --json`: the
        channel solved as si_solve does, then written at the corner's accepted step (.tran h window 0
        h) with Coppernicus's version, the channel and the assumptions in its header; only element
        lines, .tran and .end (never .control, shell or .include). Returns the file, its size, the
        step and stop, and each probe's netlist vector (e.g. v(n3_clk)). Coppernicus never runs the
        netlist: it is for the user's own simulator."""
        if path is not None and not Path(path).is_absolute():
            return _error_result({"code": E.INVALID_INPUT, "message": f"{path!r} is not an absolute path",
                                  "hint": "give the absolute path of the .cir file, or none for the output "
                                          "folder"})
        bridge = _Bridge(ctx)
        return _call("si_export_spice", service.si_export_spice, project_path, channel, path, corner=corner,
                     confirm_large=confirm_large, progress=bridge.progress, cancelled=bridge.cancelled,
                     session=session, target_pct=target_pct, group=group, pair=pair)

    @mcp.tool(annotations=WRITES_FILE)
    def si_sweep(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                "*.coppernicus.yml project file.")],
                 ctx: Context,
                 channel: Annotated[Optional[str], Field(
                     description="The channel (needed when the project has several).")] = None,
                 kinds: Annotated[Optional[list[str]], Field(
                     description="The kinds to sweep: corners, series_r_ohm, buffers, c_load_f, "
                                 "stackup_variants (default: every kind the project defines for the "
                                 "channel; corners for a channel with an IBIS end).")] = None,
                 confirm_large: Annotated[bool, Field(
                     description="Sweep even when a run's estimate (its first pair, as si_solve's channel) "
                                 "exceeds this machine's memory or the run budget's steps (otherwise refused "
                                 "with that run's estimate as soon as it is built, before any transient: "
                                 "solve_too_large). The sweep's totals (expected and worst case) are "
                                 "reported, never refused. Ask the user first.")] = False,
                 quick: Annotated[bool, Field(
                     description="The quick level (opt-in): a 4h and a 2h solve per section, no "
                                 "extrapolation, box check or skin factor; each Z0 and delay estimated from "
                                 "its 4h -> 2h change, within the target when at most the project's "
                                 "si.options.quick_error_pct (default 5 %, at most 10); each section "
                                 "flagged quick, one warning per channel.")] = False,
                 super_quick: Annotated[bool, Field(
                     description="The super quick level (opt-in, not with quick): an 8h and a 4h solve per "
                                 "section at a fixed window, no material ranges; indicative values only, "
                                 "no verdict (every item not judged); each section flagged super_quick, the "
                                 "disclaimer in the result. Never for a decision: use quick or the full "
                                 "level.")] = False,
                 target_pct: Annotated[Optional[float], Field(
                     description="The accuracy target (opt-in, 5; not with quick or super_quick): rise-time "
                                 "cells of at most a tenth of the channel's edge t_r (its driver's or "
                                 "stimulus'; a single piece may be longer), each Z0 judged as its average "
                                 "+- its stated error, its pieces' extremes shown, not judged; a channel "
                                 "with no edge time runs the quick "
                                 "level and says so. Default: the project's si.options.target_pct, else the "
                                 "full level; 0: the full level even when the project sets "
                                 "si.options.target_pct.")] = None,
                 ) -> dict[str, Any]:
        """One SI channel solved per sweep value, as `coppernicus si sweep --json` (D9): the nominal channel,
        then each value of each kind the project defines (the channel's sweep: series_r_ohm per series
        resistor, buffers for the IBIS driver (a [Model Selector] runs each entry), c_load_f at the
        receivers; si.stackup_variants, re-extracted), one kind at a time; a channel with an IBIS end runs
        every run over its corners (corners, its default kind: the nominal compared across them). Per run:
        its measurements, verdicts (as si_solve: only against thresholds and limits the user set) and
        accuracy, and its extraction counts (the series R and C load runs reuse the nominal extraction:
        reused_cuts, none looked up); a buffer that is the nominal's own, or already run, adds no run
        (skipped_runs); a comparison table, one overlay PNG per kind, the waveforms CSV. Rule D: the step
        accepted on the first run is reused by the others (a reused run's timestep error is the first run's
        estimate, or its own line-interpolation bound when larger). Heavy: the estimate is in the result,
        the extractions (cuts to solve, at most) and the transients (grid steps expected and worst case);
        each run is checked as si_solve checks a channel once it is built, and one over this machine's
        memory or the run budget's steps stops the call before any transient (solve_too_large) unless
        confirm_large. A run that fails is that run's error, the others kept; a cancel after a finished run
        keeps the finished runs (verdict error, cancelled says after how many); a channel whose IBIS model
        file is not in the library is not swept (si_ibis_not_in_library, with the import hint). To sweep
        other values, write them into the project first (write_project)."""
        bridge = _Bridge(ctx)
        return _call("si_sweep", service.solve_si, project_path, channel, kinds or True,
                     confirm_large=confirm_large, progress=bridge.progress, cancelled=bridge.cancelled,
                     session=session, quick=quick, super_quick=super_quick, target_pct=target_pct)


# ------------------------------------------------------------- si, coupled lines (0.7)

_Project = Annotated[str, Field(description="Absolute path to a *.coppernicus.yml project file.")]
_Confirm = Annotated[bool, Field(description="Solve even when the estimate exceeds this machine's memory "
                                             "or the run budget's steps (otherwise refused with the "
                                             "estimate: solve_too_large). Ask the user first.")]
_Quick = Annotated[bool, Field(description="The quick level (opt-in): coarser solves and a pessimistic "
                                           "estimated error; near a limit more is not judged.")]
_SuperQuick = Annotated[bool, Field(description="The super quick level (opt-in, not with quick): indicative "
                                                "values only, no verdict. Never for a decision.")]


def _register_si_coupled_tools(mcp: MCPServer, session: Session) -> None:
    """si_crosstalk and si_pair (WRITES_FILE, as si_solve), over
    :mod:`coppernicus.service.si_crosstalk` and :mod:`coppernicus.service.si_pair`, the path the CLI
    takes. The services are imported at the first call."""

    def run(ctx: Context, solve, project_path: str, **options):
        bridge = _Bridge(ctx)
        return solve(project_path, progress=bridge.progress, cancelled=bridge.cancelled, session=session,
                     **options)

    @mcp.tool(annotations=WRITES_FILE)
    def si_crosstalk(project_path: _Project, ctx: Context,
                     group: Annotated[Optional[str], Field(
                         description="A group of si: crosstalk: (default: every one).")] = None,
                     find_only: Annotated[bool, Field(
                         description="Find and rank the neighbours only: no transient, nothing "
                                     "judged.")] = False,
                     confirm_large: _Confirm = False, quick: _Quick = False,
                     super_quick: _SuperQuick = False) -> dict[str, Any]:
        """The noise neighbouring lines couple into a victim line, as `coppernicus si crosstalk --json`,
        for the project's si: crosstalk: groups: each neighbour with its near-end and far-end noise
        (or why it is not simulated), the victim's noise in the runs made (other delays can be
        worse), and verdicts only against the receiver's thresholds or the user's limit, each with
        its source. not_judged is never a pass: a neighbour's drive assumed, an unreliable error, a
        result within its errors of a limit, no threshold or limit, or super_quick. A neighbour is
        an aggressor only through a channel with a confirmed driver. No accuracy target here
        (full, quick or super_quick). Heavy: the estimate is in the result; over budget the call is
        refused (solve_too_large) unless confirm_large."""
        from coppernicus.service.si_crosstalk import solve_crosstalk
        return _call("si_crosstalk", run, ctx, solve_crosstalk, project_path, group=group,
                     find_only=find_only, confirm_large=confirm_large, quick=quick, super_quick=super_quick)

    @mcp.tool(annotations=WRITES_FILE)
    def si_pair(project_path: _Project, ctx: Context,
                pair: Annotated[Optional[str], Field(
                    description="A pair of si: pairs: (default: every one).")] = None,
                extract_only: Annotated[bool, Field(
                    description="The line constants only: no transient.")] = False,
                confirm_large: _Confirm = False, quick: _Quick = False,
                super_quick: _SuperQuick = False) -> dict[str, Any]:
        """A differential pair, as `coppernicus si pair --json`, for the project's si: pairs:: Zodd,
        Zeven, Zdiff and Zcm per section with their errors, uncoupled lengths, length difference,
        skew and the waveforms of P, N, difference and common mode. The two lines are driven by two
        single-ended buffers, not a true differential one (the result says so). Zdiff and Zcm are
        judged only against the user's limits, skew only against skew_max_s; not_judged (a value
        within its error of a limit, no limit, super_quick) is never a pass. No accuracy target
        here (full, quick or super_quick). Heavy: the estimate is in the result; over budget the
        call is refused (solve_too_large) unless confirm_large."""
        from coppernicus.service.si_pair import solve_pair
        return _call("si_pair", run, ctx, solve_pair, project_path, pair=pair, extract_only=extract_only,
                     confirm_large=confirm_large, quick=quick, super_quick=super_quick)


def build_server(session: Optional[Session] = None, log_level: str = "INFO") -> MCPServer:
    """The MCP server with Coppernicus's tools, over ``session`` (a new one by default)."""
    session = session or Session()
    mcp = MCPServer("coppernicus", title="Coppernicus", version=__version__,
                    instructions=INSTRUCTIONS, log_level=log_level)
    _register_si_ibis_tools(mcp)                 # si_ibis_import, si_ibis_list (3.5), si_ibis_inspect (3.4)
    _register_si_tools(mcp, session)             # si_propose_channel, si_extract, si_solve, si_export_spice,
                                                 # si_sweep
    _register_si_coupled_tools(mcp, session)     # si_crosstalk, si_pair (0.7)

    @mcp.tool(annotations=READ_ONLY)
    def open_board(path: Annotated[str, Field(description="Absolute path to a .kicad_pcb (or ODB++, "
                                                          "HyperLynx, EasyEDA Pro .epro2 (experimental), "
                                                          "KiPI snapshot) file.")]
                   ) -> dict[str, Any]:
        """Open a board read-only. Returns board_id, copper layers with thickness, counts,
        outline bounding box and import warnings. Reopening an unchanged file returns the
        same board_id."""
        return _call("open_board", session.open_board, path)

    @mcp.tool(annotations=READ_ONLY)
    def list_nets(board_id: str,
                  kind: Literal["power_or_ground", "power", "ground", "signal", "all"] = "power_or_ground",
                  filter: Annotated[Optional[str], Field(
                      description="Case-insensitive substring, or a glob over whole names "
                                  "such as '+3V*'.")] = None,
                  limit: Annotated[int, Field(ge=1, le=5000)] = 200) -> dict[str, Any]:
        """Nets of an open board with their kind (a name-and-zone heuristic) and the copper
        layers each one is on."""
        return _call("list_nets", session.list_nets, board_id, kind, filter, limit)

    @mcp.tool(annotations=READ_ONLY)
    def net_parts(board_id: str, net: str) -> dict[str, Any]:
        """Parts on a net with value, footprint and pins (to choose sources and loads), and
        the net ties that join it to other nets (solved as shorts)."""
        return _call("net_parts", session.net_parts, board_id, net)

    @mcp.tool(annotations=READ_ONLY)
    def board_fields(board_id: str) -> dict[str, Any]:
        """The board's KiCad footprint fields (PI_RAIL, PI_SOURCE, PI_LOAD, PI_PINS,
        PI_LIMIT_DROP, PI_KIND, PI_EFF, PI_IQ, PI_VOUT, PI_IMAX, PI_FSW, PI_INPUT, PI_GND,
        PI_SOURCE_REF, PI_GND_REF, PI_LINK, PI_LINK_PINS...; KiCad board files only) and the rails and
        links they describe, each value with the field it came from. Library-only parts
        (PI_KIND, PI_EFF, PI_IQ, PI_VOUT, PI_IMAX, PI_FSW without PI_RAIL) make no rail.
        A load's PI_TOL / PI_DC_TOL / PI_AC_TOL and a source's PI_ACC are in its rail entry, or
        in part_tolerances without PI_RAIL; capacitors (PI_C, PI_ESR, PI_ESL, PI_VRATED,
        PI_DIELECTRIC) gives each capacitor's model, or in missing what it lacks (no model:
        its AC probes and noise victims are not judged).
        Nothing is solved; solve_project and solve_tree use them by default. If you copy these
        values into solve_rail, say they come from the KiCad fields."""
        return _call("board_fields", session.board_fields, board_id)

    @mcp.tool(annotations=READ_ONLY)
    def solve_rail(board_id: str, net: str, sources: list[SourceSpec], loads: list[LoadSpec],
                   ctx: Context, limits: Optional[LimitsSpec] = None,
                   settings: Optional[SettingsSpec] = None, follow_net_ties: bool = True,
                   top: Annotated[int, Field(ge=1, le=50, description="Hotspots and vias to rank.")] = 5,
                   mesher: Mesher = None) -> dict[str, Any]:
        """Solve the DC voltage drop and current density of one power net. Sources hold
        voltage_v on their pins; loads draw current_a split equally across their pins.
        Returns result_id and a summary: load voltages and drops, max drop, loss per layer,
        busiest layer, top problems, verdict (only against the limits given), assumptions
        and warnings. No project: only the loads given are drawn (solve_project also draws
        the regulator inputs and links a rail feeds, estimated)."""
        bridge = _Bridge(ctx)
        return _call("solve_rail", session.solve_rail, board_id, net,
                     [s.model_dump() for s in sources], [ld.model_dump() for ld in loads],
                     _dump(limits), _dump(settings), follow_net_ties, top,
                     progress=bridge.progress, cancelled=bridge.cancelled, mesher=mesher)

    @mcp.tool(annotations=READ_ONLY)
    def get_problems(result_id: str, limits: Optional[LimitsSpec] = None,
                     top: Annotated[int, Field(ge=1, le=50)] = 5) -> dict[str, Any]:
        """Ranked problems of a result (loads by drop, current-crowding spots by mean |J|,
        vias by current), each with layer and x/y in mm and a severity: fail (over a limit
        given), attention (a spot above Coppernicus's current-density default: never a
        verdict) or info. Pass limits to re-judge without solving again (default: the limits
        given at solve time). Rail results only: a tree group's problems are in solve_tree's
        groups[].problems."""
        return _call("get_problems", session.get_problems, result_id,
                     None if limits is None else _dump(limits), top)

    @mcp.tool(annotations=WRITES_FILE)
    def render_map(result_id: str, layer: Annotated[Optional[str], Field(
                       description="Copper layer name; default: the layer with the most "
                                   "copper loss.")] = None,
                   field: Literal["drop", "voltage", "current"] = "drop",
                   region_mm: Annotated[Optional[list[float]], Field(
                       min_length=4, max_length=4,
                       description="Zoom to [x_min, y_min, x_max, y_max], mm.")] = None,
                   dpi: Annotated[int, Field(ge=50, le=300)] = 110) -> CallToolResult:
        """A colour map of one layer of a result as a PNG image (also saved; the path is
        returned): voltage drop (mV), voltage (V) or current density (A/mm²), with sources,
        loads and current-crowding spots marked. result_id may be a power-tree group's
        ('t1:GND' from solve_tree; on a ground the drop map is its rise above 0 V)."""
        out = _call("render_map", session.render_map, result_id, layer, field, region_mm, dpi)
        if isinstance(out, CallToolResult):
            return out
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(out, ensure_ascii=False)),
                                       Image(path=out["path"]).to_image_content()],
                              structured_content=out)

    @mcp.tool(annotations=READ_ONLY)
    def probe(result_id: str, layer: str, x_mm: float, y_mm: float,
              relative_to: Annotated[Optional[ReferenceSpec], Field(
                  description="Also give delta_v: this point's voltage minus the voltage at "
                              "this point or pad of the same solve.")] = None) -> dict[str, Any]:
        """Voltage, drop and current density (magnitude and vector) at a point of a layer.
        Off copper, says which layers have copper there and where the nearest copper is.
        result_id may be a power-tree group's ('t1:GND', 't1:+3V3' from solve_tree): the
        answer then has group, kind (rail or ground), drop_word ('drop', 'rise' or 'shift')
        with drop_unit naming what drop_mv measures, and net where it is known exactly.
        relative_to ({layer, x_mm, y_mm} or {pad: 'U3.2'}, result_id for another group of the
        same tree) adds delta_v and the reference's own reading: e.g. a chip's supply pad
        against its ground pad is the voltage across it."""
        return _call("probe", session.probe, result_id, layer, x_mm, y_mm, _dump(relative_to))

    @mcp.tool(annotations=READ_ONLY)
    def cut_current(result_id: str, layer: str, x1_mm: float, y1_mm: float, x2_mm: float,
                    y2_mm: float) -> dict[str, Any]:
        """Cross-section along the segment (x1, y1)→(x2, y2) on one layer: copper width
        crossed, current through it (∫ J·n t ds, signed along 'normal'), mean and max |J|.
        Use it to measure a neck or bottleneck. result_id may be a power-tree group's
        ('t1:GND')."""
        return _call("cut_current", session.cut_current, result_id, layer, [x1_mm, y1_mm],
                     [x2_mm, y2_mm])

    @mcp.tool(annotations=READ_ONLY)
    def compare_results(result_a: str, result_b: str) -> dict[str, Any]:
        """What-if deltas b − a between two results: settings changed, max drop, loss, drop per
        load and loss per layer, and both verdicts; a warning when they were meshed by different
        meshers. Rail results only (not tree groups)."""
        return _call("compare_results", session.compare_results, result_a, result_b)

    @mcp.tool(annotations=READ_ONLY)
    def solve_project(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                     "*.coppernicus.yml project file.")],
                      ctx: Context,
                      rails: Annotated[Optional[list[str]], Field(
                          description="Nets to solve; default all.")] = None,
                      top: Annotated[int, Field(ge=1, le=50)] = 5,
                      use_board_fields: Annotated[Optional[bool], Field(
                          description="false: ignore the board's KiCad footprint fields (PI_RAIL, "
                                      "PI_SOURCE, PI_LOAD, ...); default: the project file's "
                                      "use_board_fields, which is on.")] = None,
                      mesher: Mesher = None,
                      ) -> dict[str, Any]:
        """Solve the rails of a project file with its sources, loads, limits and settings
        (including its optional what-if copper_thickness_mm, named in each rail's
        assumptions). Each rail also draws the regulator inputs and links it feeds, estimated
        at nominal voltages: loads with "estimated": true. Returns one solve_rail summary
        (with result_id) per rail, a rail that fails reported in place, a rail with nothing
        to draw as skipped, and an overall verdict. Rails also come from the board's KiCad
        footprint fields (on by default), which win over a project-file rail of the same net
        unless it sets override_board_fields: each summary has from_board_fields,
        overrides_board_fields and board_fields_warnings, and its assumptions give each value
        with its field ("from KiCad field PI_LOAD ...")."""
        bridge = _Bridge(ctx)
        return _call("solve_project", session.solve_project, project_path, rails, top,
                     progress=bridge.progress, cancelled=bridge.cancelled,
                     use_board_fields=use_board_fields, mesher=mesher)

    @mcp.tool(annotations=READ_ONLY)
    def solve_tree(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                  "*.coppernicus.yml project file.")],
                   ctx: Context,
                   top: Annotated[int, Field(ge=1, le=50)] = 5,
                   use_board_fields: Annotated[Optional[bool], Field(
                       description="false: ignore the board's KiCad footprint fields (PI_RAIL, "
                                   "PI_SOURCE, PI_LOAD, ...); default: the project file's "
                                   "use_board_fields, which is on.")] = None,
                   thermal: Annotated[Optional[bool], Field(
                       description="true: also solve the board temperature (electro-thermal, "
                                   "heavier); false: the plain tree; default: the project's "
                                   "thermal.enabled.")] = None,
                   thermal_options: Annotated[Optional[ThermalSpec], Field(
                       description="Overrides of the project's thermal: block for this solve "
                                   "(not saved); given, they imply thermal: true.")] = None,
                   confirm_large: Annotated[bool, Field(
                       description="Solve even when the estimate exceeds this machine's memory "
                                   "(otherwise refused with the estimate: solve_too_large). Ask "
                                   "the user first.")] = False,
                   reference: Annotated[Optional[TreeReferenceSpec], Field(
                       description="Show the voltages from 0 V at a part's ground pins "
                                   "({ground_of: 'U1'}) or at pads ({pads: ['R12.2']}), for this "
                                   "solve only (not saved; replaces the project's tree: reference). "
                                   "A display shift: every value stays in the solve's frame, the "
                                   "document adds reference.offset_v to subtract from an absolute "
                                   "voltage; drops, rises and verdicts are from the solve's 0 V.")] = None,
                   mesher: Mesher = None,
                      ) -> dict[str, Any]:
        """Solve a project's whole power tree at once: every rail and ground group together,
        with the regulators' input currents and the ground return computed exactly (when a
        ground net is solved, loads and regulators need their ground pins). Returns the VRM,
        load, link and group tables, each group's problems ("load" on a rail; "rise" and
        "return" on a ground), the verdict per group
        against the project's own limits, assumptions and warnings: the same document as
        `coppernicus solve --tree --json`, plus tree_id ('t1') and each group's result_id
        ('t1:GND', split on the first ':'). probe, render_map and cut_current take a group's
        result_id, report the tree_id; the tree is kept as one result and dropped from
        memory whole (solve again if a call says result_evicted). With the board temperature, the
        document has `thermal` (verdict, peak, per-layer rows, history, load drops at the
        ambient and electro-thermal) and `thermal_estimate` (grid, unknowns, memory against
        this machine's), given before the solve starts. Each VRM has v_out_across_v (V out
        across its own pins); `reference` {label, pads, offset_v, spread_v, given} says where
        the voltages are shown from (the solve's 0 V unless one is given); a probe on a group
        adds voltage_from_reference_v."""
        bridge = _Bridge(ctx)
        return _call("solve_tree", session.solve_tree, project_path, top,
                     progress=bridge.progress, cancelled=bridge.cancelled,
                     use_board_fields=use_board_fields, thermal=thermal,
                     thermal_options=(thermal_options.model_dump(exclude_none=True)
                                      if thermal_options is not None else None),
                     confirm_large=confirm_large,
                     reference=(reference.model_dump(exclude_none=True)
                                if reference is not None else None),
                     mesher=mesher)

    @mcp.tool(annotations=WRITES_FILE)
    def solve_ac(project_path: Annotated[str, Field(description="Absolute path to a *.coppernicus.yml "
                                                                 "project file with probes.")],
                 ctx: Context,
                 rails: Annotated[Optional[list[str]], Field(
                     description="Nets of the rails to solve (default: every rail a probe is on).")] = None,
                 confirm_large: Annotated[bool, Field(
                     description="Solve even when the estimate exceeds this machine's memory "
                                 "(otherwise refused with the estimate: solve_too_large). Ask the "
                                 "user first.")] = False,
                 use_board_fields: Annotated[Optional[bool], Field(
                     description="false: ignore the board's KiCad footprint fields.")] = None,
                 mesher: Mesher = None,
                 ) -> dict[str, Any]:
        """The open-loop PDN impedance |Z|(f) at the project's probes (probes:, capacitors: and
        ac: in the project file), rail by rail: the same document as `coppernicus ac --json`
        (kind ac_impedance, verdict against the probes' own targets only, rails with their
        probes' worst |Z| and where, csv_file and png_file of |Z|(f), assumptions, warnings,
        stats with memory_peak_mb). Heavy (minutes and GBs on a large board): each rail is
        sized first, in `estimate` (mesh, ports, frequencies, unknowns, memory against this
        machine's); over this machine's memory nothing is solved and the call is refused
        (solve_too_large) unless confirm_large. Files go to this server's output folder."""
        bridge = _Bridge(ctx)
        return _call("solve_ac", session.solve_ac, project_path, rails, progress=bridge.progress,
                     cancelled=bridge.cancelled, confirm_large=confirm_large,
                     use_board_fields=use_board_fields, mesher=mesher)

    @mcp.tool(annotations=WRITES_FILE)
    def solve_noise(project_path: Annotated[str, Field(description="Absolute path to a *.coppernicus.yml "
                                                                    "project file with aggressors.")],
                    ctx: Context,
                    aggressors: Annotated[Optional[list[str]], Field(
                        description="Names of the aggressors to solve (default: every one).")] = None,
                    confirm_large: Annotated[bool, Field(
                        description="Solve even when the estimate exceeds this machine's memory "
                                    "(otherwise refused with the estimate: solve_too_large). Ask the "
                                    "user first.")] = False,
                    use_board_fields: Annotated[Optional[bool], Field(
                        description="false: ignore the board's KiCad footprint fields.")] = None,
                    mesher: Mesher = None,
                    ) -> dict[str, Any]:
        """The DC-DC ripple and coupled noise of the project's switching regulators (aggressors:,
        victims:, noise: in the project file), aggressor by aggressor: the same document as
        `coppernicus noise --json` (kind noise, verdict, failed and not_judged with each entry's
        aggressor; per aggressor its hot loops, ripple, victims with peak, margin and reason,
        stand_ins, assumptions, warnings, csv_file and png_files). The verdict comes only from
        the noise margins the user set (noise_margin_v, a preset's own, or the JESD8 levels of
        an entered logic_v); a KiPI default standing in for a value (stand_ins) makes a victim
        not judged, never a pass. A line already past its threshold when idle has no margin
        left (margin_mv negative, ratio null): with the terminations entered (custom) it fails
        whatever the stand-ins; on a preset it is not judged, with the reason. The ripple and
        the radiated estimate are never judged. Heavy
        (minutes and GBs on a large board): each aggressor is sized first, in `estimate`
        (harmonics, board model mesh, ports, field solves, unknowns, memory against this
        machine's); over this machine's memory nothing is solved and the call is refused
        (solve_too_large) unless confirm_large. Files go to this server's output folder."""
        bridge = _Bridge(ctx)
        return _call("solve_noise", session.solve_noise, project_path, aggressors,
                     progress=bridge.progress, cancelled=bridge.cancelled,
                     confirm_large=confirm_large, use_board_fields=use_board_fields, mesher=mesher)

    @mcp.tool(annotations=WRITES_FILE)
    def solve_tolerance(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                        "*.coppernicus.yml project file.")],
                        ctx: Context,
                        skip_ac: Annotated[bool, Field(
                            description="No AC solve: KiPI's transient estimate (shown, never judged) "
                                        "is left out.")] = False,
                        skip_noise: Annotated[bool, Field(
                            description="No noise solve: the ripple of the aggressors is left missing "
                                        "(not judged).")] = False,
                        confirm_large: Annotated[bool, Field(
                            description="Solve even when an estimate exceeds this machine's memory "
                                        "(otherwise refused with the estimate: solve_too_large). Ask the "
                                        "user first.")] = False,
                        use_board_fields: Annotated[Optional[bool], Field(
                            description="false: ignore the board's KiCad footprint fields.")] = None,
                        mesher: Mesher = None,
                        ) -> dict[str, Any]:
        """Each load's tolerance stack-up (tol_*, dc_tol_*, ac_tol_* on the loads, accuracy_* on
        the sources, ripple_mv / transient_mv entered, tolerance: in the project file): per load
        and per side (below and above nominal) the DC drop on its worst pins (power tree) + its
        source's DC accuracy, against the DC tolerance; ripple (the aggressors listing its
        probe, or ripple_mv) + transient (transient_mv), against the AC tolerance; their total,
        against the tolerance. The same document as `coppernicus tolerance --json` (kind
        tolerance, verdict, failed, not_judged, per load its parts with where each came from,
        hints for a missing part, floors, checks with allowed, margin and reason; assumptions,
        warnings, estimates, csv_file). The verdict comes only from the tolerances the user set,
        and a check is judged only when every part is known: a missing part is never 0, so a
        check can fail on its known parts but passes only with all of them. KiPI's transient
        estimate is shown, never judged. Heavy where a load with a tolerance needs an AC or
        noise solve: every solve is sized first, in `estimates`; over this machine's memory
        nothing is solved and the call is refused (solve_too_large) unless confirm_large. Files
        go to this server's output folder."""
        bridge = _Bridge(ctx)
        return _call("solve_tolerance", session.solve_tolerance, project_path, skip_ac, skip_noise,
                     progress=bridge.progress, cancelled=bridge.cancelled,
                     confirm_large=confirm_large, use_board_fields=use_board_fields, mesher=mesher)

    @mcp.tool(annotations=WRITES_FILE)
    def solve_thermal_transient(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                   "*.coppernicus.yml project file with a "
                                                                   "thermal: transient: block.")],
                                ctx: Context,
                                timelines: Annotated[Optional[list[str]], Field(
                                    description="Only these timelines (default: all).")] = None,
                                dt_s: Annotated[Optional[float], Field(
                                    description="The time step in seconds, instead of the project's, for "
                                                "this call: smaller, less time-step error.")] = None,
                                confirm_large: Annotated[bool, Field(
                                    description="Solve even when the estimate exceeds this machine's memory "
                                                "(otherwise refused with the estimate: solve_too_large). Ask "
                                                "the user first.")] = False,
                                use_board_fields: Annotated[Optional[bool], Field(
                                    description="false: ignore the board's KiCad footprint fields.")] = None,
                                mesher: Mesher = None,
                                ) -> dict[str, Any]:
        """The board's temperature over time: the load states of the project's thermal: transient:
        block (loads per rail, and dissipation_w: the watts a part dissipates by itself, the user's
        figures, never a guess), one after the other along each timeline. The same document as
        `coppernicus thermal-transient --json` (kind thermal_transient): per timeline the hottest cell,
        the probes and the hottest parts (max_c, t_s when, end_c) and the CSV and PNG of the curves,
        the maps at the saved instants; states (heat, by kind, the parts' own watts in dissipation_w),
        heat_capacity, warnings, assumptions. These are board temperatures: the die is hotter than the
        board under it and heats faster, and no junction temperature is estimated. The heat of a state
        is fixed (copper at the project's temperature), the convection is one value for the whole run.
        The heat capacities are estimates, not calibrated: the times are less certain than the settled
        temperatures, and the parts listed in
        warnings add no heat capacity. verdicts only against limits the user set (thermal: transient:
        limits: max_board_c, max_part_c), with first_exceeded_s; never invent a limit. A limit passes
        only when the maximum plus error_margin (2) times the time-step error there (error_c, an
        estimate, not a bound) is within it, every state with heat lasts two time steps or more, the
        step is no longer than board_time_scale_s, the check covers the whole timeline, every power tree
        converged and every load is reached; else it is in not_judged with the reason, never a pass, and
        dt_s_needed (when set) is the dt_s to solve again with (it may take a few tries). accuracy: the
        estimated time-step error of each timeline (error_c, when and where; lower dt_s to reduce it) and
        unresolved_states (too short for the step: their peak is not known), to give with the result.
        Heavy: sized first, in `estimate`; over this machine's memory nothing is solved and the call is
        refused (solve_too_large) unless confirm_large. Files go to this server's output folder."""
        bridge = _Bridge(ctx)
        return _call("solve_thermal_transient", session.solve_thermal_transient, project_path, timelines,
                     dt_s, progress=bridge.progress, cancelled=bridge.cancelled, confirm_large=confirm_large,
                     use_board_fields=use_board_fields, mesher=mesher)

    @mcp.tool(annotations=WRITES_FILE)
    def compare_revisions(result_a: Annotated[str, Field(description="The result before the change.")],
                          result_b: Annotated[str, Field(description="The result after it.")],
                          ) -> dict[str, Any]:
        """Compare two revisions of a board: results from different board files (or the same
        file edited and saved in KiCad, then opened again), whose meshes differ. Per-load drop
        deltas (matched by part), per-layer loss deltas, via currents matched by position and
        drill, where the drop grew or shrank most (B's drop mapped onto A's mesh; a PNG map per
        layer), and what could not be matched: parts moved, removed or added, a renamed net,
        copper only one of them has. Warns when the currents, sources, settings or meshers differ."""
        return _call("compare_revisions", session.compare_revisions, result_a, result_b)

    @mcp.tool(annotations=READ_ONLY)
    def copper_step(result_id: str, layer: Annotated[str, Field(description="A copper layer, e.g. B.Cu.")],
                    ctx: Context,
                    step: Annotated[Literal["up", "down"], Field(
                        description="One standard weight up or down (0.5, 1, 2, 3 oz).")] = "up",
                    ) -> dict[str, Any]:
        """What-if: re-solve a result with one copper layer ONE standard weight up or down
        (0.5 oz 0.0175 mm, 1 oz 0.035, 2 oz 0.070, 3 oz 0.105), from the design's own thickness,
        and compare it with that result (compare_results' deltas, plus the new result_id).
        Bigger jumps, a non-standard start and stepping a what-if are refused: real changes are
        made in KiCad. The stack is rebuilt, so via barrels change length too, and the mesher is
        the baseline's. Rail results
        only: for the tree, one step of copper_thickness_mm in the project, then solve_tree."""
        bridge = _Bridge(ctx)
        return _call("copper_step", session.copper_step, result_id, layer, step,
                     progress=bridge.progress, cancelled=bridge.cancelled)

    @mcp.tool(annotations=READ_ONLY)
    def propose_fields(project_path: Annotated[Optional[str], Field(
                           description="A *.coppernicus.yml whose rails and links to describe.")] = None,
                       result_id: Annotated[Optional[str], Field(
                           description="Or a solved rail (from solve_rail or solve_project; for a "
                                       "power tree, give its project_path).")] = None,
                       ) -> dict[str, Any]:
        """The KiCad PI_* field text that describes a project's rails and links (or one solved
        rail), part by part: library_symbol fields (PI_KIND, PI_EFF, PI_IQ, PI_IMAX, PI_FSW;
        a load's PI_TOL...; a capacitor model's PI_C, PI_ESR, PI_ESL, PI_VRATED, PI_DIELECTRIC)
        and schematic_instance fields (PI_RAIL, PI_SOURCE, PI_SOURCE_REF, PI_LOAD, PI_PINS,
        PI_INPUT, PI_GND, PI_LINK, PI_LINK_PINS, PI_ACC...), ';' between rails by position. Give the
        user this text to paste; nothing
        is written to KiCad files. not_expressed lists what fields cannot carry."""
        return _call("propose_fields", session.propose_fields, project_path, result_id)

    @mcp.tool(annotations=READ_ONLY)
    def read_project(project_path: Annotated[str, Field(description="Absolute path to a "
                                                                    "*.coppernicus.yml project file.")]
                     ) -> dict[str, Any]:
        """A project file as written (rails, sources, loads, limits, links, settings; unknown
        keys included), checked by the project loader, with the board it names."""
        return _call("read_project", session.read_project, project_path)

    @mcp.tool(annotations=OVERWRITES_FILE)
    def write_project(project_path: Annotated[str, Field(description="Absolute path of the "
                                                                     "*.coppernicus.yml to write.")],
                      board_path: Annotated[Optional[str], Field(
                          description="The board the project is for (a new project needs it).")] = None,
                      rails: Annotated[Optional[list[RailSpec]], Field(
                          description="Rails to add, or to replace whole (by net).")] = None,
                      remove_rails: Annotated[Optional[list[str]], Field(
                          description="Nets of rails to remove.")] = None,
                      links: Annotated[Optional[list[LinkSpec]], Field(
                          description="Links (ferrite, sense resistor, fuse) to add or replace "
                                      "(by name).")] = None,
                      remove_links: Annotated[Optional[list[str]], Field(
                          description="Names of links to remove.")] = None,
                      settings: Annotated[Optional[dict[str, Any]], Field(
                          description="Settings keys to set (max_edge_mm, via_plating_um, copper_temp_c, "
                                      "copper_thickness_mm, and the advanced min_edge_mm and "
                                      "grading near plated holes, and mesher: 'rust', the "
                                      "default, or 'triangle', only when the user asks); null "
                                      "removes one "
                                      "(its default). "
                                      "copper_thickness_mm merges by layer (a layer set to null "
                                      "goes back to the board file); each layer changed takes a "
                                      "standard weight at most one step from the board file's "
                                      "thickness.")] = None,
                      use_board_fields: Annotated[Optional[bool], Field(
                          description="false: ignore the board's KiCad footprint fields.")] = None,
                      from_project: Annotated[Optional[str], Field(
                          description="Start from this project file (to save an edited copy).")] = None,
                      overwrite: Annotated[bool, Field(description="Replace an existing file.")] = False,
                      si: Annotated[Optional[dict[str, Any]], Field(
                          description="The project's si: section, replaced whole (channels with their "
                                      "confirmed series values and reference nets, driver, receivers, "
                                      "stimulus, limits; models; options), as si_propose_channel's entry "
                                      "once the user confirmed it; checked by the project loader.")] = None,
                      ) -> dict[str, Any]:
        """Create or edit a project file for the user and save it to project_path. Starts from
        from_project, else the existing file at project_path, else an empty project for
        board_path. Rails are replaced whole by net. An existing file is replaced only with
        overwrite: true; the file is rewritten from its data (comments are lost, unknown keys
        kept) and checked by the project loader before it is replaced. The board is only
        read. A warning says when the board's KiCad fields define a rail you wrote (they win:
        set override_board_fields: true on it to use yours)."""
        return _call("write_project", session.write_project, project_path, board_path,
                     [r.model_dump(exclude_none=True) for r in rails] if rails is not None else None,
                     remove_rails,
                     [k.model_dump(exclude_none=True) for k in links] if links is not None else None,
                     remove_links, settings, use_board_fields, from_project, overwrite, si)

    @mcp.tool(annotations=WRITES_FILE)
    def report(result_ids: Annotated[Optional[list[str]], Field(
                   description="Results to include; default: every rail result still in memory. "
                               "A power tree's tree_id alone (['t1']) writes the tree's page.")] = None,
               path: Annotated[Optional[str], Field(
                   description="Absolute path of the .html file; default: the server's maps folder.")] = None
               ) -> dict[str, Any]:
        """Write an offline, interactive HTML report of solved results for a person to open
        in a browser: every layer's drop, voltage and current-density map with zoom, pan and
        a hover readout, the problems, worst values, assumptions and warnings. Returns its
        path and size; the file needs no network. With a tree_id (['t1'] from solve_tree):
        the power tree's page, as `coppernicus solve --tree --html` writes it (every group's
        maps and problems, the tree's verdict, its VRM, load and link tables)."""
        return _call("report", session.report, result_ids, path)

    return mcp


def _configure_logging(log_file: Optional[str], level: str) -> None:
    """Everything to stderr (or a file), never stdout: stdout is the protocol."""
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    if log_file:
        logging.basicConfig(filename=log_file, level=level, format=fmt, encoding="utf-8")
    else:
        logging.basicConfig(stream=sys.stderr, level=level, format=fmt)
    logging.captureWarnings(True)


def run_stdio(out_dir=None, log_file: Optional[str] = None, log_level: str = "INFO",
              max_results: int = 8, max_result_mb: float = 2048) -> int:
    """Serve over stdio until the client disconnects. Maps go to a new ``session-…`` folder
    inside ``out_dir``: result ids restart at r1 in every server, so sessions must not share
    a folder."""
    _configure_logging(log_file, log_level)
    if out_dir:
        out_dir = Path(out_dir).expanduser() / f"session-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    session = Session(out_dir=out_dir, max_results=max_results, max_result_mb=max_result_mb)
    server = build_server(session, log_level)
    log.info("Coppernicus %s MCP server on stdio; maps go to %s", __version__, session.out_dir())
    server.run()
    return 0
