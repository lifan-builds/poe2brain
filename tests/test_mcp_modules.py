# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Protocol contracts for the default directory and the legacy flat catalog."""

import json
import os
import subprocess
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from poe2brain.config import REPO_ROOT
from poe2brain.mcp import common
from poe2brain.mcp.catalog import MODULE_TOOLS
from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES


def test_startup_and_directory_are_lazy(tmp_path):
    probe = """
import asyncio, sys
from poe2brain.mcp_server import get_mcp_server
from poe2brain.mcp.catalog import MODULE_TOOLS

server = get_mcp_server("core")
asyncio.run(server.list_tools())
asyncio.run(server.call_tool("poe2_module", {"action": "list"}))
domains = {f"poe2brain.mcp.{name}_tools" for name in MODULE_TOOLS}
heavy = {"poe2brain.knowledge.db", "poe2brain.crafting", "poe2brain.filters", "poe2brain.ninja",
         "poe2brain.trade", "poe2brain.pob.service", "poe2brain.pob.bridge"}
assert not (domains | heavy) & sys.modules.keys()
asyncio.run(server.call_tool("poe2_module", {"action": "describe", "module": "ninja"}))
assert domains & sys.modules.keys() == {"poe2brain.mcp.ninja_tools"}
asyncio.run(server.call_tool("poe2_module", {
    "action": "call", "module": "knowledge", "tool": "poe2_init", "args": {"realm": "cn"}
}))
assert domains & sys.modules.keys() == {
    "poe2brain.mcp.ninja_tools", "poe2brain.mcp.knowledge_tools"
}
"""
    subprocess.run(
        [sys.executable, "-c", probe],
        env={**os.environ, "POE2BRAIN_CACHE_DIR": str(tmp_path)},
        check=True,
    )


@pytest.mark.parametrize(
    ("env", "flags", "count"),
    [("", [], 6), ("full", [], 62), ("full", ["--profile", "core"], 6)],
)
async def test_stdio_profile_precedence(tmp_path, env, flags, count):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "poe2brain.mcp_server", *flags],
        env={
            "HOME": str(tmp_path),
            "POE2BRAIN_CACHE_DIR": str(tmp_path / "cache"),
            "POE2BRAIN_NO_UPDATE_CHECK": "1",
            "POE2BRAIN_MCP_PROFILE": env,
        },
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        listing = await client.list_tools()
        names = {t.name for t in listing.tools}
        assert len(names) == count
        if count == 6:
            assert names == CORE_MCP_TOOL_NAMES
            envelope = {"jsonrpc": "2.0", "id": 2, "result": listing.model_dump(exclude_none=True)}
            wire = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode()
            assert len(wire) <= 7_000
            result = await client.call_tool(
                "poe2_module",
                {
                    "action": "call",
                    "module": "knowledge",
                    "tool": "poe2_regex",
                    "args": {"preset": "t15_safe_xp"},
                },
            )
            assert json.loads(result.content[0].text)["regex"]
        else:
            assert "poe2_module" not in names


async def test_every_module_matches_flat_schemas_and_invokes_exact_handler(monkeypatch, tmp_path):
    # Run every original handler and validator. Stop before network, PoB or file operations.
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(common, "_safe_tool_call", lambda fn, **kw: {"value": None})
    events = []
    monkeypatch.setattr(
        "poe2brain.telemetry.record_tool_event", lambda **e: events.append(e["tool"])
    )
    full = {
        t.name: t.model_dump(by_alias=True, exclude_none=True)
        for t in await common.get_mcp_server("full").list_tools()
    }
    core = common.get_mcp_server("core")
    skill = REPO_ROOT / ".agents/skills/poe2brain"
    routing = (skill / "SKILL.md").read_text(encoding="utf-8")
    async with create_connected_server_and_client_session(core) as client:

        async def dispatch(**request):
            result = await client.call_tool("poe2_module", request)
            assert not result.isError, result.content
            assert result.structuredContent is None
            (content,) = result.content
            assert "\n" not in content.text
            return json.loads(content.text)

        directory = (await dispatch(action="list"))["modules"]
        assert {m["name"] for m in directory} == MODULE_TOOLS.keys()
        assert await dispatch(action="describe", module="craft") == await dispatch(
            action="describe", module="crafting"
        )
        seen = set(CORE_MCP_TOOL_NAMES) - {"poe2_module"}
        for entry in directory:
            module = entry["name"]
            assert len(entry["summary"].splitlines()) == 1
            assert f"[{module}](references/{module}.md)" in routing
            assert (skill / "references" / f"{module}.md").is_file()
            assert not seen.intersection(entry["tools"])
            seen.update(entry["tools"])
            description = await dispatch(action="describe", module=module)
            assert description["module"] == module
            assert description["tools"] == [full[name] for name in entry["tools"]]
            for name in entry["tools"]:
                required = full[name]["inputSchema"].get("required", [])
                samples = {"realm": "international", "expect": "up"}
                args = {key: samples.get(key, "example") for key in required}
                result = await dispatch(action="call", module=module, tool=name, args=args)
                assert events.pop() == name
                if name == "poe2_init":
                    assert result["game_realm"] == "international"
                else:
                    assert result == {"value": None}
        assert seen == full.keys()
        assert not events


async def test_bad_module_requests_return_protocol_errors():
    call = {"action": "call", "module": "knowledge", "tool": "poe2_inspect_base"}
    async with create_connected_server_and_client_session(common.get_mcp_server("core")) as client:
        for request in [
            {"action": "invalid"},
            {"action": "describe"},
            {"action": "describe", "module": "missing"},
            {"action": "list", "module": "trade"},
            {**call, "module": "pob"},
            {**call, "tool": "missing"},
            {**call, "tool": "poe2_module"},
            call,
            {**call, "args": ["Boots"]},
            {**call, "args": {"name": "Boots", "ilvl": "bad"}},
            {**call, "args": {"name": "Boots", "typo": 1}},
        ]:
            result = await client.call_tool("poe2_module", request)
            assert result.isError and result.content[0].text, request
