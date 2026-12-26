# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Conquerors of Wraeclast journeys against bundled SQLite and the native PoB2 runtime."""

from __future__ import annotations

import base64
import json
import struct
import subprocess
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from poe2brain.config import POB2_PINNED_COMMIT, get_pob2_paths
from poe2brain.crafting import CraftingMod, CraftingState, ModPoolEngine
from poe2brain.crafting.hypergraph import HypergraphSspSolver
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import OperatorKind, parse_currency_rule
from poe2brain.filters.coop import extract_build_filter_context_from_xml
from poe2brain.filters.generator import FilterGenerator
from poe2brain.i18n import resolve_entity
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.mcp import common, pob_tools
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob import BuildService
from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR
from poe2brain.pob.guide_importers import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideItemSpec,
    GuideSkillGroup,
    decode_passive_tree_url,
    synthesize_pob2_xml,
)
from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations
from poe2brain.pob.wegame import wegame_bundle_to_pob2_xml

DB = Path(__file__).resolve().parents[1] / "data" / "poe2.sqlite"


@pytest.fixture(scope="module")
def wiki() -> Iterator[KnowledgeService]:
    with GamedataDB(DB, auto_sync=False) as db:
        assert db.get_meta()["client_version"] == "1.0.0.5"
        yield KnowledgeService(db)


@pytest.fixture(autouse=True)
def _private_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = get_pob2_paths().root_dir
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(root))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")


@pytest.fixture
def pob(monkeypatch: pytest.MonkeyPatch, pob_daemon_socket: Path) -> BuildService:
    """Share the warm LuaJIT process across CLI and MCP, with private slot snapshots."""
    manifest = get_pob2_paths().root_dir / "manifest.json"
    assert json.loads(manifest.read_text(encoding="utf-8"))["pob2_commit"] == POB2_PINNED_COMMIT
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    service = common.get_build_service()
    assert service.bridge.ping()["hasNative10Data"]
    return service


def _skills(*names: str) -> list[GuideSkillGroup]:
    return [GuideSkillGroup(gems=[GuideGemSpec(name=name)]) for name in names]


def _item(slot: str, base: str) -> GuideItemSpec:
    return GuideItemSpec(slot=slot, raw_text=f"Rarity: NORMAL\n{base}\nImplicits: 0")


