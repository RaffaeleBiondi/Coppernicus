"""The board temperature in the agent and CI interfaces: a rail-by-rail solve with
board-temperature limits set lists them as not judged (the temperature is a power-tree solve),
so the CLI and CI exit 3 instead of passing silently. Synthetic examples only."""

import shutil
from pathlib import Path

import pytest

from coppernicus import ci
from coppernicus.cli import EXIT_NOT_JUDGED, main
from coppernicus.project import Project
from coppernicus.service import Session

ROOT = Path(__file__).resolve().parents[1]
REASON = "solved with the power tree only"


@pytest.fixture()
def relaxed(tmp_path):
    shutil.copytree(ROOT / "examples" / "demo", tmp_path / "demo")
    return tmp_path / "demo" / "demo-relaxed.coppernicus.yml"


def with_thermal_limit(path: Path, **limits) -> Path:
    p = Project.load(path)
    for k, v in limits.items():
        setattr(p.thermal, k, v)
    p.save()
    return path


def test_a_rail_solve_lists_the_board_temperature_limits_as_not_judged(relaxed, tmp_path, capsys,
                                                                     monkeypatch):
    base = Session(out_dir=tmp_path / "o0").solve_project(relaxed)
    assert base["verdict"] == "pass" and base["not_judged"] == []          # the demo passes 1 %
    with_thermal_limit(relaxed, max_rise_c=20.0, max_temp_c=60.0)
    doc = Session(out_dir=tmp_path / "o1").solve_project(relaxed)
    assert doc["verdict"] == "not_judged"
    board = [u for u in doc["not_judged"] if u["item"] == "board temperature"]
    assert {u["limit"] for u in board} == {"max_rise_c", "max_temp_c"}
    assert all(REASON in u["reason"] and u["rail"] is None for u in board)
    assert "board temperature" in doc["verdict_note"]
    capsys.readouterr()
    assert main(["solve", str(relaxed), "--no-maps", "--out", str(tmp_path / "cli")]) == EXIT_NOT_JUDGED
    assert "NOT JUDGED board temperature (max_rise_c)" in capsys.readouterr().out
    # CI: the run's code is 3 and the job summary says why.
    monkeypatch.chdir(tmp_path)
    index = ci.solve_all(["demo/demo-relaxed.coppernicus.yml"], Path("ci"), html=False)
    assert index["exit_code"] == EXIT_NOT_JUDGED and index["verdict"] == "not_judged"
    assert "NOT JUDGED board temperature (max_rise_c)" in ci.summary_markdown(index)



@pytest.fixture()
def thermal_demo(tmp_path):
    shutil.copytree(ROOT / "examples" / "demo", tmp_path / "demo")
    return tmp_path / "demo" / "demo-thermal.coppernicus.yml"


def test_solve_tree_takes_thermal_options_and_returns_the_estimate(thermal_demo, tmp_path):
    from coppernicus.service import ServiceError
    session = Session(out_dir=tmp_path / "o")
    doc = session.solve_tree(thermal_demo)                       # the project enables it
    est = doc["thermal_estimate"]
    assert doc["thermal"]["iterations"] == 3 and est["unknowns"] == est["cells"] * est["layers"]
    assert est["exceeds_memory"] is False and est["memory_bytes"] > 0
    assert "unknowns" in est["text"] and "needs about" in est["text"]
    off = session.solve_tree(thermal_demo, thermal=False)
    assert "thermal" not in off and "thermal_estimate" not in off
    tuned = session.solve_tree(thermal_demo, thermal_options={"iterations": 1, "max_rise_c": 100.0})
    assert tuned["thermal"]["iterations"] == 1 and tuned["thermal"]["limits"] == {"max_rise_c": 100.0}
    assert Project.load(thermal_demo).thermal.iterations == 3              # the file is not changed
    with pytest.raises(ServiceError) as e:
        session.solve_tree(thermal_demo, thermal_options={"iterations": 0})
    assert e.value.code == "invalid_input"


