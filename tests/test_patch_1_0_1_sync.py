# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from contextlib import closing

import pytest

from poe2brain.crafting.mechanics import parse_currency_rule
from poe2brain.crafting.pool_catalog import PoolCatalog
from poe2brain.i18n.resolver import resolve_entity
from poe2brain.knowledge.atlas import load_atlas_nodes
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.patch_deltas import _row_to_delta, load_1_0_deltas, lookup_1_0_delta
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.tree import load_passive_tree, load_passive_tree_from_sqlite
from poe2brain.pob import BuildService
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item


def test_ggg_hotfix_history_is_preserved_and_search_returns_current_rules():
    with GamedataDB() as db:
        sources = {d.id: d for d in load_1_0_deltas() if d.patch == "1.0.1"}
        assert len(sources) == 106
        legacy = db.query_one(
            "SELECT id, entity_type, name, change_type, summary, pob2_0_5_status, "
            "source_section, source_url FROM patch_1_0_deltas WHERE source_url LIKE '%/24252'"
        )
        assert _row_to_delta(legacy).patch == "1.0.1"
        assert sources == {d.id: d for d in load_1_0_deltas(db) if d.patch == "1.0.1"}
        atlas = load_atlas_nodes(db)
        latest = atlas[32210]["patch_note"]
        assert latest["source"].endswith("/26966") and "Temporarily disabled" in latest["summary"]
        assert "maximum sockets" in atlas[59874]["patch_note"]["summary"]
        assert "brambles" in atlas[45795]["patch_note"]["summary"]
        assert lookup_1_0_delta("神庙", db=db).source_url.endswith("/26966")
        assert "7 (previously 5)" in lookup_1_0_delta("陷阱上限", db=db).summary
        assert "existing items" in lookup_1_0_delta("Prospero's Coin", db=db).summary
        result = db.query_one("SELECT name FROM anoints WHERE node_id='27417'")
        assert result["name"] == "Explosives Expert"
        for skill, cost in [
            ("FragmentationRoundsPlayer", 42),
            ("IceShardsPlayer", 6),
            ("RapidShotPlayer", 5),
            ("GalvanicRoundsPlayer", 7),
            ("ArmourPiercingBoltsPlayer", 7),
            ("ShockburstShardsPlayer", 35),
        ]:
            row = db.query_one("SELECT * FROM skill_mechanics WHERE skill_id=?", (skill,))
            assert row["mana_cost_l20"] == cost
            assert json.loads(row["level_scaling_json"])[19]["costs"]["Mana"] == cost
        assert (
            db.query_one(
                "SELECT count(*) AS n FROM mod_tiers WHERE base_group_slug "
                "IN ('Rings','Amulets') AND source_pool='normal' AND (stat_text LIKE "
                "'(12-14)% increased % Damage' OR stat_text LIKE '(42-48)% increased Spell Damage')"
            )["n"]
            == 5
        )
    service = KnowledgeService()
    passive = service.search("Explosives Expert", limit=1)[0]
    assert passive.id == "27417" and passive.patch == "1.0.1"
    assert "2026-12-23" in passive.metadata["patch_1_0_delta"]["source_section"]
    for name in ("Toxic Residue", "Scattered Fragments", "余毒", "零星碎片"):
        gem = service.inspect_gem(name)
        assert gem.gem_kind == "support" and "1.0.1" in gem.warning
        assert gem.patch_1_0_delta.source_url.endswith("/24252")
        assert not gem.compatible_gems
        assert gem.support_tier == (3 if gem.name == "Toxic Residue" else 5)


def test_current_uniques_exclude_legacy_version_rows():
    with GamedataDB() as db:
        for name, obsolete in [
            ("Wulfsbane", "Permanently"),
            ("Olroth's Resolve", "Regenerate"),
            ("Idol of Uldurn", "Version:"),
            ("Controlled Metamorphosis", "Chaos Resistance"),
        ]:
            row = db.query_one("SELECT explicits_json FROM uniques WHERE name=?", (name,))
            assert obsolete not in row["explicits_json"] and "Version:" not in row["explicits_json"]
            assert (
                obsolete
                not in db.query_one(
                    "SELECT body FROM knowledge_fts WHERE doc_type='unique' AND title=?", (name,)
                )["body"]
            )
        assert (
            "once per second"
            in db.query_one("SELECT explicits_json FROM uniques WHERE name='Cradle of Blood'")[
                "explicits_json"
            ]
        )


