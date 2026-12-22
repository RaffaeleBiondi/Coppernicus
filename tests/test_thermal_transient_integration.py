"""The board's temperature over time in the CLI, the service and the MCP server, on the synthetic example
(examples/transient): one document for all three, its verdicts against the user's limits only, the files."""

import copy
import csv
import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

from coppernicus.cli import EXIT_ERROR, EXIT_LIMIT, EXIT_NOT_JUDGED, EXIT_OK, main
from coppernicus.engine import Board
from coppernicus.engine import thermal_transient as engine
from coppernicus.project import Project
from coppernicus.service import ServiceError, Session
from coppernicus.thermal_transient_doc import judge, transient_summary, transient_text, write_files

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "transient" / "transient.coppernicus.yml"
STEM = "transient.coppernicus"
FAST = ["--dt", "10"]                     # the numbers do not matter here, only where they go


@pytest.fixture(scope="module")
def solved():
    """(result, options): the example at a coarse step."""
    project = Project.load(EXAMPLE)
    options = dataclasses.replace(project.thermal_transient, dt_s=10.0)
    return engine.solve_thermal_transient(Board.open(project.board_path()), project, options), options


def limited(solved, **limits):
    result, options = solved
    return result, dataclasses.replace(options, **{"max_board_c": None, "max_part_c": {}, **limits})


def edited(tmp_path, change):
    """The example with its transient block changed, its board where it is."""
    project = Project.load(EXAMPLE)
    project.board = project.board_path().as_posix()
    change(project)
    return project.save(tmp_path / "t.coppernicus.yml")


# ---------------------------------------------------------------------- the verdicts

def test_without_a_limit_nothing_is_judged(solved):
    doc = transient_summary(*limited(solved))
    assert (doc["verdicts"], doc["not_judged"], doc["verdict"], doc["limits"]) == ([], [], "not_judged", {})
    assert "No limits set" in doc["verdict_note"]


def test_a_limit_is_judged_on_the_largest_value_with_the_first_instant_over_it(solved):
    result, _ = solved
    run = result.runs["cold start"]
    top = float(run.board_max_c.max())
    doc = transient_summary(*limited(solved, max_board_c=top - 20, max_part_c={"U1": 500.0}))
    board, u1 = [v for v in doc["verdicts"] if v["timeline"] == "cold start"]
    assert set(board) == {"timeline", "target", "limit_c", "max_c", "first_exceeded_s", "status", "source"}
    first = run.times_s[np.flatnonzero(run.board_max_c > top - 20)[0]]
    assert (board["target"], board["status"], board["max_c"]) == ("board", "fail", pytest.approx(top))
    assert board["first_exceeded_s"] == first > 0
    assert board["source"] == "thermal.transient.limits.max_board_c"
    assert (u1["target"], u1["status"], u1["first_exceeded_s"]) == ("U1", "pass", None)
    assert u1["max_c"] == pytest.approx(float(run.part("U1").max_c.max()))
    assert doc["verdict"] == "fail" and "the board in cold start" in doc["verdict_note"]
    highest = max(float(r.board_max_c.max()) for r in result.runs.values())
    at_it = judge(*limited(solved, max_board_c=highest))[0]
    assert [v["status"] for v in at_it] == ["pass", "pass"]              # at the limit is not over it


def test_a_maximum_within_the_time_step_error_of_its_limit_is_said(solved):
    result, _ = solved
    run = result.runs["cold start"]
    top, error = float(run.board_max_c.max()), run.check.error_c
    for limit, near in ((top + error / 2, True), (top - error / 2, True), (top + 2 * error, False)):
        doc = transient_summary(*limited(solved, max_board_c=limit))
        said = [w for w in doc["warnings"] if "closer to its limit" in w and "cold start" in w]
        assert bool(said) is near, limit
    assert doc["verdicts"][0]["status"] == "pass"                        # the rule itself does not move