def _check_cli_slot(slot: str, equip_slot: str, base: str) -> None:
    proc = subprocess.run(
        [
            "poe2",
            "pob",
            "eval-item",
            "--slot",
            slot,
            "--equip-slot",
            equip_slot,
            "--item-text",
            f"Rarity: NORMAL\n{base}",
            "--json",
        ],
        encoding="utf-8",
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(proc.stdout)
    assert result["equipment_slot"] == equip_slot
    assert base in result["candidate_item_text"]


def _rule(wiki: KnowledgeService, slug: str) -> str:
    card = wiki.explain_mechanic(slug).facts[0]
    assert card.slug == slug and card.patch_verified in ("1.0.0", "1.0.1")
    return card.poe2_live_rule


def test_journey_1_0_shadow_assassin_stealth_necrotic_poison_and_voronoi(
    wiki: KnowledgeService,
    pob: BuildService,
) -> None:
    shadow = wiki.inspect_ascendancy("Shadow")
    assert {a.name for a in shadow.ascendancies} == {"Assassin", "Infiltrator"}
    assert wiki.inspect_ascendancy("Assassin").primary.class_name == "Shadow"
    assert "Necrotic Poison" in wiki.inspect_gem("Viper's Bite").description
    assert {"trap", "chaos", "hazard"} <= set(wiki.inspect_gem("Poison Trap").tags)
    stealth = _rule(wiki, "stealth_ambushing_high_alert_1_0")
    assert "no Presence" in stealth and "High Alert" in stealth and "Ambushing Hit" in stealth
    traps = _rule(wiki, "traps_detonation_limit_1_0")
    assert "default Trap Limit is 7" in traps and "cannot trigger in Stealth" in traps

    slot = "journey_shadow"
    spec = GuideBuildSpec(
        title="Venom",
        class_name="Shadow",
        ascendancy_name="Assassin",
        skill_groups=_skills(
            "Viper's Bite", "Poison Trap", "Shroud", "Purity of Fire", "Skeletal Sniper"
        ),
        items=[_item("Weapon 1", "Cinquedea"), _item("Weapon 1 Set 2", "Refined Trap")],
    )
    xml = synthesize_pob2_xml(spec)
    gear = inspect_pob2_xml_or_code(xml).equipped_items
    assert {i.slot: i.item_class for i in gear} == {"Weapon 1": "Dagger", "Weapon 1 Swap": "Trap"}
    baseline = pob.load_build(xml, slot=slot)
    assert (baseline.class_name, baseline.ascendancy_name) == ("Shadow", "Assassin")
    items = pob.bridge.call("get_build_summary", {"slot": slot})["items"]
    assert any(i["slot"] == "Weapon 1" and i["type"] == "Dagger" for i in items)
    assert {
        "Viper's Bite",
        "Poison Trap",
        "Shroud",
        "Purity of Fire",
        "Skeletal Sniper Minion",
    } <= set(baseline.active_skills)
    assert any(i["slot"] == "Weapon 1 Swap" and i["type"] == "Trap" for i in items)
    root = ET.fromstring(xml)
    ET.SubElement(
        root.find("Config/ConfigSet"),
        "Input",
        name="customMods",
        string="Can have up to 2 additional Traps placed at a time",
    )
    stats = pob.load_build(ET.tostring(root, encoding="unicode"), slot=slot)
    assert baseline.active_trap_limit is not None
    assert stats.active_trap_limit == baseline.active_trap_limit + 2
    audit = pob.audit_build(slot=slot, lang="en")
    assert audit.raw_stats.active_trap_limit == stats.active_trap_limit
    assert audit.sustainable_pinnacle_stats.active_trap_limit == baseline.active_trap_limit
    assert {"stealth_presence_conflict", "stealth_minion_totem_conflict"} <= set(
        audit.warning_codes
    )

    common.save_pob_slot_snapshot(pob, slot)
    nearby = pob_tools.poe2_pob_tree(slot=slot, class_region="Shadow", reachable_within=3, top_n=20)
    assert 7576 in {node["node_id"] for node in nearby["matches"]}
    distant = pob_tools.poe2_pob_tree(slot=slot, class_region="Duelist", reachable_within=3)
    assert distant["matches"] == []
    route = pob_tools.poe2_pob_tree(slot=slot, class_region="Shadow", path_to=7576)
    assert route["path_node_ids"] == [10364, 42857, 7576]
    assert route["point_cost"] == 3


def test_journey_1_0_duelist_knight_valour_anti_synergy_and_swords(
    wiki: KnowledgeService,
    pob: BuildService,
) -> None:
    rule = _rule(wiki, "duelist_stances_valour_parry_1_0")
    assert "Valour is mutually exclusive with Rage and Darkness" in rule
    assert "Ready Stance" in rule and "Targes" in rule and "grant Parry" in rule
    slot = "journey_knight"
    spec = GuideBuildSpec(
        title="Parry",
        class_name="Duelist",
        ascendancy_name="The Knight",
        skill_groups=_skills("Honourbound Blade", "Maul"),
        items=[_item("Weapon 1", "Broadsword"), _item("Weapon 2", "Golden Targe")],
    )
    stats = pob.load_build(synthesize_pob2_xml(spec), slot=slot)
    assert (stats.class_name, stats.ascendancy_name) == ("Duelist", "Knight")
    assert {"Honourbound", "Maul", "Sword Slash"} <= set(stats.active_skills)
    items = pob.bridge.call("get_build_summary", {"slot": slot})["items"]
    assert {i["slot"]: i["baseName"] for i in items} == {
        "Weapon 1": "Broadsword",
        "Weapon 2": "Golden Targe",
    }
    assert "valour_rage_darkness_conflict" in pob.audit_build(slot=slot).warning_codes


def test_journey_1_0_duelist_master_at_arms_three_weapon_sets_and_warband(
    pob: BuildService,
) -> None:
    slot = "journey_warband"
    spec = GuideBuildSpec(
        title="Redblade",
        class_name="Duelist",
        ascendancy_name="Master at Arms",
        passive_node_ids=[42459, 635, 34463, 50042],
        variant_overrides={635: 19007},
        skill_groups=_skills("Spark"),
        items=[
            GuideItemSpec(
                slot=weapon,
                name="Night Cry",
                base_type="Withered Wand",
                explicits=[f"+{amount} to Spirit"],
            )
            for weapon, amount in (("Weapon 1", 10), ("Weapon 1 Set 2", 40), ("Weapon 1 Set 3", 75))
        ],
    )
    spec.items.append(_item("Weapon 2 Set 3", "Twig Focus"))
    guide = synthesize_pob2_xml(spec)
    # Version 6 tree URLs encode the Lessons in War choice as (effect, node).
    raw = struct.pack(">IBBB2HBB2H", 6, 3, 1, 2, 42459, 635, 0, 1, 19007, 635)
    code = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    url = f"https://pathofexile2.com/passive-skill-tree/{code}"
    for xml in (decode_passive_tree_url(url).pob_xml, guide):
        override = ET.fromstring(xml).find("Tree/Spec/Overrides/VariantOverride")
        assert override.attrib == {"nodeId": "635", "effectId": "19007"}
        stats = pob.load_build(xml, slot=slot)
        assert (stats.class_name, stats.ascendancy_name) == ("Duelist", "Master at Arms")
        tree = pob.bridge.call("get_build_summary", {"slot": slot})["tree"]
        lesson = next(n for n in tree["ascendancyNodes"] if n["id"] == 635)
        assert lesson["name"] == "Redblade"
        assert "Grants Skill: Forge of the Molten One" in lesson["stats"]

    report = optimize_spirit_reservations(pob, slot=slot, weapon_set=3)
    assert {p.weapon_set: p.spirit_total for p in report.weapon_set_pools} == {
        1: 110,
        2: 140,
        3: 175,
    }
    assert report.capacity == 175
    swap = pob.audit_build(slot=slot).weapon_swap_audit
    assert {ws: stats.spirit_total for ws, stats in swap.stats_by_set.items()} == {
        1: 110,
        2: 140,
        3: 175,
    }
    common.save_pob_slot_snapshot(pob, slot)
    _check_cli_slot(slot, "Weapon 1 Set 3", "Withered Wand")
    _check_cli_slot(slot, "Weapon 2 Set 3", "Twig Focus")


@pytest.mark.parametrize("name", ["深渊巫妖", "深淵妖巫"], ids=["zh-CN", "zh-TW"])
def test_journey_1_0_abyssal_lich_umbral_well_native_bridge_and_tw_import(
    pob: BuildService,
    name: str,
) -> None:
    slot = "journey_lich"
    # Allocate the Lich start and its connected small node. The Abyssal Lich
    # variant of 26085 is Umbral Well, replacing Necromantic Conduit.
    nodes = [23710, 51142]
    bundle = {
        "roleInfo": {"role": {"class_name": name}},
        "talentTree": {"talent_tree": {"hashes": nodes}},
        "skills": {
            "skills": [
                {"baseType": gem} for gem in ("Arc", "Skeletal Frost Mage", "Skeletal Cleric")
            ]
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "BodyArmour",
                    "baseType": "Silk Robe",
                    "name": "Dusk Veil",
                    "frameType": 2,
                    "explicitMods": ["+100 to maximum Energy Shield"],
                }
            ]
        },
    }
    before = pob.load_build(wegame_bundle_to_pob2_xml(bundle)[0], slot=slot)
    nodes.append(26085)
    after = pob.load_build(wegame_bundle_to_pob2_xml(bundle)[0], slot=slot)
    assert (after.class_name, after.ascendancy_name) == ("Witch", "Abyssal Lich")
    assert before.total_dps > 0 and before.energy_shield > 0
    assert after.total_dps / before.total_dps == pytest.approx(1.10, abs=0.001)
    assert after.energy_shield == round(before.energy_shield * 1.15)
    for stat, source, value in (
        ("DamageGainAsCold", "Skeletal Frost Mage", 10),
        ("EnergyShield", "Skeletal Cleric", 15),
    ):
        mods = pob.explain_calc(stat, slot=slot).modifiers
        buffs = [m for m in mods if m.stat_name == stat and "Umbral Well" in m.source_label]
        assert [m.value for m in buffs] == [value]
        assert source in buffs[0].source_label


