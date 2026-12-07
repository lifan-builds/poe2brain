# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Phase-0 PoE2 1.0 ("Conquerors of Wraeclast") core plumbing & 0.5.5 compatibility tests."""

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
    OperatorKind,
    fracture_excludes_desecrated,
    parse_currency_text,
    parse_omen_rule,
)
from poe2brain.crafting.pool import CraftingMod, CraftingState, ModPoolEngine
from poe2brain.crafting.pool_catalog import POB_CLASS_TO_SLUG_PREFIX
from poe2brain.filters.coop import (
    _ALL_OFFHAND_FILTER_CLASSES,
    OFFHAND_FILTER_CLASSES,
    WEAPON_FILTER_CLASSES,
    _infer_class_armour_tags,
    _infer_class_weapon_and_offhand_defaults,
)
from poe2brain.filters.grammar import FilterGamedataIndex, get_filter_gamedata_index
from poe2brain.filters.neversink import _heal_single_class
from poe2brain.filters.simulator import _DEFAULT_CLASS_DIMENSIONS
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
from poe2brain.trade.item_parser import (
    _EQUIPMENT_CATEGORIES,
    EE2_CATEGORY_TO_TRADE,
    ITEM_CLASS_TO_CATEGORY,
    resolve_slot_or_category,
)
from poe2brain.trade.link_builder import _TRADE_CAT_TO_MOD_SLUGS, build_trade_link

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gamedata.ee2_parsers import (  # noqa: E402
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
    assert updater._clean_patch_version("latest") is None
    assert updater._clean_patch_version("  ") is None
    assert updater._clean_patch_version("v1.0.0") == "1.0.0"
    assert updater._clean_patch_version("0.5.5") == "0.5.5"

    monkeypatch.setattr(updater, "get_update_check_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    base_status = updater.get_update_status(cached_only=True)
    assert base_status.patch_outdated is False
    assert updater.is_effective_patch_at_least((1, 0, 0), cached_only=True) is False

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    override_status = updater.get_update_status(cached_only=True)
    assert override_status.live_poe2_patch == "1.0.0"
    assert override_status.patch_outdated is True
    assert updater.resolve_effective_live_patch(cached_only=True) == "1.0.0"
    assert updater.is_effective_patch_at_least((1, 0, 0), cached_only=True) is True


def test_pob2_tree_lag_notice_gates_on_patch_and_tree_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status_05 = UpdateStatus(
        installed_version="1.0.0",
        local_poe2_patch="0.5.5",
        live_poe2_patch="0.5.5",
        patch_outdated=False,
        upgrade_command="poe2 update",
        mcp_reload_hint="Restart MCP server.",
    )
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.setattr(setup_tools, "get_update_status", lambda **_kw: status_05)
    monkeypatch.setattr(mcp_common, "_detect_local_pob2_tree_version", lambda: "0_5")
    assert all(n["code"] != "pob2_tree_lag" for n in mcp_common.collect_runtime_notices())

    # 1.0 live patch + 0_5 local tree -> pob2_tree_lag fires
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    notices = mcp_common.collect_runtime_notices()
    lag = [n for n in notices if n["code"] == "pob2_tree_lag"]
    assert len(lag) == 1
    assert "0_5" in lag[0]["message"]
    assert "1.0.0" in lag[0]["message"]

    # Once TreeData/1_0 lands, notice disappears automatically
    monkeypatch.setattr(mcp_common, "_detect_local_pob2_tree_version", lambda: "1_0")
    assert all(n["code"] != "pob2_tree_lag" for n in mcp_common.collect_runtime_notices())


def test_ee2_parsers_shield_split_and_13_tuple_mechanics_rows() -> None:
    assert map_base_to_poe2db_slug("Tower Shield", "Colossal Tower Shield", []) == "Shields_str"
    assert map_base_to_poe2db_slug("Crest Shield", "Omen Crest Shield", []) == "Shields_str_int"
    assert map_base_to_poe2db_slug("Round Shield", "Spiked Round Shield", []) == "Shields_str_dex"
    assert map_base_to_poe2db_slug("Targe", "Iron Targe", []) == "Shields_str_dex"
    assert map_base_to_poe2db_slug("Shield", "Tower Shield", ["str_armour"]) == "Shields_str"
    assert (
        map_base_to_poe2db_slug("Shield", "Crest Shield", ["str_int_armour"]) == "Shields_str_int"
    )
    assert (
        map_base_to_poe2db_slug("Shield", "Targe", ["str_dex_armour"]) == "Shields_str_dex"
    )

    rows, fts_rows = build_mechanics_fact_rows(
        [
            {
                "slug": "withered_1_0",
                "title": "Withered & Withering Collapse",
                "category": "ailments",
                "tags": ["withered", "chaos", "withering collapse"],
                "poe1_or_stale_trap": "Assuming 0.5.5 Withered has no 10-stack collapse.",
                "poe2_live_rule": "1.0 Withered triggers Withering Collapse at 10 stacks.",
                "formula_expr": None,
                "source_ref": "Version_1.0.0",
                "patch_verified": "1.0.0",
                "changed_in_patch": "1.0.0",
                "prior_rule_0_5": "0.5.5 Withered stacked to 10 with no collapse explosion.",
                "pob2_calc_status": "stale_pre_1_0",
                "preliminary": True,
            }
        ],
    )
    assert len(rows) == 1
    assert len(rows[0]) == 13
    assert rows[0][9:13] == (
        "1.0.0",
        "0.5.5 Withered stacked to 10 with no collapse explosion.",
        "stale_pre_1_0",
        1,
    )
    assert "no collapse explosion" in fts_rows[0][4]


def test_crafting_mechanics_1_0_fracture_and_alloy_omen_parsing() -> None:
    for cls, expected in (
        ("Tower Shield", "Shields_str"),
        ("Crest Shield", "Shields_str_int"),
        ("Round Shield", "Shields_str_dex"),
        ("Targe", "Shields_str_dex"),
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
        "Fracture a random modifier on a Rare item with at least 4 fracturable modifiers.",
        "Fractures a random modifier on a Rare item with at least 4 splittable modifiers.",
        "Fracture a random modifier on a Rare item with at least 4 modifiers. "
        "Cannot fracture Desecrated modifiers.",
    ):
        r10 = parse_currency_text("currency", "rare->rare", text_10)
        assert r10 is not None and r10.kind == OperatorKind.FRACTURE
        assert r10.min_mods == 4 and r10.excludes_desecrated is True

    alloy_omen = _SyntheticLever(
        lever_id="omen_of_dextral_crystallisation_1_0",
        name="Omen of Dextral Crystallisation",
        category="omen",
        applies_to_rarities="active_inventory_modifier",
        description=(
            "While this item is active in your inventory your next "
            "Perfect Essence, Corrupted Essence, or Verisium Alloy "
            "will remove only suffix modifiers"
        ),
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

        # 0.5.5 default: 3 normal + 1 Desecrated IS fracturable at 1/4 = 25%
        monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "0.5.5")
        assert fracture_excludes_desecrated(None) is False
        ev_05 = eng.evaluate_action(state_3n_1d, {prefixes[0].mod_id}, "Fracturing Orb")
        assert ev_05.hit_probability == pytest.approx(0.25)

        # 1.0.0: 3 normal + 1 Desecrated is blocked; 4 normal + 1 Desecrated has 1/4 odds (not 1/5)
        monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
        assert fracture_excludes_desecrated(None) is True
        ev_10_blocked = eng.evaluate_action(state_3n_1d, {prefixes[0].mod_id}, "Fracturing Orb")
        assert ev_10_blocked.hit_probability == 0.0
        assert "Desecrated" in ev_10_blocked.notes
        assert "preliminary 1.0 rule" in ev_10_blocked.notes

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

        # 0.5.5: 4 total mods with junk desec works at 0.25/0.75
        monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "0.5.5")
        res_05 = solver._expand_action(st_3n_1d, frac_act)
        assert res_05 is not None
        outcomes_05, _, col_05 = res_05
        assert sum(p for _, p in outcomes_05) == pytest.approx(1.0)
        assert col_05 == pytest.approx(0.75)

        # 1.0.0: 3n+1d rejected; 4n+1d gives 0.25 hit / 0.75 miss; desec-only hit rejected;
        # 2 hits (1 normal + 1 desec) gives 0.25 total lock / 0.75 miss summing to 1.0
        monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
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

    for ic in ("Tower Shields", "Crest Shields", "Round Shields", "Targes", "Traps", "TrapTool"):
        assert ic in ITEM_CLASS_TO_CATEGORY
    for cat in ("Tower Shield", "Crest Shield", "Round Shield", "Targe", "Trap", "TrapTool"):
        assert cat in EE2_CATEGORY_TO_TRADE
    for cat in ("Tower Shield", "Crest Shield", "Round Shield", "Trap"):
        assert cat in _EQUIPMENT_CATEGORIES
    for tcat in ("armour.towershield", "armour.crestshield", "armour.roundshield", "weapon.trap"):
        assert tcat in _TRADE_CAT_TO_MOD_SLUGS

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "0.5.5")
    res_05 = build_trade_link(preset="triple_flat_quiver", live=False)
    assert not any("1.0.0" in w for w in res_05.warnings)

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    res_10 = build_trade_link(preset="triple_flat_quiver", live=False)
    assert any("1.0.0" in w and "Quiver" in w for w in res_10.warnings)


