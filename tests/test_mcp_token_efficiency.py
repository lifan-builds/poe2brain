# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for MCP schema compaction, compact wire JSON, and validation parity."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from poe2brain import mcp_server
from poe2brain.mcp.common import _compact_mcp_tool_schema, get_mcp_server


def _walk_schema_nodes(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, dict):
        out.append(node)
        for v in node.values():
            out.extend(_walk_schema_nodes(v))
    elif isinstance(node, list):
        for item in node:
            out.extend(_walk_schema_nodes(item))
    return out


def test_compact_mcp_tool_schema_helper() -> None:
    from poe2brain.config import DEFAULT_LEAGUE

    raw = {
        "title": "sampleArguments",
        "type": "object",
        "properties": {
            "a": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "A"},
            "b": {
                "anyOf": [
                    {"items": {"type": "string"}, "type": "array"},
                    {"type": "string"},
                    {"type": "null"},
                ],
                "default": None,
                "description": "List or str",
                "title": "B",
            },
            "c": {"default": 15, "title": "C", "type": "integer"},
            "league": {"default": DEFAULT_LEAGUE, "type": "string"},
            "slot": {"default": "main", "type": "string"},
            "craft": {"additionalProperties": True, "type": "object"},
            "apply": {"default": False, "type": "boolean"},
            "enabled": {"default": True, "type": "boolean"},
            "offset": {"default": 0, "type": "integer"},
        },
        "required": ["a"],
    }
    compact = _compact_mcp_tool_schema(raw)
    assert compact == {
        "type": "object",
        "properties": {
            "a": {"type": "string"},
            "b": {
                "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "string"}],
                "description": "List or str",
            },
            "c": {"default": 15, "type": "integer"},
            "league": {"type": "string"},
            "slot": {"type": "string"},
            "craft": {"type": "object"},
            "apply": {"type": "boolean"},
            "enabled": {"default": True, "type": "boolean"},
            "offset": {"default": 0, "type": "integer"},
        },
        "required": ["a"],
    }


def test_trade_exchange_string_or_list_schema_preserves_item_types():
    from jsonschema import Draft202012Validator

    tools = asyncio.run(get_mcp_server("full").list_tools())
    trade = next(tool for tool in tools if tool.name == "poe2_trade_link")
    schema = trade.inputSchema["properties"]["exchange_want"]
    validator = Draft202012Validator(schema)
    assert validator.is_valid("Divine Orb")
    assert validator.is_valid(["Divine Orb", "Exalted Orb"])
    assert not validator.is_valid(["Exalted Orb", 123])
    assert not validator.is_valid({"id": "exalted"})


def test_mcp_list_tools_schema_compacted_and_within_token_budget() -> None:
    async def _collect() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        full = await get_mcp_server("full").list_tools()
        core = await get_mcp_server("core").list_tools()
        return (
            [t.model_dump(by_alias=True, exclude_none=True) for t in full],
            [t.model_dump(by_alias=True, exclude_none=True) for t in core],
        )

    full_wire, core_wire = asyncio.run(_collect())
    assert len(full_wire) == 63
    assert len(core_wire) == 6

    for tool_dict in full_wire + core_wire:
        assert "outputSchema" not in tool_dict, f"{tool_dict['name']} emitted dummy outputSchema"
        desc = tool_dict.get("description") or ""
        assert desc == " ".join(desc.split()), tool_dict["name"]
        assert len(desc) <= 160, f"{tool_dict['name']} description too verbose ({len(desc)}c)"
        for node in _walk_schema_nodes(tool_dict["inputSchema"]):
            assert "title" not in node, f"{tool_dict['name']} kept redundant title: {node}"
            assert not (
                "default" in node and node["default"] is None
            ), f"{tool_dict['name']} kept redundant default=None: {node}"
            if "anyOf" in node and isinstance(node["anyOf"], list):
                assert {"type": "null"} not in node["anyOf"], (
                    f"{tool_dict['name']} kept redundant null branch in anyOf: {node}"
                )

    # Keep the historical json.dumps budget and check actual compact UTF-8 as well.
    wire_bytes = len(json.dumps(full_wire, ensure_ascii=False, separators=(",", ":")).encode())
    assert wire_bytes <= 38_300
    core_wire_bytes = len(json.dumps(core_wire, ensure_ascii=False, separators=(",", ":")).encode())
    assert core_wire_bytes <= 8_000
    assert core_wire_bytes <= 0.30 * wire_bytes
    full_bytes = len(json.dumps(full_wire))
    core_bytes = len(json.dumps(core_wire))
    assert full_bytes < 41_900, f"Full tools/list wire JSON regressed to {full_bytes}B"
    assert core_bytes <= 8_000, f"Core tools/list wire JSON regressed to {core_bytes}B"


def test_mcp_call_tool_returns_compact_json_and_preserves_python_dict_and_validation() -> None:
    from poe2brain.config import POE2_PATCH

    # 1. Direct Python tool calls still return plain dict (required by web/cloudrun/server.py)
    direct_status = mcp_server.poe2_status()
    assert isinstance(direct_status, dict)
    assert direct_status["patch"] == POE2_PATCH

    direct_regex = mcp_server.poe2_regex(preset="t15_safe_xp")
    assert isinstance(direct_regex, dict)
    assert direct_regex.get("regex")

    # 2. MCP wire call_tool returns single-line compact JSON with no duplicate structuredContent
    async def _call() -> tuple[Any, Any, Any]:
        srv = get_mcp_server("full")
        res_status = await srv.call_tool("poe2_status", {})
        # Explicit None on compacted optional parameter still validates via arg_model
        res_regex_none = await srv.call_tool(
            "poe2_regex", {"preset": "t15_safe_xp", "slot": None, "min_tier": None}
        )
        # Valid typed optional argument works cleanly
        res_regex_typed = await srv.call_tool(
            "poe2_regex", {"domain": "waystone", "min_pack_size": 25}
        )
        return res_status, res_regex_none, res_regex_typed

    res_status, res_regex_none, res_regex_typed = asyncio.run(_call())
    assert isinstance(res_status, list), "structured_output=False should not return tuple"
    wire_text = res_status[0].text
    assert "\n" not in wire_text
    parsed_status = json.loads(wire_text)
    assert parsed_status["patch"] == POE2_PATCH
    pretty_len = len(json.dumps(parsed_status, ensure_ascii=False, indent=2))
    assert len(wire_text) < pretty_len

    parsed_none = json.loads(res_regex_none[0].text)
    assert parsed_none.get("regex")
    parsed_typed = json.loads(res_regex_typed[0].text)
    assert parsed_typed.get("regex")

    # 3. Invalid argument type is still rejected by FastMCP Pydantic arg_model
    from mcp.server.fastmcp.exceptions import ToolError

    async def _call_invalid() -> Any:
        return await get_mcp_server("full").call_tool("poe2_regex", {"min_tier": "not_an_int"})

    with pytest.raises((ToolError, ValueError)):
        asyncio.run(_call_invalid())