def test_what_cannot_be_judged_is_never_a_pass(solved):
    result, options = limited(solved, max_board_c=1.0, max_part_c={"U1": 500.0})
    broken = copy.copy(result)
    broken.states = {**result.states, "run": dataclasses.replace(result.states["run"], converged=False)}
    doc = transient_summary(broken, options)
    assert doc["verdicts"] == [] and doc["verdict"] == "not_judged" and len(doc["not_judged"]) == 4
    assert "state run did not converge" in doc["not_judged"][0]["reason"]
    assert "NOT JUDGED" in "\n".join(transient_text(doc))

    run = result.runs["cold start"]
    lost = dataclasses.replace(run, energy=dataclasses.replace(run.energy, heat_j=run.energy.heat_j * 1.1))
    broken = copy.copy(result)
    broken.runs = {"cold start": lost}
    assert [e["target"] for e in judge(broken, options)[1]] == ["board", "U1"]

    no_curve = copy.copy(result)
    no_curve.runs = {"cold start": dataclasses.replace(run, parts=[p for p in run.parts if p.name != "U1"])}
    verdicts, [left], _ = judge(no_curve, options)
    assert [v["target"] for v in verdicts] == ["board"] and "no curve" in left["reason"]


# ---------------------------------------------------------------------- the document and the files

def test_the_document_gives_the_accuracy_and_the_limits_of_the_method(solved):
    result, _ = solved
    doc = transient_summary(*limited(solved), top=1, steady_limits=["max_rise_c"])
    assert [a["timeline"] for a in doc["accuracy"]] == ["cold start", "three boots"]
    a = doc["accuracy"][0]
    assert a["error_c"] == result.runs["cold start"].check.error_c > 0 and a["whole_span"] is True
    assert {"t_s", "x_mm", "y_mm", "layer", "until_s"} <= set(a) and "smaller dt_s" in a["text"]
    words = " ".join(doc["assumptions"])
    assert "die is hotter" in words and "one value for the whole run" in words and "UNVERIFIED" in words
    assert any("max_rise_c judge the settled" in w for w in doc["warnings"])
    t = doc["timelines"][0]
    assert len(t["parts"]) == 1 and t["parts_not_listed"] == 4
    assert [s["t_s"] for s in t["saved"]] == [60, 240, 600, 900]
    listed = transient_summary(*limited(solved, max_part_c={"C1": 500.0}), top=1)["timelines"][0]["parts"]
    assert "C1" in [p["part"] for p in listed]
    text = "\n".join(transient_text(doc))
    assert a["text"] in text and "die is hotter" in text and "marked DNP" in text and "not calibrated" in text


def test_a_run_without_the_check_says_so(solved):
    result, options = limited(solved, max_board_c=500.0)
    bare = copy.copy(result)
    bare.runs = {"cold start": dataclasses.replace(result.runs["cold start"], check=None)}
    doc = transient_summary(bare, options)
    assert doc["accuracy"] == []
    assert any("time-step error of cold start is not known" in w for w in doc["warnings"])
    assert "time-step error: not checked" in "\n".join(transient_text(doc))