def test_an_estimate_over_the_machines_memory_needs_a_confirmation(thermal_demo, tmp_path, monkeypatch):
    """Never a silent multi-GB solve from an agent: over this machine's memory, solve_tree
    refuses with the estimate unless confirm_large is given."""
    from coppernicus.engine import ac
    from coppernicus.service import ServiceError
    monkeypatch.setattr(ac, "total_memory_bytes", lambda: 1_000_000)        # a 1 MB machine
    session = Session(out_dir=tmp_path / "o")
    with pytest.raises(ServiceError) as e:
        session.solve_tree(thermal_demo)
    assert e.value.code == "solve_too_large"
    assert "unknowns" in e.value.message and "confirm_large" in e.value.hint and "grid_mm" in e.value.hint
    doc = session.solve_tree(thermal_demo, confirm_large=True)
    assert doc["thermal_estimate"]["exceeds_memory"] is True and "thermal" in doc


def test_the_mcp_solve_tree_tool_takes_the_thermal_options(thermal_demo, tmp_path):
    import anyio
    from mcp import Client

    from coppernicus.mcp_server import build_server

    async def scenario():
        async with Client(build_server(Session(out_dir=tmp_path / "out")), raise_exceptions=True) as c:
            ok = await c.call_tool("solve_tree", {"project_path": str(thermal_demo), "thermal": True,
                                                  "thermal_options": {"iterations": 1}})
            bad = await c.call_tool("solve_tree", {"project_path": str(thermal_demo),
                                                   "thermal_options": {"iterationz": 1}})
            return ok.structured_content, bad
    doc, bad = anyio.run(scenario)
    assert doc["thermal"]["iterations"] == 1 and "thermal_estimate" in doc
    assert bad.is_error


def test_the_cli_prints_the_estimate_before_an_electro_thermal_solve(thermal_demo, tmp_path, capsys):
    import json
    code = main(["solve", str(thermal_demo), "--thermal", "--no-maps", "--out", str(tmp_path / "a")])
    assert code in (0, 1)
    out = capsys.readouterr().out
    head = out[:out.index("VRMs")]                        # printed before the solve's tables
    assert "Board temperature: " in head and "unknowns" in head and "needs about" in head
    main(["solve", str(thermal_demo), "--thermal", "--json", "--no-maps", "--out", str(tmp_path / "b")])
    captured = capsys.readouterr()
    assert "unknowns" in captured.err and json.loads(captured.out)["thermal_estimate"]["unknowns"] > 0



def test_the_tree_report_has_a_board_temperature_section_with_its_maps(thermal_demo, tmp_path, capsys):
    """solve --thermal --html: the page holds the board temperature (the document's thermal
    block) and one temperature map per copper layer, inside the file (it works offline)."""
    import base64
    import json
    import re
    from importlib.resources import files
    page = tmp_path / "tree.html"
    main(["solve", str(thermal_demo), "--thermal", "--no-maps", "--out", str(tmp_path / "o"),
          "--html", str(page)])
    text = page.read_text(encoding="utf-8")
    meta = json.loads(re.search(r'id="meta">(.*?)</script>', text, re.S).group(1))
    th = meta["tree"]["thermal"]
    assert th["verdict"] in ("fail", "pass", "not_judged") and th["layers"] and th["peak_c"] > th["ambient_c"]
    assert [m["layer"] for m in th["maps"]] == ["F.Cu", "B.Cu"]
    for m in th["maps"]:
        assert m["png"].startswith("data:image/png;base64,")
        assert base64.b64decode(m["png"].split(",", 1)[1])[:8] == b"\x89PNG\r\n\x1a\n"
    assert 'id="thermal"' in text and "https://" not in text.split("<script")[0]
    js = files("coppernicus").joinpath("report_assets", "report.js").read_text(encoding="utf-8")
    assert "T.thermal" in js and "Board temperature" in js
    plain = tmp_path / "plain.html"
    main(["solve", str(thermal_demo), "--tree", "--no-maps", "--out", str(tmp_path / "p"),
          "--html", str(plain)])
    found = re.search(r'id="meta">(.*?)</script>', plain.read_text(encoding="utf-8"), re.S).group(1)
    assert "thermal" in json.loads(found)["tree"]                  # the project enables it
    capsys.readouterr()