def test_journey_1_0_six_charm_slots_live_engine_and_fast_cli(pob: BuildService) -> None:
    slot = "journey_charms"
    charms = ("Silver", "Golden", "Ruby", "Topaz", "Sapphire", "Amethyst")
    spec = GuideBuildSpec(
        title="Six charms",
        class_name="Witch",
        skill_groups=_skills("Arc"),
        items=[
            GuideItemSpec(
                slot="Belt",
                name="Dusk Bind",
                base_type="Plate Belt",
                implicits=["Has 3 Charm Slots"],
            ),
            *[_item(f"Charm {i}", f"{name} Charm") for i, name in enumerate(charms, 1)],
        ],
    )
    root = ET.fromstring(synthesize_pob2_xml(spec))
    for charm in root.findall("Items/ItemSet/Slot")[1:]:
        charm.set("active", "true")
    config = root.find("Config/ConfigSet")
    ET.SubElement(config, "Input", name="conditionUsingCharm", boolean="true")
    ET.SubElement(config, "Input", name="customMods", string="+3 Charm Slots")
    pob.load_build(ET.tostring(root, encoding="unicode"), slot=slot)
    summary = pob.bridge.call("get_build_summary", {"slot": slot})
    assert summary["stats"]["CharmLimit"] == 6
    assert {i["slot"] for i in summary["items"] if i["active"]} == {
        f"Charm {n}" for n in range(1, 7)
    }
    # Topaz and Sapphire in slots 4 and 5 grant the same resistance as Ruby in slot 3.
    stats = summary["stats"]
    assert stats["LightningResist"] == stats["ColdResist"] == stats["FireResist"] == -25
    assert stats["ChaosResist"] == 18
    common.save_pob_slot_snapshot(pob, slot)
    for n in (4, 5, 6):
        _check_cli_slot(slot, f"Charm {n}", "Stone Charm")

    planner = json.loads(pob.export_build(slot, fmt="ggg_json"))
    pack = json.loads(pob.export_build(slot, fmt="ggg_build_pack"))
    for doc in (planner, pack["milestones"][-1]["build"]):
        pob.load_build(json.dumps(doc), slot="charm_copy")
        items = pob.inspect_build("charm_copy")["items"]
        assert {i["slot"]: i["baseName"] for i in items if i["type"] == "Charm"} == {
            f"Charm {i}": f"{name} Charm" for i, name in enumerate(charms, 1)
        }


