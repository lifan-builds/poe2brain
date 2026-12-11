# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0.0 ("Conquerors of Wraeclast") native cutover & core plumbing tests."""

from __future__ import annotations

import random
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from poe2brain import setup_tools
from poe2brain.cli import _fast_common, _fast_craft
from poe2brain.cli import common as cli_common
from poe2brain.crafting.hypergraph import HypergraphSspSolver
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import (
    OFFICIAL_1_0_PATCH_NOTES_URL,
    OperatorKind,
    forced_mod_is_fractured,
    fracture_excludes_desecrated,
    max_item_quality_cap,
    parse_currency_text,
    parse_omen_rule,
    sanctification_roll_range,
)
from poe2brain.crafting.pool import CraftingMod, CraftingState, ModPoolEngine
from poe2brain.crafting.pool_catalog import (
    POB_CLASS_TO_SLUG_PREFIX,
    collect_1_0_crafting_pool_warnings,
)
from poe2brain.crafting.profit import CraftProfitScanner
from poe2brain.filters.coop import (
    _ALL_OFFHAND_FILTER_CLASSES,
    OFFHAND_FILTER_CLASSES,
    WEAPON_FILTER_CLASSES,
    _infer_class_armour_tags,
    _infer_class_weapon_and_offhand_defaults,
)
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.filters.neversink import _heal_single_class
from poe2brain.filters.simulator import _DEFAULT_CLASS_DIMENSIONS
from poe2brain.filters.validator import FilterValidator
from poe2brain.knowledge.regex.presets import ITEM_CLASS_SPECS, KNOWN_POE1_WAYSTONE_TRAPS
from poe2brain.mcp import common as mcp_common
from poe2brain.models.common import UpdateStatus
from poe2brain.models.items import ItemRarity
from poe2brain.pob.day0_probe import _pick_live_bases
from poe2brain.pob.guide_importers import (
    _FALLBACK_ASCENDANCY_TO_CLASS,
    _FALLBACK_CLASSES,
    _MAXROLL_V2_SLOT_MAP,
    _SLOT_NAME_MAP,
)
from poe2brain.pob.wegame import _KEYWORD_ITEM_CLASS_FALLBACKS, wegame_bundle_to_pob2_xml
from poe2brain.setup import updater
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.farming import recommend_farming_strategies
from poe2brain.trade.item_parser import (
    _EQUIPMENT_CATEGORIES,
    EE2_CATEGORY_TO_TRADE,
    ITEM_CLASS_TO_CATEGORY,
    parse_clipboard_item,
    resolve_slot_or_category,
)
from poe2brain.trade.link_builder import _TRADE_CAT_TO_MOD_SLUGS, build_trade_link

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gamedata.ee2_parsers import (  # noqa: E402
    build_augment_rows,
    build_mechanics_fact_rows,
    map_base_to_poe2db_slug,
)


@dataclass(frozen=True)
class _SyntheticLever:
    lever_id: str
    name: str
    category: str
    applies_to_rarities: str
    description: str