def test_filters_and_regex_presets_1_0_plumbing() -> None:
    assert "Traps" in WEAPON_FILTER_CLASSES
    assert {"Tower Shields", "Crest Shields", "Round Shields"}.issubset(
        _ALL_OFFHAND_FILTER_CLASSES
    )
    # 0.5.5 DB keeps OFFHAND_FILTER_CLASSES restricted to live 0.5.5 valid classes
    assert "Shields" in OFFHAND_FILTER_CLASSES
    assert "Crest Shields" not in OFFHAND_FILTER_CLASSES
    assert _infer_class_weapon_and_offhand_defaults("Duelist Master-at-Arms")[0] == [
        "One Hand Swords",
        "Two Hand Swords",
    ]
    assert _infer_class_weapon_and_offhand_defaults("Shadow Infiltrator")[0] == ["Daggers", "Traps"]
    assert "str_dex_armour" in _infer_class_armour_tags("Duelist Knight")
    assert "dex_int_armour" in _infer_class_armour_tags("Shadow Assassin")

    for cls in ("Tower Shields", "Crest Shields", "Round Shields", "Traps"):
        assert cls in _DEFAULT_CLASS_DIMENSIONS

    # On 0.5.5 DB, shield subclasses safely fall back to "Shields" while Traps stays "Traps"
    idx_05 = get_filter_gamedata_index()
    internal_ci = {k.lower(): v for k, v in idx_05.internal_only_class_ids.items()}
    valid_ci = {fc.lower(): fc for fc in idx_05.valid_filter_classes}
    healed_targe_05, _ = _heal_single_class(
        "Targe", is_exact=True, index=idx_05, internal_ci=internal_ci, valid_fc_ci=valid_ci
    )
    assert healed_targe_05 == "Shields"
    healed_trap_05, _ = _heal_single_class(
        "TrapTool", is_exact=True, index=idx_05, internal_ci=internal_ci, valid_fc_ci=valid_ci
    )
    assert healed_trap_05 == "Traps"

    # On 1.0 DB where Tower/Crest/Round Shields exist, aliases heal to exact 1.0 classes
    idx_10 = FilterGamedataIndex(
        patch="1.0.0",
        sqlite_to_filter_class={},
        valid_filter_classes=frozenset(
            {"Tower Shields", "Crest Shields", "Round Shields", "Traps"}
        ),
        internal_only_class_ids={"TrapTool": "Traps"},
        basetype_to_classes={},
        basetype_drop_levels={},
        live_poe2_basetypes=frozenset(),
        dormant_or_removed_basetypes=frozenset(),
        uniques_by_basetype={},
    )
    valid_10_ci = {fc.lower(): fc for fc in idx_10.valid_filter_classes}
    for raw, expected in (
        ("Targe", "Round Shields"),
        ("Round Shield", "Round Shields"),
        ("Tower Shield", "Tower Shields"),
        ("Crest Shield", "Crest Shields"),
        ("trap", "Traps"),
    ):
        healed, _ = _heal_single_class(
            raw,
            is_exact=True,
            index=idx_10,
            internal_ci={"traptool": "Traps"},
            valid_fc_ci=valid_10_ci,
        )
        assert healed == expected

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
    assert ITEM_CLASS_SPECS["圆盾"] == ("Round Shields", ("Shields_str_dex",))
    assert ITEM_CLASS_SPECS["轻盾"] == ("Bucklers", ("Bucklers",))