def test_journey_1_0_conquerors_crafting_forgemarks_bloodmarks_and_desecrated_fracture(
    wiki: KnowledgeService,
) -> None:
    with ModPoolEngine(db_path=wiki.db.db_path) as engine:
        for name, kind, floor, cap in (
            ("Crimson Iron", OperatorKind.FORGEMARK, 1, 64),
            ("Sanguine Iron", OperatorKind.FORGEMARK, 35, None),
            ("Sovereign Iron", OperatorKind.FORGEMARK, 50, None),
            ("Crimson Copper", OperatorKind.UPGRADING_FORGEMARK, 1, 35),
        ):
            lever = engine.resolve_lever(name)
            op = engine.kernel.operator_for(lever)
            assert op.rule == parse_currency_rule(lever)
            assert (op.kind, op.min_mod_level, op.max_item_level) == (kind, floor, cap)
            assert op.rule.item_classes == ("Weapon", "Quiver")
            assert op.rule.chooses_modifier and op.rule.adds == op.rule.removes == 1

        blood = parse_currency_rule(engine.resolve_lever("Bloodvial of Komaki"))
        assert blood.kind == OperatorKind.BLOODMARK and blood.item_classes == ("Weapon",)
        assert blood.side == AffixSide.SUFFIX and blood.max_per_item == 1
        assert blood.chooses_modifier and blood.removes == blood.adds == 1
        jewel = parse_currency_rule(engine.resolve_lever("Potent Liquid Contempt"))
        assert jewel.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        assert jewel.guaranteed and jewel.adds_fractured
        assert jewel.item_classes == ("Basic Jewel",)
        assert jewel.item_bases == ("Ruby", "Emerald", "Sapphire", "Diamond")

        _check_fracture_odds(engine)


