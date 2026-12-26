# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for PoE2 1.0.0 PoB2-decoupled gamedata sync, standalone tree JSON, and patch deltas."""

from __future__ import annotations

import base64
import gzip
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, REPO_ROOT

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_gamedata  # noqa: E402
from gamedata.tree_parsers import resolve_passive_tree_source  # noqa: E402


def _make_ee2_icon_url(dds_path: str, leaf: str) -> str:
    payload = json.dumps([25, 14, {"f": dds_path, "w": 2, "h": 2, "scale": 1, "realm": "poe2"}])
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"https://web.poecdn.com/gen/image/{encoded}/deadbeef/{leaf}.png"


def _write_synthetic_0_5_pob_and_1_0_upstreams(
    root: Path,
    *,
    include_repoe_uniques: bool = True,
    include_pob_1_0_tree: bool = False,
    include_patch_deltas: bool = True,
) -> tuple[Path, Path, Path, Path]:
    """Create a realistic Day-0 fixture: 1.0 RePoE2 + EE2 paired against a 0.5.5 PoB2 dir."""
    cache_dir = root / "cache"
    repoe_dir = cache_dir / "repoe"
    ee2_dir = cache_dir / "ee2"
    pob_src_dir = root / "pob2_src"
    pob_data_dir = pob_src_dir / "Data"
    bundled_dir = root / "bundled"

    for d in (
        repoe_dir,
        ee2_dir / "en",
        ee2_dir / "zh-CN",
        pob_data_dir / "Skills",
        pob_data_dir / "Uniques",
        pob_src_dir / "TreeData" / "0_5",
        bundled_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    # 1. RePoE2 1.0 base_items: split shield classes + Swords/Daggers/Traps + legacy Shield + Alloy
    base_items = {
        "Metadata/Items/Armours/Shields/TowerShield1": {
            "name": "Colossal Tower Shield",
            "item_class": "Tower Shields",
            "drop_level": 78,
            "release_state": "released",
            "tags": ["str_armour", "shield", "armour", "default"],
            "implicits": [],
            "properties": {"block": 26},
        },
        "Metadata/Items/Armours/Shields/CrestShield1": {
            "name": "Omen Crest Shield",
            "item_class": "Crest Shields",
            "drop_level": 75,
            "release_state": "released",
            "tags": ["str_int_armour", "shield", "armour", "default"],
            "implicits": [],
            "properties": {"block": 25},
        },
        "Metadata/Items/Armours/Shields/Targe1": {
            "name": "Iron Targe",
            "item_class": "Targes",
            "drop_level": 12,
            "release_state": "released",
            "tags": ["str_dex_armour", "shield", "armour", "default"],
            "implicits": ["ImplicitTargeParry1"],
            "properties": {"block": 24},
        },
        "Metadata/Items/Armours/Shields/LegacyShield1": {
            "name": "Splintered Tower Shield",
            "item_class": "Shield",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["str_armour", "shield", "armour", "default"],
            "implicits": [],
            "properties": {"block": 25},
        },
        "Metadata/Items/Weapons/TwoHandWeapons/Traps/Trap1": {
            "name": "Shrapnel Trap",
            "item_class": "Traps",
            "drop_level": 10,
            "release_state": "released",
            "tags": ["trap", "twohand", "default"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/Weapons/OneHandWeapons/OneHandSwords/Sword1": {
            "name": "Broadsword",
            "item_class": "One Hand Swords",
            "drop_level": 6,
            "release_state": "released",
            "tags": ["sword", "one_hand_weapon", "weapon", "default"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/Weapons/TwoHandWeapons/TwoHandSwords/Greatsword1": {
            "name": "Blessed Claymore",
            "item_class": "Two Hand Swords",
            "drop_level": 11,
            "release_state": "released",
            "tags": ["sword", "two_hand_weapon", "weapon", "default"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/Weapons/OneHandWeapons/Daggers/Dagger1": {
            "name": "Glass Shank",
            "item_class": "Daggers",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["dagger", "one_hand_weapon", "weapon", "default"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/SoulCores/RuneLiberation": {
            "name": "Rune of Liberation",
            "item_class": "SoulCore",
            "drop_level": 50,
            "release_state": "released",
            "tags": ["rune", "default"],
            "implicits": [],
            "properties": {"description": "Grants immunity to hindered movement."},
            "visual_identity": {"dds_file": "Art/2DItems/SoulCores/RuneLiberation.dds"},
        },
        "Metadata/Items/SoulCores/SoulCoreQuipolatl": {
            "name": "Soul Core of Quipolatl",
            "item_class": "SoulCore",
            "drop_level": 60,
            "release_state": "released",
            "tags": ["soul_core", "default"],
            "implicits": [],
            "properties": {"description": "Limited to: 1. 5% increased Skill Speed."},
        },
        "Metadata/Items/SoulCores/AncientConquest": {
            "name": "Ancient Rune of Conquest",
            "item_class": "SoulCore",
            "drop_level": 75,
            "release_state": "released",
            "tags": ["rune", "ancient_augment", "default"],
            "implicits": [],
            "properties": {
                "description": (
                    "Limit: 1 Ancient Augment. Socket-Bound. Cannot be retrieved or replaced."
                )
            },
        },
        "Metadata/Items/SoulCores/UnusedDntAug": {
            "name": "[DNT-Unused] Old Rune",
            "item_class": "SoulCore",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/Currency/CurrencyVerisiumAlloy10": {
            "name": "Aetheric Alloy",
            "item_class": "StackableCurrency",
            "drop_level": 65,
            "release_state": "released",
            "tags": ["currency", "alloy", "default"],
            "implicits": [],
            "properties": {
                "description": (
                    "Removes a random modifier from a Rare item and augments it with a guaranteed "
                    "1.0 Alloy modifier."
                )
            },
        },
        "Metadata/Items/Currency/CurrencyAddModToRare": {
            "name": "Exalted Orb",
            "item_class": "StackableCurrency",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["currency"],
            "implicits": [],
            "properties": {"description": "Augments a Rare item with a new modifier"},
        },
    }
    (repoe_dir / "base_items.min.json").write_text(json.dumps(base_items), encoding="utf-8")

    (repoe_dir / "mods.min.json").write_text(
        json.dumps(
            {
                "ImplicitTargeParry1": {
                    "name": "Parrying",
                    "type": "GrantedSkillParry",
                    "generation_type": "implicit",
                    "required_level": 1,
                    "groups": ["GrantedSkill"],
                    "text": "Grants Skill: [Parry]",
                    "stats": [],
                },
                "LocalAddedPhysicalDamage1": {
                    "name": "Heavy",
                    "type": "LocalAddedPhysicalDamage",
                    "generation_type": "prefix",
                    "required_level": 1,
                    "groups": ["PhysicalDamage"],
                    "text": "Adds 1 to 2 Physical Damage",
                    "stats": [],
                },
            }
        ),
        encoding="utf-8",
    )

    (repoe_dir / "keywords.min.json").write_text(
        json.dumps({"Trap": {"term": "Trap", "definition": "Deploys a [Trap] device."}}),
        encoding="utf-8",
    )

    (repoe_dir / "augments.min.json").write_text(
        json.dumps(
            {
                "Metadata/Items/SoulCores/RuneLiberation": {
                    "name": "Rune of Liberation",
                    "type_name": "[Rune|Rune]",
                    "required_level": 50,
                    "categories": {
                        "Boots": {"stat_text": ["10% increased [MovementSpeed|Movement Speed]"]},
                        "Targe": {"stat_text": ["+15% to Parry Stun Buildup"]},
                    },
                },
                "Metadata/Items/SoulCores/SoulCoreQuipolatl": {
                    "name": "Soul Core of Quipolatl",
                    "type_name": "[SoulCore|Soul Core]",
                    "required_level": 60,
                    "categories": {
                        "Martial Weapon": {"stat_text": ["5% increased Attack Speed"]},
                    },
                },
                "Metadata/Items/SoulCores/AncientConquest": {
                    "name": "Ancient Rune of Conquest",
                    "type_name": "[Rune|Rune]",
                    "required_level": 75,
                    "categories": {
                        "One Hand Sword": {"stat_text": ["+20% to Critical Damage Bonus"]},
                    },
                },
                "Metadata/Items/SoulCores/UnusedDntAug": {
                    "name": "[DNT-Unused] Old Rune",
                    "type_name": "[Rune|Rune]",
                    "required_level": 1,
                    "categories": {},
                },
            }
        ),
        encoding="utf-8",
    )

    # 2. RePoE2 1.0 skill_gems: 0.5.5 Lightning Arrow + new 1.0 Trap/Sword/Support/Lineage gems
    skill_gems = {
        "Metadata/Items/Gems/SkillGemLightningArrow": {
            "color": "g",
            "crafting_level": 1,
            "gem_type": "active",
            "base_item": {"display_name": "Lightning Arrow", "release_state": "released"},
            "recommended_supports": [],
        },
        "Metadata/Items/Gem/SkillGemBladeTrap": {
            "color": "g",
            "crafting_level": 5,
            "crafting_types": ["Trap"],
            "gem_type": "active",
            "grants_skills": ["BladeTrapPlayer"],
            "icon_dds_file": "Art/2DArt/SkillIcons/4k/BladeTrap.dds",
            "requirement_weights": {"strength": 0, "dexterity": 100, "intelligence": 0},
            "tags": ["attack", "trap", "physical"],
            "description": "Throws a [Trap] that unleashes spinning blades.",
            "base_item": {"display_name": "Blade Trap", "release_state": "released"},
            "recommended_supports": ["Metadata/Items/Gem/SupportGemTrapMasteryTwo"],
        },
        # RePoE2-only 1.0 Sword skill NOT even in EE2 yet (Day-0 RePoE2 lead)
        "Metadata/Items/Gem/SkillGemTempestSlash": {
            "color": "r",
            "crafting_level": 7,
            "crafting_types": ["Sword"],
            "gem_type": "active",
            "grants_skills": ["TempestSlashPlayer"],
            "icon_dds_file": "Art/2DArt/SkillIcons/4k/TempestSlash.dds",
            "requirement_weights": {"strength": 50, "dexterity": 50, "intelligence": 0},
            "tags": ["attack", "melee", "sword", "lightning"],
            "description": "Cleaves enemies with a charged sword arc.",
            "base_item": {"display_name": "Tempest Slash", "release_state": "released"},
            "recommended_supports": [],
        },
        "Metadata/Items/Gem/SupportGemTrapMasteryTwo": {
            "color": "g",
            "crafting_level": 2,
            "gem_type": "support",
            "support_text": "Supports [Trap] Skills. Supported Skills trigger 20% faster.",
            "tags": ["support", "trap"],
            "base_item": {"display_name": "Trap Mastery II", "release_state": "released"},
        },
        "Metadata/Items/Gem/SupportGemKalandrasSnare": {
            "color": "b",
            "crafting_level": 0,
            "gem_type": "support",
            "is_lineage": True,
            "support_text": "Supports [Trap] Skills, causing them to trigger an additional time.",
            "tags": ["support", "lineage", "trap"],
            "base_item": {"display_name": "Kalandra's Snare", "release_state": "released"},
        },
        "Metadata/Items/Gems/SkillGemUnknown1": {
            "color": "w",
            "crafting_level": 1,
            "gem_type": "active",
            "base_item": {"display_name": "Coming Soon", "release_state": "released"},
        },
    }
    (repoe_dir / "skill_gems.min.json").write_text(json.dumps(skill_gems), encoding="utf-8")

    if include_repoe_uniques:
        (repoe_dir / "uniques.min.json").write_text(
            json.dumps(
                {
                    "UniqueFangOfInfiltrator": {
                        "name": "Fang of the Infiltrator",
                        "base_type": "Glass Shank",
                        "release_state": "released",
                        "required_level": 24,
                        "explicits": [
                            "120% increased Physical Damage",
                            "+2% to Critical Hit Chance with Dagger Skills",
                        ],
                        "drop_source": "Conquerors of Wraeclast Core Drop",
                        "visual_identity": {
                            "dds_file": "Art/2DItems/Weapons/Daggers/Uniques/FangInfiltrator.dds"
                        },
                    }
                }
            ),
            encoding="utf-8",
        )

    # 3. EE2 1.0 items.ndjson (EN + ZH-CN): new 1.0 Unique, EE2-only Gem, and placeholders
    aegis_icon = _make_ee2_icon_url(
        "Art/2DItems/Armours/Shields/Uniques/AegisOfWraeclast.dds", "AegisOfWraeclast"
    )
    shadow_step_icon = _make_ee2_icon_url(
        "Art/2DArt/SkillIcons/4k/ShadowStep.dds", "ShadowStep"
    )
    ee2_en_rows = [
        *(
            {"name": nm, "refName": nm, "namespace": "ITEM"}
            for nm in (
                "Colossal Tower Shield",
                "Omen Crest Shield",
                "Iron Targe",
                "Splintered Tower Shield",
                "Shrapnel Trap",
                "Broadsword",
                "Blessed Claymore",
                "Glass Shank",
                "Rune of Liberation",
                "Soul Core of Quipolatl",
                "Ancient Rune of Conquest",
                "Exalted Orb",
            )
        ),
        {
            "name": "Lightning Arrow",
            "refName": "Lightning Arrow",
            "namespace": "GEM",
            "craftable": {"category": "Active Skill Gem"},
        },
        {
            "name": "Blade Trap",
            "refName": "Blade Trap",
            "namespace": "GEM",
            "craftable": {"category": "Active Skill Gem"},
        },
        {
            "name": "Trap Mastery II",
            "refName": "Trap Mastery II",
            "namespace": "GEM",
            "craftable": {"category": "Support Skill Gem"},
        },
        # EE2-only 1.0 Gem (absent from both 0.5.5 PoB2 and RePoE2 skill_gems.min.json)
        {
            "name": "Shadow Step",
            "refName": "Shadow Step",
            "namespace": "GEM",
            "icon": shadow_step_icon,
            "tags": ["travel", "dagger"],
            "craftable": {"category": "Active Skill Gem"},
        },
        # Existing 0.5.5 PoB2 Unique
        {
            "name": "Headhunter",
            "refName": "Headhunter",
            "namespace": "UNIQUE",
            "unique": {"base": "Heavy Belt"},
        },
        # Brand-new 1.0 EE2 Unique (with Runemastered duplicate to verify canonical base priority)
        {
            "name": "Aegis of Wraeclast",
            "refName": "Aegis of Wraeclast",
            "namespace": "UNIQUE",
            "unique": {"base": "Runemastered Iron Targe"},
            "icon": aegis_icon,
            "tags": ["str_dex_armour", "runeforged"],
        },
        {
            "name": "Aegis of Wraeclast",
            "refName": "Aegis of Wraeclast",
            "namespace": "UNIQUE",
            "unique": {"base": "Iron Targe"},
            "icon": aegis_icon,
            "tags": ["str_dex_armour"],
        },
        # Placeholders that must be ignored
        {
            "name": "INCOMPLETE",
            "refName": "INCOMPLETE",
            "namespace": "UNIQUE",
            "unique": {"base": "Glass Shank"},
        },
        {
            "name": "",
            "refName": "",
            "namespace": "UNIQUE",
            "unique": {"base": "Glass Shank"},
        },
    ]
    (ee2_dir / "en" / "items.ndjson").write_text(
        "\n".join(json.dumps(r) for r in ee2_en_rows) + "\n",
        encoding="utf-8",
    )
    ee2_zh_rows = [
        {"name": "瓦尔克拉斯之盾", "refName": "Aegis of Wraeclast", "namespace": "UNIQUE"},
        {"name": "暗影步", "refName": "Shadow Step", "namespace": "GEM"},
        {"name": "利刃陷阱", "refName": "Blade Trap", "namespace": "GEM"},
    ]
    (ee2_dir / "zh-CN" / "items.ndjson").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in ee2_zh_rows) + "\n",
        encoding="utf-8",
    )
    (ee2_dir / "remnants.json").write_text(
        json.dumps(
            {
                "recipes": {"Sun|2|2": [0]},
                "rewards": [{"id": "2SlotReward", "refReward": "Exalted Orb", "count": 2}],
            }
        ),
        encoding="utf-8",
    )

    # 4. Stale 0.5.5 PoB2 data dir (ONLY Lightning Arrow, Headhunter, and TreeData/0_5!)
    (pob_data_dir / "Gems.lua").write_text(
        (
            "return {\n"
            '\t["Metadata/Items/Gems/SkillGemLightningArrow"] = {\n'
            '\t\tname = "Lightning Arrow",\n'
            '\t\tbaseTypeName = "Lightning Arrow",\n'
            '\t\tgemType = "Skill",\n'
            '\t\tgrantedEffectId = "LightningArrowPlayer",\n'
            "\t\ttags = { attack = true, lightning = true },\n"
            "\t\treqDex = 100,\n"
            "\t},\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    (pob_data_dir / "Skills" / "act_dex.lua").write_text(
        (
            '\nskills["LightningArrowPlayer"] = {\n'
            '\tname = "Lightning Arrow",\n'
            '\tdescription = "Fires a charged arrow.",\n'
            "\tcastTime = 1.0,\n"
            "\tskillTypes = { [SkillType.Attack] = true },\n"
            "\tlevels = {\n"
            "\t\t[1] = { levelRequirement = 1, Mana = 6, critChance = 5 },\n"
            "\t},\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    (pob_data_dir / "Uniques" / "belt.lua").write_text(
        "return {\n[[\nHeadhunter\nHeavy Belt\nImplicits: 0\n+40 to Strength\n]],\n}\n",
        encoding="utf-8",
    )

    tree_0_5 = {
        "classes": [
            {
                "name": "Ranger",
                "ascendancies": [{"id": "Deadeye", "name": "Deadeye"}],
            }
        ],
        "nodes": {
            "52": {
                "skill": 52,
                "name": "Zealot's Oath",
                "isKeystone": True,
                "stats": ["Excess Life Recovery from Regeneration is applied to Energy Shield"],
                "connections": [{"id": 55, "orbit": 0}],
            },
            "55": {
                "skill": 55,
                "name": "Fast Acting Toxins",
                "isNotable": True,
                "stats": ["Damaging Ailments deal damage 12% faster"],
                "recipe": ["Paranoia", "Greed", "Isolation"],
                "connections": [{"id": 52, "orbit": 0}],
            },
        },
    }
    (pob_src_dir / "TreeData" / "0_5" / "tree.json").write_text(
        json.dumps(tree_0_5), encoding="utf-8"
    )

    if include_pob_1_0_tree:
        t10_dir = pob_src_dir / "TreeData" / "1_0"
        t10_dir.mkdir(parents=True, exist_ok=True)
        (t10_dir / "tree.json").write_text(
            json.dumps(_make_standalone_1_0_tree_payload(source_marker="pob2_upstream")),
            encoding="utf-8",
        )

    # 5. Bundled weights, overrides, mechanics_facts, zh_localization, and patch_1_0_deltas
    with gzip.open(bundled_dir / "modsview_weights.json.gz", "wt", encoding="utf-8") as gz:
        json.dump(
            {
                "classes": {
                    "One_Hand_Swords": {
                        "has_measured_normal_weights": True,
                        "pools": {
                            "normal": [
                                {
                                    "mod_id": "LocalAddedPhysicalDamage1",
                                    "gen_type_id": 1,
                                    "level": 1,
                                    "drop_chance": 1000,
                                }
                            ]
                        },
                    }
                }
            },
            gz,
        )
    (bundled_dir / "weights_overrides.json").write_text(
        json.dumps(
            {
                "defaults": {
                    "desecrated_unomen_weight": 500,
                    "corrupted_implicit_weight": 100,
                    "unmeasured_normal_pool_weight": 1000,
                },
                "removed_levers_in_patch": ["Vision Rune"],
            }
        ),
        encoding="utf-8",
    )
    (bundled_dir / "mechanics_facts.json").write_text(
        json.dumps(
            [
                {
                    "slug": "test-fact",
                    "title": "Test Fact",
                    "category": "combat",
                    "tags": ["test"],
                    "poe1_or_stale_trap": "old rule",
                    "poe2_live_rule": "live rule",
                    "formula_expr": None,
                    "source_ref": "https://pathofexile2.com/community/post/683",
                    "patch_verified": POE2_PATCH,
                }
            ]
        ),
        encoding="utf-8",
    )
    with gzip.open(bundled_dir / "zh_localization.json.gz", "wt", encoding="utf-8") as gz:
        json.dump(
            {
                "build_names": {"skill": {"Lightning Arrow": "闪电箭"}},
                "entity_aliases": [["skill", "Lightning Arrow", "zh-CN", "闪电箭"]],
                "item_modifiers": {},
            },
            gz,
        )
    if include_patch_deltas:
        (bundled_dir / "patch_1_0_deltas.json").write_text(
            json.dumps(
                {
                    "patch": "1.0.0",
                    "source_url": "https://pathofexile2.com/community/post/683",
                    "entries": [
                        {
                            "id": "support_gem:surprise_attack",
                            "entity_type": "support_gem",
                            "name": "Surprise Attack",
                            "aliases": ["Blind I", "奇袭辅助"],
                            "change_type": "renamed",
                            "renamed_from": "Blind I",
                            "summary": "Renamed from Blind I in PoE2 1.0.0.",
                            "details": ["Previously Blind I; reworked blind interaction."],
                            "pob2_0_5_status": "modeled_by_overlay",
                            "source_section": "Support Gem Changes",
                        },
                        {
                            "id": "keystone:withering_disintegration",
                            "entity_type": "keystone",
                            "name": "Withering Disintegration",
                            "aliases": ["凋零崩解"],
                            "change_type": "added",
                            "renamed_from": None,
                            "summary": (
                                "New 1.0 Keystone converting Withered to Chaos Hit damage taken."
                            ),
                            "details": [
                                "Withered increases Chaos Hit damage taken; cannot deal DoT."
                            ],
                            "pob2_0_5_status": "missing_in_0_5",
                            "source_section": "Passive Skill Tree",
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    return repoe_dir, ee2_dir, pob_data_dir, bundled_dir


def _make_standalone_1_0_tree_payload(*, source_marker: str = "standalone_1_0") -> dict:
    """Build a synthetic PoE2 1.0 standalone passive tree with Duelist, Shadow & all 6 Keystones."""
    return {
        "tree_version": "1_0",
        "classes": [
            {
                "name": "Duelist",
                "integerId": 7,
                "ascendancies": [
                    {"id": "Duelist1", "name": "The Knight"},
                    {"id": "Duelist2", "name": "The Master at Arms"},
                ],
            },
            {
                "name": "Shadow",
                "integerId": 8,
                "ascendancies": [
                    {"id": "Shadow1", "name": "The Assassin"},
                    {"id": "Shadow2", "name": "The Infiltrator"},
                ],
            },
        ],
        "nodes": {
            "root": {"out": ["1000"]},
            "1000": {
                "skill": 1000,
                "name": "Duelist",
                "classesStart": ["Duelist"],
                "out": ["1001"],
            },
            "1001": {
                "skill": 1001,
                "name": "Chivalric Vow",
                "isNotable": True,
                "ascendancyName": "The Knight",
                "stats": [f"+25% to Block Chance with Targes ({source_marker})"],
                "in": ["1000"],
                "out": ["1002"],
            },
            "1002": {
                "skill": 1002,
                "name": "Arsenal Mastery",
                "isNotable": True,
                "ascendancyName": "The Master at Arms",
                "stats": ["30% increased Attack Damage with Swords"],
                "in": ["1001"],
            },
            "2001": {
                "skill": 2001,
                "name": "Lethal Ambush",
                "isNotable": True,
                "ascendancyName": "The Assassin",
                "stats": ["+2% to Critical Hit Chance with Daggers"],
                "connections": [{"id": 2002}],
            },
            "2002": {
                "skill": 2002,
                "name": "Sabotage Network",
                "isNotable": True,
                "ascendancyName": "The Infiltrator",
                "stats": ["+2 to maximum number of Deployed Traps"],
                "connections": [{"id": 2001}],
            },
            "3001": {
                "skill": 3001,
                "name": "Emergency Aid",
                "isKeystone": True,
                "stats": ["Life Flasks apply instantly while on Low Life"],
                "flavourText": ["No hesitation in the breach."],
            },
            "3002": {
                "skill": 3002,
                "name": "Trarthan Ingenuity",
                "isKeystone": True,
                "stats": ["Traps trigger an additional time with reduced area"],
            },
            "3003": {
                "skill": 3003,
                "name": "Arcane Archery",
                "isKeystone": True,
                "stats": ["Modifiers to Spell Damage also apply to Bow Attacks"],
            },
            "3004": {
                "skill": 3004,
                "name": "Withering Disintegration",
                "isKeystone": True,
                "stats": ["Withered increases Chaos Hit Damage taken instead of DoT"],
            },
            "3005": {
                "skill": 3005,
                "name": "Indomitable Will",
                "isKeystone": True,
                "stats": ["Maximum Fortification is doubled"],
            },
            "3006": {
                "skill": 3006,
                "name": "Embrace the Night",
                "isKeystone": True,
                "stats": ["Shroud effects grant additional Chaos Damage"],
            },
            "4001": {
                "skill": 4001,
                "name": "Precision Trigger",
                "isNotable": True,
                "stats": ["20% increased Trap Throwing Speed"],
                "recipe": ["Guilt", "Greed", "Envy"],
            },
            "5001": {
                "skill": 5001,
                "name": "Dexterity",
                "stats": ["+5 to Dexterity"],
            },
        },
    }


def test_decoupled_1_0_sync_gems_bases_augments_uniques_tree_and_deltas(tmp_path: Path) -> None:
    repoe_dir, ee2_dir, pob_data_dir, bundled_dir = _write_synthetic_0_5_pob_and_1_0_upstreams(
        tmp_path
    )
    standalone_tree = tmp_path / "tree_1_0.json"
    standalone_tree.write_text(
        json.dumps(_make_standalone_1_0_tree_payload()), encoding="utf-8"
    )
    out_db = tmp_path / "poe2_1_0_decoupled.sqlite"

    counts = sync_gamedata.build_database(
        repoe_dir,
        ee2_dir,
        pob_data_dir,
        bundled_dir,
        out_db,
        tree_json=standalone_tree,
    )

    assert out_db.is_file()
    assert counts["pob2_tree_version"] == "0_5"
    assert counts["tree_source"] == "standalone_json:tree_1_0.json"
    assert counts["tree_version"] == "1_0"
    assert counts["gems_repoe2_supplemented_count"] == "5"
    assert counts["uniques_ee2_supplemented_count"] == "2"
    assert counts["patch_1_0_deltas_count"] == "2"
    assert int(counts["passive_nodes_count"]) == 13

    conn = sqlite3.connect(out_db)
    conn.row_factory = sqlite3.Row
    try:
        # 1. Brand-new 1.0 Gems (RePoE2 active, RePoE2-only Sword, Support, Lineage, EE2-only)
        gems = {
            r["name"]: dict(r)
            for r in conn.execute("SELECT * FROM gems WHERE is_live_poe2 = 1")
        }
        assert {
            "Lightning Arrow",
            "Blade Trap",
            "Tempest Slash",
            "Trap Mastery II",
            "Kalandra's Snare",
            "Shadow Step",
        } == set(gems.keys())
        assert "Coming Soon" not in gems

        bt = gems["Blade Trap"]
        assert bt["gem_kind"] == "active"
        assert bt["uncut_gem_tier"] == 5
        assert bt["support_tier"] is None
        assert bt["required_level"] == 14
        assert bt["req_dex"] > 0
        assert bt["art_leaf"] == "BladeTrap"
        assert "trap" in json.loads(bt["tags_json"])
        assert "Throws a Trap" in (bt["description"] or "")

        ts = gems["Tempest Slash"]
        assert ts["gem_kind"] == "active"
        assert ts["uncut_gem_tier"] == 7
        assert ts["required_level"] == 22
        assert ts["req_str"] > 0 and ts["req_dex"] > 0

        tm = gems["Trap Mastery II"]
        assert tm["gem_kind"] == "support"
        assert tm["support_tier"] == 2
        assert tm["required_level"] == 25
        assert "Supports Trap Skills" in (tm["description"] or "")

        ks = gems["Kalandra's Snare"]
        assert ks["gem_kind"] == "lineage_support"
        assert ks["max_copies_per_char"] == 1
        assert ks["required_level"] == 65

        ss = gems["Shadow Step"]
        assert ss["gem_kind"] == "active"
        assert ss["id"] == "ee2:gem:shadow_step"
        assert ss["art_leaf"] == "ShadowStep"

        # 2. 1.0 Base Items (Tower Shields, Crest Shields, Targes, Traps, Swords, Daggers + legacy)
        bases = {
            r["name"]: dict(r)
            for r in conn.execute("SELECT * FROM base_items WHERE is_live_poe2 = 1")
        }
        expected_slugs = {
            "Colossal Tower Shield": "Shields_str",
            "Omen Crest Shield": "Shields_str_int",
            "Iron Targe": "Shields_str_dex",
            "Splintered Tower Shield": "Shields_str",
            "Shrapnel Trap": "Traps",
            "Broadsword": "One_Hand_Swords",
            "Blessed Claymore": "Two_Hand_Swords",
            "Glass Shank": "Daggers",
        }
        for bname, expected_slug in expected_slugs.items():
            assert bname in bases, f"Missing live 1.0 base: {bname}"
            assert bases[bname]["poe2db_slug"] == expected_slug

        # 3. 1.0 Augments & Alloys without PoB2 ModRunes.lua
        augs = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM augments")}
        assert "[DNT-Unused] Old Rune" not in augs
        assert augs["Rune of Liberation"]["is_live_poe2"] == 1
        assert augs["Soul Core of Quipolatl"]["limit_count"] == 1
        assert augs["Ancient Rune of Conquest"]["limit_id"] == "AncientAugment"
        assert augs["Ancient Rune of Conquest"]["is_ancient_augment"] == 1
        assert augs["Ancient Rune of Conquest"]["is_socket_bound"] == 1

        levers = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM crafting_levers")}
        assert levers["Aetheric Alloy"]["category"] == "alloy"
        assert levers["Aetheric Alloy"]["is_active_drop_in_patch"] == 1

        # 4. 1.0 Uniques (EE2-only + RePoE2 uniques.min.json + existing PoB2 Headhunter)
        uniques = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM uniques")}
        assert set(uniques.keys()) == {
            "Headhunter",
            "Aegis of Wraeclast",
            "Fang of the Infiltrator",
        }
        aegis = uniques["Aegis of Wraeclast"]
        assert aegis["base_type"] == "Iron Targe"
        assert aegis["slot_category"] == "shield"
        assert aegis["req_level"] == 12
        assert aegis["art_leaf"] == "AegisOfWraeclast"
        assert aegis["dds_file"] == "2DItems/Armours/Shields/Uniques/AegisOfWraeclast"
        assert aegis["is_live_poe2"] == 1

        fang = uniques["Fang of the Infiltrator"]
        assert fang["base_type"] == "Glass Shank"
        assert fang["slot_category"] == "dagger"
        assert fang["drop_source"] == "Conquerors of Wraeclast Core Drop"
        assert "+2% to Critical Hit Chance with Dagger Skills" in json.loads(fang["explicits_json"])

        # 5. Standalone 1.0 Passive Tree Nodes + Anoints
        pnodes = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM passive_nodes")}
        assert pnodes["Chivalric Vow"]["class_name"] == "Duelist"
        assert pnodes["Chivalric Vow"]["ascendancy_name"] == "The Knight"
        assert pnodes["Arsenal Mastery"]["class_name"] == "Duelist"
        assert pnodes["Arsenal Mastery"]["ascendancy_name"] == "The Master at Arms"
        assert pnodes["Lethal Ambush"]["class_name"] == "Shadow"
        assert pnodes["Lethal Ambush"]["ascendancy_name"] == "The Assassin"
        assert pnodes["Sabotage Network"]["class_name"] == "Shadow"
        assert pnodes["Sabotage Network"]["ascendancy_name"] == "The Infiltrator"
        for ks_name in (
            "Emergency Aid",
            "Trarthan Ingenuity",
            "Arcane Archery",
            "Withering Disintegration",
            "Indomitable Will",
            "Embrace the Night",
        ):
            assert pnodes[ks_name]["is_keystone"] == 1
            assert pnodes[ks_name]["node_type"] == "keystone"
            assert pnodes[ks_name]["tree_version"] == "1_0"

        anoints = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM anoints")}
        assert "Precision Trigger" in anoints
        assert anoints["Precision Trigger"]["recipe_key"] == "guilt|greed|envy"

        deltas = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM patch_1_0_deltas")}
        assert set(deltas.keys()) == {
            "support_gem:surprise_attack",
            "keystone:withering_disintegration",
        }
        assert deltas["support_gem:surprise_attack"]["renamed_from"] == "Blind I"

        # 7. FTS5 & CJK FTS5 search verification across ALL new 1.0 entities
        for query, expected_doc_type, expected_title in (
            ("Blade Trap", "gem", "Blade Trap"),
            ("Tempest Slash", "gem", "Tempest Slash"),
            ("Shadow Step", "gem", "Shadow Step"),
            ("Aegis Wraeclast", "unique", "Aegis of Wraeclast"),
            ("Fang Infiltrator", "unique", "Fang of the Infiltrator"),
            ("Iron Targe", "base_item", "Iron Targe"),
            ("Trarthan Ingenuity", "passive_node", "Trarthan Ingenuity"),
            ("Chivalric Vow Duelist", "passive_node", "Chivalric Vow"),
            ("Sabotage Infiltrator", "passive_node", "Sabotage Network"),
            ("Surprise Attack Blind", "patch_delta", "Surprise Attack"),
        ):
            hits = conn.execute(
                "SELECT doc_type, title FROM knowledge_fts WHERE knowledge_fts MATCH ?",
                (query,),
            ).fetchall()
            assert any(
                h["doc_type"] == expected_doc_type and h["title"] == expected_title for h in hits
            ), f"FTS query {query!r} missed ({expected_doc_type}, {expected_title}); got {hits}"

        for zh_query, expected_title in (
            ("瓦尔克拉斯之盾", "Aegis of Wraeclast"),
            ("利刃陷阱", "Blade Trap"),
            ("暗影步", "Shadow Step"),
            ("奇袭辅助", "Surprise Attack"),
            ("凋零崩解", "Withering Disintegration"),
        ):
            cjk_hits = conn.execute(
                "SELECT title FROM knowledge_cjk_fts WHERE knowledge_cjk_fts MATCH ?",
                (f'"{zh_query}"',),
            ).fetchall()
            assert any(h["title"] == expected_title for h in cjk_hits), (
                f"CJK FTS query {zh_query!r} missed {expected_title!r}; got {cjk_hits}"
            )

        # 8. Provenance persisted in SQLite `meta` table
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
        assert meta["pob2_tree_version"] == "0_5"
        assert meta["tree_source"] == "standalone_json:tree_1_0.json"
        assert meta["gems_repoe2_supplemented_count"] == "5"
        assert meta["uniques_ee2_supplemented_count"] == "2"
        assert meta["patch_1_0_deltas_count"] == "2"
    finally:
        conn.close()


def test_tree_resolution_priority_auto_cache_pob10_preference_and_05_fallback(
    tmp_path: Path,
) -> None:
    # A. Auto-detection of `passive_skill_tree.json` in cache dir while PoB2 is on 0_5
    root_a = tmp_path / "case_a"
    repoe_a, ee2_a, pob_a, bundled_a = _write_synthetic_0_5_pob_and_1_0_upstreams(root_a)
    cache_a = repoe_a.parent
    # Wrap payload in GGG web export envelope to test wrapper unwrapping + anoint fallback
    wrapped_1_0 = {"passiveSkillTreeData": _make_standalone_1_0_tree_payload()}
    del wrapped_1_0["passiveSkillTreeData"]["nodes"]["4001"]["recipe"]
    (cache_a / "passive_skill_tree.json").write_text(json.dumps(wrapped_1_0), encoding="utf-8")

    db_a = tmp_path / "case_a.sqlite"
    counts_a = sync_gamedata.build_database(
        repoe_a, ee2_a, pob_a, bundled_a, db_a, cache_dir=cache_a
    )
    assert counts_a["pob2_tree_version"] == "0_5"
    assert counts_a["tree_source"] == "cache_json:passive_skill_tree.json"
    # Standalone tree omitted anoint recipes -> fell back cleanly to 0_5 PoB2 anoints
    assert int(counts_a["anoints_count"]) == 1

    # B. Automatic preference for upstream PoB2 TreeData/1_0 even when cache tree_1_0.json exists!
    root_b = tmp_path / "case_b"
    repoe_b, ee2_b, pob_b, bundled_b = _write_synthetic_0_5_pob_and_1_0_upstreams(
        root_b, include_pob_1_0_tree=True
    )
    cache_b = repoe_b.parent
    (cache_b / "tree_1_0.json").write_text(
        json.dumps(_make_standalone_1_0_tree_payload(source_marker="stale_cache")),
        encoding="utf-8",
    )
    db_b = tmp_path / "case_b.sqlite"
    counts_b = sync_gamedata.build_database(
        repoe_b, ee2_b, pob_b, bundled_b, db_b, cache_dir=cache_b
    )
    assert counts_b["pob2_tree_version"] == "1_0"
    assert counts_b["tree_source"] == "pob2:TreeData/1_0"
    con_b = sqlite3.connect(db_b)
    try:
        cv_stats = con_b.execute(
            "SELECT stats_json FROM passive_nodes WHERE name = 'Chivalric Vow'"
        ).fetchone()[0]
        assert "pob2_upstream" in cv_stats
    finally:
        con_b.close()

    # C. Clean fallback to local PoB2 TreeData/0_5 when neither TreeData/1_0 nor tree JSON exists
    root_c = tmp_path / "case_c"
    repoe_c, ee2_c, pob_c, bundled_c = _write_synthetic_0_5_pob_and_1_0_upstreams(root_c)
    db_c = tmp_path / "case_c.sqlite"
    counts_c = sync_gamedata.build_database(repoe_c, ee2_c, pob_c, bundled_c, db_c)
    assert counts_c["pob2_tree_version"] == "0_5"
    assert counts_c["tree_source"] == "pob2:TreeData/0_5"
    assert int(counts_c["passive_nodes_count"]) == 2
    con_c = sqlite3.connect(db_c)
    try:
        names = {r[0] for r in con_c.execute("SELECT name FROM passive_nodes")}
        assert names == {"Zealot's Oath", "Fast Acting Toxins"}
    finally:
        con_c.close()

    # D. Missing explicit --tree-json raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        resolve_passive_tree_source(pob_c, tree_json=tmp_path / "does_not_exist.json")


def test_cli_exposes_tree_json_and_bundled_patch_deltas_index_cleanly(tmp_path: Path) -> None:
    help_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "sync_gamedata.py"), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--tree-json" in help_proc.stdout

    # If bundled data/patch_1_0_deltas.json exists on disk, verify it compiles cleanly into SQLite
    real_deltas = BUNDLED_DATA_DIR / "patch_1_0_deltas.json"
    if real_deltas.is_file():
        repoe_dir, ee2_dir, pob_data_dir, bundled_dir = _write_synthetic_0_5_pob_and_1_0_upstreams(
            tmp_path, include_patch_deltas=False
        )
        (bundled_dir / "patch_1_0_deltas.json").write_bytes(real_deltas.read_bytes())
        out_db = tmp_path / "real_deltas_check.sqlite"
        counts = sync_gamedata.build_database(repoe_dir, ee2_dir, pob_data_dir, bundled_dir, out_db)
        expected_entries = len(json.loads(real_deltas.read_text(encoding="utf-8"))["entries"])
        assert int(counts["patch_1_0_deltas_count"]) == expected_entries
        assert expected_entries > 0


def test_patch_1_0_post_sync_overrides_for_stale_0_5_upstreams(tmp_path: Path) -> None:
    from poe2brain.crafting.pool_catalog import PoolCatalog, RemovedLeverError

    repoe_dir, ee2_dir, pob_data_dir, bundled_dir = _write_synthetic_0_5_pob_and_1_0_upstreams(
        tmp_path
    )

    # Inject stale 0.5.5 upstream entries into base_items, augments, and EE2 live_names
    base_items = json.loads((repoe_dir / "base_items.min.json").read_text(encoding="utf-8"))
    augments = json.loads((repoe_dir / "augments.min.json").read_text(encoding="utf-8"))

    # Replace native Rune of Liberation with stale 0.5.5 Rune of Acrobatics
    base_items.pop("Metadata/Items/SoulCores/RuneLiberation", None)
    augments.pop("Metadata/Items/SoulCores/RuneLiberation", None)
    # Remove explicit "Limited to: 1" on Quipolatl to simulate 0.5.5 upstream lag
    base_items["Metadata/Items/SoulCores/SoulCoreQuipolatl"]["properties"] = {
        "description": "5% increased Attack Speed."
    }

    stale_base_entries = {
        "Metadata/Items/Currency/OmenChaoticRarity": {
            "name": "Omen of Chaotic Rarity",
            "item_class": "Omen",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["omen"],
            "implicits": [],
            "properties": {"description": "Modifies Waystone rarity."},
        },
        "Metadata/Items/Currency/OmenChaoticQuantity": {
            "name": "Omen of Chaotic Quantity",
            "item_class": "Omen",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["omen"],
            "implicits": [],
            "properties": {"description": "Modifies Waystone quantity."},
        },
        "Metadata/Items/Currency/OmenChaoticMonsters": {
            "name": "Omen of Chaotic Monsters",
            "item_class": "Omen",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["omen"],
            "implicits": [],
            "properties": {"description": "Modifies Waystone monsters."},
        },
        "Metadata/Items/Currency/OmenChaoticEffectiveness": {
            "name": "Omen of Chaotic Effectiveness",
            "item_class": "Omen",
            "drop_level": 1,
            "release_state": "released",
            "tags": ["omen"],
            "implicits": [],
            "properties": {"description": "Modifies Waystone effectiveness."},
        },
        "Metadata/Items/SoulCores/RuneAccuracyLesser": {
            "name": "Lesser Vision Rune",
            "item_class": "SoulCore",
            "drop_level": 16,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/SoulCores/RuneAccuracy": {
            "name": "Vision Rune",
            "item_class": "SoulCore",
            "drop_level": 15,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/SoulCores/RuneAccuracyGreater": {
            "name": "Greater Vision Rune",
            "item_class": "SoulCore",
            "drop_level": 30,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/SoulCores/RuneAccuracyPerfect": {
            "name": "Perfect Vision Rune",
            "item_class": "SoulCore",
            "drop_level": 50,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {},
        },
        "Metadata/Items/SoulCores/SoulCoreVision": {
            "name": "Soul Core of Vizoma",
            "item_class": "SoulCore",
            "drop_level": 35,
            "release_state": "released",
            "tags": ["soul_core"],
            "implicits": [],
            "properties": {"description": "Place into an empty Augment Socket in a Weapon."},
        },
        "Metadata/Items/SoulCores/RuneWarpingOlrothsLegacy": {
            "name": "Aldur's Legacy",
            "item_class": "SoulCore",
            "drop_level": 65,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {"description": "Destroys a Unique to create a Legacy Rune."},
        },
        "Metadata/Items/SoulCores/RuneOlrothsLegacyBristleboar": {
            "name": "Legacy of Bristleboar",
            "item_class": "SoulCore",
            "drop_level": 65,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {"description": "Place into Body Armour."},
        },
        "Metadata/Items/SoulCores/RuneWarpingAdditionalCraftedMod": {
            "name": "Astrid's Creativity",
            "item_class": "SoulCore",
            "drop_level": 65,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {"description": "Can have 1 additional Crafted Modifier."},
        },
        "Metadata/Items/SoulCores/RuneOfTheAncients16": {
            "name": "Rune of Acrobatics",
            "item_class": "SoulCore",
            "drop_level": 15,
            "release_state": "released",
            "tags": ["rune"],
            "implicits": [],
            "properties": {"description": "Place into a weapon or pair of Boots."},
        },
    }
    base_items.update(stale_base_entries)
    (repoe_dir / "base_items.min.json").write_text(json.dumps(base_items), encoding="utf-8")

    augments.update(
        {
            "Metadata/Items/SoulCores/RuneAccuracyLesser": {
                "name": "Lesser Vision Rune",
                "type_name": "Rune",
                "required_level": 16,
                "categories": {"Martial Weapon": {"stat_text": ["+60 to Accuracy Rating"]}},
            },
            "Metadata/Items/SoulCores/RuneAccuracy": {
                "name": "Vision Rune",
                "type_name": "Rune",
                "required_level": 15,
                "categories": {"Martial Weapon": {"stat_text": ["+90 to Accuracy Rating"]}},
            },
            "Metadata/Items/SoulCores/RuneAccuracyGreater": {
                "name": "Greater Vision Rune",
                "type_name": "Rune",
                "required_level": 30,
                "categories": {"Martial Weapon": {"stat_text": ["+120 to Accuracy Rating"]}},
            },
            "Metadata/Items/SoulCores/RuneAccuracyPerfect": {
                "name": "Perfect Vision Rune",
                "type_name": "Rune",
                "required_level": 50,
                "categories": {"Martial Weapon": {"stat_text": ["+150 to Accuracy Rating"]}},
            },
            "Metadata/Items/SoulCores/SoulCoreVision": {
                "name": "Soul Core of Vizoma",
                "type_name": "Soul Core",
                "required_level": 35,
                "limit": 1,
                "categories": {
                    "Martial Weapon": {"stat_text": ["+150 to Accuracy Rating"]},
                    "Wand or Staff": {
                        "stat_text": ["30% increased Critical Hit Chance for Spells"]
                    },
                },
            },
            "Metadata/Items/SoulCores/RuneWarpingOlrothsLegacy": {
                "name": "Aldur's Legacy",
                "type_name": "Rune",
                "required_level": 65,
                "categories": {"All": {"stat_text": ["Creates a Legacy Rune"]}},
            },
            "Metadata/Items/SoulCores/RuneOlrothsLegacyBristleboar": {
                "name": "Legacy of Bristleboar",
                "type_name": "Rune",
                "required_level": 65,
                "limit": 1,
                "categories": {"Body Armour": {"stat_text": ["Gain 5 Rage when Hit"]}},
            },
            "Metadata/Items/SoulCores/RuneWarpingAdditionalCraftedMod": {
                "name": "Astrid's Creativity",
                "type_name": "Rune",
                "required_level": 65,
                "limit": 1,
                "categories": {"All": {"stat_text": ["Can have 1 additional Crafted Modifier"]}},
            },
            "Metadata/Items/SoulCores/RuneOfTheAncients16": {
                "name": "Rune of Acrobatics",
                "type_name": "Rune",
                "required_level": 15,
                "limit": 1,
                "categories": {
                    "Boots": {"stat_text": ["+0.3 metres to Dodge Roll distance"]},
                    "Martial Or Caster Weapon": {
                        "stat_text": ["Flasks gain 0.2 charges per Second"]
                    },
                },
            },
        }
    )
    (repoe_dir / "augments.min.json").write_text(json.dumps(augments), encoding="utf-8")

    # EE2 0.5.5 live list: includes Chaotic Omens, Vision Runes, Acrobatics; OMITS Vizoma!
    ee2_en = ee2_dir / "en" / "items.ndjson"
    existing_lines = [
        ln
        for ln in ee2_en.read_text(encoding="utf-8").splitlines()
        if "Rune of Liberation" not in ln
    ]
    for nm in (
        "Omen of Chaotic Rarity",
        "Omen of Chaotic Quantity",
        "Omen of Chaotic Monsters",
        "Omen of Chaotic Effectiveness",
        "Lesser Vision Rune",
        "Vision Rune",
        "Greater Vision Rune",
        "Perfect Vision Rune",
        "Aldur's Legacy",
        "Legacy of Bristleboar",
        "Astrid's Creativity",
        "Rune of Acrobatics",
    ):
        existing_lines.append(json.dumps({"name": nm, "refName": nm, "namespace": "ITEM"}))
    ee2_en.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")

    # Clear weights_overrides removed_levers_in_patch so overrides prove built-in 1.0 enforcement
    (bundled_dir / "weights_overrides.json").write_text(
        json.dumps(
            {
                "defaults": {
                    "desecrated_unomen_weight": 500,
                    "corrupted_implicit_weight": 100,
                    "unmeasured_normal_pool_weight": 1000,
                },
                "removed_levers_in_patch": [],
            }
        ),
        encoding="utf-8",
    )

    out_db = tmp_path / "poe2_1_0_overrides.sqlite"
    sync_gamedata.build_database(repoe_dir, ee2_dir, pob_data_dir, bundled_dir, out_db)

    conn = sqlite3.connect(out_db)
    conn.row_factory = sqlite3.Row
    try:
        levers = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM crafting_levers")}
        for omen_name in (
            "Omen of Chaotic Rarity",
            "Omen of Chaotic Quantity",
            "Omen of Chaotic Monsters",
            "Omen of Chaotic Effectiveness",
        ):
            assert levers[omen_name]["is_active_drop_in_patch"] == 0

        augs = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM augments")}
        for vr in (
            "Lesser Vision Rune",
            "Vision Rune",
            "Greater Vision Rune",
            "Perfect Vision Rune",
        ):
            assert augs[vr]["is_live_poe2"] == 0

        assert augs["Soul Core of Vizoma"]["is_live_poe2"] == 1
        assert augs["Soul Core of Quipolatl"]["limit_count"] == 1
        assert augs["Aldur's Legacy"]["is_socket_bound"] == 1
        assert augs["Legacy of Bristleboar"]["is_socket_bound"] == 1
        assert augs["Astrid's Creativity"]["is_socket_bound"] == 1
        assert json.loads(augs["Astrid's Creativity"]["socket_rules_json"])["is_socket_bound"]

        assert "Rune of Acrobatics" not in augs
        lib = augs["Rune of Liberation"]
        assert lib["is_live_poe2"] == 1
        lib_fx = json.loads(lib["slot_effects_json"])
        assert lib_fx["Martial Or Caster Weapon"] == ["+1 Charm Slot"]
        assert lib_fx["Boots"] == ["+0.3 metres to Dodge Roll distance"]

        for q in ("Rune of Liberation", "Rune of Acrobatics", "Soul Core of Vizoma"):
            hits = conn.execute(
                "SELECT doc_type, title FROM knowledge_fts "
                "WHERE knowledge_fts MATCH ? AND doc_type = 'augment'",
                (q,),
            ).fetchall()
            expected = "Soul Core of Vizoma" if "Vizoma" in q else "Rune of Liberation"
            assert any(h["title"] == expected for h in hits), (q, hits)
    finally:
        conn.close()

    cat = PoolCatalog(db_path=out_db)
    try:
        for omen_name in (
            "Omen of Chaotic Rarity",
            "Omen of Chaotic Quantity",
            "Omen of Chaotic Monsters",
            "Omen of Chaotic Effectiveness",
        ):
            with pytest.raises(RemovedLeverError, match="post/683"):
                cat.resolve_lever(omen_name)
    finally:
        cat.close()


def test_fresh_build_uses_tree_revision_and_missing_support_backfills(tmp_path: Path):
    repoe, ee2, pob, bundled = _write_synthetic_0_5_pob_and_1_0_upstreams(tmp_path)
    overlay = Path("overlays/support_gems_1_0_1.json")
    (bundled / overlay).parent.mkdir(exist_ok=True)
    (bundled / overlay).write_bytes((BUNDLED_DATA_DIR / overlay).read_bytes())
    tree = tmp_path / "tree.json"
    tree.write_text(json.dumps(_make_standalone_1_0_tree_payload()), encoding="utf-8")
    out = tmp_path / "fresh.sqlite"
    counts = sync_gamedata.build_database(
        repoe, ee2, pob, bundled, out, tree_json=tree, tree_source="test_revision"
    )
    assert counts["tree_source"] == "test_revision"
    with sqlite3.connect(out) as db:
        assert db.execute("SELECT DISTINCT tree_source FROM passive_nodes").fetchall() == [
            ("test_revision",)
        ]
        for name in ("Toxic Residue", "Scattered Fragments"):
            assert db.execute("SELECT count(*) FROM gems WHERE name=?", (name,)).fetchone()[0] == 1
            assert db.execute(
                "SELECT count(*) FROM knowledge_fts WHERE title=?", (name,)
            ).fetchone()[0] == 1


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_failed_archive_publish_rolls_back_catalog(tmp_path, existing, monkeypatch, error):
    db = tmp_path / "db"
    if existing:
        db.write_bytes(b"old")
    incoming = tmp_path / "new"
    incoming.write_bytes(b"new")
    archive = tmp_path / "archive"
    archive.write_bytes(b"pending")
    replace = sync_gamedata.os.replace

    def fail_tree(src, dest):
        if src == archive:
            raise error
        replace(src, dest)

    monkeypatch.setattr(sync_gamedata.os, "replace", fail_tree)
    with pytest.raises(error):
        sync_gamedata._publish_catalog(incoming, db, archive)
    assert not (tmp_path / ".cache/db.previous").exists()
    if existing:
        assert db.read_bytes() == b"old"
    else:
        assert not db.exists()


def test_versioned_unique_headers_and_combined_tags(tmp_path):
    from gamedata.pob_parsers import parse_pob_uniques

    from poe2brain.knowledge.mechanics import _clean_unique_lines

    source = tmp_path / "ring.lua"
    for selected in ("", "Selected Version: 2"):
        source.write_text(
            f"""[[
Test
Gold Ring
Version: Legacy
Version: Current
Version: Old
{selected}
Implicits: 0
{{version:1}}{{tags:chaos}}Old
{{version:2}}{{tags:chaos}}Kept
{{version:3}}Old
]]""",
            encoding="utf-8",
        )
        row = parse_pob_uniques(tmp_path, {"Test"})[0]
        assert json.loads(row[6]) == ["Kept"]
    assert _clean_unique_lines(["Version: Current", "Selected Version: 2", "Kept"]) == (
        ["Kept"],
        True,
    )


def test_alternate_output_isolated_from_installed_archive(tmp_path):
    installed = tmp_path / "poe2.sqlite"
    packaged = tmp_path / sync_gamedata.TREE_1_0_LUA_GZ_FILENAME
    packaged.write_bytes(b"installed")
    assert sync_gamedata.get_target_gamedata_tree_archive(installed) == packaged
    db = tmp_path / "trial.sqlite"
    incoming, archive = tmp_path / "incoming", tmp_path / "archive"
    incoming.write_bytes(b"new")
    archive.write_bytes(b"trial")
    db.write_bytes(b"old")
    source = db.stat()
    sync_gamedata._publish_catalog(incoming, db, archive)
    assert db.read_bytes() == b"new"
    assert sync_gamedata.get_target_gamedata_tree_archive(db).read_bytes() == b"trial"
    assert packaged.read_bytes() == b"installed"

    incoming.write_bytes(b"stale refresh")
    with pytest.raises(RuntimeError, match="Catalog changed"):
        sync_gamedata._publish_catalog(incoming, db, archive, source=source)
    assert db.read_bytes() == b"new"


def test_interrupted_link_keeps_original_catalog_and_allows_retry(tmp_path, monkeypatch):
    db, incoming, tree = [tmp_path / name for name in ("db", "incoming", "archive")]
    db.write_bytes(b"original")
    incoming.write_bytes(b"new")
    tree.write_bytes(b"archive")
    link = sync_gamedata.os.link

    def interrupt(source, target):
        link(source, target)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(sync_gamedata.os, "link", interrupt)
        with pytest.raises(KeyboardInterrupt):
            sync_gamedata._publish_catalog(incoming, db, tree)
    assert db.read_bytes() == b"original"
    sync_gamedata._publish_catalog(incoming, db, tree)
    assert db.read_bytes() == b"new"