@pytest.mark.parametrize("max_rise, code, verdict", [(100.0, 0, "pass"), (0.1, 1, "fail")])   # ~1 °C rise
def test_ci_judges_the_board_temperature_when_the_tree_solves_it(relaxed, tmp_path, monkeypatch,
                                                                 max_rise, code, verdict):
    """With the tree input, a project that enables the temperature is judged by it in CI: its
    verdict replaces the rail-by-rail "not judged" entries and sets the code (1 fail, 3 not
    judged); the job summary has a Board temperature block."""
    with_thermal_limit(relaxed, enabled=True, max_rise_c=max_rise)
    monkeypatch.chdir(tmp_path)
    index = ci.solve_all(["demo/demo-relaxed.coppernicus.yml"], Path("ci"), html=False, tree=True)
    [entry] = index["projects"]
    assert entry["tree"]["thermal"]["verdict"] == verdict
    assert (index["exit_code"], index["verdict"]) == (code, verdict)
    assert not [u for u in entry["doc"]["not_judged"] if u["item"] == "board temperature"]
    md = ci.summary_markdown(index)
    assert "#### Board temperature" in md and "| F.Cu |" in md and "Grid peak" in md
    without = ci.solve_all(["demo/demo-relaxed.coppernicus.yml"], Path("ci2"), html=False)
    assert without["exit_code"] == EXIT_NOT_JUDGED                 # no tree: not judged, exit 3



def test_thermal_options_imply_the_board_temperature(relaxed, tmp_path):
    """thermal_options with thermal omitted solve the temperature even when the project does
    not enable it (they are never ignored silently); thermal: false with options is refused."""
    from coppernicus.service import ServiceError
    session = Session(out_dir=tmp_path / "o")
    assert Project.load(relaxed).thermal.enabled is False
    doc = session.solve_tree(relaxed, thermal_options={"iterations": 1})
    assert doc["thermal"]["iterations"] == 1 and "thermal_estimate" in doc
    with pytest.raises(ServiceError) as e:
        session.solve_tree(relaxed, thermal=False, thermal_options={"iterations": 1})
    assert e.value.code == "invalid_input" and "thermal" in e.value.hint


# ---------------------------------------------------------------------- heat that is missing

def _lost_load_project(tmp_path, lost: str, **limits) -> Path:
    """U1 (0.1 A) and U9 (1 A) on +5V from J1, their power heating the board. ``lost``: "supply" or
    "ground", U9's pad on copper joined to nothing, so its 5 W is not on the board; "" reached."""
    from shapely.geometry import box

    from coppernicus.engine.synthetic import B, F, SyntheticBoard, save_snapshot, two_layer_stackup
    from coppernicus.project import Load, Rail, Source, ThermalOptions
    b = SyntheticBoard("lost_load", two_layer_stackup())
    for net, layer, pin, what in (("+5V", F, "1", "supply"), ("GND", B, "2", "ground")):
        b.zone(net, layer, box(0, 0, 34 if lost == what else 50, 20))
        if lost == what:
            b.zone(net, layer, box(36, 0, 50, 20))
        for ref, x in (("J1", 2), ("U1", 25), ("U9", 42)):
            b.pad(ref, pin, net, box(x, 8, x + 2, 12), layers=(layer,))
    save_snapshot(b.snapshot(), tmp_path / "lost.kipi.json.gz")
    project = Project(board="lost.kipi.json.gz", rails=[
        Rail("+5V", sources=[Source("J1", 5.0, ["1"], ground_pins=["2"], ground_net="GND")],
             loads=[Load(ref, amps, ["1"], ground_pins=["2"], ground_net="GND")
                    for ref, amps in (("U1", 0.1), ("U9", 1.0))])])
    project.thermal = ThermalOptions(enabled=True, load_heat=True, grid_mm=1.0, **limits)
    return project.save(tmp_path / "lost.coppernicus.yml")


LOST = "no copper path reaches U9 (1 A): that heat is missing, so the temperature is too low"


def _tree_json(path, out, capsys, *flags):
    import json
    capsys.readouterr()
    code = main(["solve", str(path), "--tree", "--json", "--no-maps", "--out", str(out), *flags])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("lost", ["supply", "ground"])