def test_the_files_hold_every_curve(solved, tmp_path):
    result, options = solved
    renamed = copy.copy(result)              # two names that give one file name
    renamed.runs = {"Cold/start": result.runs["cold start"], "cold start": result.runs["three boots"]}
    files, parts_file = write_files(renamed, options, tmp_path, "p")
    paths = [parts_file]
    for f in files.values():
        paths += [f["csv_file"], f["png_file"], *f["map_files"]]
    assert len({p.lower() for p in paths}) == len(paths) == 13 and all(Path(p).stat().st_size for p in paths)
    with open(files["cold start"]["csv_file"], encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    run = result.runs["three boots"]
    assert len(rows) == len(run.times_s) and list(rows[0])[:4] == ["time_s", "heat_w", "board_max_c",
                                                                   "probe far corner_c"]
    assert [float(r["part U1_max_c"]) for r in rows] == pytest.approx(run.part("U1").max_c.tolist(), rel=1e-6)
    with open(parts_file, encoding="utf-8", newline="") as fh:
        parts = {r["part"]: r for r in csv.DictReader(fh)}
    assert {k: p["source"] for k, p in parts.items()} == {"J1": "user", "U1": "3d_model", "U2": "3d_model",
                                                          "U3": "none", "C1": "none"}
    assert "DNP" in parts["U3"]["reason"] and parts["C1"]["heat_capacity_j_per_k"] == ""
    assert write_files(result, options, tmp_path / ".", "q", maps=False)[0]["cold start"]["map_files"] == []


# ---------------------------------------------------------------------- the command

def run_json(capsys, *args):
    code = main(["thermal-transient", *map(str, args), "--json"])
    out = capsys.readouterr()
    return code, json.loads(out.out), out.err


def without_runs(doc):
    """What two runs of one project share (not the times taken and the paths)."""
    drop = ("stats", "summary_file", "parts_file", "timelines")
    timelines = [{k: v for k, v in t.items() if not k.endswith(("file", "files"))} for t in doc["timelines"]]
    return {**{k: v for k, v in doc.items() if k not in drop}, "timelines": timelines}


def test_the_example_through_the_command(tmp_path, capsys):
    """As the docs give it: the board holds its limit, U1 passes its own in the first boot; each maximum is
    well away from its limit, so another platform's mesh does not move a verdict."""
    code, doc, err = run_json(capsys, EXAMPLE, "--out", tmp_path / "o", "--no-maps")
    assert code == EXIT_LIMIT and err.startswith("Estimate: Temperature over time: 100 × 80 cells")
    assert [(v["timeline"], v["target"], v["status"]) for v in doc["verdicts"]] == [
        ("cold start", "board", "pass"), ("cold start", "U1", "fail"),
        ("three boots", "board", "pass"), ("three boots", "U1", "fail")]
    assert all(abs(v["max_c"] - v["limit_c"]) >= 5 for v in doc["verdicts"])
    assert not [w for w in doc["warnings"] if "closer to its limit" in w]
    assert 0 < doc["verdicts"][3]["first_exceeded_s"] < 60               # in the first boot
    assert doc["kind"] == "thermal_transient" and doc["mesher"]["name"]
    assert doc["estimate"]["exceeds_memory"] is False
    assert json.loads((tmp_path / "o" / f"{STEM}_thermal_transient_summary.json").read_text("utf-8")) == doc


def test_the_service_gives_the_commands_document(tmp_path, capsys):
    _, doc, _ = run_json(capsys, EXAMPLE, *FAST, "--out", tmp_path / "o", "--no-maps")
    again = Session(out_dir=tmp_path / "s").solve_thermal_transient(EXAMPLE, dt_s=10, maps=False)
    assert without_runs(again) == without_runs(doc)
    assert Path(again["summary_file"]).is_relative_to((tmp_path / "s").resolve())


def test_one_timeline_with_another_step(tmp_path, capsys):
    """An instant to save after the chosen timeline's end is left out, not an error."""
    def shorter(project):
        t = project.thermal_transient
        t.timelines["cold start"] = t.timelines["cold start"][:1]
        t.max_board_c, t.max_part_c = None, {}
    path = edited(tmp_path, shorter)
    code, doc, _ = run_json(capsys, path, "--timeline", "cold start", *FAST, "--out", tmp_path / "o")
    [t] = doc["timelines"]
    assert code == EXIT_OK and t["dt_s"] == 10 and [s["t_s"] for s in t["saved"]] == [60]
    assert len(t["map_files"]) == 1 and Path(t["map_files"][0]).is_file()


def test_the_text_and_the_exit_code_of_a_limit_not_judged(tmp_path, capsys, monkeypatch):
    real = engine._solve_states

    def stuck(*args):
        out = real(*args)
        for heat, *_ in out.values():
            heat.converged = False
        return out
    monkeypatch.setattr(engine, "_solve_states", stuck)
    code = main(["thermal-transient", str(EXAMPLE), *FAST, "--out", str(tmp_path), "--no-maps"])
    out = capsys.readouterr().out
    assert code == EXIT_NOT_JUDGED and "NOT JUDGED the board under U1" in out and "NOT CONVERGED" in out
    assert out.index("Estimate:") < out.index("Timeline cold start") and "Verdict: not_judged" in out


@pytest.mark.parametrize("args, code, words", [
    (["--timeline", "nope"], "invalid_input", "no timeline nope"),
    (["--dt", "0"], "invalid_input", "time step"), (["--html", "a.txt"], "invalid_input", "*.html"),
])
def test_what_the_command_refuses(tmp_path, capsys, args, code, words):
    exit_code, doc, _ = run_json(capsys, EXAMPLE, *args, "--out", tmp_path / "o")
    assert exit_code == EXIT_ERROR and doc["error"]["code"] == code and words in doc["error"]["message"]
    assert not (tmp_path / "o").exists()


@pytest.mark.parametrize("change, code, words", [
    (lambda p: p.thermal_transient.max_part_c.update(U9=90.0), "solve_failed", "max_part_c names U9"),
    (lambda p: p.thermal_transient.part_heat.update(U8=p.thermal_transient.part_heat["J1"]), "solve_failed",
     "parts names U8"),
    (lambda p: setattr(p, "thermal_transient", None), "invalid_input", "no thermal: transient: block"),
])
def test_what_the_board_or_the_project_lacks_is_refused_first(tmp_path, monkeypatch, change, code, words):
    monkeypatch.setattr(engine, "_solve", lambda *a: pytest.fail("solved"))
    with pytest.raises(ServiceError) as e:
        Session(out_dir=tmp_path / "o").solve_thermal_transient(edited(tmp_path, change))
    assert e.value.code == code and words in e.value.message and e.value.hint


def test_over_the_memory_nothing_is_solved_without_a_confirmation(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(engine, "total_memory_bytes", lambda: 1_000_000)
    code, doc, err = run_json(capsys, EXAMPLE, *FAST, "--out", tmp_path / "o")
    error = doc["error"]
    assert code == EXIT_ERROR and error["code"] == "solve_too_large" and "unknowns" in error["message"]
    assert "--confirm-large" in error["hint"] and "grid_mm" in error["hint"]
    assert "Estimate:" in err and not (tmp_path / "o").exists()
    code, doc, _ = run_json(capsys, EXAMPLE, *FAST, "--out", tmp_path / "o", "--no-maps", "--confirm-large")
    assert code == EXIT_LIMIT and doc["estimate"]["exceeds_memory"] is True


def test_a_cancel_is_the_calls_error(tmp_path):
    with pytest.raises(ServiceError) as e:
        Session(out_dir=tmp_path / "o").solve_thermal_transient(EXAMPLE, cancelled=lambda: True)
    assert e.value.code == "cancelled"


def test_the_html_page(tmp_path):
    doc = Session(out_dir=tmp_path).solve_thermal_transient(EXAMPLE, dt_s=10.0, maps=False, html="")
    text = Path(doc["report_file"]).read_text(encoding="utf-8")
    assert "three boots" in text and "FAIL: 2 of 4 limit(s) exceeded." in text
    assert "die is hotter" in text and "thermal.transient.limits.max_part_c.U1" in text


# ---------------------------------------------------------------------- the MCP tool

def test_the_mcp_tool(tmp_path):
    import anyio
    from mcp import Client

    from coppernicus.mcp_server import INSTRUCTIONS, build_server

    async def scenario():
        async with Client(build_server(Session(out_dir=tmp_path / "o")), raise_exceptions=True) as c:
            res = await c.call_tool("solve_thermal_transient", {
                "project_path": str(EXAMPLE), "timelines": ["cold start"], "dt_s": 10})
            return res.structured_content, {t.name: t for t in (await c.list_tools()).tools}
    doc, tools = anyio.run(scenario)
    assert doc["kind"] == "thermal_transient" and [t["timeline"] for t in doc["timelines"]] == ["cold start"]
    assert doc["accuracy"] and doc["estimate"]["text"] and Path(doc["timelines"][0]["csv_file"]).is_file()
    tool = tools["solve_thermal_transient"]
    assert tool.annotations.read_only_hint is False and tool.annotations.destructive_hint is False
    assert {"timelines", "dt_s", "confirm_large", "use_board_fields"} <= set(tool.input_schema["properties"])
    words = " ".join(tool.description.split())
    for phrase in ("die is hotter", "no junction temperature", "limits the user set", "never invent a limit",
                   "one value for the whole run", "confirm_large"):
        assert phrase in words, phrase
    assert "solve_thermal_transient" in INSTRUCTIONS and "never the die's" in " ".join(INSTRUCTIONS.split())
