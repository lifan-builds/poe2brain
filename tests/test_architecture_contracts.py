# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified architecture, cold-import, AST acyclicity, SPDX, and facade contract tests."""

from __future__ import annotations

import ast
import importlib
import inspect
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import typer
from typer.testing import CliRunner

from poe2brain.config import REPO_ROOT

SRC_DIR = REPO_ROOT / "src" / "poe2brain"
SCRIPTS_DIR = REPO_ROOT / "scripts"
LUA_DIR = SRC_DIR / "pob" / "lua"

_COLD_IMPORT_LEAF_FIRST = (
    # Crafting (including _linalg, mdp_solver, hypergraph subpackage)
    "poe2brain.crafting._linalg",
    "poe2brain.crafting.pool_catalog",
    "poe2brain.crafting.pool",
    "poe2brain.crafting.mdp_solver",
    "poe2brain.crafting.planner",
    "poe2brain.crafting.hypergraph.models",
    "poe2brain.crafting.hypergraph.transitions",
    "poe2brain.crafting.hypergraph.graph_builder",
    "poe2brain.crafting.hypergraph.policy_solver",
    "poe2brain.crafting.hypergraph",
    "poe2brain.crafting.profit_specs",
    "poe2brain.crafting.profit_pricing",
    "poe2brain.crafting.profit",
    "poe2brain.crafting",
    "poe2brain.filters.sections",
    "poe2brain.filters.coop",
    "poe2brain.filters.theme_presets",
    "poe2brain.filters.themes",
    "poe2brain.filters.generator",
    "poe2brain.filters",
    # Knowledge & i18n
    "poe2brain.knowledge.mechanics",
    "poe2brain.knowledge.support_matcher",
    "poe2brain.knowledge.inspectors",
    "poe2brain.knowledge.service",
    "poe2brain.knowledge.meta_catalog",
    "poe2brain.knowledge.meta",
    "poe2brain.knowledge.regex.presets",
    "poe2brain.knowledge.regex.syntax",
    "poe2brain.knowledge.regex.catalog",
    "poe2brain.knowledge.regex.waystone_hazards",
    "poe2brain.knowledge.regex.builder",
    "poe2brain.knowledge.regex",
    "poe2brain.knowledge.tablet.models",
    "poe2brain.knowledge.tablet.data",
    "poe2brain.knowledge.tablet.blueprints",
    "poe2brain.knowledge.tablet.catalog",
    "poe2brain.knowledge.tablet.inspect",
    "poe2brain.knowledge.tablet.regex",
    "poe2brain.knowledge.tablet.planner",
    "poe2brain.knowledge.tablet",
    "poe2brain.knowledge",
    "poe2brain.i18n",
    "poe2brain.ninja.fetchers",
    "poe2brain.ninja.scoring",
    "poe2brain.ninja.service",
    "poe2brain.ninja",
    # Discovery engine (Layer 1 MIG)
    "poe2brain.discovery.mig.graph",
    "poe2brain.discovery.mig.extract_text",
    "poe2brain.discovery.mig.extract_statid",
    "poe2brain.discovery.mig.extract_types",
    "poe2brain.discovery.mig.extract_glossary",
    "poe2brain.discovery.mig.pob2_blindspot",
    "poe2brain.discovery.mig.build",
    "poe2brain.discovery.mig",
    "poe2brain.discovery",
    # PoB
    "poe2brain.pob.bridge",
    "poe2brain.pob.spirit.models",
    "poe2brain.pob.spirit.scoring",
    "poe2brain.pob.spirit.knapsack",
    "poe2brain.pob.spirit.optimizer",
    "poe2brain.pob.fix_gaps.models",
    "poe2brain.pob.fix_gaps.parsers",
    "poe2brain.pob.fix_gaps.stages",
    "poe2brain.pob.service",
    "poe2brain.trade.arbitrage_orderbook",
    "poe2brain.trade.arbitrage_recipes",
    "poe2brain.trade.arbitrage",
    "poe2brain.trade.economy_sources",
    "poe2brain.trade.economy_bosses",
    "poe2brain.trade.economy",
    "poe2brain.trade",
    # Setup / MCP / CLI
    "poe2brain.setup",
    "poe2brain.mcp_server",
    "poe2brain.cli",
)

_COLD_IMPORT_REVERSE = (
    "poe2brain.cli",
    "poe2brain.mcp_server",
    "poe2brain.pob.service",
    "poe2brain.pob.fix_gaps.parsers",
    "poe2brain.pob.spirit.knapsack",
    "poe2brain.knowledge.tablet",
    "poe2brain.crafting.hypergraph",
    "poe2brain.crafting.planner",
    "poe2brain.trade.economy",
    "poe2brain.trade.arbitrage",
    "poe2brain.ninja",
    "poe2brain.filters",
    "poe2brain.discovery.mig",
)


def _imported_module_names(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module)
            if node.level > 0:
                imported.add(f".{node.module or ''}")
                for alias in node.names:
                    imported.add(f".{alias.name}")
    return imported