def test_a_limit_does_not_pass_with_the_heat_of_a_load_missing(tmp_path, capsys, lost):
    """The JSON, the CLI text and code, the page: with U9 reached the limit is exceeded; with its heat
    missing the board is colder than the limit, which says nothing."""
    import json
    import re
    path = _lost_load_project(tmp_path, "", max_rise_c=60.0)
    code, doc = _tree_json(path, tmp_path / "a", capsys)
    assert (code, doc["thermal"]["verdict"], doc["thermal"]["not_judged"]) == (1, "fail", [])

    path = _lost_load_project(tmp_path, lost, max_rise_c=60.0, max_temp_c=100.0)
    page = tmp_path / "tree.html"
    code, doc = _tree_json(path, tmp_path / "b", capsys, "--html", str(page))
    th = doc["thermal"]
    assert max(r["rise_c"] for r in th["layers"]) < 60.0                       # it used to pass, exit 0
    assert code == EXIT_NOT_JUDGED and doc["verdict"] == th["verdict"] == "not_judged"
    assert th["not_judged"] == [{"item": "board temperature", "net": "", "limit": k, "reason": LOST}
                                for k in ("max_temp_c", "max_rise_c")]
    assert doc["not_judged"] == th["not_judged"] and LOST in doc["verdict_note"]
    assert [r["exceeds_limit"] for r in th["layers"]] == [None, None]          # no layer reads "within"
    meta = json.loads(re.search(r'id="meta">(.*?)</script>', page.read_text(encoding="utf-8"), re.S).group(1))
    shown = meta["tree"]["thermal"]
    assert shown["verdict"] == "not_judged" and LOST in shown["verdict_note"]
    assert [r["exceeds_limit"] for r in shown["layers"]] == [None, None]

    assert main(["solve", str(path), "--tree", "--no-maps", "--out", str(tmp_path / "c")]) == EXIT_NOT_JUDGED
    text = capsys.readouterr().out
    assert "board temperature: not_judged. Board temperature not judged against" in text and LOST in text
    rows = [line for line in text.splitlines() if line.startswith(("  F.Cu", "  B.Cu")) and "°C" in line]
    assert len(rows) == 2 and all(line.endswith("not judged") for line in rows)


def test_a_limit_exceeded_fails_even_with_heat_missing(tmp_path, capsys):
    code, doc = _tree_json(_lost_load_project(tmp_path, "supply", max_rise_c=0.5), tmp_path / "o", capsys)
    assert (code, doc["verdict"], doc["thermal"]["verdict"], doc["thermal"]["not_judged"]) == (
        1, "fail", "fail", [])
    # A layer under the limit is not "within" it either: no row passes on missing heat.
    assert {r["exceeds_limit"] for r in doc["thermal"]["layers"]} <= {True, None}


def test_the_mcp_tool_does_not_pass_a_limit_with_heat_missing(tmp_path):
    import anyio
    from mcp import Client

    from coppernicus.mcp_server import build_server
    path = _lost_load_project(tmp_path, "supply", max_temp_c=100.0)

    async def scenario():
        async with Client(build_server(Session(out_dir=tmp_path / "out")), raise_exceptions=True) as c:
            return (await c.call_tool("solve_tree", {"project_path": str(path)})).structured_content
    doc = anyio.run(scenario)
    assert doc["verdict"] == doc["thermal"]["verdict"] == "not_judged"
    assert doc["thermal"]["not_judged"][0]["reason"] == LOST


def test_ci_does_not_pass_a_limit_with_heat_missing(tmp_path, monkeypatch):
    """U9 lost on its ground: rail by rail nothing is wrong (no ground is solved there), so the tree's
    verdict sets the code. Lost on its supply, the rail itself is an error (exit 2) as before."""
    _lost_load_project(tmp_path, "ground", max_temp_c=100.0)
    monkeypatch.chdir(tmp_path)
    index = ci.solve_all(["lost.coppernicus.yml"], Path("ci"), html=False, tree=True)
    assert (index["exit_code"], index["verdict"]) == (EXIT_NOT_JUDGED, "not_judged")
    md = ci.summary_markdown(index)
    assert LOST in md and "| not judged |" in md and "| within |" not in md
    _lost_load_project(tmp_path, "supply", max_temp_c=100.0)
    index = ci.solve_all(["lost.coppernicus.yml"], Path("ci2"), html=False, tree=True)
    assert index["exit_code"] == ci.EXIT_ERROR
