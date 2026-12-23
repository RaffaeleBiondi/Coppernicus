"""The MCP server's INSTRUCTIONS (the text a client shows its model) name every registered SI tool and
state the SI rules (SI Task 6.3 gate; spec D8, Q11 a): heavy calls behind their estimate and
confirm_large, no invented thresholds, not_judged as an answer. The tool names come from the server's
own registry, so a tool added later without a word in the instructions fails here."""

import re

import anyio
from mcp import Client

from coppernicus.mcp_server import INSTRUCTIONS, build_server
from coppernicus.service import Session


def _registered_tools(tmp_path):
    async def main():
        async with Client(build_server(Session(out_dir=tmp_path / "out")), raise_exceptions=True) as client:
            return (await client.list_tools()).tools
    return anyio.run(main)


def test_the_instructions_name_every_registered_si_tool(tmp_path):
    si_tools = sorted(t.name for t in _registered_tools(tmp_path) if t.name.startswith("si_"))
    assert len(si_tools) >= 10                   # 0.6.0: propose, extract, solve, sweep, export, 3 x ibis;
                                                 # 0.7.0: crosstalk, pair
    named = set(re.findall(r"\bsi_\w+", INSTRUCTIONS))
    assert [t for t in si_tools if t not in named] == []


def test_the_instructions_state_the_si_rules():
    words = " ".join(INSTRUCTIONS.split())
    si = words[words.index("Signal integrity"):words.index("Units are in every key name")]
    assert "confirm_large" in si and "estimate" in si
    assert "not_judged" in si and "invent" in si


def test_the_instructions_say_what_not_judged_means_for_coupled_lines():
    words = " ".join(INSTRUCTIONS.split())
    coupled = words[words.index("Coupled lines"):words.index("IBIS models come from")]
    assert "si_crosstalk" in coupled and "si_pair" in coupled
    assert "not_judged" in coupled and "never a pass" in coupled and "assumed" in coupled