def test_class_variants_and_quest_nodes():
    for tree in (load_passive_tree(), load_passive_tree_from_sqlite()):
        assert tree.nodes[9609].name == "Prospero's Pact"
        assert tree.nodes[27417].name == "Explosives Expert"
        node = tree.nodes[1143]
        assert node.for_class("Druid").stats == ("Regenerate 0.2% of maximum Life per second",)
        assert node.for_class("Druid").stats != node.stats
        assert tree.nodes[7753].is_quest_reward and 7753 not in tree.passive_ids
    native = load_passive_tree()
    assert native.nodes[59].for_class("Witch", "Abyssal Lich").stats == native.nodes[59].stats
    assert {n.node_id for n in native.nodes.values() if n.is_only_weapon_set} == {
        n.node_id for n in load_passive_tree_from_sqlite().nodes.values() if n.is_only_weapon_set
    }
    assert sum(n.is_only_weapon_set for n in native.nodes.values()) == 7


@pytest.mark.parametrize(
    "serle,astrid,header",
    [
        (
            "Rune: Serle's Triumph",
            "Rune: Astrid's Creativity",
            '{ Prefix Modifier "Healthy" (Tier: 2) }',
        ),
        ("符文：瑟尔的凯旋", "符文：阿斯特丽德的创造", "{ 前缀词缀 “健康” （阶级：2） }"),
        ("符文：瑟雷的凱旋", "符文：阿斯垂德的創造", "{ 前綴詞綴 「健康」 （階級：2） }"),
    ],
)
def test_rune_bonuses_do_not_stack_with_combined_effects(serle, astrid, header):
    text = f"""Item Class: Boots
Rarity: Rare
Storm Road
Rawhide Boots
--------
Item Level: 80
{serle}
{astrid}
--------
+1 Suffix Modifier allowed (rune)
Can have 1 additional Crafted Modifier (rune)
--------
{header}
+33(30-40) to maximum Life"""
    for bundle in [None, get_default_bundle()]:
        item = parse_clipboard_item(text, bundle)
        assert item.socketed_runes == ["Serle's Triumph", "Astrid's Creativity"]
        assert item.open_suffixes == 4 and item.crafted_modifier_limit == 2
        assert item.mods[-1].display_tier == 2 and item.mods[-1].roll_max == 40
        with closing(PoolCatalog()) as cat:
            state = cat.parse_state_from_item(item)
            assert state.max_slots_for_rarity() == (3, 4)
            assert state.clone().crafted_modifier_limit == 2
        assert parse_clipboard_item(text.replace("Rare", "Magic"), bundle).extra_suffixes == 0


def test_sceptre_free_army_and_optional_boons(shared_pob_service: BuildService):
    svc = shared_pob_service
    slot = "free_warriors"
    before = svc.create_character("Witch", "Infernalist", level=85, slot=slot)
    info = svc.bridge.call("get_build_summary", {"slot": slot})
    boons = info["config"]["logbookBoons"]
    assert len(boons) == 3 and not any(b["selected"] for b in boons)
    assert (
        svc.alloc_passive_nodes([7753], slot=slot, connect_path=False).spirit_total
        == before.spirit_total + 10
    )
    svc.equip_item(
        "Rarity: NORMAL\nRattling Sceptre\nImplicits: 1\n"
        "Grants Skill: Level 10 Skeletal Warrior Minion",
        target_slot="Weapon 1",
        slot=slot,
    )
    info = svc.bridge.call("get_build_summary", {"slot": slot})
    group = next(
        g
        for g in info["skills"]["socketGroups"]
        if g["sourceItemName"] and "Sceptre" in g["sourceItemName"]
    )
    assert group["groupCount"] == 2
    assert info["stats"]["SpiritReserved"] == 0


