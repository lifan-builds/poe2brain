# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from poe2brain.mcp import _MCP_TOOL_REGISTRY, get_mcp_server

_ARGUMENTS = {
    "league_starter": {"goal": "fast maps", "budget": "15 ex", "hardcore": "true"},
    "loot_filter": {"strictness": "strict", "theme": "forbidden_abyss"},
    "market_arbitrage": {"budget": "20 div", "gold": "50000"},
    "combo_discovery": {"query": "Spark"},
    "dual_stack_upgrade": {"goal": "endgame DPS", "budget": "10 div"},
}
_TOOLS = {
    "league_starter": {"poe2_meta_ladder", "poe2_ninja_search", "poe2_search_knowledge"},
    "loot_filter": {"poe2_filter_presets", "poe2_filter_generate", "poe2_filter_validate"},
    "market_arbitrage": {
        "poe2_market_economy",
        "poe2_scan_arbitrage",
        "poe2_farming_strategy",
    },
    "combo_discovery": {"poe2_discover_combos", "poe2_search_knowledge"},
    "dual_stack_upgrade": {
        "poe2_meta_ladder",
        "poe2_ninja_search",
        "poe2_evaluate_upgrades",
        "poe2_filter_generate",
        "poe2_filter_validate",
    },
}


@pytest.mark.parametrize("profile", ["full", "core"])
async def test_mcp_prompts(profile: str) -> None:
    server = get_mcp_server(profile)
    async with create_connected_server_and_client_session(server) as client:
        prompts = (await client.list_prompts()).prompts
        assert {p.name for p in prompts} == _ARGUMENTS.keys()
        tools = {t.name for t in (await client.list_tools()).tools}
        assert tools == {fn.__name__ for fn in _MCP_TOOL_REGISTRY}

        rendered = {}
        for prompt in prompts:
            name = prompt.name
            args = _ARGUMENTS[name]
            assert [a.name for a in prompt.arguments] == list(args)
            result = await client.get_prompt(name, args)
            (message,) = result.messages
            assert message.role == "user"
            assert message.content.type == "text"
            text = message.content.text
            rendered[name] = text
            assert len(text) <= 1200, name
            assert all(value.lower() in text.lower() for value in args.values())
            for phrase in ("never guess numbers", "cite tool outputs", "realm", "names_zh", "cn"):
                assert phrase in text.lower()
            refs = set(re.findall(r"\bpoe2_\w+", text))
            assert refs <= tools, refs - tools
            assert _TOOLS[name] | {"poe2_status"} <= refs

        assert "hc_tank" in rendered["league_starter"]
        args = {**_ARGUMENTS["league_starter"], "hardcore": "false"}
        starter = await client.get_prompt("league_starter", args)
        assert "league_start" in starter.messages[0].content.text
