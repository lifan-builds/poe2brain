# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Protocol contracts for the lean 15-tool companion MCP server."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from poe2brain.mcp import (
    _MCP_TOOL_REGISTRY,
    common,
    core_tools,
    filter_tools,
    knowledge_tools,
    trade_tools,
)
from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES

EXPECTED_15_TOOLS = (
    "poe2_filter_presets",
    "poe2_filter_generate",
    "poe2_filter_restyle",
    "poe2_filter_validate",
    "poe2_ninja_snapshots",
    "poe2_ninja_search",
    "poe2_ninja_character",
    "poe2_market_economy",
    "poe2_evaluate_upgrades",
    "poe2_scan_arbitrage",
    "poe2_farming_strategy",
    "poe2_search_knowledge",
    "poe2_meta_ladder",
    "poe2_discover_combos",
    "poe2_status",
)


def test_exact_15_tool_contract() -> None:
    registry_names = tuple(fn.__name__ for fn in _MCP_TOOL_REGISTRY)
    assert registry_names == EXPECTED_15_TOOLS
    assert CORE_MCP_TOOL_NAMES == frozenset(EXPECTED_15_TOOLS)


@pytest.mark.parametrize(
    ("env", "flags"),
    [("", []), ("full", []), ("core", ["--profile", "core"])],
)
async def test_stdio_profile_exposes_exact_15_tools(
    tmp_path: Path, env: str, flags: list[str]
) -> None:
    params = StdioServerParameters(
        command="poe2brain-mcp",
        args=flags,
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
        names = tuple(t.name for t in listing.tools)
        assert names == EXPECTED_15_TOOLS

        status_res = await client.call_tool("poe2_status", {})
        assert not status_res.isError
        status = json.loads(status_res.content[0].text)
        assert status["tool_count"] == 15
        assert status["companion_of"] == "Path-of-Agents/pob4agents"
        assert "pob4agents" in status
        assert "dual_stack_ready" in status

        presets_res = await client.call_tool("poe2_filter_presets", {})
        assert not presets_res.isError
        presets = json.loads(presets_res.content[0].text)
        assert presets["visual_themes"]
        assert presets["strictness_tiers"]


async def test_key_companion_tools_direct_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))

    status = core_tools.poe2_status()
    assert status["tool_count"] == 15

    presets = filter_tools.poe2_filter_presets()
    assert "visual_themes" in presets

    combos = knowledge_tools.poe2_discover_combos(mode="structural", top_k=5)
    assert combos["mode"] == "structural"
    assert "detectors" in combos

    econ = trade_tools.poe2_market_economy(mode="boss_ev")
    assert isinstance(econ, dict)

    server = common.get_mcp_server("full")
    async with create_connected_server_and_client_session(server) as client:
        res = await client.call_tool(
            "poe2_search_knowledge",
            {"query": "Deflection", "category": "keywords", "limit": 3},
        )
        assert not res.isError
        payload = json.loads(res.content[0].text)
        assert payload["count"] >= 1