def test_patch_drops_and_omen_scopes():
    with GamedataDB() as db:
        for name, count in (("Goldshaper", 8), ("Gatecrasher", 5), ("Zalatl's Ire", 6)):
            row = db.query_one("SELECT explicits_json FROM uniques WHERE name=?", (name,))
            assert len(json.loads(row["explicits_json"])) == count
        bat = db.query_one("SELECT * FROM augments WHERE name='Bat Idol'")
        assert bat["limit_count"] == 1 and bat["required_level"] == 50
        assert "25%" in json.loads(bat["bonded_effects_json"])["Sceptre"][0]
    for locale, name in (("zh-CN", "破门者"), ("zh-TW", "破門者")):
        assert resolve_entity("Gatecrasher", category="unique", target_locale=locale) == name
    with closing(PoolCatalog()) as cat:
        for boss in ("Blackblooded", "Liege", "Sovereign"):
            omen = cat.resolve_lever(f"Omen of the {boss}")
            for base in ("Shortsword", "Basket Trap", "Ethereal Blade", "Gold Ring"):
                assert cat.lever_matches_base_class(cat.resolve_base(base), omen)
            assert not cat.lever_matches_base_class(cat.resolve_base("Rawhide Boots"), omen)
        for name, good, bad, stat in (
            ("Bloodbound Essence", "Basket Trap", "Attuned Wand", "21-27"),
            ("Essence of the Sanguar", "Attuned Wand", "Basket Trap", "20-30"),
        ):
            essence = cat.resolve_lever(name)
            assert parse_currency_rule(essence).guaranteed
            assert stat in cat.forced_mod_entries(cat.resolve_base(good), essence)[0].stat_text
            assert not cat.forced_mod_entries(cat.resolve_base(bad), essence)


def test_patch_frequencies_and_passive_deltas():
    with GamedataDB() as db:
        for mod_type, weight, n in (
            ("IncreasedCastSpeed", 1250, 11),
            ("LifeRegeneration", 800, 17),
            ("FireDamagePercentage", 750, 6),
        ):
            assert (
                db.query_one(
                    "SELECT count(*) AS n FROM mod_tiers WHERE mod_type=? AND weight=? "
                    "AND weight_confidence='patch_estimate'",
                    (mod_type, weight),
                )["n"]
                == n
            )
    for name in ("Entwined Realities", "Shaper of Storms"):
        assert lookup_1_0_delta(name, "passive_node").patch == "1.0.1"


def test_native_quest_simulation_and_resets(shared_pob_service: BuildService):
    svc = shared_pob_service
    slot = "quest_sim"
    svc.create_character("Witch", "Infernalist", level=65, slot=slot)
    fixed = "questAct 1FreythornKing In The Mists"
    choice = "questAct 3Venom CryptsVenom Draught"

    def rewards():
        return {row["key"]: row for row in svc.inspect_build(slot)["config"]["questRewards"]}

    svc.set_config(reset_keys=[fixed, choice], slot=slot)
    before = rewards()
    assert not before[fixed]["selected"] and not before[choice]["selected"]
    first, second = before[choice]["options"][:2]
    svc.what_if(slot=slot, set_config={fixed: True, choice: first}, apply=False)
    assert rewards() == before
    svc.set_config({choice: first}, slot=slot)
    selected = rewards()
    assert selected[choice]["selected"]
    svc.what_if(slot=slot, set_config={choice: second}, apply=False)
    assert rewards() == selected
    svc.set_config(reset_keys=[choice], slot=slot)
    assert not rewards()[choice]["selected"]


def test_rune_lookup_escaped_sqlite_and_curly_quotes(tmp_path):
    import sqlite3

    from poe2brain.crafting.mechanics import rune_affix_bonuses

    path = tmp_path / "install#10%.sqlite"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE augments (name TEXT, slot_effects_json TEXT,is_live_poe2 INT)")
        conn.execute(
            "INSERT INTO augments VALUES (?,?,1)",
            ("Serle's Triumph", json.dumps({"All Equipment": ["+1 Suffix Modifier allowed"]})),
        )
        conn.commit()
    assert rune_affix_bonuses(str(path), ["Serle’s Triumph"]) == (1, 0)