def _check_fracture_odds(engine: ModPoolEngine) -> None:
    ring = engine.resolve_base("Prismatic Ring")
    ordinary = [
        engine.resolve_target("Rings", query, 82)
        for query in (
            "T1 maximum Life",
            "T1 maximum Mana",
            "T1 Fire Resistance",
            "T1 Cold Resistance",
            "T1 Accuracy Rating",
        )
    ]
    desecrated = engine.resolve_target("Rings", "AbyssModRingAmanamuSuffixLifeLeechAmount", 82)
    for k in (4, 5):
        targets = [*ordinary[:k], desecrated]
        state = CraftingState(
            base=ring,
            ilvl=82,
            rarity=ItemRarity.RARE,
            mods=[CraftingMod.from_entry(t.matching_entries[0]) for t in targets],
        )
        assert state.mods[-1].is_desecrated
        solver = HypergraphSspSolver(
            engine,
            ring,
            82,
            want_specs=targets,
            flex_raw_groups=(),
            jackpots=(),
            price_book=PriceBook.build(),
            base_cost_ex=1.0,
            can_restart=True,
            use_fallback_prices=True,
            init_state=state,
        )
        fracture = solver._actions_rare_frac[0]
        outcomes, _, miss = solver._expand_action(solver.abstract_state(state), fracture)
        # HyperState[8] is the bit mask of targets locked by this fracture.
        assert miss == 0
        assert len(outcomes) == k
        assert {nxt[8]: p for nxt, p in outcomes} == {1 << i: 1 / k for i in range(k)}
        for mod in state.mods:
            direct = engine.evaluate_action(state, {mod.mod_id}, "Fracturing Orb")
            assert direct.hit_probability == (0 if mod.is_desecrated else 1 / k)


