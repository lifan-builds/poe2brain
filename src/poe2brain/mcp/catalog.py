# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Ordered flat catalog of the 15 companion MCP tools."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from typing import Any

SUMMARIES = {
    "filter": "Loot filter presets, build-aware generation, restyling and validation.",
    "ninja": "League snapshots, ladder search and individual poe.ninja characters.",
    "trade": (
        "Market economy rates/scans/boss EV, upgrade & craft EV pricing, "
        "currency arbitrage and farming strategies."
    ),
    "knowledge": "Synced PoE2 gamedata search, meta ladder shares and mechanic combo discovery.",
    "core": "Dual-stack companion readiness (poe2brain + pob4agents), DB status and rate limits.",
}

# Exact 15-tool companion MCP pack paired with Path-of-Agents/pob4agents.
TOOL_MODULES: dict[str, str] = {
    "poe2_filter_presets": "filter",
    "poe2_filter_generate": "filter",
    "poe2_filter_restyle": "filter",
    "poe2_filter_validate": "filter",
    "poe2_ninja_snapshots": "ninja",
    "poe2_ninja_search": "ninja",
    "poe2_ninja_character": "ninja",
    "poe2_market_economy": "trade",
    "poe2_evaluate_upgrades": "trade",
    "poe2_scan_arbitrage": "trade",
    "poe2_farming_strategy": "trade",
    "poe2_search_knowledge": "knowledge",
    "poe2_meta_ladder": "knowledge",
    "poe2_discover_combos": "knowledge",
    "poe2_status": "core",
}


def handler(name: str) -> Callable[..., Any]:
    owner = TOOL_MODULES[name]
    return getattr(import_module(f"poe2brain.mcp.{owner}_tools"), name)
