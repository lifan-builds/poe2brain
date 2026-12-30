# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""The core profile names every module tool in the server instructions.

With only the six core tools visible, small models often did not open poe2_module and
answered from memory instead (a hand-written stash regex instead of poe2_regex, "no data for
craft odds" instead of poe2_craft_odds). Listing the modules and their tools fixes that for
about 1.6 KB of instructions, far less than listing every tool schema.
"""

from __future__ import annotations

from poe2brain.mcp import common
from poe2brain.mcp.catalog import MODULE_TOOLS, SUMMARIES


def test_core_instructions_name_every_module_tool() -> None:
    text = common.get_mcp_server("core").instructions or ""
    for module, tools in MODULE_TOOLS.items():
        assert f"{module}: {SUMMARIES[module]}" in text
        for name in tools:
            assert name in text, name


def test_full_profile_has_no_overview() -> None:
    assert "Modules:" not in (common.get_mcp_server("full").instructions or "")


def test_a_client_that_cuts_the_text_only_loses_the_list() -> None:
    core = common.get_mcp_server("core").instructions or ""
    rules, overview = core.split(" Modules: ")
    assert len(rules) < 2_048 and len(core) < 4_096
    assert "_runtime_notices" in rules and "75% elemental resists" in rules
    assert overview.startswith("knowledge: ")