def test_journey_1_0_death_recap_hc_audit_and_item_fit_grading(pob: BuildService) -> None:
    slot = "journey_survival"
    pob.create_character("Ranger", level=85, slot=slot)
    common.save_pob_slot_snapshot(pob, slot)
    audit = pob_tools.poe2_pob_hc_audit(
        slot=slot,
        top_nodes=1,
        lang="en",
        death_recap=(
            "Damage source: Vaal Brute\nPrevious hit: 250 Cold\n"
            "Lethal hit: 4,320 Physical + 890 Chaos\nLethal: Corrupted Blood"
        ),
    )
    recap = audit["death_recap_analysis"]
    assert recap["source"] == "Vaal Brute"
    assert recap["lethal_types"] == ["physical", "chaos", "corrupted blood"]
    physical, chaos, blood = recap["layers"]
    assert physical["amount"] == 4320 > physical["max_hit"] > 0
    assert chaos["amount"] == 890 and chaos["resistance"] < 75
    assert blood["kind"] == "stored" and blood["corrupted_blood_cap"] > 0
    fixes = " ".join(recap["prioritized_fixes"])
    assert "Physical Max Hit" in fixes and "Chaos Resistance" in fixes
    assert "Corrupted Blood" in fixes and "overflowing Life" in fixes

    result = pob_tools.poe2_pob_eval_item(
        slot=slot,
        equip_slot="Ring 1",
        item_text=(
            "Rarity: RARE\nDoom Circle\nPrismatic Ring\nItem Level: 82\nImplicits: 0\n"
            "+120 to maximum Life\n+35% to Fire Resistance\n+25% to Chaos Resistance"
        ),
    )
    assert result["equipment_slot"] == "Ring 1"
    assert result["life_delta"] > 0 and result["chaos_max_hit_delta"] > 0
    fit = result["item_fit"]
    assert fit["verdict"] == "upgrade" and fit["primary_driver"] == "EHP"
    assert (fit["prefix_count"], fit["suffix_count"]) == (1, 2)
    assert (fit["open_prefixes"], fit["open_suffixes"]) == (2, 1)
    assert [(mod["affix_side"], mod["display_tier"]) for mod in fit["mods"]] == [
        ("prefix", 1),
        ("suffix", 3),
        ("suffix", 1),
    ]


def test_journey_1_0_filter_studio_all_10_classes_and_bilingual_parity(
    wiki: KnowledgeService,
) -> None:
    classes = {c.name: c for c in wiki.list_classes()}
    assert set(classes) == {
        "Shadow",
        "Duelist",
        "Witch",
        "Ranger",
        "Huntress",
        "Warrior",
        "Sorceress",
        "Mercenary",
        "Monk",
        "Druid",
    }
    generator = FilterGenerator()
    priority = {
        "Shadow": {"Assassin", "Infiltrator"},
        "Duelist": {"Knight", "Master at Arms"},
    }
    for cls in classes.values():
        choices = priority.get(cls.name, {cls.ascendancies[0].name})
        for asc in sorted(choices):
            spec = GuideBuildSpec(title=asc, class_name=cls.name, ascendancy_name=asc)
            context = extract_build_filter_context_from_xml(synthesize_pob2_xml(spec))
            assert (context.class_name, context.ascendancy_name) == (cls.name, asc)
            compiled = generator.generate(build_context=context, use_live_economy=False)
            assert compiled.patch == "1.0.0"
            assert compiled.validation.valid, compiled.validation.diagnostics
            assert f"Build Priority ({asc}" in compiled.filter_text
            if cls.name == "Shadow":
                assert 'Class == "Daggers" "Traps"' in compiled.filter_text
            if cls.name == "Duelist":
                assert '"One Hand Swords" "Targes"' in compiled.filter_text
                assert '"Two Hand Swords"' in compiled.filter_text

    assert wiki.inspect_ascendancy("The Knight").primary.name == "Knight"
    for en, cn, tw, cls_name in (
        ("Knight", "断罪骁骑", "斷罪驍騎", "Duelist"),
        ("Master at Arms", "万兵之主", "萬兵之主", "Duelist"),
        ("Assassin", "刺客", "刺客", "Shadow"),
        ("Infiltrator", "潜伏者", "潛伏者", "Shadow"),
        ("Spirit Walker", "灵魂行者", "魂靈行者", "Huntress"),
        ("Abyssal Lich", "深渊巫妖", "深淵妖巫", "Witch"),
    ):
        for locale, label in (("en", en), ("zh-CN", cn), ("zh-TW", tw)):
            assert resolve_entity(en, category="ascendancy", target_locale=locale) == label
            assert resolve_entity(label, category="ascendancy") == en
            detail = wiki.inspect_ascendancy(label).primary
            assert (detail.name, detail.class_name) == (en, cls_name)

    report = wiki.verify_mechanics()
    assert report.checked_cards >= 90
    assert report.conflict_count == 0, report.conflicts
    assert report.verified_count + report.static_only_count == report.checked_cards
