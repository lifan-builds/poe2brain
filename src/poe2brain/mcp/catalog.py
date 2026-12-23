# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Ordered flat catalog and module directory, independent of handler imports."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from typing import Any

from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES

SUMMARIES = {
    "knowledge": (
        "Realm, player notes, mechanics, items, gems, ascendancies, ladder, regex, "
        "tablets and relics."
    ),
    "pob": "Build imports, slots, stats, comparisons, optimizers, trees and exports.",
    "trade": "Prices, farming, arbitrage, item checks and upgrade planning.",
    "crafting": "Craft odds, steps, item levels, omens and profit.",
    "ninja": "League snapshots and individual poe.ninja characters.",
    "filter": "Loot filter presets, generation, restyling, validation and repair.",
}

# Preserve the original tools/list order regardless of the order modules are opened.
TOOL_MODULES = {
    "poe2_init": "knowledge",
    "poe2_status": "knowledge",
    "poe2_notes": "knowledge",
    "poe2_search_knowledge": "knowledge",
    "poe2_explain_mechanic": "knowledge",
    "poe2_inspect_gem": "knowledge",
    "poe2_inspect_base": "knowledge",
    "poe2_inspect_unique": "knowledge",
    "poe2_inspect_augment": "knowledge",
    "poe2_inspect_ascendancy": "knowledge",
    "poe2_meta_ladder": "knowledge",
    "poe2_regex": "knowledge",
    "poe2_tablet_plan": "knowledge",
    "poe2_relic_plan": "knowledge",
    "poe2_scan_sleepers": "knowledge",
    "poe2_pob_load": "pob",
    "poe2_pob_stats": "pob",
    "poe2_pob_audit": "pob",
    "poe2_pob_eval_item": "pob",
    "poe2_pob_stat_weights": "pob",
    "poe2_pob_suggest_nodes": "pob",
    "poe2_pob_optimize_runes": "pob",
    "poe2_pob_compare": "pob",
    "poe2_pob_hc_audit": "pob",
    "poe2_pob_calc_breakdown": "pob",
    "poe2_pob_supports": "pob",
    "poe2_pob_radius_jewels": "pob",
    "poe2_pob_what_if": "pob",
    "poe2_pob_import_local": "pob",
    "poe2_pob_import_character": "pob",
    "poe2_pob_notes": "pob",
    "poe2_pob_export": "pob",
    "poe2_pob_fix_gaps": "pob",
    "poe2_pob_spirit": "pob",
    "poe2_pob_tree": "pob",
    "poe2_pob_ablate": "pob",
    "poe2_pob_undo": "pob",
    "poe2_pob_redo": "pob",
    "poe2_pob_verify": "pob",
    "poe2_currency_price": "trade",
    "poe2_market_scan": "trade",
    "poe2_boss_ev": "trade",
    "poe2_farming_strategy": "trade",
    "poe2_scan_arbitrage": "trade",
    "poe2_parse_item": "trade",
    "poe2_price_check": "trade",
    "poe2_find_upgrades": "trade",
    "poe2_plan_upgrades": "trade",
    "poe2_triage_dump": "trade",
    "poe2_trade_link": "trade",
    "poe2_craft_odds": "crafting",
    "poe2_craft_plan": "crafting",
    "poe2_scan_craft_profit": "crafting",
    "poe2_craft_semi_plan": "crafting",
    "poe2_craft_next": "crafting",
    "poe2_craft_sweetspot": "crafting",
    "poe2_craft_omens": "crafting",
    "poe2_ninja_snapshots": "ninja",
    "poe2_ninja_search": "ninja",
    "poe2_ninja_character": "ninja",
    "poe2_filter_presets": "filter",
    "poe2_filter_generate": "filter",
    "poe2_filter_restyle": "filter",
    "poe2_filter_validate": "filter",
    "poe2_filter_heal": "filter",
}

MODULE_TOOLS = {
    module: [
        name
        for name, owner in TOOL_MODULES.items()
        if owner == module and name not in CORE_MCP_TOOL_NAMES
    ]
    for module in SUMMARIES
}


def handler(name: str) -> Callable[..., Any]:
    owner = "core" if name in CORE_MCP_TOOL_NAMES else TOOL_MODULES[name]
    return getattr(import_module(f"poe2brain.mcp.{owner}_tools"), name)