def test_clean_patch_version_and_live_patch_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.config import DEFAULT_LEAGUE, normalize_league_name

    assert DEFAULT_LEAGUE == "Conquerors of Wraeclast"
    assert normalize_league_name("瓦尔克拉斯征服者") == "Conquerors of Wraeclast"
    assert normalize_league_name("专家 瓦尔克拉斯征服者") == "HC Conquerors of Wraeclast"
    assert normalize_league_name("hc") == "HC Conquerors of Wraeclast"
    assert normalize_league_name("独狼") == "SSF Conquerors of Wraeclast"
    assert normalize_league_name("专家独狼") == "HC SSF Conquerors of Wraeclast"

    assert updater._clean_patch_version("latest") is None
    assert updater._clean_patch_version("  ") is None
    assert updater._clean_patch_version("v1.0.0") == "1.0.0"
    assert updater._clean_patch_version("1.1.0") == "1.1.0"

    monkeypatch.setattr(updater, "get_update_check_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setenv("POE2BRAIN_PATCH", "1.0.0")
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    base_status = updater.get_update_status(cached_only=True)
    assert base_status.patch_outdated is False
    assert updater.is_effective_patch_at_least((1, 0, 0), cached_only=True) is True

    # Live patch matching local 1.0.0 must NOT emit false patch_outdated
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    same_status = updater.get_update_status(cached_only=True)
    assert same_status.live_poe2_patch == "1.0.0"
    assert same_status.patch_outdated is False

    # Future live patch (> 1.0.0) MUST trigger patch_outdated
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.1.0")
    override_status = updater.get_update_status(cached_only=True)
    assert override_status.live_poe2_patch == "1.1.0"
    assert override_status.patch_outdated is True
    assert updater.resolve_effective_live_patch(cached_only=True) == "1.1.0"
    assert updater.is_effective_patch_at_least((1, 1, 0), cached_only=True) is True


def test_pob2_tree_lag_notice_gates_on_patch_and_tree_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status_10 = UpdateStatus(
        installed_version="1.0.0",
        local_poe2_patch="1.0.0",
        live_poe2_patch="1.0.0",
        patch_outdated=False,
        upgrade_command="poe2 update",
        mcp_reload_hint="Restart MCP server.",
    )
    monkeypatch.setenv("POE2BRAIN_PATCH", "1.0.0")
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.setattr(setup_tools, "get_update_status", lambda **_kw: status_10)
    monkeypatch.setattr(mcp_common, "_detect_local_pob2_tree_version", lambda: "0_5")
    notices = mcp_common.collect_runtime_notices()
    assert all(n["code"] != "patch_outdated" for n in notices)
    lag = [n for n in notices if n["code"] == "pob2_tree_lag"]
    assert len(lag) == 1
    assert "0_5" in lag[0]["message"]
    assert "1.0.0" in lag[0]["message"]
    assert "Lua 1.0 overlay" in lag[0]["message"]

    # Once TreeData/1_0 lands, notice disappears automatically
    monkeypatch.setattr(mcp_common, "_detect_local_pob2_tree_version", lambda: "1_0")
    assert all(n["code"] != "pob2_tree_lag" for n in mcp_common.collect_runtime_notices())


def test_ee2_parsers_shield_split_and_13_tuple_mechanics_rows() -> None:
    assert map_base_to_poe2db_slug("Tower Shield", "Colossal Tower Shield", []) == "Shields_str"
    assert map_base_to_poe2db_slug("Crest Shield", "Omen Crest Shield", []) == "Shields_str_int"
    assert map_base_to_poe2db_slug("Targe", "Iron Targe", []) == "Shields_str_dex"
    assert map_base_to_poe2db_slug("Round Shield", "Spiked Round Shield", []) == "Shields_str_dex"
    assert map_base_to_poe2db_slug("Trap", "Bear Trap", []) == "Traps"
    assert map_base_to_poe2db_slug("TrapTool", "Bear Trap", []) == "Traps"
    assert map_base_to_poe2db_slug("Shield", "Tower Shield", ["str_armour"]) == "Shields_str"
    assert (
        map_base_to_poe2db_slug("Shield", "Crest Shield", ["str_int_armour"]) == "Shields_str_int"
    )
    assert (
        map_base_to_poe2db_slug("Shield", "Targe", ["str_dex_armour"]) == "Shields_str_dex"
    )

    aug_rows, _ = build_augment_rows(
        {"Metadata/Items/Socketables/LegacyWanderlust": {"name": "Legacy of Wanderlust"}},
        {
            "Metadata/Items/Socketables/LegacyWanderlust": {
                "name": "Legacy of Wanderlust",
                "properties": {"description": "Socket-Bound. 66% reduced Slowing Potency."},
            }
        },
        {"Legacy of Wanderlust"},
    )
    assert len(aug_rows) == 1
    assert aug_rows[0][7] == 1  # is_socket_bound

    rows, fts_rows = build_mechanics_fact_rows(
        [
            {
                "slug": "withered_1_0",
                "title": "Withered & Withering Disintegration",
                "category": "ailments",
                "tags": ["withered", "chaos", "withering disintegration"],
                "poe1_or_stale_trap": "Assuming 0.5.5 Withered still buffs Chaos Hits directly.",
                "poe2_live_rule": (
                    "1.0 Withered increases all DoT taken; Withering Disintegration adds "
                    "Chaos Hit damage taken and disables DoT."
                ),
                "formula_expr": None,
                "source_ref": OFFICIAL_1_0_PATCH_NOTES_URL,
                "patch_verified": "1.0.0",
                "changed_in_patch": "1.0.0",
                "prior_rule_0_5": "0.5.5 Withered increased Chaos Damage taken.",
                "pob2_calc_status": "modeled_via_overlay",
                "preliminary": False,
            }
        ],
    )
    assert len(rows) == 1
    assert len(rows[0]) == 13
    assert rows[0][9:13] == (
        "1.0.0",
        "0.5.5 Withered increased Chaos Damage taken.",
        "modeled_via_overlay",
        0,
    )
    assert "increased Chaos Damage taken" in fts_rows[0][4]


def test_crafting_mechanics_1_0_fracture_and_alloy_omen_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    import subprocess

    # Pure-stdlib cold-start guarantee on crafting/mechanics.py
    probe = (
        "import json, sys, poe2brain.crafting.mechanics; "
        "heavy = ['poe2brain.setup', 'poe2brain.setup.updater', 'poe2brain.config', "
        "'pydantic', 'click', 'rich']; "
        "print(json.dumps([m for m in heavy if m in sys.modules]))"
    )
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == []

    for cls, expected in (
        ("Tower Shield", "Shields_str"),
        ("Crest Shield", "Shields_str_int"),
        ("Targe", "Shields_str_dex"),
        ("Round Shield", "Shields_str_dex"),
        ("Trap", "Traps"),
        ("TrapTool", "Traps"),
    ):
        assert POB_CLASS_TO_SLUG_PREFIX[cls] == expected

    rule_05 = parse_currency_text(
        "currency",
        "rare->rare",
        "Fracture a random modifier on a Rare item with at least 4 modifiers, locking it in place.",
    )
    assert rule_05 is not None and rule_05.kind == OperatorKind.FRACTURE
    assert rule_05.min_mods == 4 and rule_05.excludes_desecrated is False

    for text_10 in (
        "Fracture a random modifier on a Rare item with at least 4 Fracturable modifiers.",
        "Fracture a random Fracturable modifier on a Rare item with at least 4 Fracturable "
        "modifiers, locking it in place.",
        "Fracture a random modifier on a Rare item with at least 4 modifiers. "
        "Desecrated modifiers cannot be Fractured.",
    ):
        r10 = parse_currency_text("currency", "rare->rare", text_10)
        assert r10 is not None and r10.kind == OperatorKind.FRACTURE
        assert r10.min_mods == 4 and r10.excludes_desecrated is True

    # Essence of the Breach 1.0 Fractured modifier description parses with adds_fractured=True
    breach_rule_10 = parse_currency_text(
        "perfect_or_corrupted_essence",
        "rare->remove_1_add_1_forced",
        "Removes a random modifier and augments a Rare item with a new guaranteed "
        "Fractured modifier",
    )
    assert breach_rule_10 is not None
    assert breach_rule_10.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
    assert breach_rule_10.adds_fractured is True
    assert forced_mod_is_fractured(breach_rule_10, "+20% to Maximum Quality") is True

    # Unconditional PoE2 1.0.0 quality cap (50%), Sanctification (78-122%), and Fractured mods
    assert max_item_quality_cap() == 50
    assert sanctification_roll_range() == (0.78, 1.22)
    assert forced_mod_is_fractured(None, "+20% to Maximum Quality") is True
    assert forced_mod_is_fractured(None, "+1 Prefix Modifier allowed") is True
    assert forced_mod_is_fractured(None, "+1 Suffix Modifier allowed") is True
    assert forced_mod_is_fractured(None, "+100 to maximum Life") is False

    for alloy_desc in (
        "While this item is active in your inventory your next "
        "Perfect Essence, Corrupted Essence, or Verisium Alloy "
        "will remove only suffix modifiers",
        "While this item is active in your inventory your next "
        "Perfect or Corrupted Essence or Alloy will remove only Prefix modifiers",
        "While this item is active in your inventory your next "
        "Perfect Essence, Corrupted Essence, or Alloys will remove only Suffix modifiers",
    ):
        alloy_omen = _SyntheticLever(
            lever_id=f"omen_crystallisation_{abs(hash(alloy_desc))}",
            name="Omen of Dextral Crystallisation",
            category="omen",
            applies_to_rarities="active_inventory_modifier",
            description=alloy_desc,
        )
        parsed_omen = parse_omen_rule(alloy_omen)
        assert parsed_omen is not None
        assert parsed_omen.target == OperatorKind.PERFECT_ESSENCE_OR_ALLOY


def test_fracturing_orb_pool_and_hypergraph_respect_1_0_desecrated_exclusion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eng = ModPoolEngine()
    try:
        ring = eng.resolve_base("Prismatic Ring")
        normal_mods = eng.get_mod_tiers("Rings", "normal")
        prefixes = []
        suffixes = []
        seen_fams: set[str] = set()
        for m in normal_mods:
            if m.family_id in seen_fams:
                continue
            if m.affix_side.value == "prefix" and len(prefixes) < 3:
                prefixes.append(m)
                seen_fams.add(m.family_id)
            elif m.affix_side.value == "suffix" and len(suffixes) < 3:
                suffixes.append(m)
                seen_fams.add(m.family_id)
            if len(prefixes) == 3 and len(suffixes) == 3:
                break

        desec_mod = CraftingMod.from_entry(suffixes[2], is_desecrated=True)
        # 3 normal + 1 Desecrated = 4 total mods
        state_3n_1d = CraftingState(
            base=ring,
            ilvl=82,
            rarity=ItemRarity.RARE,
            mods=[
                CraftingMod.from_entry(prefixes[0]),
                CraftingMod.from_entry(prefixes[1]),
                CraftingMod.from_entry(suffixes[0]),
                desec_mod,
            ],
        )
        # 4 normal + 1 Desecrated = 5 total mods
        state_4n_1d = CraftingState(
            base=ring,
            ilvl=82,
            rarity=ItemRarity.RARE,
            mods=[
                CraftingMod.from_entry(prefixes[0]),
                CraftingMod.from_entry(prefixes[1]),
                CraftingMod.from_entry(suffixes[0]),
                CraftingMod.from_entry(suffixes[1]),
                desec_mod,
            ],
        )

        # Unconditional PoE2 1.0.0: 3 normal + 1 Desecrated is blocked;
        # 4 normal + 1 Desecrated has 1/4 odds (not 1/5)
        assert fracture_excludes_desecrated(None) is True
        ev_10_blocked = eng.evaluate_action(state_3n_1d, {prefixes[0].mod_id}, "Fracturing Orb")
        assert ev_10_blocked.hit_probability == 0.0
        assert "Desecrated" in ev_10_blocked.notes
        assert "PoE2 1.0.0" in ev_10_blocked.notes
        assert OFFICIAL_1_0_PATCH_NOTES_URL in ev_10_blocked.notes
        assert "preliminary" not in ev_10_blocked.notes.lower()

        # Essence of the Breach +20% Max Quality lands Fractured in 1.0.0
        breach_lv = eng.resolve_lever("Essence of the Breach")
        breach_mod = eng._lookup_forced_mod_entry(ring, breach_lv)
        assert breach_mod is not None
        ev_breach = eng.evaluate_action(state_3n_1d, {breach_mod.mod_id}, "Essence of the Breach")
        assert "Fractured in PoE2 1.0.0" in ev_breach.notes
        nxt_breach = eng.sample_transition(
            state_3n_1d, "Essence of the Breach", [], set(), rng=random.Random(3)
        )
        added_breach = [m for m in nxt_breach.mods if m.mod_id == breach_mod.mod_id]
        assert len(added_breach) == 1 and added_breach[0].fractured is True

        # Cross-patch Bladed Spear resolution + 1.0 pool drift warnings
        assert eng.resolve_base("Bladed Spear").poe2db_slug == "Spears"
        quiver_base = eng.resolve_base("Quivers")
        q_fire = eng.resolve_target("Quivers", "Fire damage to Attacks", ilvl=82)
        q_warns = collect_1_0_crafting_pool_warnings(quiver_base, [q_fire])
        assert any("Quivers" in w and OFFICIAL_1_0_PATCH_NOTES_URL in w for w in q_warns)
        from poe2brain.crafting.pool import AffixSide, TargetSpec

        wand_base = eng.resolve_base("Galvanic Wand")
        w_lvl = eng.resolve_target("Wands", "Level of all Lightning Spell Skills", ilvl=81)
        # Live 1.0.0.2 SQLite natively places Wand +Level of Spell Skills in Prefix (no lag warn)
        assert w_lvl.affix_side == AffixSide.PREFIX
        # Synthetic pre-1.0 Suffix TargetSpec still emits the official 1.0 Prefix-move warning
        w_lvl_legacy = TargetSpec(
            label="+5 to Level of all Lightning Spell Skills",
            affix_side=AffixSide.SUFFIX,
            mod_type=w_lvl.mod_type,
            family_id=w_lvl.family_id,
            matching_mod_ids=frozenset({"GlobalLightningSpellGemsLevelWeapon5"}),
            matching_entries=(),
        )
        w_warns = collect_1_0_crafting_pool_warnings(wand_base, [w_lvl_legacy])
        assert any("Prefix" in w and OFFICIAL_1_0_PATCH_NOTES_URL in w for w in w_warns)

        # Profit scanner evaluates updated 1.0 Focus Prefix +1 recipe cleanly with zero stale-pool
        # Suffix warnings on live 1.0.0.2 SQLite
        scanner = CraftProfitScanner(pool_engine=eng)
        focus_recipes = [
            r
            for r in scanner.default_recipes()
            if r.recipe_id == "focus_plus2_spell_transcendent_es"
        ]
        rep_10 = scanner.scan(
            recipes=focus_recipes,
            live_economy=False,
            live_trade=False,
            n_sims=100,
        )
        assert len(rep_10.evaluations) == 1
        assert rep_10.evaluations[0].expected_cost_exalted > 0

        ev_10_ok = eng.evaluate_action(state_4n_1d, {prefixes[0].mod_id}, "Fracturing Orb")
        assert ev_10_ok.hit_probability == pytest.approx(0.25)
        assert ev_10_ok.eligible_pool_weight == 4
        assert ev_10_ok.warnings == ()

        ev_10_desec_target = eng.evaluate_action(state_4n_1d, {desec_mod.mod_id}, "Fracturing Orb")
        assert ev_10_desec_target.hit_probability == 0.0

        rng = random.Random(7)
        for _ in range(40):
            nxt = eng.sample_transition(state_4n_1d, "Fracturing Orb", [], set(), rng=rng)
            locked = [m for m in nxt.mods if m.fractured]
            assert len(locked) == 1
            assert locked[0].is_desecrated is False

        # Hypergraph _expand_action direct verification
        want_p = eng.resolve_target("Rings", prefixes[0].mod_id, ilvl=82)
        want_s = eng.resolve_target("Rings", suffixes[0].mod_id, ilvl=82)
        solver = HypergraphSspSolver(
            eng,
            ring,
            82,
            want_specs=(want_p, want_s),
            flex_raw_groups=(),
            jackpots=(),
            price_book=PriceBook.build(),
            base_cost_ex=1.0,
            can_restart=True,
            use_fallback_prices=True,
            init_state=CraftingState(base=ring, ilvl=82, rarity=ItemRarity.NORMAL),
        )
        frac_act = next(a for a in solver._compile_actions() if a.kind == OperatorKind.FRACTURE)

        # (rarity=2, hit_mask, blocked, p, s, desec, jp, has_frac, lock, can_w)
        st_3n_1d = (2, 0b01, 0, 2, 2, 1, 0, False, 0, False)
        st_4n_1d = (2, 0b01, 0, 3, 2, 1, 0, False, 0, False)
        st_4n_1d_desec_only_hit = (2, 0b01, 0, 3, 2, 3, 0, False, 0, False)
        st_4n_1d_two_hits_one_desec = (2, 0b11, 0, 3, 2, 3, 0, False, 0, False)

        # Unconditional PoE2 1.0.0: 3n+1d rejected; 4n+1d gives 0.25 hit / 0.75 miss;
        # desec-only hit rejected; 2 hits (1 normal + 1 desec) gives 0.25 lock / 0.75 miss
        assert solver._expand_action(st_3n_1d, frac_act) is None
        res_4n = solver._expand_action(st_4n_1d, frac_act)
        assert res_4n is not None
        outcomes_4n, _, col_4n = res_4n
        assert sum(p for _, p in outcomes_4n) == pytest.approx(1.0)
        assert col_4n == pytest.approx(0.75)

        assert solver._expand_action(st_4n_1d_desec_only_hit, frac_act) is None

        res_2h = solver._expand_action(st_4n_1d_two_hits_one_desec, frac_act)
        assert res_2h is not None
        outcomes_2h, _, col_2h = res_2h
        assert sum(p for _, p in outcomes_2h) == pytest.approx(1.0)
        assert col_2h == pytest.approx(0.75)
    finally:
        eng.close()


def test_trade_item_parser_and_link_builder_1_0_plumbing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for alias, expected in (
        ("tower shield", "armour.shield"),
        ("crest shield", "armour.shield"),
        ("round shield", "armour.shield"),
        ("targe", "armour.shield"),
        ("trap", "weapon"),
        ("traptool", "weapon"),
        ("charm 4", "flask.charm"),
        ("charm 5", "flask.charm"),
        ("charm 6", "flask.charm"),
        ("塔盾", "armour.shield"),
        ("纹章盾", "armour.shield"),
        ("圆盾", "armour.shield"),
        ("轻盾", "armour.buckler"),
        ("陷阱", "weapon"),
    ):
        assert resolve_slot_or_category(alias) == expected

    for ic in ("Tower Shields", "Crest Shields", "Targes", "Round Shields", "Traps", "TrapTool"):
        assert ic in ITEM_CLASS_TO_CATEGORY
    assert ITEM_CLASS_TO_CATEGORY["Targes"] == ("Targe", "armour.shield")
    assert ITEM_CLASS_TO_CATEGORY["Round Shields"] == ("Targe", "armour.shield")
    for cat in ("Tower Shield", "Crest Shield", "Targe", "Round Shield", "Trap", "TrapTool"):
        assert cat in EE2_CATEGORY_TO_TRADE
    for cat in ("Tower Shield", "Crest Shield", "Targe", "Round Shield", "Trap"):
        assert cat in _EQUIPMENT_CATEGORIES
    for tcat in (
        "armour.towershield",
        "armour.crestshield",
        "armour.targe",
        "armour.roundshield",
        "weapon.trap",
    ):
        assert tcat in _TRADE_CAT_TO_MOD_SLUGS

    # Parse 1.0 Targe with Grants Skill: Parry + Bladed Spear / Sword Spear rename
    bundle = get_default_bundle()
    targe_item = parse_clipboard_item(
        "Item Class: Targes\nRarity: Rare\nAegis Guard\nHardwood Targe\n--------\n"
        "Item Level: 82\n--------\nGrants Skill: Parry\n--------\n+90 to maximum Life\n",
        bundle=bundle,
    )
    assert targe_item.item_class == "Targes"
    assert "Parry" in targe_item.granted_skills
    assert targe_item.unrecognized_mods == []

    # Unconditional PoE2 1.0.0 base rename & trade link warnings
    bladed_item = parse_clipboard_item(
        "Item Class: Spears\nRarity: Normal\nBladed Spear\n--------\nItem Level: 80\n",
        bundle=bundle,
    )
    assert bladed_item.stale_base_warnings == []

    sword_spear_item = parse_clipboard_item(
        "Item Class: Spears\nRarity: Normal\nSword Spear\n--------\nItem Level: 80\n",
        bundle=bundle,
    )
    assert any("Bladed Spear" in w for w in sword_spear_item.stale_base_warnings)

    res_10 = build_trade_link(preset="triple_flat_quiver", live=False)
    assert any(
        "1.0.0" in w and "Quiver" in w and OFFICIAL_1_0_PATCH_NOTES_URL in w
        for w in res_10.warnings
    )
    assert all("preliminary" not in w.lower() for w in res_10.warnings)

    gloves_10 = build_trade_link(
        category="gloves", stats=["Critical Damage Bonus >= 20"], live=False
    )
    assert any("Gloves" in w and "Critical Hit Chance" in w for w in gloves_10.warnings)

    wand_10 = build_trade_link(
        category="wand", stats=["Level of all Spell Skills >= 3"], live=False
    )
    assert any("Prefix" in w and OFFICIAL_1_0_PATCH_NOTES_URL in w for w in wand_10.warnings)


def test_trade_farming_and_forgemasters_bench_1_0_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _StubRates:
        divine_exalted = 400.0

    class _StubEcon:
        def get_reference_rates(self, league: str, force_refresh: bool = False) -> _StubRates:
            return _StubRates()

        def get_category_market_summary(self, *args, **kwargs) -> dict:
            return {
                "categories": [],
                "priced_count": 0,
                "liquid_count": 0,
                "total_volume_divine": 0.0,
                "volume_weighted_change_7d_pct": None,
                "median_liquid_divine": 0.0,
                "p90_liquid_divine": 0.0,
                "top_liquid_items": [],
                "entry_tickets": [],
            }

    # Unconditional PoE2 1.0.0 farming rules (no 0.5.5 branch)
    rep_10 = recommend_farming_strategies(_StubEcon())  # type: ignore[arg-type]
    by_id = {s["id"]: s for s in rep_10["strategies"]}
    assert "Forbidden Rites" not in by_id["ritual_wildwood"]["name"]
    boss_steps = " ".join(by_id["boss_rush_vaaltemple"]["execution_steps"])
    assert "NO LONGER scale Boss Fragments" in boss_steps
    assert "Amanamu's Void" in boss_steps
    assert "Stack Waystone Drop Chance on Citadel maps" not in boss_steps

    fort_steps = " ".join(by_id["fortress_atlas_rush"]["execution_steps"])
    assert "75-point Core Atlas" in fort_steps
    assert "3 Atlas Passive Points" in fort_steps
    assert "6 single-try Failable Maps" in fort_steps

    rit_steps = " ".join(by_id["ritual_wildwood"]["execution_steps"])
    assert "Omen of Chaotic" in rit_steps

    del_steps = " ".join(by_id["delirium_simulacrum"]["execution_steps"])
    assert "Forgemaster's Bench" in del_steps
    assert "Reforging Bench" not in del_steps

    sek_steps = " ".join(by_id["sekhema_trials"]["execution_steps"])
    assert "Ward" in sek_steps and "Honour" in sek_steps

    rules_blob = " ".join(rep_10["global_rules"])
    assert "Forgemaster's Bench" in rules_blob
    assert "6 Failable Maps" in rules_blob


def test_filters_and_regex_presets_1_0_plumbing(tmp_path: Path) -> None:
    from poe2brain.filters.neversink import heal_filter_text

    assert {"Traps", "One Hand Swords", "Two Hand Swords", "Daggers"}.issubset(
        WEAPON_FILTER_CLASSES
    )
    assert {"Tower Shields", "Crest Shields", "Targes"}.issubset(
        _ALL_OFFHAND_FILTER_CLASSES
    )
    assert {"Tower Shields", "Crest Shields", "Targes"}.issubset(OFFHAND_FILTER_CLASSES)
    assert "Shields" not in OFFHAND_FILTER_CLASSES
    assert _infer_class_weapon_and_offhand_defaults("Duelist Master-at-Arms")[0] == [
        "One Hand Swords",
        "Two Hand Swords",
    ]
    assert _infer_class_weapon_and_offhand_defaults("Shadow Infiltrator")[0] == ["Daggers", "Traps"]
    assert "str_dex_armour" in _infer_class_armour_tags("Duelist Knight")
    assert "dex_int_armour" in _infer_class_armour_tags("Shadow Assassin")

    for cls in ("Tower Shields", "Crest Shields", "Targes", "Round Shields", "Traps"):
        assert cls in _DEFAULT_CLASS_DIMENSIONS

    # Active 1.0 filter index natively includes Tower Shields / Crest Shields / Targes / Traps
    idx_live = get_filter_gamedata_index()
    assert {
        "Tower Shields",
        "Crest Shields",
        "Targes",
        "Traps",
        "One Hand Swords",
        "Two Hand Swords",
        "Daggers",
    }.issubset(idx_live.valid_filter_classes)
    assert "Shields" not in idx_live.valid_filter_classes
    internal_ci = {k.lower(): v for k, v in idx_live.internal_only_class_ids.items()}
    valid_ci = {fc.lower(): fc for fc in idx_live.valid_filter_classes}

    healed_exact, fix_exact = _heal_single_class(
        "Targes", is_exact=True, index=idx_live, internal_ci=internal_ci, valid_fc_ci=valid_ci
    )
    assert healed_exact == "Targes" and fix_exact is None
    for raw, expected in (
        ("Targe", "Targes"),
        ("Round Shield", "Targes"),
        ("Round Shields", "Targes"),
        ("Tower Shield", "Tower Shields"),
        ("Crest Shield", "Crest Shields"),
        ("TrapTool", "Traps"),
        ("trap", "Traps"),
    ):
        healed, _ = _heal_single_class(
            raw, is_exact=True, index=idx_live, internal_ci=internal_ci, valid_fc_ci=valid_ci
        )
        assert healed == expected

    # Healing pre-1.0 Class == "Shields" expands cleanly into all 3 official 1.0 shield classes
    heal_rep = heal_filter_text('Show\n\tClass == "Shields"\n', index=idx_live)
    assert heal_rep.valid is True
    assert heal_rep.validation.valid is True
    assert '"Tower Shields"' in heal_rep.healed_text
    assert '"Crest Shields"' in heal_rep.healed_text
    assert '"Targes"' in heal_rep.healed_text

    # Validator gives actionable 1.0 hints for stale "Shields" and "Round Shields"
    val_shields = FilterValidator(index=idx_live).validate_text('Show\n\tClass == "Shields"\n')
    assert val_shields.valid is False
    assert any("Tower Shields" in (d.suggestion or "") for d in val_shields.diagnostics)

    val_round = FilterValidator(index=idx_live).validate_text('Show\n\tClass == "Round Shields"\n')
    assert val_round.valid is False
    assert any("Targes" in (d.suggestion or "") for d in val_round.diagnostics)

    # Validating official 1.0 classes succeeds with 0 errors
    val_10_ok = FilterValidator(index=idx_live).validate_text(
        'Show\n\tClass == "Tower Shields" "Crest Shields" "Targes" "Traps"\n'
    )
    assert val_10_ok.valid is True

    # Synthetic 1.0 SQLite DB automatically activates patch_1_0_item_classes from item_classes.json
    db_10_flt = tmp_path / "poe2_filter_1_0.sqlite"
    con = sqlite3.connect(db_10_flt)
    con.execute(
        "CREATE TABLE base_items "
        "(name TEXT, item_class TEXT, drop_level INTEGER, is_live_poe2 INTEGER)"
    )
    con.execute("CREATE TABLE gems (name TEXT, gem_kind TEXT, is_live_poe2 INTEGER)")
    con.execute("CREATE TABLE augments (name TEXT, is_live_poe2 INTEGER)")
    con.execute(
        "CREATE TABLE crafting_levers "
        "(name TEXT, category TEXT, is_active_drop_in_patch INTEGER)"
    )
    con.execute("CREATE TABLE uniques (name TEXT, base_type TEXT, is_live_poe2 INTEGER)")
    con.execute("INSERT INTO base_items VALUES ('Iron Targe', 'Targe', 12, 1)")
    con.execute("INSERT INTO base_items VALUES ('Colossal Tower Shield', 'Tower Shield', 78, 1)")
    con.execute("INSERT INTO base_items VALUES ('Omen Crest Shield', 'Crest Shield', 75, 1)")
    con.commit()
    con.close()
    idx_from_10_db = get_filter_gamedata_index(db_10_flt)
    assert {"Tower Shields", "Crest Shields", "Targes"}.issubset(
        idx_from_10_db.valid_filter_classes
    )
    assert idx_from_10_db.basetype_to_classes["Iron Targe"] == frozenset({"Targes"})

    # Regex presets: no stale "0.5.5" strings + new classes present
    assert all("0.5.5" not in msg for msg in KNOWN_POE1_WAYSTONE_TRAPS.values())
    for alias in (
        "tower shields",
        "crest shields",
        "round shields",
        "targes",
        "traps",
        "塔盾",
        "纹章盾",
        "圆盾",
        "轻盾",
        "陷阱",
    ):
        assert alias in ITEM_CLASS_SPECS
    assert ITEM_CLASS_SPECS["圆盾"][1] == ("Shields_str_dex",)
    assert ITEM_CLASS_SPECS["圆盾"][0] == "Targes"
    assert ITEM_CLASS_SPECS["轻盾"] == ("Bucklers", ("Bucklers",))


def test_pob_charm_slots_classes_and_shield_fallback(tmp_path: Path) -> None:
    for i in range(1, 7):
        assert _MAXROLL_V2_SLOT_MAP[f"charm{i}"] == f"Charm {i}"
        assert _SLOT_NAME_MAP[f"charm{i}"] == f"Charm {i}"
    assert _FALLBACK_ASCENDANCY_TO_CLASS["knight"] == ("Duelist", "Knight")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["masteratarms"] == ("Duelist", "Master at Arms")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["assassin"] == ("Shadow", "Assassin")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["infiltrator"] == ("Shadow", "Infiltrator")
    assert _FALLBACK_CLASSES["duelist"] == "Duelist"
    assert _FALLBACK_CLASSES["shadow"] == "Shadow"

    # helpers.lua defines Charm 1..6 defaults
    helpers_lua = (
        REPO_ROOT / "src" / "poe2brain" / "pob" / "lua" / "modules" / "helpers.lua"
    ).read_text(encoding="utf-8")
    for i in range(1, 7):
        assert f'["Charm {i}"]' in helpers_lua

    # WeGame importer maps 6 charms without dropping slots 4..6
    charm_names = [
        "Thawing Charm",
        "Staunching Charm",
        "Grounding Charm",
        "Ruby Charm",
        "Sapphire Charm",
        "Topaz Charm",
    ]
    bundle = {
        "roleInfo": {"role": {"name": "SixCharmTest", "level": 90, "class_name": "Ranger"}},
        "equipments": {
            "equipments": [
                {"inventoryId": "Flask", "baseType": nm, "typeLine": nm, "frameType": 1}
                for nm in charm_names
            ]
        },
    }
    xml_text, _ = wegame_bundle_to_pob2_xml(bundle)
    for i in range(1, 7):
        assert f'name="Charm {i}"' in xml_text

    # day0_probe picks live Shield on 0.5.5 DB and Tower Shield on synthetic 1.0 DB
    bases_05 = _pick_live_bases()
    assert bases_05["shield"] not in ("Shield", "Tower Shield")

    db_10 = tmp_path / "poe2_1_0.sqlite"
    con = sqlite3.connect(db_10)
    con.execute(
        "CREATE TABLE base_items "
        "(name TEXT, item_class TEXT, drop_level INTEGER, tags_json TEXT, is_live_poe2 INTEGER)"
    )
    con.execute(
        "INSERT INTO base_items VALUES (?, ?, ?, ?, ?)",
        ("Colossal Tower Shield", "Tower Shield", 78, '["str_armour", "shield"]', 1),
    )
    con.commit()
    con.close()
    assert _pick_live_bases(db_10)["shield"] == "Colossal Tower Shield"


def test_cli_and_fast_paths_honor_live_patch_override_and_pob2_tree_lag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. Local 1.0.0 SQLite + 0_5 tree emits pob2_tree_lag WITHOUT false patch_outdated
    monkeypatch.delitem(sys.modules, "poe2brain.mcp.common", raising=False)
    monkeypatch.setenv("POE2BRAIN_PATCH", "1.0.0")
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.setattr(updater, "get_update_check_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(updater, "detect_local_pob2_tree_version", lambda: "0_5")
    attached_10 = cli_common._attach_cli_runtime_notices({"ok": True})
    codes_10 = {n["code"] for n in attached_10.get("_runtime_notices", ())}
    assert "patch_outdated" not in codes_10
    assert "pob2_tree_lag" in codes_10

    # Future live patch override (> 1.0.0) triggers both patch_outdated and pob2_tree_lag
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.1.0")
    attached = cli_common._attach_cli_runtime_notices({"ok": True})
    codes = {n["code"] for n in attached.get("_runtime_notices", ())}
    assert "patch_outdated" in codes
    assert "pob2_tree_lag" in codes

    # Once TreeData/1_0 ships and live patch == 1.0.0, neither fires
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.setattr(updater, "detect_local_pob2_tree_version", lambda: "1_0")
    attached_clean = cli_common._attach_cli_runtime_notices({"ok": True})
    codes_clean = {n["code"] for n in attached_clean.get("_runtime_notices", ())}
    assert "patch_outdated" not in codes_clean
    assert "pob2_tree_lag" not in codes_clean

    # 2. Fast stdlib CLI paths (_fast_common & _fast_craft) stay pure-stdlib on 1.0.0 + 0_5 tree,
    #    and fall back to Typer on future patch_outdated (1.1.0)
    monkeypatch.setattr(_fast_common, "_fast_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(_fast_craft, "_fast_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(_fast_common, "_fast_local_pob2_tree_version", lambda: "0_5")
    monkeypatch.setattr(_fast_craft, "_fast_local_pob2_tree_version", lambda: "0_5")
    (tmp_path / "realm").write_text("international\n", encoding="utf-8")

    fast_10_common = _fast_common._fast_attach_runtime_notices({"ok": True})
    assert fast_10_common is not None
    assert [n["code"] for n in fast_10_common["_runtime_notices"]] == ["pob2_tree_lag"]
    assert "Lua 1.0 overlay" in fast_10_common["_runtime_notices"][0]["message"]

    fast_10_craft = _fast_craft._fast_attach_runtime_notices({"ok": True})
    assert fast_10_craft is not None
    assert [n["code"] for n in fast_10_craft["_runtime_notices"]] == ["pob2_tree_lag"]

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.1.0")
    assert _fast_common._fast_attach_runtime_notices({"ok": True}) is None
    assert _fast_craft._fast_attach_runtime_notices({"ok": True}) is None

    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    fast_upd = _fast_common._fast_build_update_status_dict()
    assert fast_upd is not None
    assert fast_upd["live_poe2_patch"] == "1.1.0"
    assert fast_upd["patch_outdated"] is True
    assert fast_upd["should_notify"] is True

    # 3. WeGame CN keyword fallback keeps 轻盾 -> Buckler and leaves 圆盾 to Shield
    buckler_kws = next(kws for kws, cls in _KEYWORD_ITEM_CLASS_FALLBACKS if cls == "Buckler")
    assert "轻盾" in buckler_kws
    assert "圆盾" not in buckler_kws


def test_doctor_and_status_report_native_1_0_tree_without_lag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.setup import doctor as doctor_mod

    monkeypatch.setenv("POE2BRAIN_PATCH", "1.0.0")
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.setattr(updater, "detect_local_pob2_tree_version", lambda: "1_0")
    monkeypatch.setattr(doctor_mod, "detect_local_pob2_tree_version", lambda: "1_0")

    status = mcp_common.collect_engine_status()
    assert status.patch == "1.0.0"
    assert status.pob2_tree_version == "1_0"
    assert status.pob2_tree_native_1_0 is True
    assert all(n["code"] != "pob2_tree_lag" for n in mcp_common.collect_runtime_notices())

    diag = doctor_mod.run_doctor(check_network=False, home=tmp_path)
    assert diag["patch"] == "1.0.0"
    assert diag["pob2_tree_version"] == "1_0"
    assert diag["pob2_tree_native_1_0"] is True
    assert all(i["code"] != "pob2_tree_lag" for i in diag["issues"])


def test_offline_passive_tree_share_url_decoding() -> None:
    import base64
    import struct

    from poe2brain.pob.guide_importers import (
        GuideImportError,
        decode_passive_tree_url,
        import_guide_url,
        is_passive_tree_share_url,
    )

    def _encode_tree_token(
        *, class_int_id: int, asc_bits: int, node_ids: list[int], ver: int = 6
    ) -> str:
        buf = bytearray(struct.pack(">IBBB", ver, class_int_id, asc_bits, len(node_ids)))
        for nid in node_ids:
            buf.extend(struct.pack(">H", nid))
        buf.append(0)  # cluster count
        if ver >= 6:
            buf.append(0)  # mastery count
        return base64.urlsafe_b64encode(bytes(buf)).decode("ascii").rstrip("=")

    # Duelist (integerId=3) / Master at Arms (asc=1) + Arcane Archery & Manifold Master
    duelist_tok = _encode_tree_token(class_int_id=3, asc_bits=1, node_ids=[55208, 50042])
    ggg_url = f"https://www.pathofexile.com/passive-skill-tree/{duelist_tok}"
    assert is_passive_tree_share_url(ggg_url) is True
    res = decode_passive_tree_url(ggg_url)
    assert res.source_kind == "passive_tree_url"
    assert 'className="Duelist"' in res.pob_xml
    assert 'ascendClassName="Master at Arms"' in res.pob_xml
    assert "55208" in res.pob_xml and "50042" in res.pob_xml

    # PoE2DB URL for Shadow (integerId=4) / Infiltrator (asc=2) via import_guide_url (zero HTTP!)
    shadow_tok = _encode_tree_token(class_int_id=4, asc_bits=2, node_ids=[15622])
    poe2db_url = f"https://poe2db.tw/us/passive-skill-tree/{shadow_tok}"
    assert is_passive_tree_share_url(poe2db_url) is True
    res_infilt = import_guide_url(poe2db_url, http_client=None)  # type: ignore[arg-type]
    assert 'className="Shadow"' in res_infilt.pob_xml
    assert 'ascendClassName="Infiltrator"' in res_infilt.pob_xml
    assert "15622" in res_infilt.pob_xml

    # Witch (integerId=1) / Abyssal Lich (asc_id=4 encoded in ascendancy bits)
    abyss_tok = _encode_tree_token(class_int_id=1, asc_bits=4, node_ids=[55208])
    res_abyss = decode_passive_tree_url(f"https://pathofexile2.com/passive-skill-tree/{abyss_tok}")
    assert 'className="Witch"' in res_abyss.pob_xml
    assert 'ascendClassName="Abyssal Lich"' in res_abyss.pob_xml

    # Truncated / bad version payload and unused PoE2 class integerId (5) rejected cleanly
    bad_tok = base64.urlsafe_b64encode(b"\x00\x00\x00\x99\x01\x00").decode("ascii").rstrip("=")
    with pytest.raises(GuideImportError):
        decode_passive_tree_url(f"https://www.pathofexile.com/passive-skill-tree/{bad_tok}")
    bad_cls_tok = _encode_tree_token(class_int_id=5, asc_bits=0, node_ids=[55208])
    with pytest.raises(GuideImportError):
        decode_passive_tree_url(f"https://www.pathofexile.com/passive-skill-tree/{bad_cls_tok}")

    # v6 mastery pairs are parsed without corrupting node IDs
    raw_v6 = bytearray(struct.pack(">IBBB", 6, 3, 1, 1))
    raw_v6.extend(struct.pack(">H", 50042))
    raw_v6.append(0)  # 0 clusters
    raw_v6.append(1)  # 1 mastery pair (effect_id=1234, node_id=50042)
    raw_v6.extend(struct.pack(">HH", 1234, 50042))
    v6_tok = base64.urlsafe_b64encode(bytes(raw_v6)).decode("ascii").rstrip("=")
    res_v6 = decode_passive_tree_url(f"https://www.pathofexile.com/passive-skill-tree/{v6_tok}")
    assert any("1 mastery/variant" in n for n in res_v6.notes)


def test_audit_37_and_41_precision_guards() -> None:
    from poe2brain.knowledge.meta_catalog import _ASCENDANCY_PROFILES
    from poe2brain.models.builds import BuildStats, weapon_sets_overlap
    from poe2brain.pob.audit import _detect_resist_inversion_and_ignore_anti_synergies
    from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks
    from poe2brain.pob.optimizer import _normalize_rune_equip_slot

    # 1. Potent Exposure (effect support) must NOT false-positive as an Exposure applier
    st = BuildStats(
        class_name="Witch",
        ascendancy_name="None",
        level=90,
        main_skill="Arc",
        effective_dps=100000.0,
        crit_chance=65.0,
    )
    findings_pe = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info={
            "socketGroups": [
                {
                    "enabled": True,
                    "gems": [
                        {"name": "Arc", "isSupport": False, "enabled": True},
                        {"name": "Rakiata's Flow", "isSupport": True, "enabled": True},
                        {"name": "Potent Exposure", "isSupport": True, "enabled": True},
                    ],
                }
            ]
        },
        items=[],
        tree_info={},
        sust_stats=st,
    )
    assert all(code != "resist_inversion_exposure_curse_anti_synergy" for code, _ in findings_pe)

    # 2. Invoker Sunder my Enemies... + Cold Pen STILL warns even with Leopold's Applause
    #    (CalcOffence.lua:476 returns 0 BEFORE calcPenResist)
    findings_sunder = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info={
            "socketGroups": [
                {
                    "enabled": True,
                    "gems": [
                        {"name": "Ice Strike", "isSupport": False, "enabled": True},
                        {"name": "Cold Penetration", "isSupport": True, "enabled": True},
                    ],
                }
            ]
        },
        items=[{"name": "Leopold's Applause", "raw": "Leopold's Applause\nGloves"}],
        tree_info={
            "ascendancyNodes": [
                {
                    "name": "Sunder my Enemies...",
                    "stats": ["Critical Hits ignore Enemy Monster Elemental Resistances"],
                }
            ]
        },
        sust_stats=st,
    )
    assert any(code == "ignore_ele_res_penetration_dead_weight" for code, _ in findings_sunder)

    # 3. Non-Witchhunter generic sharedAegis must NOT falsely trigger Sorcery Ward HC risk
    non_wh = BuildStats(
        class_name="Warrior",
        ascendancy_name="Titan",
        level=90,
        life=4000.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=75.0,
    )
    risks, _, _ = _evaluate_hc_rip_risks(non_wh, raw_pob_stats={"sharedAegis": 1200.0})
    assert all(r.risk_id != "sekhemas_ward_honour_1_0" for r in risks)

    # 4. weapon_sets_overlap & Weapon 1/2 Set 3 rune slot normalization
    assert weapon_sets_overlap("All", "Set 3") is True
    assert weapon_sets_overlap("Set 1+3", "Set 3") is True
    assert weapon_sets_overlap("Set 1+2", "Set 3") is False
    assert _normalize_rune_equip_slot("Weapon 1 Set 3") == "Weapon 1 Set 3"
    assert _normalize_rune_equip_slot("weapon 2 set 3") == "Weapon 2 Set 3"

    # 5. Verified 1.0 meta_catalog fixes
    assert "78 skill alt-quality" in _ASCENDANCY_PROFILES["Gemling Legionnaire"]["summary"]
    assert "Unnamed Heartwood" in _ASCENDANCY_PROFILES["Oracle"]["summary"]
    assert "25% more vs Open Weakness" in _ASCENDANCY_PROFILES["Amazon"]["summary"]
    assert "1 free Weapon Mastery per Weapon Set" in (
        _ASCENDANCY_PROFILES["The Master at Arms"]["summary"]
    )
    assert "100% reduced Critical Damage Bonus" in (
        _ASCENDANCY_PROFILES["Smith of Kitava"]["summary"]
    )

    # 6. #2711 isMultipleChoiceVariant ascendancy nodes survive _to_build_stats, and
    #    GuideBuildSpec/synthesize_pob2_xml serialize WeaponSet3 + VariantOverride
    from poe2brain.pob.guide_importers import GuideBuildSpec, synthesize_pob2_xml
    from poe2brain.pob.stats import _to_build_stats

    st_var = _to_build_stats(
        {},
        tree={
            "ascendancyNodes": [
                {"name": "Traditions of Combat", "type": "Normal", "isMultipleChoiceVariant": True}
            ]
        },
    )
    assert "Traditions of Combat" in st_var.ascendancy_notables

    xml_ws3 = synthesize_pob2_xml(
        GuideBuildSpec(
            title="Set3 Variant Test",
            class_name="Duelist",
            ascendancy_name="Master at Arms",
            passive_node_ids=[50042],
            weapon_set3_node_ids=[50042],
            variant_overrides={34566: 12345},
        )
    )
    assert 'weaponSet3Nodes="50042"' in xml_ws3
    assert '<WeaponSet3 nodes="50042"/>' in xml_ws3
    assert '<VariantOverride nodeId="34566" effectId="12345"/>' in xml_ws3


def test_third_weapon_set_python_models_and_helpers() -> None:
    from poe2brain.models.builds import SkillWeaponSetBinding, WeaponSwapAudit
    from poe2brain.pob.spirit.optimizer import (
        _matches_weapon_set,
        _normalize_ws_label,
        _weapon_sets_overlap,
        _weapon_slots_for_set,
    )
    from poe2brain.pob.tree_ops import _extract_skill_weapon_set_bindings, analyze_weapon_set_tree

    assert _weapon_slots_for_set(3) == frozenset({"Weapon 1 Set 3", "Weapon 2 Set 3"})
    assert _normalize_ws_label("Set 3") == "Set 3"
    assert _normalize_ws_label("Sets 1, 3") == "Set 1+3"
    assert _normalize_ws_label("Sets 2, 3") == "Set 2+3"
    assert _normalize_ws_label("All") == "All"
    assert _matches_weapon_set("Set 3", 3) is True
    assert _matches_weapon_set("Set 3", 1) is False
    assert _matches_weapon_set("All", 3) is True
    assert _weapon_sets_overlap("Set 1+3", "Set 3") is True
    assert _weapon_sets_overlap("Set 1+2", "Set 3") is False

    swap_audit = WeaponSwapAudit(
        has_weapon_swap=True,
        active_set=1,
        alternate_set=3,
        weapon_set1_passives=6,
        weapon_set2_passives=6,
        weapon_set3_passives=6,
    )
    assert swap_audit.weapon_set3_passives == 6

    bindings = _extract_skill_weapon_set_bindings(
        {
            "socketGroups": [
                {
                    "index": 1,
                    "mainActiveSkillName": "Arc",
                    "weaponSet": "Set 3",
                    "enabled": True,
                },
                {
                    "index": 2,
                    "mainActiveSkillName": "Blink",
                    "weaponSet1": True,
                    "weaponSet2": True,
                    "weaponSet3": True,
                    "enabled": True,
                },
            ]
        }
    )
    assert bindings[0] == SkillWeaponSetBinding(
        group_index=1, skill_name="Arc", weapon_set="Set 3"
    )
    assert bindings[1].weapon_set == "All"

    class _FakeBridge:
        def call(self, method: str, _params: dict[str, object]) -> dict[str, object]:
            assert method == "get_build_summary"
            return {
                "character": {
                    "className": "Duelist",
                    "ascendClassName": "Master at Arms",
                    "level": 90,
                },
                "stats": {"FullDPS": 100000.0, "TotalEHP": 20000.0, "CalculatedWeaponSet": 3},
                "tree": {
                    "weaponSet1NodeIds": [101],
                    "weaponSet2NodeIds": [102],
                    "weaponSet3NodeIds": [103, 104],
                },
                "items": [
                    {"slot": "Weapon 1", "name": "Main Sword"},
                    {"slot": "Weapon 1 Swap", "name": "Swap Bow"},
                    {"slot": "Weapon 1 Set 3", "name": "Third Axe"},
                ],
                "skills": {
                    "socketGroups": [
                        {"index": 1, "mainActiveSkillName": "Cleave", "weaponSet": "Set 3"}
                    ]
                },
                "weaponSwap": {
                    "activeSet": 3,
                    "weaponSet1Passives": 1,
                    "weaponSet2Passives": 1,
                    "weaponSet3Passives": 2,
                },
            }

    class _FakeService:
        bridge = _FakeBridge()

    rep = analyze_weapon_set_tree(_FakeService(), slot="main")  # type: ignore[arg-type]
    assert rep.active_weapon_set == 3
    assert rep.ws3_points_used == 2
    assert len(rep.ws3_nodes) == 2
    assert rep.equipped_ws3_weapons == ["Weapon 1 Set 3: Third Axe"]
    assert rep.ws3_skills == ["Cleave"]