def test_cold_imports_batched_no_circular_dependencies() -> None:
    """Verify cold imports in leaf-first and reverse orders in 2 batched subprocesses."""
    leaf_script = (
        "import importlib, sys\n"
        f"for mod in {_COLD_IMPORT_LEAF_FIRST!r}:\n"
        "    importlib.import_module(mod)\n"
        "sys.path.insert(0, 'scripts')\n"
        "from sync_gamedata import parse_pob_gems, build_database\n"
        "import gamedata.schema, gamedata.pob_parsers, gamedata.ee2_parsers\n"
        "assert callable(parse_pob_gems) and callable(build_database)\n"
    )
    proc_leaf = subprocess.run(
        [sys.executable, "-c", leaf_script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_leaf.returncode == 0, f"Batched leaf-first cold import failed:\n{proc_leaf.stderr}"

    rev_script = (
        "import importlib, importlib.util, sys\n"
        f"for mod in {_COLD_IMPORT_REVERSE!r}:\n"
        "    importlib.import_module(mod)\n"
    )
    proc_rev = subprocess.run(
        [sys.executable, "-c", rev_script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_rev.returncode == 0, f"Batched reverse cold import failed:\n{proc_rev.stderr}"


def test_cli_module_and_sync_script_entrypoints() -> None:
    """Verify `python -m poe2brain.cli version --json` and `sync_gamedata.py --help`."""
    proc = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "version", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert "version" in payload
    assert "patch" in payload

    sync_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "sync_gamedata.py"), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sync_proc.returncode == 0, sync_proc.stderr
    assert "Build PoE2" in sync_proc.stdout


def test_leaf_modules_have_no_back_imports() -> None:
    """Unified AST acyclicity checks across crafting, knowledge, ninja, and trade leaves."""
    # Pure zero-internal-import leaves
    for rel_path in (
        "crafting/_linalg.py",
        "knowledge/meta_catalog.py",
        "knowledge/regex/presets.py",
    ):
        imports = _imported_module_names(SRC_DIR / rel_path)
        internal = sorted(m for m in imports if m.startswith("poe2brain") or m.startswith("."))
        assert internal == [], f"{rel_path} must be a leaf module, found: {internal}"

    # Directed no-back-import constraints
    forbidden_edges: list[tuple[str, tuple[str, ...]]] = [
        (
            "crafting/pool_catalog.py",
            (
                "poe2brain.crafting.pool",
                "poe2brain.crafting.profit",
                "poe2brain.crafting.profit_specs",
                "poe2brain.crafting.profit_pricing",
                "poe2brain.crafting.planner",
                "poe2brain.crafting.mdp_solver",
                "poe2brain.crafting.hypergraph",
            ),
        ),
        (
            "crafting/profit_specs.py",
            (
                "poe2brain.crafting.profit",
                "poe2brain.crafting.profit_pricing",
                "poe2brain.crafting.pool",
                "poe2brain.crafting.pool_catalog",
                "poe2brain.crafting.planner",
                "poe2brain.crafting.mdp_solver",
            ),
        ),
        ("crafting/profit_pricing.py", ("poe2brain.crafting.profit",)),
        (
            "crafting/mdp_solver.py",
            ("poe2brain.crafting.planner", "poe2brain.crafting.hypergraph"),
        ),
        (
            "crafting/hypergraph/models.py",
            (
                "poe2brain.crafting.hypergraph.transitions",
                "poe2brain.crafting.hypergraph.graph_builder",
                "poe2brain.crafting.hypergraph.policy_solver",
                "poe2brain.crafting.planner",
            ),
        ),
        ("ninja/fetchers.py", ("poe2brain.ninja.service", ".service")),
        ("ninja/scoring.py", ("poe2brain.ninja.service", ".service")),
        ("trade/arbitrage_orderbook.py", ("poe2brain.trade.arbitrage", ".arbitrage")),
        ("trade/arbitrage_recipes.py", ("poe2brain.trade.arbitrage", ".arbitrage")),
        ("trade/economy_sources.py", ("poe2brain.trade.economy", ".economy")),
        ("trade/economy_bosses.py", ("poe2brain.trade.economy", ".economy")),
    ]
    for rel_path, forbidden in forbidden_edges:
        imports = _imported_module_names(SRC_DIR / rel_path)
        for bad in forbidden:
            assert bad not in imports, f"{rel_path} must not import {bad}"


def test_all_source_modules_carry_spdx_header() -> None:
    """Every Python module under `src/poe2brain/` carries GPL-3.0-only SPDX & copyright."""
    expected_l1 = "# SPDX-License-Identifier: GPL-3.0-only"
    expected_l2 = (
        "# Copyright (C) 2026 lifan-builds. poe2brain; "
        "Section 7 attribution terms in ATTRIBUTION.md."
    )
    failures: list[str] = []
    for py_file in sorted(SRC_DIR.rglob("*.py")):
        lines = py_file.read_text(encoding="utf-8").splitlines()
        rel = py_file.relative_to(SRC_DIR)
        if len(lines) < 2 or lines[0] != expected_l1 or lines[1] != expected_l2:
            failures.append(str(rel))
    assert failures == [], f"Missing canonical SPDX header in: {failures}"


def test_crafting_package_and_submodule_contracts() -> None:
    """Verify crafting package, pool, profit, planner/mdp_solver, and hypergraph exports."""
    from poe2brain import crafting
    from poe2brain.crafting import (
        _linalg,
        hypergraph,
        mdp_solver,
        planner,
        pool,
        pool_catalog,
        profit,
        profit_pricing,
        profit_specs,
    )
    from poe2brain.crafting.hypergraph import models as hg_models

    assert not (SRC_DIR / "crafting" / "hypergraph.py").exists()
    assert (SRC_DIR / "crafting" / "hypergraph" / "__init__.py").is_file()

    for name in (
        "MARK_OF_ABYSS_MOD_ID",
        "POB_CLASS_TO_SLUG_PREFIX",
        "RemovedLeverError",
        "BaseItemEntry",
        "ModEntry",
        "LeverEntry",
        "CraftingMod",
        "CraftingState",
        "TargetSpec",
        "PoolEvalResult",
        "PoolCatalog",
        "_RANGE_OR_NUM_TOKEN_RE",
        "_norm_key",
        "_extract_primary_roll_bounds",
        "_extract_all_roll_bounds",
        "_strip_numbers_to_pattern",
    ):
        assert getattr(pool, name) is getattr(pool_catalog, name), f"pool.{name} mismatch"

    for name in (
        "ActionTransitionKernel",
        "OperatorKind",
        "ModPoolEngine",
        "exact_three_choice_unveil_prob",
        "exact_two_draw_hypergeometric_prob",
        "AffixSide",
    ):
        assert hasattr(pool, name), name

    for name in (
        "BudgetTier",
        "CraftStageKind",
        "MarketQuerySpec",
        "CraftStageSpec",
        "CraftRecipeSpec",
        "MarketQuoteSummary",
        "RecipeExecutionStep",
        "CraftProfitEvaluation",
        "CraftProfitScanReport",
        "default_curated_recipes",
    ):
        assert getattr(profit, name) is getattr(profit_specs, name), f"profit.{name} mismatch"

    for name in (
        "MIN_TRUSTED_EXCHANGE_VOLUME_DIV",
        "_TIER_ORDER_CHAINS",
        "classify_budget_tier",
        "build_sanitized_crafting_prices",
        "build_trade_query_from_market_spec",
    ):
        assert getattr(profit, name) is getattr(profit_pricing, name), f"profit.{name} mismatch"
    assert hasattr(profit, "CraftProfitScanner")

    # planner <-> mdp_solver re-export parity
    for name in (
        "CraftingMdpSolver",
        "MdpAction",
        "MdpSolution",
        "PriceBook",
        "_bone_family_for_base",
        "_percentile",
    ):
        assert getattr(planner, name) is getattr(mdp_solver, name), f"planner.{name} mismatch"

    # hypergraph package & _linalg parity
    for name in (
        "FlexGroupSpec",
        "HypergraphPlanSolution",
        "JackpotSpec",
        "parse_flex_expression",
        "parse_jackpot_expression",
        "_estimate_jackpot_resale_ex",
        "_guard_removed_lever_in_target",
    ):
        assert getattr(hypergraph, name) is getattr(hg_models, name), f"hypergraph.{name} mismatch"
    assert hypergraph._solve_multi_rhs_linear is _linalg.solve_multi_rhs_linear
    assert callable(hypergraph.plan_craft_v2)

    for sym in crafting.__all__:
        assert hasattr(crafting, sym), f"Missing crafting.{sym}"
    assert crafting.ModPoolEngine is pool.ModPoolEngine
    assert crafting.CraftProfitScanner is profit.CraftProfitScanner
    assert crafting.default_curated_recipes is profit_specs.default_curated_recipes
    assert (
        crafting.build_sanitized_crafting_prices is profit_pricing.build_sanitized_crafting_prices
    )


def test_cli_package_and_command_contracts() -> None:
    """Verify CLI package entrypoint, registered commands/sub-apps, and help output."""
    import poe2brain.cli as cli_pkg
    from poe2brain.cli import app, console, main

    top_level_commands = (
        "init",
        "status",
        "version",
        "doctor",
        "setup-mcp",
        "update",
        "uninstall",
        "translate",
        "audit-card",
        "web",
    )
    sub_apps = (
        "wiki",
        "pob",
        "econ",
        "trade",
        "craft",
        "ninja",
        "filter",
        "auth",
        "sync",
        "bootstrap",
    )
    expected_submodules = (
        "poe2brain.cli.common",
        "poe2brain.cli.setup_cmds",
        "poe2brain.cli.wiki_cmds",
        "poe2brain.cli.pob_cmds",
        "poe2brain.cli.trade_cmds",
        "poe2brain.cli.craft_cmds",
        "poe2brain.cli.ninja_cmds",
        "poe2brain.cli.filter_cmds",
        "poe2brain.cli.translate_cmds",
        "poe2brain.cli.web_cmds",
    )

    assert isinstance(app, typer.Typer)
    assert callable(main)
    assert console is cli_pkg.console
    assert callable(cli_pkg.collect_engine_status)
    assert callable(cli_pkg._choose_first_realm)
    assert callable(cli_pkg._prompt_realm)
    for mod_name in expected_submodules:
        assert importlib.import_module(mod_name) is not None

    registered_commands = {cmd.name for cmd in app.registered_commands}
    registered_groups = {grp.name for grp in app.registered_groups}
    for name in top_level_commands:
        assert name in registered_commands, f"Missing top-level command: {name}"
    for name in sub_apps:
        assert name in registered_groups, f"Missing sub-app group: {name}"

    runner = CliRunner()
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    for name in (*top_level_commands, *sub_apps):
        assert name in help_res.stdout
        sub_res = runner.invoke(app, [name, "--help"])
        assert sub_res.exit_code == 0, f"`poe2 {name} --help` failed: {sub_res.output}"
        assert "Usage:" in sub_res.stdout

    ver_res = runner.invoke(app, ["version", "--json"])
    assert ver_res.exit_code == 0, ver_res.output
    payload = json.loads(ver_res.stdout)
    assert "version" in payload
    assert "patch" in payload


def test_filters_and_sync_gamedata_contracts() -> None:
    """Verify filters facade symbol identity and scripts/sync_gamedata schema contract."""
    from poe2brain.filters import coop, generator, sections

    for name in (
        "WEAPON_FILTER_CLASSES",
        "OFFHAND_FILTER_CLASSES",
        "ARMOUR_FILTER_CLASSES",
        "_SKILL_IMPLICIT_WEAPON_CLASSES",
        "_dedup_preserve_order",
        "merge_build_filter_contexts",
        "_infer_class_weapon_and_offhand_defaults",
        "_infer_class_armour_tags",
        "_build_filter_context_from_parts",
        "extract_build_filter_context_from_xml",
        "extract_build_filter_context",
        "_query_top_bases_for_context",
    ):
        assert getattr(generator, name) is getattr(coop, name), f"Mismatch for {name}"

    for name in (
        "StrictnessPolicy",
        "STRICTNESS_POLICIES",
        "CHANCING_BASES_055",
        "ENDGAME_JEWELLERY_BASES_055",
        "META_CRAFTING_BASES_055",
        "ULTIMATE_FLASKS_055",
        "_quote_list",
        "_style_lines",
        "_render_show_block",
    ):
        assert getattr(generator, name) is getattr(sections, name), f"Mismatch for {name}"

    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    import gamedata
    import sync_gamedata
    from gamedata import ee2_parsers, pob_parsers, schema

    for name in (
        "parse_pob_uniques",
        "parse_pob_essences",
        "parse_pob_skills",
        "parse_pob_gems",
        "parse_verisium_crafts",
        "parse_pob_skill_mechanics",
        "parse_pob_spectres",
        "parse_pob_veiled_mods",
        "parse_pob_quest_rewards",
    ):
        assert getattr(sync_gamedata, name) is getattr(pob_parsers, name)
        assert getattr(gamedata, name) is getattr(pob_parsers, name)

    for name in (
        "REPOE_BASE_URL",
        "EE2_RAW_BASE_URL",
        "REPOE_FILES",
        "MARKUP_LINK_RE",
        "MARKUP_SINGLE_RE",
        "HTML_TAG_RE",
        "_download_if_missing",
        "ensure_upstream_cache",
        "clean_ggg_markup",
        "infer_keyword_category",
        "map_base_to_poe2db_slug",
        "gen_type_id_to_side",
    ):
        assert getattr(sync_gamedata, name) is getattr(ee2_parsers, name)
        assert getattr(gamedata, name) is getattr(ee2_parsers, name)

    assert ee2_parsers.clean_ggg_markup("[Ignite|Ignited] <b>hits</b>") == "Ignited hits"
    assert ee2_parsers.infer_keyword_category("k", "Ignite", "fire ailment") == "ailment"
    assert ee2_parsers.map_base_to_poe2db_slug("Bow", "Gemini Bow", ["bow"]) == "Bows"
    assert ee2_parsers.gen_type_id_to_side(1, None, "normal") == "prefix"

    conn = sqlite3.connect(":memory:")
    try:
        schema.init_schema(conn)
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        expected_tables = {
            "meta",
            "keywords",
            "mechanics_facts",
            "gems",
            "uniques",
            "base_items",
            "augments",
            "mod_tiers",
            "crafting_levers",
            "runeforge_recipes",
            "zh_build_names",
            "entity_names",
            "zh_item_modifiers",
            "skill_mechanics",
            "spectres",
            "quest_rewards",
            "knowledge_fts",
            "knowledge_cjk_fts",
        }
        assert expected_tables.issubset(tables)
    finally:
        conn.close()


def test_knowledge_package_and_reexport_contracts() -> None:
    """Verify knowledge regex, meta, mechanics, and inspector re-export parity."""
    from poe2brain import knowledge
    from poe2brain.knowledge import (
        inspectors,
        mechanics,
        meta,
        meta_catalog,
        regex,
        service,
        tablet,
    )
    from poe2brain.knowledge.regex import presets as regex_presets

    for name in (
        "WAYSTONE_REVIVES_BY_MOD_COUNT",
        "WAYSTONE_REVIVE_LABELS",
        "HazardSeverity",
        "REGEX_PRESETS",
        "TABLET_REGEX_PRESETS",
        "RELIC_REGEX_PRESETS",
        "VENDOR_REGEX_PRESETS",
        "KNOWN_WAYSTONE_HAZARDS",
        "DEFAULT_MAPPER_HAZARDS",
        "waystone_revives_for_mod_count",
    ):
        assert getattr(regex, name) is getattr(regex_presets, name), name

    assert len(regex_presets.TABLET_REGEX_PRESETS) == 7
    assert set(regex_presets.TABLET_REGEX_PRESETS) == set(tablet.TABLET_REGEX_PRESET_SPECS)
    assert len(regex_presets.RELIC_REGEX_PRESETS) >= 4
    assert len(regex_presets.VENDOR_REGEX_PRESETS) >= 5
    assert len(regex_presets.REGEX_PRESETS) >= 30
    assert len(regex_presets.KNOWN_WAYSTONE_HAZARDS) == 20
    assert [regex_presets.waystone_revives_for_mod_count(i) for i in range(7)] == [
        5,
        5,
        4,
        3,
        2,
        1,
        0,
    ]
    assert len(regex.build_revive_schedule()) == 7

    for name in (
        "POE1_OR_UNRELEASED_TRAP_CLASSES",
        "ASCENDANCY_SHORTHAND_ALIASES",
        "_ASCENDANCY_PROFILES",
        "_DEMAND_ARCHETYPE_HINTS",
        "_SKIP_CONST_STATS",
        "_GRANTS_SKILL_RE",
        "_NON_ALNUM_RE",
        "_norm_key",
        "_extract_granted_skills",
        "_infer_demand_archetypes",
    ):
        assert getattr(meta, name) is getattr(meta_catalog, name), name

    assert meta.MetaService._SKIP_CONST_STATS is meta_catalog._SKIP_CONST_STATS
    assert len(meta_catalog._ASCENDANCY_PROFILES) == 27
    assert "scion" in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert "trickster" in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert "slayer" in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert "shadow" not in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert "duelist" not in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    assert meta_catalog.ASCENDANCY_SHORTHAND_ALIASES["gemling"] == "Gemling Legionnaire"
    assert meta_catalog._norm_key("Blood Mage") == "bloodmage"
    assert meta_catalog._extract_granted_skills(["Grants Skill: Blink", "+10 Spirit"]) == ["Blink"]
    assert "Gemling Legionnaire" in meta_catalog._infer_demand_archetypes(
        "rakiata-s-flow", "Rakiata's Flow"
    )

    for name in (
        "POSSESSIVE_RE",
        "TOKEN_RE",
        "PLUS_LEVEL_RE",
        "STALE_BASE_PREFIX_RE",
        "ROMAN_SUFFIX_RE",
        "POB_UNIQUE_META_PREFIXES",
        "FTS_STOPWORDS",
        "SPELLING_SYNONYMS",
        "TOPIC_ABBREVIATIONS",
        "MECHANIC_HINT_TERMS",
        "CATEGORY_DOC_TYPE_ALIASES",
        "POE1_BASE_TRAP_MAP",
        "BASE_NOUN_SLUG_HINTS",
        "GEM_GENERIC_TAGS",
        "KeywordEntry",
        "MechanicExplanation",
        "extract_query_tokens",
        "sanitize_fts5_query",
        "_clean_unique_lines",
        "_truncate_text",
    ):
        assert getattr(service, name) is getattr(mechanics, name), name

    for name in (
        "GemInspection",
        "TopAffixSummary",
        "BaseItemInspection",
        "UniqueInspection",
        "AugmentSummary",
        "RuneforgeRecipeSummary",
    ):
        assert getattr(service, name) is getattr(inspectors, name), name

    for pkg_sym in (
        "KnowledgeService",
        "MetaService",
        "KeywordEntry",
        "MechanicExplanation",
        "GemInspection",
        "TopAffixSummary",
        "BaseItemInspection",
        "UniqueInspection",
        "AugmentSummary",
        "RuneforgeRecipeSummary",
        "extract_query_tokens",
        "sanitize_fts5_query",
        "POE2_STASH_REGEX_MAX_CHARS",
        "WAYSTONE_REVIVES_BY_MOD_COUNT",
        "build_poe2_regex",
        "build_revive_schedule",
        "compile_int_range_regex",
        "compile_minimal_stash_regex",
        "evaluate_poe2_search_regex",
        "waystone_revives_for_mod_count",
    ):
        assert hasattr(knowledge, pkg_sym), pkg_sym


def test_ninja_service_and_reexport_contracts() -> None:
    """Verify NinjaBuildsService public API, delegation signatures, and re-exports."""
    import poe2brain.ninja.fetchers as ninja_fetchers
    import poe2brain.ninja.scoring as ninja_scoring
    import poe2brain.ninja.service as ninja_service
    from poe2brain.ninja import (
        POENINJA_BUILD_INDEX_URL,
        POENINJA_CHAR_POB_RAW_URL,
        POENINJA_DICTIONARY_BASE_URL,
        POENINJA_INDEX_STATE_URL,
        POENINJA_SNAPSHOT_VERSIONS_URL,
        NinjaBuildsService,
    )

    expected_public = {
        "close",
        "sync_build_index",
        "fetch_dictionary",
        "get_snapshot_state",
        "search_builds",
        "probe_character_timeline",
        "fetch_character",
    }
    actual_public = {
        name
        for name, _ in inspect.getmembers(NinjaBuildsService, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert actual_public == expected_public

    for method, fn in (
        (NinjaBuildsService.fetch_dictionary, ninja_fetchers.fetch_dictionary),
        (NinjaBuildsService.get_snapshot_state, ninja_fetchers.get_snapshot_state),
        (NinjaBuildsService._try_fetch_char_pob, ninja_fetchers.try_fetch_char_pob),
        (
            NinjaBuildsService._discover_nearest_timemachine,
            ninja_fetchers.discover_nearest_timemachine,
        ),
        (NinjaBuildsService.probe_character_timeline, ninja_fetchers.probe_character_timeline),
        (NinjaBuildsService.fetch_character, ninja_fetchers.fetch_character),
    ):
        method_params = list(inspect.signature(method).parameters.values())[1:]
        fn_params = list(inspect.signature(fn).parameters.values())[1:]
        assert [(p.name, p.kind, p.default) for p in method_params] == [
            (p.name, p.kind, p.default) for p in fn_params
        ], f"Signature drift on {method.__name__}"

    assert ninja_service.NinjaBuildsService is NinjaBuildsService
    assert ninja_service.POENINJA_BUILD_INDEX_URL == POENINJA_BUILD_INDEX_URL
    assert ninja_service.POENINJA_INDEX_STATE_URL == POENINJA_INDEX_STATE_URL
    assert ninja_service.POENINJA_SNAPSHOT_VERSIONS_URL == POENINJA_SNAPSHOT_VERSIONS_URL
    assert ninja_service.POENINJA_CHAR_POB_RAW_URL == POENINJA_CHAR_POB_RAW_URL
    assert ninja_service.POENINJA_DICTIONARY_BASE_URL == POENINJA_DICTIONARY_BASE_URL

    for sym in (
        "POENINJA_ORIGIN",
        "POENINJA_BUILD_INDEX_URL",
        "POENINJA_INDEX_STATE_URL",
        "POENINJA_SNAPSHOT_VERSIONS_URL",
        "POENINJA_CHAR_POB_RAW_URL",
        "POENINJA_SHARE_POB_RAW_BASE_URL",
        "POENINJA_DICTIONARY_BASE_URL",
        "DEFAULT_BUILD_INDEX_TTL_SECONDS",
        "DEFAULT_SNAPSHOT_TTL_SECONDS",
        "DEFAULT_CHAR_POB_TTL_SECONDS",
        "DEFAULT_DICTIONARY_TTL_SECONDS",
        "DEFAULT_MIN_UNCACHED_CHAR_INTERVAL_SECONDS",
        "_NINJA_CHAR_URL_RE",
        "_NINJA_PROFILE_URL_RE",
        "_NINJA_POB_SHARE_RE",
        "_POE2DB_POB_RE",
        "_MAXROLL_POB_RE",
        "_POBBIN_POB_RE",
        "_TM_LABEL_RE",
        "_league_family_specs",
        "_normalize_account_tag",
        "_time_machine_age_hours",
        "sort_time_machine_labels",
    ):
        assert getattr(ninja_service, sym) is getattr(ninja_fetchers, sym), sym

    for sym in (
        "_NON_ALNUM_RE",
        "_WEAPON_SHORTHAND_MAP",
        "_T0_TRADE_CHASE_UNIQUES",
        "_MOBILITY_SKILL_TAGS",
        "NINJA_SEARCH_PRESETS",
        "_norm_token",
        "_percentile",
        "_stat_summary",
        "_top_facets",
        "_split_include_exclude",
        "_derive_mobility_and_chase",
        "_compute_sleeper_score",
    ):
        assert getattr(ninja_service, sym) is getattr(ninja_scoring, sym), sym


def test_pob_service_subpackages_and_lua_layout_contracts() -> None:
    """Verify BuildService API/signatures/re-exports, spirit/fix_gaps packages, and Lua layout."""
    import poe2brain.pob.audit as pob_audit
    import poe2brain.pob.fix_gaps as fix_gaps_pkg
    import poe2brain.pob.hc_audit as pob_hc_audit
    import poe2brain.pob.optimizer as pob_optimizer
    import poe2brain.pob.service as pob_service
    import poe2brain.pob.spirit as spirit_pkg
    import poe2brain.pob.stats as pob_stats
    import poe2brain.pob.upgrades as pob_upgrades
    import poe2brain.pob.what_if as pob_what_if
    from poe2brain.pob import (
        BuildService,
        LiveSlotUpgradeReport,
        LiveUpgradeCandidate,
        PassiveNodeUpgrade,
        get_default_build_service,
    )
    from poe2brain.pob.fix_gaps import models as fg_models
    from poe2brain.pob.fix_gaps import parsers as fg_parsers
    from poe2brain.pob.fix_gaps import stages as fg_stages
    from poe2brain.pob.spirit import knapsack as sp_knapsack
    from poe2brain.pob.spirit import models as sp_models
    from poe2brain.pob.spirit import optimizer as sp_optimizer
    from poe2brain.pob.spirit import scoring as sp_scoring

    expected_methods = {
        "close",
        "list_slots",
        "switch_slot",
        "clone_slot",
        "reset_slot",
        "delete_slot",
        "undo",
        "redo",
        "load_build",
        "import_ggg_character_json",
        "export_build",
        "get_stats",
        "inspect_build",
        "list_classes",
        "create_character",
        "equip_item",
        "unequip_item",
        "set_gem_links",
        "list_valid_supports",
        "estimate_gold_respec_cost",
        "compare_slots",
        "compare_target_checklist",
        "set_config",
        "set_patch_overlay",
        "alloc_passive_nodes",
        "dealloc_passive_nodes",
        "search_passive_nodes",
        "audit_build",
        "audit_hc_rip_risks",
        "diff_item",
        "diff_items_batch",
        "rank_passive_upgrades",
        "search_passive_tree",
        "diff_passive_nodes",
        "slot_resistance_floors",
        "compute_slot_trade_weights",
        "find_live_slot_upgrades",
        "explain_calc",
        "rank_support_gems",
        "rank_radius_jewels",
        "what_if",
        "find_megalomaniac_upgrades",
        "optimize_rune_sockets",
        "fix_gaps",
        "optimize_spirit",
        "rank_passive_wheels",
        "prune_passive_nodes",
        "analyze_weapon_set_tree",
        "ablate_build",
    }
    actual_public = {
        name
        for name, _ in inspect.getmembers(BuildService, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert actual_public == expected_methods

    for method, fn in (
        (BuildService.audit_build, pob_audit.audit_build),
        (BuildService.audit_hc_rip_risks, pob_hc_audit.audit_hc_rip_risks),
        (BuildService.estimate_gold_respec_cost, pob_upgrades.estimate_gold_respec_cost),
        (BuildService.compare_slots, pob_upgrades.compare_slots),
        (BuildService.diff_item, pob_upgrades.diff_item),
        (BuildService.diff_items_batch, pob_upgrades.diff_items_batch),
        (BuildService.slot_resistance_floors, pob_upgrades.slot_resistance_floors),
        (BuildService.compute_slot_trade_weights, pob_upgrades.compute_slot_trade_weights),
        (BuildService.find_live_slot_upgrades, pob_upgrades.find_live_slot_upgrades),
        (BuildService.rank_passive_upgrades, pob_optimizer.rank_passive_upgrades),
        (BuildService.search_passive_tree, pob_optimizer.search_passive_tree),
        (BuildService.diff_passive_nodes, pob_optimizer.diff_passive_nodes),
        (BuildService.explain_calc, pob_optimizer.explain_calc),
        (BuildService.rank_support_gems, pob_optimizer.rank_support_gems),
        (BuildService.rank_radius_jewels, pob_optimizer.rank_radius_jewels),
        (BuildService.find_megalomaniac_upgrades, pob_optimizer.find_megalomaniac_upgrades),
        (BuildService.what_if, pob_what_if.what_if),
    ):
        method_params = list(inspect.signature(method).parameters.values())[1:]
        fn_params = list(inspect.signature(fn).parameters.values())[1:]
        assert [(p.name, p.kind, p.default) for p in method_params] == [
            (p.name, p.kind, p.default) for p in fn_params
        ], f"Signature drift on {method.__name__}"

    opt_method_params = list(
        inspect.signature(BuildService.optimize_rune_sockets).parameters.values()
    )[1:]
    opt_fn_params = [
        p
        for p in list(
            inspect.signature(pob_optimizer.optimize_rune_sockets).parameters.values()
        )[1:]
        if p.name != "rewrite_item_runes"
    ]
    assert [(p.name, p.kind, p.default) for p in opt_method_params] == [
        (p.name, p.kind, p.default) for p in opt_fn_params
    ]

    assert pob_service.BuildService is BuildService
    assert pob_service.get_default_build_service is get_default_build_service
    assert callable(pob_service._close_default_build_service)
    assert pob_service._to_build_stats is pob_stats._to_build_stats
    assert pob_service._active_skill_names is pob_stats._active_skill_names
    assert pob_service._parse_int_stat is pob_stats._parse_int_stat
    assert pob_service._spirit_reading is pob_stats._spirit_reading
    assert pob_service._elemental_resistances is pob_stats._elemental_resistances
    assert pob_service._CONDITIONAL_PADDING_SUPPORTS is pob_audit._CONDITIONAL_PADDING_SUPPORTS
    assert (
        pob_service._detect_conditional_support_padding
        is pob_audit._detect_conditional_support_padding
    )
    assert pob_service._evaluate_hc_rip_risks is pob_hc_audit._evaluate_hc_rip_risks
    assert pob_service.GOLD_RESPEC_PRICES is pob_upgrades.GOLD_RESPEC_PRICES
    assert (
        pob_service.ASCENDANCY_RESPEC_MULTIPLIER
        is pob_upgrades.ASCENDANCY_RESPEC_MULTIPLIER
    )
    assert (
        pob_service.ATLAS_PASSIVE_RESPEC_GOLD
        is pob_upgrades.ATLAS_PASSIVE_RESPEC_GOLD
    )
    assert pob_service.estimate_poe2_gold_respec is pob_upgrades.estimate_poe2_gold_respec
    assert pob_service.LiveUpgradeCandidate is LiveUpgradeCandidate
    assert pob_service.LiveSlotUpgradeReport is LiveSlotUpgradeReport
    assert pob_service._to_item_upgrade_diff is pob_upgrades._to_item_upgrade_diff
    assert pob_service._classify_topoff_slot_profile is pob_upgrades._classify_topoff_slot_profile
    assert (
        pob_service._synthesize_topoff_pob_item_text
        is pob_upgrades._synthesize_topoff_pob_item_text
    )
    assert pob_service.AnointSsfTier is pob_optimizer.AnointSsfTier
    assert (
        pob_service.LIQUID_EMOTION_BY_RECIPE_TOKEN is pob_optimizer.LIQUID_EMOTION_BY_RECIPE_TOKEN
    )
    assert pob_service._resolve_anoint_emotions is pob_optimizer._resolve_anoint_emotions
    assert pob_service.PassiveNodeUpgrade is PassiveNodeUpgrade
    assert pob_service.PassiveTreeSearchReport is pob_optimizer.PassiveTreeSearchReport
    assert pob_service._rewrite_item_runes is pob_optimizer._rewrite_item_runes
    assert pob_service._edit_pob_item_text is pob_what_if._edit_pob_item_text

    # spirit & fix_gaps subpackages
    pob_dir = SRC_DIR / "pob"
    assert not (pob_dir / "spirit.py").exists()
    assert not (pob_dir / "fix_gaps.py").exists()
    assert spirit_pkg.SpiritOptimizationReport is sp_models.SpiritOptimizationReport
    assert spirit_pkg._score_spirit_skill is sp_scoring._score_spirit_skill
    assert spirit_pkg.solve_spirit_knapsack is sp_knapsack.solve_spirit_knapsack
    assert spirit_pkg.optimize_spirit_reservations is sp_optimizer.optimize_spirit_reservations
    assert fix_gaps_pkg.GapFixReport is fg_models.GapFixReport
    assert fix_gaps_pkg._parse_stat_gains is fg_parsers._parse_stat_gains
    assert fix_gaps_pkg.fix_build_gaps is fg_stages.fix_build_gaps

    # Modular Lua layout (includes self-retiring 1.0 tree overlay bootstrap)
    bridge_path = LUA_DIR / "pob2_bridge.lua"
    assert bridge_path.is_file()
    assert len(bridge_path.read_text(encoding="utf-8").splitlines()) < 450
    modules_dir = LUA_DIR / "modules"
    assert modules_dir.is_dir()
    for lua_mod in (
        "helpers.lua",
        "item_patches.lua",
        "skills_grants.lua",
        "stats.lua",
        "calcs.lua",
        "optimizers.lua",
        "what_if.lua",
        "patch_1_0_overlay.lua",
        "rpc.lua",
    ):
        mod_path = modules_dir / lua_mod
        assert mod_path.is_file() and mod_path.stat().st_size > 0, f"Missing Lua file: {mod_path}"


def test_setup_and_trade_reexport_contracts() -> None:
    """Verify setup facade and trade arbitrage/economy re-exports and service APIs."""
    from poe2brain import setup as setup_pkg
    from poe2brain import setup_tools
    from poe2brain.setup import doctor, mcp_clients, uninstall, updater
    from poe2brain.trade import (
        arbitrage,
        arbitrage_orderbook,
        arbitrage_recipes,
        economy,
        economy_bosses,
        economy_sources,
    )

    for name in (
        "CORE_MCP_TOOL_NAMES",
        "SUPPORTED_MCP_CLIENTS",
        "SUPPORTED_MCP_PROFILES",
        "build_mcp_server_entry",
        "detect_installed_clients",
        "resolve_uv_executable",
        "setup_mcp_clients",
    ):
        assert getattr(setup_pkg, name) is getattr(mcp_clients, name)
        assert getattr(setup_tools, name) is getattr(mcp_clients, name)

    for name in (
        "AUTO_UPDATE_LOCK_FILENAME",
        "AUTO_UPDATE_LOCK_STALE_SECONDS",
        "AUTO_UPDATE_RETRY_COOLDOWN_SECONDS",
        "CN_GITHUB_MIRRORS",
        "CN_PYPI_FALLBACK_URL",
        "CN_PYPI_INDEX_URL",
        "CN_PYTHON_INSTALL_MIRROR",
        "MCP_RELOAD_HINT",
        "UPDATE_CHECK_TTL_SECONDS",
        "UPDATE_FAILURE_BACKOFF_SECONDS",
        "UPDATE_NOTIFY_SNOOZE_SECONDS",
        "clear_update_check_cache",
        "detect_install_kind",
        "detect_package_manager",
        "format_upgrade_command",
        "get_auto_update_lock_path",
        "get_update_status",
        "is_auto_updatable_install_kind",
        "is_auto_update_disabled",
        "is_update_check_disabled",
        "mark_update_notified",
        "maybe_sync_installed_setup_on_version_change",
        "maybe_trigger_auto_update",
        "parse_version_tuple",
        "resolve_uvx_executable",
        "run_background_auto_update",
        "run_update",
    ):
        assert getattr(setup_pkg, name) is getattr(updater, name)
        assert getattr(setup_tools, name) is getattr(updater, name)

    assert setup_pkg.run_doctor is doctor.run_doctor
    assert setup_tools.run_doctor is doctor.run_doctor
    assert setup_pkg.run_uninstall is uninstall.run_uninstall
    assert setup_tools.run_uninstall is uninstall.run_uninstall
    assert setup_tools._pull_git_checkout is updater._pull_git_checkout
    assert setup_tools._refresh_archive_checkout is updater._refresh_archive_checkout

    # Arbitrage re-exports
    for name in (
        "DEFAULT_EXCHANGE_TRIANGLE_PAIRS",
        "SPLINTER_OR_SHARD_SLUGS",
        "ArbitrageMechanism",
        "ArbitrageTrapWarning",
        "OrderBookQuote",
        "ArbitrageOpportunity",
        "ArbitrageScanReport",
        "CompoundingRung",
        "CompoundingLadderReport",
        "_positive_rate",
        "_spread_pct",
        "_divine_exalted",
        "_meets_volume_floor",
        "estimate_alva_gold_per_unit",
        "estimate_leg_gold",
        "compute_profit_per_10k_gold",
        "_select_clean_offer",
    ):
        assert getattr(arbitrage, name) is getattr(arbitrage_orderbook, name), name
    for name in (
        "TIERED_RUNE_BASES",
        "EMPIRICAL_CATALYST_REFORGE_WEIGHTS",
        "_deduplicate_traps",
    ):
        assert getattr(arbitrage, name) is getattr(arbitrage_recipes, name), name

    # Economy re-exports & EconomyService methods
    for name in (
        "DEFAULT_ECONOMY_TTL_SECONDS",
        "POENINJA_EXCHANGE_TYPES",
        "POENINJA_STASH_ITEM_TYPES",
        "_NINJA_ITEM_TYPE_TO_CATEGORY",
        "POE2SCOUT_UNIQUE_CATEGORIES",
        "CRAFTING_CATEGORIES",
        "REQUIRED_CRAFTING_SLUGS",
        "DIRECT_SLUG_ALIASES",
        "_NINJA_TYPE_TO_CATEGORY",
        "_TIERED_ORB_SLUG_CHAINS",
        "_SHARD_PARENT_ORBS",
        "_APOSTROPHE_RE",
        "_NON_ALNUM_RE",
        "_is_placeholder_item_name",
        "normalize_market_slug",
        "_candidate_alias_slugs",
        "LeagueEconomySummary",
        "ReferenceRates",
        "UniqueMarketQuote",
        "PriceHistoryPoint",
        "MarketOpportunity",
        "_MergedMarketEntry",
        "_LeagueSnapshot",
        "_positive_float",
        "_normalize_category_filter",
        "_matches_category",
        "_compute_7d_change_from_logs",
        "_build_quote",
        "_extract_ninja_exalted_price",
        "_build_league_snapshot",
        "export_snapshot_dict",
        "load_snapshot_from_dict",
    ):
        assert getattr(economy, name) is getattr(economy_sources, name), name

    for name in ("ENDGAME_BOSS_SPECS", "calculate_boss_ev", "drop_pricing_note"):
        assert getattr(economy, name) is getattr(economy_bosses, name), name

    for method_name in (
        "close",
        "list_leagues",
        "get_exchange_overview",
        "get_item_overview",
        "get_reference_rates",
        "convert_to_exalted",
        "get_price",
        "search_prices",
        "get_bulk_crafting_prices",
        "get_currencies_by_category",
        "get_uniques_by_category",
        "get_item_history",
        "get_pair_history",
        "scan_market_opportunities",
        "compare_boss_ev",
        "get_category_market_summary",
        "_scout_url",
        "_ninja_url",
        "_cached_get",
        "_resolve_scout_currency_item_id",
        "_resolve_scout_item_id",
        "_try_load_remote_snapshot",
        "_ensure_snapshot",
    ):
        assert callable(getattr(economy.EconomyService, method_name, None)), method_name
