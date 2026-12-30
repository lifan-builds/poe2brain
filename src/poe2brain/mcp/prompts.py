# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

_RULES = (
    "Call poe2_status first. Honor its game_realm and configured lang. "
    "For cn use names_zh and skip international ladder and market calls. "
    "Never guess numbers. Cite tool outputs and report missing values as None.\n"
)


def register_prompts(server: FastMCP, profile: str) -> None:
    del profile
    rules = _RULES

    @server.prompt()
    def league_starter(goal: str, budget: str, hardcore: bool) -> str:
        """Choose a league starter from poe.ninja meta and synced gamedata."""
        preset = "hc_tank" if hardcore else "league_start"
        return (
            f"{rules}Choose a starter for {goal!r} within {budget!r}, hardcore={hardcore}. "
            "On international, check poe2_ninja_snapshots for freshness and compare "
            f"poe2_ninja_search results using preset='{preset}' in the matching league, plus "
            "poe2_meta_ladder for ascendancy demand. "
            "Use poe2_search_knowledge to verify key skills and mechanics. "
            "Justify one pick and outline skills, supports, and map progression."
        )

    @server.prompt()
    def loot_filter(strictness: str, theme: str = "forbidden_abyss") -> str:
        """Generate or restyle a validated build-aware PoE2 loot filter."""
        return (
            f"{rules}Inspect poe2_filter_presets first, then run poe2_filter_generate "
            f"(strictness={strictness!r}, theme={theme!r}) — pass `build_profile` from "
            "`pob4agents` (`pob2 summary/items --json`) or `poe2_ninja_character` to highlight "
            "exact upgrade bases, chase uniques, omens, and resist/stat gap items — or "
            "poe2_filter_restyle for an existing filter. Verify zero errors via "
            "poe2_filter_validate and report the output file path and tier highlights."
        )

    @server.prompt()
    def dual_stack_upgrade(goal: str, budget: str) -> str:
        """End-to-end pob4agents + poe2brain build upgrade, craft EV, and loot filter workflow."""
        return (
            f"{rules}Run the combined dual-stack loop for {goal!r} within {budget!r}: "
            "(1) Discover meta/sleeper benchmarks via poe2_meta_ladder and poe2_ninja_search, "
            "(2) Simulate build DPS/EHP deltas, resist gaps, and craft odds via "
            "pob4agents (`pob2`), "
            "(3) Rank candidates by live DPS/EHP-per-Divine and price multi-step omen/currency "
            "craft EV via poe2_evaluate_upgrades, and (4) Compile a build-aware `.filter` via "
            "poe2_filter_generate(build_profile=...) and validate it with poe2_filter_validate."
        )

    @server.prompt()
    def market_arbitrage(budget: str, gold: int = 80000) -> str:
        """Scan live market rates, exchange arbitrage, and farming loops."""
        return (
            f"{rules}Check poe2_market_economy(query='rates') for Exalted/Divine rates, "
            f"then run poe2_scan_arbitrage(budget={budget!r}, gold={gold}) and "
            "poe2_farming_strategy(stage='mid', budget=...) to compare active farming vs "
            "currency exchange opportunities."
        )

    @server.prompt()
    def combo_discovery(query: str = "") -> str:
        """Discover non-obvious PoE2 mechanic interactions from synced gamedata."""
        return (
            f"{rules}Run poe2_discover_combos(mode='combos', query={query!r}) and "
            "poe2_discover_combos(mode='structural', query=...) to surface candidate interactions, "
            "then verify the involved gems and uniques with poe2_search_knowledge."
        )