def test_pob_charm_slots_classes_and_shield_fallback(tmp_path: Path) -> None:
    for i in range(1, 7):
        assert _MAXROLL_V2_SLOT_MAP[f"charm{i}"] == f"Charm {i}"
        assert _SLOT_NAME_MAP[f"charm{i}"] == f"Charm {i}"
    assert _FALLBACK_ASCENDANCY_TO_CLASS["knight"] == ("Duelist", "Knight")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["masteratarms"] == ("Duelist", "Master-at-Arms")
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
    # 1. Typer CLI _attach_cli_runtime_notices emits pob2_tree_lag even when mcp.common is unloaded
    monkeypatch.delitem(sys.modules, "poe2brain.mcp.common", raising=False)
    monkeypatch.setattr(updater, "get_update_check_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(updater, "detect_local_pob2_tree_version", lambda: "0_5")
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    attached = cli_common._attach_cli_runtime_notices({"ok": True})
    codes = {n["code"] for n in attached.get("_runtime_notices", ())}
    assert "patch_outdated" in codes
    assert "pob2_tree_lag" in codes

    # Unset override -> silent on 0.5.5
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    attached_05 = cli_common._attach_cli_runtime_notices({"ok": True})
    codes_05 = {n["code"] for n in attached_05.get("_runtime_notices", ())}
    assert "patch_outdated" not in codes_05
    assert "pob2_tree_lag" not in codes_05

    # 2. Fast stdlib CLI paths (_fast_common & _fast_craft) honor POE2BRAIN_LIVE_PATCH
    monkeypatch.setattr(_fast_common, "_fast_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(_fast_craft, "_fast_cache_dir", lambda: str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    assert _fast_common._fast_attach_runtime_notices({"ok": True}) is None
    assert _fast_craft._fast_attach_runtime_notices({"ok": True}) is None

    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    fast_upd = _fast_common._fast_build_update_status_dict()
    assert fast_upd is not None
    assert fast_upd["live_poe2_patch"] == "1.0.0"
    assert fast_upd["patch_outdated"] is True
    assert fast_upd["should_notify"] is True

    # 3. WeGame CN keyword fallback keeps 轻盾 -> Buckler and leaves 圆盾 to Shield
    buckler_kws = next(kws for kws, cls in _KEYWORD_ITEM_CLASS_FALLBACKS if cls == "Buckler")
    assert "轻盾" in buckler_kws
    assert "圆盾" not in buckler_kws
