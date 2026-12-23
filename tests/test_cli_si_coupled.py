"""0.7 Task 10: ``coppernicus si crosstalk`` and ``si pair``, the MCP tools ``si_crosstalk`` and
``si_pair``, the pair ``si propose`` suggests and ``si export --group | --pair``.

The two services are replaced by fakes that return the interface documents
(``tests/data/si_crosstalk_doc.json``, ``si_pair_doc.json``), with their text and HTML writers: what
is tested here is what the CLI and the MCP server do with them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType

import anyio
import pytest
from mcp import Client

import coppernicus.report
import coppernicus.service
from coppernicus import cli
from coppernicus.engine import synthetic as S
from coppernicus.mcp_server import build_server
from coppernicus.results import SiCornerWaves
from coppernicus.service import ServiceError, Session
from coppernicus.service import errors as E
from coppernicus.service import si as si_service

DATA = Path(__file__).resolve().parent / "data"
# command, service module, service function, what names one item, its "no solve" flag
KINDS = {"crosstalk": ("si_crosstalk", "solve_crosstalk", "group", "find_only", "crosstalk_text"),
         "pair": ("si_pair", "solve_pair", "pair", "extract_only", "pair_text")}


@pytest.fixture
def fakes(monkeypatch):
    """Fake services, texts and HTML writers. ``fakes.calls``: (kind, project, the options);
    ``fakes.doc[kind]``: the document returned; ``fakes.error``: raised instead."""
    state = type("Fakes", (), {})()
    state.calls, state.error, state.html = [], None, []
    state.doc = {k: json.loads((DATA / f"{KINDS[k][0]}_doc.json").read_text(encoding="utf-8"))
                 for k in KINDS}

    def module(name: str, package, short: str, **attrs):
        m = ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)
        monkeypatch.setattr(package, short, m, raising=False)

    for kind, (short, func, item, _, text) in KINDS.items():
        def solve(project, one=None, _kind=kind, _item=item, **kw):
            state.calls.append((_kind, project, {_item: one, **kw}))
            if state.error:
                raise state.error
            return json.loads(json.dumps(state.doc[_kind]))

        def write(doc, path, *, project="", board_name="", _kind=kind):
            state.html.append((_kind, Path(path), project, board_name))
            return Path(path)

        module(f"coppernicus.service.{short}", coppernicus.service, short, **{func: solve})
        results = f"{kind}_results"
        module(f"coppernicus.{results}", coppernicus, results,
               **{text: lambda doc, _kind=kind: [f"the {_kind} text"]})
        monkeypatch.setattr(coppernicus.report, f"write_{short}_report", write, raising=False)
    return state


def _verdict(doc, verdict, not_judged):
    doc.update(verdict=verdict, not_judged=[{"item": "x"}] if not_judged else [])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("verdict,not_judged,code", [
    ("pass", False, 0), ("fail", True, 1), ("error", True, 2), ("not_judged", True, 3),
    ("not_judged", False, 0)])
def test_exit_code_per_verdict(fakes, capsys, kind, verdict, not_judged, code):
    _verdict(fakes.doc[kind], verdict, not_judged)
    assert cli.main(["si", kind, "p.coppernicus.yml"]) == code
    assert f"the {kind} text" in capsys.readouterr().out


@pytest.mark.parametrize("kind", KINDS)
def test_cli_json_is_the_service_document_and_options_reach_it(fakes, capsys, kind):
    _, _, item, flag, _ = KINDS[kind]
    cli.main(["si", kind, "p.coppernicus.yml", "--json"])
    assert json.loads(capsys.readouterr().out) == fakes.doc[kind]
    (_, project, kw), = fakes.calls
    assert project == "p.coppernicus.yml"
    assert (kw[item], kw[flag], kw["quick"], kw["super_quick"], kw["confirm_large"], kw["workers"]) == (
        None, False, False, False, False, None)
    assert kw["out_dir"] == Path("p.coppernicus.yml").resolve().parent / "results"
    fakes.calls.clear()
    cli.main(["si", kind, "p.coppernicus.yml", f"--{item}", "X", "--" + flag.replace("_", "-"),
              "--quick", "--confirm-large", "--workers", "2", "--out", "somewhere"])
    (_, _, kw), = fakes.calls
    assert (kw[item], kw[flag], kw["quick"], kw["confirm_large"], kw["workers"]) == ("X", True, True, True, 2)
    assert kw["out_dir"] == Path("somewhere")
    fakes.calls.clear()
    cli.main(["si", kind, "p.coppernicus.yml", "--super-quick"])
    assert fakes.calls[0][2]["super_quick"] is True


def test_the_page_gets_the_waves_and_the_victims_path(fakes, tmp_path, monkeypatch):
    import coppernicus.service.si_crosstalk as fake
    given = {}
    solve, wave = fake.solve_crosstalk, SiCornerWaves("run 1", 1e-12, [0.0], {"U2.1": [0.0]})

    def solving(*args, held, **kw):
        held.waves["DATA0"], held.walks["DATA0"] = [wave], {0: [{"from_mm": 0.0, "to_mm": 1.0}]}
        return solve(*args, **kw)
    fake.solve_crosstalk, fake.report_walk = solving, lambda walks: walks[0]
    monkeypatch.setattr(coppernicus.report, "write_si_crosstalk_report",
                        lambda doc, path, **kw: given.update(kw) or Path(path))
    cli.main(["si", "crosstalk", "p.yml", "--out", str(tmp_path), "--html"])
    assert given["waves"] == {"DATA0": [("run 1", wave)]}
    assert given["walks"] == {"DATA0": [{"from_mm": 0.0, "to_mm": 1.0}]}


@pytest.mark.parametrize("kind", KINDS)
def test_html_report_and_its_path(fakes, capsys, tmp_path, kind):
    assert cli.main(["si", kind, "p.coppernicus.yml", "--out", str(tmp_path), "--html", "--json"]) in (0, 3)
    (_, path, project, board), = fakes.html
    assert path == tmp_path / f"p.coppernicus_si_{kind}_report.html"
    doc = fakes.doc[kind]
    assert (project, board) == (doc["project"], doc["board"])
    assert json.loads(capsys.readouterr().out)["report_file"] == path.resolve().as_posix()
    fakes.calls.clear()
    assert cli.main(["si", kind, "p.coppernicus.yml", "--html", "p.coppernicus.yml"]) == 2
    assert not fakes.calls                          # checked before the solve


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("code,exit_code", [(E.SOLVE_TOO_LARGE, 2), (E.INVALID_INPUT, 2),
                                            ("si_ibis_not_in_library", 3)])
def test_cli_service_errors(fakes, capsys, kind, code, exit_code):
    fakes.error = ServiceError(code, "no", "do this")
    assert cli.main(["si", kind, "p.coppernicus.yml", "--json"]) == exit_code
    assert json.loads(capsys.readouterr().out)["error"]["code"] == code


@pytest.mark.parametrize("kind", KINDS)
def test_help_states_the_levels_and_offers_no_accuracy_target(capsys, kind):
    with pytest.raises(SystemExit):
        cli.main(["si", kind, "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--quick" in text and "--super-quick" in text and "no accuracy target" in text
    assert "--target" not in text and "--full" not in text


def _mcp(tmp_path, scenario):
    async def main():
        session = Session(out_dir=tmp_path / "out")
        async with Client(build_server(session), raise_exceptions=True) as client:
            return await scenario(client)
    return anyio.run(main)


@pytest.mark.parametrize("kind", KINDS)
def test_mcp_tool_returns_the_service_document_and_passes_the_options(fakes, tmp_path, kind):
    short, _, item, flag, _ = KINDS[kind]

    async def scenario(client):
        tool = next(t for t in (await client.list_tools()).tools if t.name == short)
        plain = await client.call_tool(short, {"project_path": "p.yml"})
        given = await client.call_tool(short, {"project_path": "p.yml", item: "X", flag: True,
                                               "quick": True, "confirm_large": True})
        coarse = await client.call_tool(short, {"project_path": "p.yml", "super_quick": True})
        return tool, plain, given, coarse

    tool, plain, given, coarse = _mcp(tmp_path, scenario)
    assert tool.annotations.read_only_hint is False and tool.annotations.destructive_hint is False
    assert set(tool.input_schema["properties"]) == {"project_path", item, flag, "quick", "super_quick",
                                                    "confirm_large"}
    assert plain.structured_content == fakes.doc[kind] == given.structured_content
    first, second, third = (kw for _, _, kw in fakes.calls)
    assert (first[item], first[flag], first["quick"], first["confirm_large"]) == (None, False, False, False)
    assert (second[item], second[flag], second["quick"], second["confirm_large"]) == ("X", True, True, True)
    assert third["super_quick"] is True and first["session"] is not None
    assert callable(first["progress"]) and callable(first["cancelled"])


# ------------------------------------------------- the pair si propose suggests

def _two_net_board(tmp_path, a: str, b: str) -> Path:
    board = S.SyntheticBoard("two", S.si_stackup())
    for net, y, first, second in ((a, 0.0, "U1", "U2"), (b, 1.0, "U3", "U4")):
        board.square_pad(first, "1", net, 0.0, y, 0.3, value="IC")
        board.square_pad(second, "1", net, 20.0, y, 0.3, value="IC")
        board.track(net, S.F, 0.2, (0.0, y), (20.0, y))
    path = tmp_path / "board.kipi.json"
    S.save_snapshot(board.snapshot(), path)
    return path


@pytest.mark.parametrize("net,other,p,n", [("CLK_P", "CLK_N", "CLK_P", "CLK_N"),
                                           ("CLK_N", "CLK_P", "CLK_P", "CLK_N")])
def test_propose_names_the_other_net_of_a_pair(tmp_path, capsys, net, other, p, n):
    path = _two_net_board(tmp_path, "CLK_P", "CLK_N")
    doc = si_service.si_propose_channel(path, net=net)
    assert doc["pair"] == {"other_net": other, "entry": {"name": "CLK", "p": p, "n": n, "confirmed": False}}
    assert cli.main(["si", "propose", str(path), "--net", net]) == 0
    out = capsys.readouterr().out
    assert "pairs:" in out and "confirmed: false" in out and other in out


def test_propose_of_a_single_net_has_no_pair(tmp_path):
    path = _two_net_board(tmp_path, "CLK", "DATA")
    assert "pair" not in si_service.si_propose_channel(path, net="CLK")


# ------------------------------------------------- si export --group | --pair

def test_export_of_a_group_goes_to_the_crosstalk_service(tmp_path, capsys, monkeypatch):
    asked = []
    out = {"group": "G", "run": "typ, victim low, aggressors rising", "channel": "V", "corner": "typ",
           "accuracy": {"timestep_err_pct_of_swing": 0.1}, "step_s": 1e-12, "stop_s": 1e-9,
           "probes": {"U1.1": "v(n1)"}, "warnings": [], "netlist_file": "a.cir", "size_bytes": 3}
    fake = ModuleType("coppernicus.service.si_crosstalk")
    fake.export_group_spice = lambda project, group, path, **kw: asked.append((group, path, kw)) or out
    monkeypatch.setitem(sys.modules, "coppernicus.service.si_crosstalk", fake)
    assert cli.main(["si", "export", "p.yml", "--spice", "a.cir", "--group", "G", "--corner", "typ"]) == 0
    (group, path, kw), = asked
    assert (group, path, kw["corner"]) == ("G", "a.cir", "typ")
    assert "Group G, typ, victim low, aggressors rising: .tran" in capsys.readouterr().out


def test_export_of_a_pair_goes_to_the_pair_service(tmp_path, capsys, monkeypatch):
    asked = []
    out = {"pair": "CLK", "corner": "typ", "accuracy": {"timestep_err_pct_of_swing": 0.1},
           "step_s": 1e-12, "stop_s": 1e-9, "probes": {"U1.1": "v(n1)"}, "warnings": [],
           "netlist_file": "a.cir", "size_bytes": 3}
    fake = ModuleType("coppernicus.service.si_pair")
    fake.export_pair_spice = lambda project, pair, path, **kw: asked.append((pair, path, kw)) or out
    monkeypatch.setitem(sys.modules, "coppernicus.service.si_pair", fake)
    assert cli.main(["si", "export", "p.yml", "--spice", "a.cir", "--pair", "CLK", "--corner", "typ"]) == 0
    (pair, path, kw), = asked
    assert (pair, path, kw["corner"]) == ("CLK", "a.cir", "typ")
    assert "Pair CLK, corner typ: .tran" in capsys.readouterr().out


def test_export_takes_one_of_channel_group_pair():
    with pytest.raises(SystemExit):
        cli.main(["si", "export", "p.yml", "--spice", "a.cir", "--channel", "A", "--pair", "B"])
