# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Replay real first-match filter rules against deterministic, offline market slices."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import BUNDLED_DATA_DIR, DEFAULT_LEAGUE, get_gamedata_db_path
from poe2brain.filters.cn_very_strict import CUSTOM_SOUNDS
from poe2brain.filters.generator import FilterGenerator
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.filters.simulator import FilterSimulator
from poe2brain.filters.themes import compute_wcag_contrast
from poe2brain.filters.validator import FilterValidator
from poe2brain.mcp.filter_tools import poe2_filter_generate
from poe2brain.models.filters import RgbaColor, SimulatedDropItem
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import _build_league_snapshot


@pytest.fixture
def snapshot(tmp_path: Path) -> Path:
    currencies = {
        "Orb of Augmentation": 0.999,
        "Breach Splinter": 0.5,
        "Orb of Alchemy": 1,
        "Chaos Orb": 25,
        "Divine Orb": 200,
        "Ancient Jawbone": 100,
        "Iron Rune": 4.99,
        "Soul Core of Azcapa": 5,
        "Flesh Catalyst": 24.99,
        "Omen of Whittling": 99.99,
        "Crimson Copper": 2,
        "Crimson Leather": 12,
        "Crimson Silver": 125,
        "Sovereign Alloy": 7,
        "Chilling Flux": 0.4,
        "Essence of the Body": 6,
        "Liquid Envy": 0.5,
        "Inscribed Ultimatum": 0.8,
        "Djinn Barya": 5,
        "Vision Rune": 42,
        "Perfect Flux": None,
        "Greater Chaos Orb": 0,
    }
    rows = [
        {"name": name, "category": "currency", "quote": {"exalted": ex} if ex else None}
        for name, ex in currencies.items()
    ]
    for name, base, ex in [
        ("Lifesprig", "Attuned Wand", 1),
        ("Cursecarver", "Acrid Wand", 2),
        ("Cursecarver (Corrupted)", "Acrid Wand", 1),
        ("Effigy of Cruelty", "Antler Focus", 3),
        ("Dusk Vigil", "Ashen Staff", 5),
        ("Winter's Bite", "Glass Shank", 25),
        ("The Unborn Lich", "Ravenous Staff", 100),
        ("Headhunter", "Heavy Belt", 10000),
        ("Waistgate", "Heavy Belt", 1),
        ("Perandus Seal", "Gold Ring", 1),
        ("Grand Spectrum", "Emerald", 1),
        ("Test jewel", "Emerald", 120),
        ("Grand Spectrum", "Sapphire", 2),
        ("Voices", "Sapphire", 1),
        ("Unverified", "Golden Hoop", 1),
    ]:
        rows.append(
            {"name": name, "category": "unique", "base_type": base, "quote": {"exalted": ex}}
        )
    path = tmp_path / "market.json"
    path.write_text(
        json.dumps(
            {
                "league": DEFAULT_LEAGUE,
                "entries": rows,
                "updated_at": "2026-12-01T12:00:00Z",
                "rates": {"divine_exalted": 200, "chaos_exalted": 25},
            }
        )
    )
    return path


@pytest.fixture
def result(snapshot):
    return FilterGenerator().generate_cn_very_strict(offline_snapshot=snapshot)


@pytest.fixture
def drop(result):
    simulator = FilterSimulator.from_text(result.filter_text)

    def evaluate(base, rarity="Normal", **kwargs):
        return simulator.evaluate(SimulatedDropItem(base_type=base, rarity=rarity, **kwargs))

    return evaluate


def test_unit_cutoff_and_native_escalation(drop):
    for base in (
        "Orb of Augmentation",
        "Breach Splinter",
        "Liquid Envy",
        "Chilling Flux",
        "Inscribed Ultimatum",
    ):
        assert drop(base, stack_size=50).action == "Hide"
    for tier, sound, volume, size, font, items in (
        ("T0", "6", 300, 0, 45, ["Divine Orb", "Ancient Jawbone", "Sanguar Oil"]),
        ("T1", "1", 300, 0, 45, ["Chaos Orb", "Omen of Whittling"]),
        (
            "T2",
            "2",
            300,
            1,
            45,
            [
                "Soul Core of Azcapa",
                "Flesh Catalyst",
                "Sanguar Thread",
                "Djinn Barya",
                "Sovereign Alloy",
                "Essence of the Body",
            ],
        ),
        ("T3", "2", 220, 1, 43, ["Exalted Orb", "Orb of Alchemy", "Iron Rune", "Sanguar Resin"]),
    ):
        for item in items:
            hit = drop(item)
            assert (hit.action, hit.meta_tier) == ("Show", tier), item
            assert (hit.sound.sound, hit.sound.volume) == (sound, volume)
            assert (hit.minimap_icon.size, hit.font_size) == (size, font)
    assert drop("Divine Orb").beam.color == "White"
    assert drop("Divine Orb").minimap_icon.shape == "Star"
    for item in ("Mirror of Kalandra", "Perfect Flux", "Greater Chaos Orb", "Blazing Flux"):
        assert drop(item).action == "Show"


def test_market_rates_configurable_cutoffs_and_missing_data(snapshot):
    data = json.loads(snapshot.read_text())
    data["rates"] = {"divine_exalted": 150, "chaos_exalted": 12}
    snapshot.write_text(json.dumps(data))
    result = FilterGenerator().generate_cn_very_strict(
        offline_snapshot=snapshot, min_currency_ex=2, min_unique_ex=4
    )
    sim = FilterSimulator.from_text(result.filter_text)
    assert sim.evaluate(SimulatedDropItem(base_type="Orb of Alchemy")).action == "Hide"
    assert sim.evaluate(SimulatedDropItem(base_type="Omen of Whittling")).meta_tier == "T0"
    assert sim.evaluate(SimulatedDropItem(base_type="Sanguar Thread")).meta_tier == "T1"
    hit = sim.evaluate(SimulatedDropItem(base_type="Antler Focus", rarity="Unique"))
    assert hit.action == "Hide"


def test_single_unique_cutoff_and_ambiguous_max(result, drop):
    for base in ("Acrid Wand", "Attuned Wand"):
        assert drop(base, "Unique").action == "Hide"
    assert drop("Attuned Wand", "Magic", item_level=82).action == "Show"
    for base, tier, size, icon in [
        ("Antler Focus", "T3", 43, 1),
        ("Ashen Staff", "T2", 45, 1),
        ("Glass Shank", "T1", 45, 0),
        ("Ravenous Staff", "T0", 45, 0),
    ]:
        hit = drop(base, "Unique")
        assert (hit.meta_tier, hit.font_size, hit.minimap_icon.size) == (tier, size, icon)
        assert hit.sound.sound == "3"
    assert drop("Golden Hoop", "Unique").action == "Show"
    assert drop("Aged Cuffs", "Unique").action == "Show"
    for base, ex in (("Heavy Belt", 10000), ("Gold Ring", 1), ("Sapphire", 2), ("Emerald", 120)):
        assert result.price_summary["shared_max_ex"][base] == ex
        hit = drop(base, "Unique")
        assert (hit.action, hit.meta_tier) == ("Show", "multi_unique_ambiguous")
        assert (hit.sound.sound, hit.sound.volume) == ("3", 300)
        assert hit.font_size == 45
    assert result.price_summary["shared_max_ex"]["Iron Ring"] is None
    assert "Headhunter" not in result.filter_text


def test_every_shared_base_in_client_database_is_safe(drop):
    with closing(sqlite3.connect(f"file:{get_gamedata_db_path()}?mode=ro", uri=True)) as db:
        shared = {
            row[0]
            for row in db.execute(
                "SELECT base_type FROM uniques WHERE is_live_poe2 = 1 "
                "GROUP BY base_type HAVING count(DISTINCT name) > 1"
            )
        }
    assert {"Gold Ring", "Heavy Belt"} <= shared
    for base in shared:
        hit = drop(base, "Unique")
        assert hit.action == "Show", base
        if base in get_filter_gamedata_index().live_poe2_basetypes:
            assert hit.meta_tier == "multi_unique_ambiguous", base


def test_crafting_bases_and_exceptional_drops(drop):
    for base in (
        "Amethyst Ring",
        "Gold Ring",
        "Stellar Amulet",
        "Heavy Belt",
        "Siege Crossbow",
        "Warlord Cuirass",
        "Thane Mail",
        "Imperial Greathelm",
        "Blacksteel Sabatons",
        "Massive Mitts",
        "Emerald",
        "Time-Lost Ruby",
    ):
        for rarity, beam, shape, border in [
            ("Normal", "Cyan", "Square", "#92f6ff"),
            ("Magic", "Blue", "Diamond", "#337bff"),
            ("Rare", "Yellow", "Hexagon", "#ffa91f"),
        ]:
            hit = drop(base, rarity, item_level=82)
            assert hit.action == "Show", (base, rarity)
            assert (hit.beam.color, hit.minimap_icon.shape) == (beam, shape)
            assert (hit.border_color.to_hex(), hit.font_size, hit.minimap_icon.size) == (
                border,
                45,
                1,
            )
            assert (hit.sound.sound, hit.sound.volume) == ("4", 250)
    for rarity in ("Normal", "Magic", "Rare"):
        assert drop("Gold Ring", rarity, item_level=80).action == "Hide"
        assert drop("Crude Bow", rarity, item_level=82).action == "Hide"
        for prop in ({"quality": 21}, {"sockets": 3}, {"fractured_item": True}):
            hit = drop("Crude Bow", rarity, **prop)
            assert (hit.meta_tier, hit.font_size) == (rarity.lower(), 45)
    for n in (4, 5):
        assert drop("Crude Bow", "Rare", unidentified_item_tier=n).font_size == 45


def test_all_crafting_rules_match_each_rarity_at_its_t1_breakpoint(result, drop):
    # Audit what will actually match in the client, independently of the preset's selectors.
    palettes = {
        "Normal": ("#ffffff", "#92f6ff", "#112936", "Cyan", "Square"),
        "Magic": ("#85cdff", "#337bff", "#06143a", "Blue", "Diamond"),
        "Rare": ("#ffe477", "#ffa91f", "#371c08", "Yellow", "Hexagon"),
    }
    rules = {rarity: {} for rarity in palettes}
    for block in FilterSimulator.from_text(result.filter_text).parsed.blocks:
        st = {s.keyword: s.values for s in block.statements}
        if block.meta_type != "craft" or "BaseType" not in st:
            continue
        (rarity,) = st["Rarity"]
        level = int(st["ItemLevel"][0])
        for base in st["BaseType"]:
            assert base not in rules[rarity]
            rules[rarity][base] = level
            hit = drop(base, rarity, item_level=level)
            assert (hit.block_index, hit.font_size, hit.minimap_icon.size) == (
                block.block_index,
                45,
                1,
            )
            assert (
                hit.text_color.to_hex(),
                hit.border_color.to_hex(),
                hit.background_color.to_hex(),
                hit.beam.color,
                hit.minimap_icon.shape,
            ) == palettes[rarity]
            assert drop(base, rarity, item_level=level - 1).action == "Hide", (base, rarity)
    assert rules["Normal"] == rules["Magic"] == rules["Rare"]
    levels = rules["Normal"]
    craftable = {
        entry["name"]
        for entry in map(
            json.loads, (BUNDLED_DATA_DIR / "ee2/ee2_items.ndjson").read_text().splitlines()
        )
        if entry["namespace"] == "ITEM" and entry.get("craftable")
    }
    assert levels.keys() <= craftable
    assert not levels.keys() & {
        "Trarthan Cannon",
        "Runic Fork",
        "Offering Wand",
        "Icicle Staff",
        "Lupine Sceptre",
        "Golden Hoop",
        "Ring",
        "Grand Regalia",
        "Primordial Blade",
        "Keyblade",
        "Ancient Gauntlets",
        "Shrouded Mail",
        "Runeforged Vile Robe",
        "Crude Bow",
        "Dull Hatchet",
        "Crude Claw",
    }
    with closing(sqlite3.connect(f"file:{get_gamedata_db_path()}?mode=ro", uri=True)) as db:
        candidates = {
            name: slug
            for name, slug in db.execute(
                "SELECT name, poe2db_slug FROM base_items WHERE is_live_poe2=1 AND drop_level>0 "
                "AND id NOT LIKE '%Unique%' AND id NOT LIKE '%Verisium%' "
                "AND max_prefixes>0 AND max_suffixes>0"
            )
        }
        for base, level in levels.items():
            slug = candidates[base]
            expected = (
                82
                if slug.startswith("Boots_")
                else (80 if slug in {"Quivers", "Staves", "Wands", "Sceptres", "Amulets"} else 81)
            )
            assert level == expected, base
            assert db.execute(
                "SELECT 1 FROM mod_tiers WHERE base_group_slug=? AND source_pool='normal' "
                "AND weight>0 AND display_tier=1 AND required_level=? LIMIT 1",
                (slug, level),
            ).fetchone(), base


def test_armour_defence_maxima_all_offhands_weapons_and_accessories(result, drop):
    names = {
        name
        for block in FilterSimulator.from_text(result.filter_text).parsed.blocks
        if block.meta_type == "craft"
        for s in block.statements
        if s.keyword == "BaseType"
        for name in s.values
    }
    families = ("str", "dex", "int", "str_dex", "str_int", "dex_int")
    pools = [
        f"{slot}_{family}"
        for slot in ("Body_Armours", "Helmets", "Gloves", "Boots")
        for family in families
    ]
    pools.extend(["Shields_str", "Shields_str_dex", "Shields_str_int", "Foci", "Bucklers"])
    with closing(sqlite3.connect(f"file:{get_gamedata_db_path()}?mode=ro", uri=True)) as db:
        for pool in pools:
            rows = db.execute(
                "SELECT name, properties_json FROM base_items WHERE poe2db_slug=? "
                "AND is_live_poe2=1 AND id NOT LIKE '%Unique%' AND id NOT LIKE '%Verisium%' "
                "AND drop_level>=65",
                (pool,),
            )
            stats = {base: json.loads(data) for base, data in rows}
            for stat in ("armour", "evasion", "energy_shield"):
                peak = max(data.get(stat, 0) for data in stats.values())
                if peak:
                    assert {
                        base for base, data in stats.items() if data.get(stat) == peak
                    } <= names, pool
        quivers = {
            b
            for (b,) in db.execute(
                "SELECT name FROM base_items WHERE item_class='Quiver' AND is_live_poe2=1"
            )
        }
        assert len(quivers) == 11 and quivers <= names
    assert {
        "Vile Robe",
        "Conjurer Mantle",
        "Sacrificial Regalia",
        "Corsair Coat",
        "Thane Mail",
        "Siege Crossbow",
        "Elegant Crossbow",
        "Engraved Crossbow",
        "Extravagant Crossbow",
        "Gemini Bow",
        "Warmonger Bow",
        "Dueling Wand",
        "Chiming Staff",
        "Omen Sceptre",
        "Aegis Quarterstaff",
        "Temple Spear",
        "Fortified Hammer",
        "Ruination Maul",
        "Imperial Sword",
        "Greatsword",
        "Crescent Dagger",
        "Masterwork Trap",
        "Maji Talisman",
        "Amethyst Ring",
        "Prismatic Ring",
        "Breach Ring",
        "Unset Ring",
        "Gold Ring",
        "Topaz Ring",
        "Sapphire Ring",
        "Ruby Ring",
        "Solar Amulet",
        "Stellar Amulet",
        "Gold Amulet",
        "Amber Amulet",
        "Jade Amulet",
        "Lapis Amulet",
        "Crimson Amulet",
        "Heavy Belt",
        "Fine Belt",
        "Utility Belt",
        "Ornate Belt",
        "Rawhide Belt",
    } <= names
    assert drop("Aegis Quarterstaff", item_class="Quarterstaff", item_level=80).action == "Hide"
    for label in ("胸甲", "头盔", "手套", "鞋子", "箭袋", "法器", "弩", "魔杖", "腰带"):
        for rarity in ("白底", "蓝底", "黄底"):
            assert f"# {rarity} · {label} · " in result.filter_text
    for base in ("Ruby", "Sapphire", "Emerald", "Diamond"):
        for prefix in ("", "Time-Lost "):
            for rarity in ("Normal", "Magic", "Rare"):
                hit = drop(prefix + base, rarity, item_level=20)
                assert (hit.meta_type, hit.font_size, hit.minimap_icon.size) == ("jewel", 45, 1)


def test_priced_entry_tier_trial_key_keeps_full_size_and_currency_sound(snapshot):
    data = json.loads(snapshot.read_text())
    next(r for r in data["entries"] if r["name"] == "Djinn Barya")["quote"]["exalted"] = 2
    snapshot.write_text(json.dumps(data))
    result = FilterGenerator().generate_cn_very_strict(offline_snapshot=snapshot)
    sim = FilterSimulator.from_text(result.filter_text)
    hit = sim.evaluate(SimulatedDropItem(base_type="Djinn Barya"))
    assert (hit.meta_tier, hit.font_size, hit.minimap_icon.size, hit.sound.volume) == (
        "T3",
        45,
        1,
        220,
    )


def test_endgame_exceptions_and_clutter(drop):
    assert drop("Waystone (Tier 14)").action == "Hide"
    for base, corrupted, icon in [
        ("Waystone (Tier 15)", False, 1),
        ("Waystone (Tier 15)", True, 1),
        ("Waystone (Tier 16)", False, 0),
        ("Breach Tablet", False, 1),
    ]:
        hit = drop(base, corrupted=corrupted)
        assert (hit.font_size, hit.sound.sound, hit.sound.volume) == (45, "5", 300)
        assert hit.minimap_icon.size == icon
    for gem in ("Skill", "Spirit"):
        assert drop(f"Uncut {gem} Gem (Level 18)").action == "Hide"
        for level in (19, 20):
            assert drop(f"Uncut {gem} Gem (Level {level})").meta_tier == f"level_{level}"
            hit = drop(f"Uncut {gem} Gem", item_level=level)
            assert (hit.action, hit.font_size, hit.minimap_icon.size) == ("Show", 45, 20 - level)
    for base in ("Ultimate Life Flask", "Ultimate Mana Flask", "Golden Charm"):
        assert drop(base, item_level=82).font_size == 43
    for base in ("Lesser Life Flask", "Lesser Mana Flask", "Thawing Charm"):
        assert drop(base, item_level=82).action == "Hide", base


def test_native_grammar_readability_and_tokens(result):
    assert result.validation.valid
    assert result.validation.diagnostics == []
    assert "多暗金共享底材 / 需拾取鉴定" in result.filter_text
    for stale in (
        "Crimson Copper",
        "Crimson Leather",
        "Crimson Silver",
        "Vision Rune",
        "CustomAlertSound",
    ):
        assert stale not in result.filter_text
    for block in FilterSimulator.from_text(result.filter_text).parsed.blocks:
        values = {st.keyword: st.values for st in block.statements}
        for keyword in ("BaseType", "Class"):
            assert all(v.isascii() for v in values.get(keyword, []))
        if block.visibility == "Show":
            assert int(values["SetFontSize"][0]) in (43, 45)
            if "MinimapIcon" in values:
                assert int(values["MinimapIcon"][0]) in (0, 1)
            if block.meta_type in {
                "maps",
                "gems",
                "trials",
                "craft",
                "jewel",
            } or block.meta_tier in {"T0", "T1", "T2", "multi_unique_ambiguous", "chase_unpriced"}:
                assert values["SetFontSize"][0] == "45"
            text, bg = [
                RgbaColor.from_any(list(map(int, values[k])))
                for k in ("SetTextColor", "SetBackgroundColor")
            ]
            assert compute_wcag_contrast(text, bg) >= 4.5


def test_custom_clips_validate_before_write(snapshot, tmp_path):
    gen = FilterGenerator()
    path = tmp_path / "custom.filter"
    with pytest.raises(ValueError, match="missing_custom_sound_file"):
        gen.generate_cn_very_strict(
            offline_snapshot=snapshot, sound_mode="neversink-custom", output_path=path
        )
    assert not path.exists()
    for name in CUSTOM_SOUNDS.values():
        (tmp_path / name).touch()
    result = gen.generate_cn_very_strict(
        offline_snapshot=snapshot, sound_mode="neversink-custom", output_path=path
    )
    assert FilterValidator().validate_file(path).diagnostics == []
    assert "PlayAlertSound" not in result.filter_text
    sim = FilterSimulator.from_text(result.filter_text)
    for base, rarity, name in (
        ("Divine Orb", "Normal", "6veryvaluable.mp3"),
        ("Chaos Orb", "Normal", "1maybevaluable.mp3"),
        ("Iron Rune", "Normal", "2currency.mp3"),
        ("Gold Ring", "Unique", "3uniques.mp3"),
        ("Waystone (Tier 15)", "Rare", "5highmaps.mp3"),
        ("Breach Tablet", "Rare", "4maps.mp3"),
        ("Gold Ring", "Normal", "7chancing.mp3"),
    ):
        hit = sim.evaluate(SimulatedDropItem(base_type=base, rarity=rarity, item_level=82))
        assert hit.custom_sound.sound == name


def test_economy_service_keeps_unit_rates_and_unique_names(monkeypatch):
    core = {"primary": "divine", "rates": {"exalted": 200}}
    snapshot = _build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=1,
        scout_refs=[],
        scout_items=[],
        ninja_payloads={
            "Forgemarks": {
                "core": core,
                "items": [{"id": "crimson-silver", "name": "Crimson Silver"}],
                "lines": [{"id": "crimson-silver", "primaryValue": 0.003, "volumePrimaryValue": 2}],
            }
        },
        ninja_item_payloads={
            "UniqueAccessories": {
                "core": core,
                "lines": [
                    {
                        "name": "Headhunter",
                        "baseType": "Heavy Belt",
                        "listingCount": 9,
                        "primaryValue": 50,
                    },
                    {
                        "name": "Waistgate",
                        "baseType": "Heavy Belt",
                        "listingCount": 9,
                        "primaryValue": 0.005,
                    },
                ],
            }
        },
    )
    with EconomyService() as economy:
        monkeypatch.setattr(economy, "_ensure_snapshot", {DEFAULT_LEAGUE: snapshot}.__getitem__)
        result = FilterGenerator(economy_service=economy).generate_cn_very_strict()
    assert result.prices_as_of == snapshot.updated_at
    assert result.price_summary["shared_max_ex"]["Heavy Belt"] == 10000
    sim = FilterSimulator.from_text(result.filter_text)
    assert sim.evaluate(SimulatedDropItem(base_type="Sanguar Oil")).action == "Hide"


def test_cli_mcp_offline_replay(snapshot, tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("offline compilation requested live prices")

    monkeypatch.setattr(EconomyService, "_ensure_snapshot", unexpected)
    path = tmp_path / "test.filter"
    cli = CliRunner()
    args = ["filter", "generate", "--offline-snapshot", str(snapshot), "--output", str(path)]
    run = cli.invoke(
        app,
        [
            *args,
            "--preset",
            "cn-very-strict",
            "--league",
            DEFAULT_LEAGUE,
            "--min-currency-ex",
            "1.0",
            "--min-unique-ex",
            "3.0",
            "--sound-mode",
            "native",
            "--json",
        ],
    )
    assert run.exit_code == 0, run.output
    data = json.loads(run.stdout)
    assert data["validation"]["valid"] and data["validation"]["warning_count"] == 0
    assert data["preset"] == "cn-very-strict" and "filter_text" not in data
    first = path.read_bytes()
    market = json.loads(snapshot.read_text())
    market["entries"].reverse()
    snapshot.write_text(json.dumps(market))
    replay = cli.invoke(app, [*args, "--strictness", "very-strict"])
    assert replay.exit_code == 0, replay.output
    assert "中文极严" in replay.stdout and path.read_bytes() == first
    mcp = poe2_filter_generate(preset="cn-very-strict", offline_snapshot=str(snapshot))
    assert mcp["filter_text"].encode() == first
    assert mcp["price_summary"] == data["price_summary"]
    bad = cli.invoke(app, [*args, "--preset", "cn-very-strict", "--league", "Standard", "--json"])
    assert bad.exit_code != 0 and "league" in bad.stdout


@pytest.mark.parametrize(
    ("options", "strictness", "waystone"),
    [
        ({}, "semi_strict", "Show"),
        ({"theme": "colorblind_safe", "strictness": "soft"}, "soft", "Show"),
        ({"preset": "cn-very-strict"}, "very_strict", "Hide"),
    ],
)
def test_market_source_does_not_choose_rules(snapshot, monkeypatch, options, strictness, waystone):
    from types import SimpleNamespace

    payload = json.loads(snapshot.read_text())
    snap = SimpleNamespace(updated_at=payload["updated_at"])
    calls = []

    def fetch(self, league):
        calls.append(league)
        return snap

    monkeypatch.setattr(EconomyService, "_ensure_snapshot", fetch)
    monkeypatch.setattr(EconomyService, "export_market_slice", lambda self, value: payload)
    live = poe2_filter_generate(**options)
    replay = poe2_filter_generate(**options, offline_snapshot=str(snapshot))
    assert calls == [DEFAULT_LEAGUE]
    assert replay["strictness"] == live["strictness"] == strictness
    assert replay.get("preset") == options.get("preset")
    assert replay["theme_id"] == live["theme_id"]
    rules = []
    for result in (live, replay):
        text = result["filter_text"]
        rules.append([line for line in text.splitlines() if line and not line.startswith("#")])
        sim = FilterSimulator.from_text(text)
        hit = sim.evaluate(SimulatedDropItem(base_type="Waystone (Tier 14)", area_level=82))
        assert hit.action == waystone
    assert rules[0] == rules[1]


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_prices_and_build_priorities_compose_with_visual_choices(snapshot, preset):
    for archetype, weapon in [
        ("poison_pathfinder", "Bows"),
        ("duelist_leveling", "One Hand Swords"),
    ]:
        result = poe2_filter_generate(
            preset=preset,
            theme="colorblind_safe",
            offline_snapshot=str(snapshot),
            min_currency_ex=2,
            min_unique_ex=4,
            highlight_bases=["Crude Bow"],
            pob=f"archetype:{archetype}",
        )
        assert result["theme_id"] == "colorblind_safe"
        assert weapon in result["build_context"]["weapon_filter_classes"]
        sim = FilterSimulator.from_text(result["filter_text"])
        for base, rarity, action in [
            ("Crude Bow", "Normal", "Show"),
            ("Orb of Alchemy", "Normal", "Hide"),
            ("Antler Focus", "Unique", "Hide"),
            ("Gold Ring", "Unique", "Show"),
        ]:
            drop = SimulatedDropItem(base_type=base, rarity=rarity, area_level=82, item_level=82)
            assert sim.evaluate(drop).action == action
        bow = sim.evaluate(SimulatedDropItem(base_type="Gemini Bow", item_level=82, area_level=82))
        assert (bow.meta_type == "build_upgrade") == (weapon == "Bows")


def test_snapshot_cli_with_explicit_policy_and_conflicting_preset(snapshot):
    args = [
        "filter",
        "generate",
        "--offline-snapshot",
        str(snapshot),
        "--strictness",
        "soft",
        "--json",
    ]
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 0, run.output
    assert json.loads(run.stdout)["strictness"] == "soft"
    conflict = CliRunner().invoke(app, [*args, "--preset", "cn-very-strict"])
    assert conflict.exit_code != 0 and "requires very-strict" in conflict.stdout


def test_preview_error_leaves_existing_install_intact(tmp_path):
    existing = tmp_path / "chosen.filter"
    existing.write_text("# previous")
    response = poe2_filter_generate(
        offline=True,
        preset="cn-very-strict",
        theme="colorblind_safe",
        filter_name="chosen",
        install=True,
        install_dir=str(tmp_path),
        preview_html=str(tmp_path),
    )
    assert "error" in response
    assert existing.read_text() == "# previous"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_export_and_install_same_file_wait_for_preview(tmp_path, monkeypatch, preset):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    existing = tmp_path / "chosen.filter"
    existing.write_text("# previous")
    options = dict(
        offline=True,
        preset=preset,
        theme="colorblind_safe",
        out_path=str(existing),
        install=True,
        install_dir=str(tmp_path),
        sound_style="zen_minimal",
        sound_dir=str(tmp_path / "poe2brain_alerts"),
    )
    failed = poe2_filter_generate(**options, preview_html=str(tmp_path))
    assert "error" in failed
    assert existing.read_text() == "# previous"
    assert not (tmp_path / "poe2brain_alerts").exists()
    result = poe2_filter_generate(**options, musical_key="G", preview_html=str(tmp_path / "p.html"))
    assert result["validation"]["valid"]
    assert Path(result["filter_path"]).samefile(existing)
    assert existing.stat().st_size == result["filter_bytes"]
    assert FilterValidator().validate_file(existing).valid
    assert (tmp_path / "poe2brain_alerts" / "s_plus.wav").is_file()


def test_export_preserves_symlink_and_rolls_back_on_install_failure(tmp_path):
    target = tmp_path / "target.filter"
    target.write_text("# previous")
    link = tmp_path / "export.filter"
    link.symlink_to(target)
    result = poe2_filter_generate(
        offline=True,
        theme="colorblind_safe",
        out_path=str(link),
        sound_style="none",
    )
    assert result["validation"]["valid"]
    assert link.is_symlink() and link.resolve() == target.resolve()
    assert result["filter_path"] == str(link)
    assert target.stat().st_size == result["filter_bytes"]

    prior = target.read_bytes()
    install_dir = tmp_path / "install"
    (install_dir / "chosen.filter").mkdir(parents=True)
    failed = poe2_filter_generate(
        offline=True,
        strictness="very_strict",
        theme="colorblind_safe",
        filter_name="chosen",
        out_path=str(link),
        install=True,
        install_dir=str(install_dir),
        sound_style="none",
    )
    assert "error" in failed
    assert link.is_symlink() and target.read_bytes() == prior

    fresh = tmp_path / "fresh.filter"
    failed_fresh = poe2_filter_generate(
        offline=True,
        theme="colorblind_safe",
        filter_name="chosen",
        out_path=str(fresh),
        install=True,
        install_dir=str(install_dir),
        sound_style="none",
    )
    assert "error" in failed_fresh
    assert not fresh.exists()


@pytest.mark.parametrize("destination", ["install", "export", "alias"])
def test_preview_cannot_replace_filter(tmp_path, destination):
    installed = tmp_path / "chosen.filter"
    exported = tmp_path / "export.filter"
    installed.write_text("# installed")
    exported.write_text("# exported")
    preview = exported if destination == "export" else installed
    if destination == "alias":
        preview = tmp_path / "preview.html"
        preview.hardlink_to(installed)
    response = poe2_filter_generate(
        offline=True,
        preset="cn-very-strict",
        theme="colorblind_safe",
        filter_name="chosen",
        install=True,
        install_dir=str(tmp_path),
        out_path=str(exported),
        preview_html=str(preview),
    )
    assert "separate HTML preview" in response["error"]
    assert installed.read_text() == "# installed"
    assert exported.read_text() == "# exported"


@pytest.mark.parametrize("name", ["../outside", "onlinefilters/chosen", r"WeGameFilters\chosen"])
def test_install_name_cannot_redirect_filter_or_audio(tmp_path, monkeypatch, name):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    result = poe2_filter_generate(
        offline=True,
        install=True,
        install_dir=str(tmp_path / "client"),
        filter_name=name,
        sound_style="zen_minimal",
    )
    assert "filter name" in result["error"]
    assert not list(tmp_path.rglob("*.filter"))
    assert not list(tmp_path.rglob("*.wav"))


@pytest.mark.parametrize("filename", ["s_plus.wav", "s_plus.mp3", "manifest.json"])
def test_preview_cannot_replace_an_installed_sound(tmp_path, filename):
    pack = tmp_path / "poe2brain_zen_minimal"
    pack.mkdir()
    asset = pack / filename
    asset.write_bytes(b"shared asset")
    result = poe2_filter_generate(
        offline=True,
        preset="cn-very-strict",
        theme="colorblind_safe",
        install=True,
        install_dir=str(tmp_path),
        sound_style="zen_minimal",
        sound_dir=str(pack),
        preview_html=str(asset),
    )
    assert "separate HTML preview" in result["error"]
    assert asset.read_bytes() == b"shared asset"


def test_preset_preview_respects_visual_choice(snapshot, tmp_path):
    preview = tmp_path / "sample.html"
    args = {"preset": "cn-very-strict", "offline_snapshot": str(snapshot)}
    unthemed = poe2_filter_generate(**args, preview_html=str(preview))
    assert "visual theme" in unthemed["error"] and not preview.exists()
    themed = poe2_filter_generate(**args, theme="colorblind_safe", preview_html=str(preview))
    assert themed["theme_id"] == "colorblind_safe" and preview.is_file()
    assert (
        themed["filter_text"]
        == poe2_filter_generate(**args, theme="colorblind_safe")["filter_text"]
    )


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_custom_audio_does_not_change_policy_or_overwrite_on_missing_clips(
    snapshot, tmp_path, preset
):
    path = tmp_path / "local.filter"
    path.write_text("prior contents")
    options = {
        "offline_snapshot": str(snapshot),
        "out_path": str(path),
        "include_text": True,
        "highlight_bases": ["Crude Bow"],
        "sound_mode": "neversink-custom",
        "preset": preset,
    }
    if preset is None:
        options.update(strictness="soft", theme="colorblind_safe")
    missing = poe2_filter_generate(**options)
    assert "missing_custom_sound_file" in missing["error"]
    assert path.read_text() == "prior contents"
    for name in CUSTOM_SOUNDS.values():
        (tmp_path / name).touch()
    conflict = poe2_filter_generate(**options, sound_style="zen_minimal")
    assert "either" in conflict["error"] and path.read_text() == "prior contents"
    result = poe2_filter_generate(**options)
    assert result["theme_id"] == (preset or "colorblind_safe")
    assert result["strictness"] == ("very_strict" if preset else "soft")
    assert "CustomAlertSound" in result["filter_text"] and "PlayAlertSound" not in path.read_text()


@pytest.mark.parametrize(
    "name,stat,weapons,uncapped",
    [
        ("", "", [], []),
        ("Ranger", '<PlayerStat stat="FireResist" value="35"/>', ["Bows"], ["fire"]),
        (
            "Sorceress",
            '<PlayerStat stat="FireResist" value="80"/>',
            ["Wands", "Sceptres", "Staves"],
            [],
        ),
    ],
)
def test_filter_inference_only_uses_observed_resists(
    name, stat, weapons, uncapped, tmp_path, monkeypatch
):
    from poe2brain.mcp import common

    monkeypatch.setattr(common, "get_pob_slot_snapshot_path", lambda slot: tmp_path / "test.xml")
    xml = (
        f'<PathOfBuilding2><Build level="80" className="{name}" targetVersion="0_1">'
        f'<PlayerStat stat="Life" value="1000"/>{stat}</Build><Skills/><Items/></PathOfBuilding2>'
    )
    context = poe2_filter_generate(offline=True, pob=xml, slot="test-filter")["build_context"]
    assert context["weapon_filter_classes"] == weapons
    assert context["uncapped_resists"] == uncapped


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize("separate_output", [False, True])
def test_install_checks_required_clips_at_destination(tmp_path, preset, separate_output):
    dest = tmp_path / "install"
    dest.mkdir()
    installed = dest / "chosen.filter"
    previous = b"# saved filter\nShow\n"
    installed.write_bytes(previous)
    options = dict(
        offline=True,
        preset=preset,
        sound_mode="neversink-custom",
        install=True,
        install_dir=str(dest),
        filter_name="chosen",
    )
    if separate_output:
        output = tmp_path / "output"
        output.mkdir()
        for name in CUSTOM_SOUNDS.values():
            (output / name).write_bytes(b"output clip")
        options["out_path"] = str(output / "export.filter")
    failure = poe2_filter_generate(**options)
    assert "missing_custom_sound_file" in failure["error"]
    assert installed.read_bytes() == previous
    for name in CUSTOM_SOUNDS.values():
        (dest / name).write_bytes(b"user audio")
    result = poe2_filter_generate(**options)
    assert result["validation"]["valid"] and installed.read_bytes() != previous
    assert FilterValidator().validate_file(installed).diagnostics == []
    assert all((dest / name).read_bytes() == b"user audio" for name in CUSTOM_SOUNDS.values())


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize("destination", ["install", "out"])
def test_generated_alerts_leave_an_existing_pack_intact(
    tmp_path, monkeypatch, preset, destination
):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    dest = tmp_path / "filters"
    clip = dest / "poe2brain_zen_minimal" / "s_plus.wav"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"existing alert")
    options = (
        {"install": True, "install_dir": str(dest)}
        if destination == "install"
        else {"out_path": str(dest / "chosen.filter")}
    )
    result = poe2_filter_generate(
        offline=True, preset=preset, sound_style="zen_minimal", filter_name="chosen", **options
    )
    assert "Different sound pack" in result["error"]
    assert clip.read_bytes() == b"existing alert"
    assert list(clip.parent.iterdir()) == [clip]
    assert not (dest / "chosen.filter").exists()


def test_cached_alerts_keep_distinct_synthesis_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))

    def generate(key):
        result = poe2_filter_generate(offline=True, sound_style="zen_minimal", musical_key=key)
        return Path(result["sound_pack"]["pack_dir"]) / "s_plus.wav"

    first = generate("D")
    original = first.read_bytes()
    second = generate("G")
    assert second.read_bytes() != original
    assert first.read_bytes() == original
    assert json.loads((first.parent / "manifest.json").read_text())["params"]["musical_key"] == "D"


def test_cached_alerts_survive_encoder_change(tmp_path, monkeypatch):
    from poe2brain.filters import soundpacks
    from poe2brain.mcp.filter_tools import _maybe_synthesize_sound_pack

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(soundpacks.shutil, "which", lambda name: None)
    first = _maybe_synthesize_sound_pack(sound_style="zen_minimal")
    assert first and not first.clips["s_plus"].filename_mp3
    original = (Path(first.pack_dir) / "s_plus.wav").read_bytes()

    def encode(args, **kwargs):
        Path(args[-1]).write_bytes(b"encoded clip")

    monkeypatch.setattr(soundpacks.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(soundpacks.subprocess, "run", encode)
    second = _maybe_synthesize_sound_pack(sound_style="zen_minimal")
    assert second and (Path(second.pack_dir) / "s_plus.mp3").read_bytes() == b"encoded clip"
    assert not (Path(first.pack_dir) / "s_plus.mp3").exists()
    assert (Path(first.pack_dir) / "s_plus.wav").read_bytes() == original


def test_new_slot_only_publishes_complete_xml(tmp_path):
    from poe2brain.pob.slot_state import write_atomic

    snapshot = tmp_path / "build.xml"
    with pytest.raises(UnicodeEncodeError):
        write_atomic(snapshot, "\ud800", overwrite=False)
    assert not list(tmp_path.iterdir())
    write_atomic(snapshot, "<saved/>", overwrite=False)
    with pytest.raises(FileExistsError):
        write_atomic(snapshot, "<different/>", overwrite=False)
    assert snapshot.read_text() == "<saved/>"
    assert list(tmp_path.iterdir()) == [snapshot]


def test_filter_reports_new_slot_only_after_success(tmp_path, monkeypatch):
    from poe2brain.mcp import common

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    path = common.get_pob_slot_snapshot_path("new")
    xml = (
        '<PathOfBuilding2><Build level="80" className="Ranger" targetVersion="0_1">'
        '<PlayerStat stat="Life" value="1000"/></Build><Skills/><Items/></PathOfBuilding2>'
    )
    opts = dict(offline=True, preset="cn-very-strict", theme="colorblind_safe", slot="new", pob=xml)
    failed = poe2_filter_generate(**opts, preview_html=str(tmp_path))
    assert "error" in failed and not path.exists()

    def unsupported(*args, **kwargs):
        raise OSError("hard links unavailable")

    with monkeypatch.context() as m:
        m.setattr("poe2brain.pob.slot_state.os.link", unsupported)
        result = poe2_filter_generate(**opts)
    assert result["validation"]["valid"] and not path.exists()
    assert result["pob_slot"]["status"] == "not_saved"
    assert "hard links unavailable" in result["pob_slot"]["reason"]
    for sidecar in (path.with_suffix(".source.json"), path.with_suffix(".checkpoints.json")):
        sidecar.write_text("previous state")
        assert poe2_filter_generate(**opts)["pob_slot"]["status"] == "kept_existing"
        assert not path.exists() and sidecar.read_text() == "previous state"
        sidecar.unlink()
    assert poe2_filter_generate(**opts)["pob_slot"] == {"name": "new", "status": "saved"}
    assert path.read_text() == xml


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize("slot", [None, "saved"])
def test_filter_input_preserves_saved_build_and_source(tmp_path, monkeypatch, preset, slot):
    from poe2brain.mcp import common

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    path = common.get_pob_slot_snapshot_path(slot or "main")
    path.parent.mkdir(parents=True)
    path.write_text("saved build")
    source = path.with_suffix(".source.json")
    source.write_text("saved source")
    xml = (
        '<PathOfBuilding2><Build level="80" className="Ranger" targetVersion="0_1">'
        '<PlayerStat stat="Life" value="1000"/></Build><Skills/><Items/></PathOfBuilding2>'
    )
    result = poe2_filter_generate(offline=True, preset=preset, pob=xml, slot=slot)
    assert result["build_context"]["class_name"] == "Ranger"
    if slot:
        assert result["pob_slot"] == {"name": slot, "status": "kept_existing"}
    assert path.read_text() == "saved build"
    assert source.read_text() == "saved source"


def test_filter_input_with_no_player_stats_uses_a_temporary_slot(monkeypatch, private_pob_service):
    from poe2brain.mcp import common

    svc = private_pob_service
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    svc.create_character("Warrior", level=50, slot="saved")
    common.save_pob_slot_snapshot(svc, "saved")
    saved = common.get_pob_slot_snapshot_path("saved")
    original = saved.read_bytes()
    before = svc.get_stats(slot="saved")
    selection = svc.list_slots()["activeSlot"]
    xml = (
        '<PathOfBuilding2><Build level="80" className="Ranger" targetVersion="0_1"/>'
        "<Skills/><Items/></PathOfBuilding2>"
    )
    result = poe2_filter_generate(offline=True, preset="cn-very-strict", pob=xml, slot="saved")
    assert "build_context" in result, result
    assert saved.read_bytes() == original
    slots = svc.list_slots()
    assert slots["activeSlot"] == selection
    assert all(not item["slot"].startswith("__filter_") for item in slots["slots"])
    assert svc.get_stats(slot="saved") == before


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize("layout", ["inline", "separate", "staged"])
def test_generated_audio_references_resolve_beside_each_filter(
    tmp_path, monkeypatch, preset, layout
):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    options = dict(offline=True, preset=preset, sound_style="zen_minimal", include_text=True)
    paths = []
    if layout != "inline":
        paths = [tmp_path / folder / "chosen.filter" for folder in ("output", "install")]
        options.update(out_path=str(paths[0]), install=True, install_dir=str(paths[1].parent))
    if layout == "staged":
        options["sound_dir"] = str(tmp_path / "audio")
    result = poe2_filter_generate(**options)
    assert result["validation"]["diagnostics"] == []
    text = result["filter_text"]
    refs = {line.split('"')[1] for line in text.splitlines() if "CustomAlertSound" in line}
    assert refs
    roots = {Path(result["sound_pack"]["pack_dir"]).parent}
    for path in paths:
        assert path.read_text() == text
        assert FilterValidator().validate_file(path).diagnostics == []
        roots.add(path.parent)
    for root in roots:
        assert all((root / name).stat().st_size > 0 for name in refs)
    if layout == "staged":
        clip = paths[0].parent / next(iter(refs))
        clip.write_bytes(b"another filter's alert")
        paths[0].write_text("# previous")
        error = poe2_filter_generate(**options)
        assert "Different sound pack" in error["error"]
        assert clip.read_bytes() == b"another filter's alert"
        assert paths[0].read_text() == "# previous"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize(
    "skill,weapons,offhands,upgrade",
    [
        ("Incendiary Shot", ["Crossbows"], [], "Siege Crossbow"),
        ("Ice Shot", ["Bows"], ["Quivers"], "Gemini Bow"),
        ("Gas Arrow", ["Bows"], ["Quivers"], "Gemini Bow"),
        ("Spark", ["Wands", "Sceptres", "Staves"], ["Foci"], "Searing Wand"),
        ("Barrage", [], [], None),
        ("Unknown Skill", [], [], None),
        ("", [], [], None),
    ],
)
def test_skill_only_filter_uses_granted_effects(
    tmp_path, monkeypatch, preset, skill, weapons, offhands, upgrade
):
    from poe2brain.mcp import common

    monkeypatch.setattr(common, "get_pob_slot_snapshot_path", lambda slot: tmp_path / "test.xml")
    xml = (
        '<PathOfBuilding2><Build level="82" targetVersion="0_1" mainSocketGroup="1">'
        '<PlayerStat stat="Life" value="1750"/></Build><Skills><Skill>'
        f'<Gem nameSpec="{skill}" level="15" enabled="true"/>'
        "</Skill></Skills><Items/></PathOfBuilding2>"
    )
    result = poe2_filter_generate(offline=True, preset=preset, pob=xml, slot="test-filter")
    context = result["build_context"]
    assert context["weapon_filter_classes"] == weapons
    assert context["offhand_filter_classes"] == offhands
    sim = FilterSimulator.from_text(result["filter_text"])
    for base in ("Searing Wand", "Gemini Bow", "Siege Crossbow"):
        hit = sim.evaluate(SimulatedDropItem(base_type=base, item_level=83, area_level=82))
        assert (hit.meta_type == "build_upgrade") == (base == upgrade)


def _partial_skill_filter(tmp_path, monkeypatch, preset, character, skill, gear="", **options):
    from poe2brain.mcp import common

    monkeypatch.setattr(common, "get_pob_slot_snapshot_path", lambda slot: tmp_path / "test.xml")
    xml = (
        f'<PathOfBuilding2><Build className="{character}" level="82" targetVersion="0_1" '
        'mainSocketGroup="2"><PlayerStat stat="Life" value="1750"/></Build><Skills>'
        '<Skill><Gem nameSpec="Gas Arrow" enabled="true"/></Skill>'
        f'<Skill><Gem nameSpec="{skill}" level="15" enabled="true"/></Skill>'
        f'</Skills><Items activeItemSet="1">{gear}</Items></PathOfBuilding2>'
    )
    result = poe2_filter_generate(offline=True, preset=preset, pob=xml, slot="test", **options)
    context = result["build_context"]
    assert context["main_skill"] == skill
    sim = FilterSimulator.from_text(result["filter_text"])

    assert not result["validation"]["diagnostics"]

    def match(base, rarity="Normal", item_level=83, **properties):
        return sim.evaluate(
            SimulatedDropItem(
                base_type=base, rarity=rarity, item_level=item_level, area_level=82, **properties
            )
        )

    return context, match


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize(
    "character,skill,weapons,offhands,base",
    [
        ("Ranger", "Armour Piercing Rounds", ["Crossbows"], [], "Siege Crossbow"),
        ("Mercenary", "Ice Shot", ["Bows"], ["Quivers"], "Gemini Bow"),
        ("Ranger", "Explosive Grenade", ["Crossbows"], [], "Siege Crossbow"),
        ("Mercenary", "Spark", ["Wands", "Sceptres", "Staves"], ["Foci"], "Searing Wand"),
        ("Ranger", "Fire Trap", ["Traps"], [], None),
        ("Ranger", "Siege Ballista", [], [], None),
        ("", "Siege Ballista", [], [], None),
        ("Ranger", "Dark Effigy", [], [], None),
    ],
)
def test_player_skill_without_native_data(
    tmp_path, monkeypatch, preset, character, skill, weapons, offhands, base
):
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "absent"))
    context, match = _partial_skill_filter(tmp_path, monkeypatch, preset, character, skill)
    assert context["weapon_filter_classes"] == weapons
    assert context["offhand_filter_classes"] == offhands
    for drop in ("Siege Crossbow", "Gemini Bow", "Searing Wand"):
        hit = match(drop)
        assert (hit.meta_type == "build_upgrade") == (drop == base)
        if drop == base:
            assert hit.action == "Show"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize(
    "skill,weapons",
    [
        ("Siege Ballista", ["Crossbows"]),
        ("Armour Piercing Rounds", ["Crossbows"]),
        ("Shockwave Totem", []),
        ("Dark Effigy", []),
        ("Ice Strike", ["Quarterstaves"]),
    ],
)
def test_native_weapon_requirements_apply_to_player_action(
    tmp_path, monkeypatch, preset, skill, weapons
):
    from poe2brain.discovery.mig.pob2_blindspot import find_pob2_src
    from poe2brain.pob.bootstrap import is_pob2_commit_current

    if not find_pob2_src() or not is_pob2_commit_current():
        pytest.skip("Pinned PoB2 skill data not installed")
    context, match = _partial_skill_filter(tmp_path, monkeypatch, preset, "Ranger", skill)
    assert context["weapon_filter_classes"] == weapons
    assert context["offhand_filter_classes"] == []
    assert match("Gemini Bow").meta_type != "build_upgrade"
    if weapons == ["Crossbows"]:
        hit = match("Siege Crossbow")
        assert (hit.action, hit.meta_type) == ("Show", "build_upgrade")


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_equipped_weapon_and_explicit_filter_rule_take_priority(tmp_path, monkeypatch, preset):
    gear = (
        '<Item id="1">Rarity: NORMAL\nGemini Bow</Item>'
        '<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet>'
    )
    context, match = _partial_skill_filter(
        tmp_path,
        monkeypatch,
        preset,
        "Mercenary",
        "Armour Piercing Rounds",
        gear,
        highlight_bases=["Siege Crossbow"],
    )
    assert context["weapon_filter_classes"] == ["Bows"]
    assert context["offhand_filter_classes"] == ["Quivers"]
    assert match("Gemini Bow").meta_type == "build_upgrade"
    explicit = match("Siege Crossbow")
    assert (explicit.action, explicit.meta_type) == ("Show", "custom_override")


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_excluded_weapon_keeps_unique_and_other_build_priorities(tmp_path, monkeypatch, preset):
    context, match = _partial_skill_filter(
        tmp_path,
        monkeypatch,
        preset,
        "Ranger",
        "Armour Piercing Rounds",
        hide_classes=["Crossbow", "crossbows", "Jewels"],
    )
    assert context["weapon_filter_classes"] == ["Crossbows"]
    for base in ("Siege Crossbow", "Ruby"):
        for rarity in ("Normal", "Magic", "Rare"):
            hit = match(base, rarity, unidentified_item_tier=5 if rarity == "Rare" else None)
            assert (hit.action, hit.meta_type, hit.meta_tier) == (
                "Hide",
                "custom_override",
                "hide_class",
            )
        unique = match(base, "Unique")
        assert unique.action == "Show" and unique.meta_type != "custom_override"
    assert match("Cavalry Boots").meta_tier == "pob_top_armours_ilvl82"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
@pytest.mark.parametrize(
    "hide,excluded,retained",
    [("Bows", "Gemini Bow", "Visceral Quiver"), ("Quivers", "Visceral Quiver", "Gemini Bow")],
)
def test_partial_exclusion_retains_other_weapon_priorities(
    tmp_path, monkeypatch, preset, hide, excluded, retained
):
    _, match = _partial_skill_filter(
        tmp_path, monkeypatch, preset, "Mercenary", "Ice Shot", hide_classes=[hide]
    )
    for base in (excluded, retained):
        high = match(base)
        tiered = match(base, "Rare", item_level=72, unidentified_item_tier=5)
        if base == retained:
            assert high.meta_tier == "pob_top_weapons_ilvl81"
            assert tiered.meta_tier == "pob_unid_tiered_weapons"
        else:
            assert high.meta_tier == tiered.meta_tier == "hide_class"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_explicit_priorities_precede_class_exclusions_within_their_limits(
    tmp_path, monkeypatch, preset
):
    _, match = _partial_skill_filter(
        tmp_path,
        monkeypatch,
        preset,
        "Mercenary",
        "Ice Shot",
        hide_classes=["Bows", "Quivers"],
        highlight_bases=["Gemini Bow:82"],
        chancing_bases=["Gemini Bow"],
    )
    assert match("Gemini Bow", "Rare", 82).meta_tier == "highlight_base_ilvl82"
    assert match("Gemini Bow", "Normal", 81).meta_tier == "chancing_base"
    assert match("Gemini Bow", "Magic", 81).meta_tier == "hide_class"
    assert match("Visceral Quiver").meta_tier == "hide_class"
    assert match("Gemini Bow", "Unique").action == "Show"


@pytest.mark.parametrize("options", [{"preset": "cn-very-strict"}, {"strictness": "very_strict"}])
def test_excluding_all_gear_omits_empty_priorities(options):
    from poe2brain.filters.coop import (
        ARMOUR_FILTER_CLASSES,
        OFFHAND_FILTER_CLASSES,
        WEAPON_FILTER_CLASSES,
    )

    hidden = [
        *WEAPON_FILTER_CLASSES,
        *OFFHAND_FILTER_CLASSES,
        *ARMOUR_FILTER_CLASSES,
        "Rings",
        "Amulets",
        "Belts",
    ]
    result = poe2_filter_generate(offline=True, hide_classes=hidden, **options)
    assert not result["validation"]["diagnostics"]
    sim = FilterSimulator.from_text(result["filter_text"])
    assert sim.evaluate(SimulatedDropItem(base_type="Gold Ring")).meta_tier == "hide_class"
    assert sim.evaluate(SimulatedDropItem(base_type="Ruby")).action == "Show"
    assert sim.evaluate(SimulatedDropItem(base_type="Gold Ring", rarity="Unique")).action == "Show"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_excluded_class_does_not_mask_invalid_class_or_missing_audio(tmp_path, preset):
    out = tmp_path / "installed.filter"
    out.write_text("existing")
    options = dict(offline=True, out_path=str(out), preset=preset, pob="archetype:ice_shot_deadeye")
    invalid = poe2_filter_generate(**options, hide_classes=["Bows", "NotAClass"])
    assert "NotAClass" in invalid["error"]
    missing = poe2_filter_generate(
        **options, hide_classes=["Bows", "Quivers"], sound_mode="neversink-custom"
    )
    assert "missing_custom_sound_file" in missing["error"]
    assert out.read_text() == "existing"


@pytest.mark.parametrize("hide_boots", [False, True])
def test_campaign_restyle_exclusions_apply_to_each_priority(hide_boots):
    from poe2brain.filters.neversink import NeverSinkAdapter
    from poe2brain.models.filters import BuildFilterContext, FilterCustomRules

    result = NeverSinkAdapter().restyle_and_heal(
        source_filter_text="Show\n\tSetFontSize 30\n",
        build_context=BuildFilterContext(level=20, weapon_filter_classes=["Bows"]),
        custom_rules=FilterCustomRules(hide_classes=["Bows", "Boots"] if hide_boots else ["Bows"]),
    )
    assert not result.validation.diagnostics
    sim = FilterSimulator.from_text(result.filter_text)
    boots = sim.evaluate(
        SimulatedDropItem(base_type="Cavalry Boots", rarity="Magic", area_level=35)
    )
    assert boots.meta_tier == ("hide_class" if hide_boots else "day0_campaign_boots_ms")
    assert sim.evaluate(SimulatedDropItem(base_type="Gemini Bow", area_level=35)).action == "Hide"


@pytest.mark.parametrize("preset", [None, "cn-very-strict"])
def test_remaining_crafting_base_keeps_magic_and_rare_after_chancing(preset):
    result = poe2_filter_generate(
        offline=True,
        preset=preset,
        hide_classes=["Rings", "Amulets"],
        chancing_bases=["Heavy Belt"],
    )
    assert not result["validation"]["diagnostics"]
    sim = FilterSimulator.from_text(result["filter_text"])
    for rarity in ("Normal", "Magic", "Rare", "Unique"):
        hit = sim.evaluate(SimulatedDropItem(base_type="Heavy Belt", rarity=rarity, item_level=84))
        assert hit.action == "Show"
        if rarity == "Normal":
            assert hit.meta_tier == "chancing_base"
        elif rarity == "Unique":
            assert hit.meta_type in {"unique", "uniques"}
        else:
            assert hit.meta_type in {"craft", "crafting_bases"}


def test_explicit_rule_conflict_is_still_reported():
    result = poe2_filter_generate(
        offline=True,
        preset="cn-very-strict",
        hide_classes=["Bows"],
        highlight_bases=["Gemini Bow"],
        chancing_bases=["Gemini Bow"],
    )
    assert "shadowed_rule" in result["error"]


def test_cli_exclusion_with_strictness_alias(tmp_path, monkeypatch):
    from poe2brain.mcp import common

    monkeypatch.setattr(common, "get_pob_slot_snapshot_path", lambda slot: tmp_path / "test.xml")
    result = CliRunner().invoke(
        app,
        [
            "filter",
            "generate",
            "--offline",
            "--json",
            "--strictness",
            "very-strict",
            "--pob",
            "archetype:ice_shot_deadeye",
            "--hide-class",
            "Bows,Quivers",
            "--highlight-base",
            "Gemini Bow:82",
        ],
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert not payload["validation"]["diagnostics"]
    sim = FilterSimulator.from_text(payload["filter_text"])
    assert sim.evaluate(SimulatedDropItem(base_type="Gemini Bow", item_level=82)).action == "Show"
    assert sim.evaluate(SimulatedDropItem(base_type="Gemini Bow", item_level=81)).action == "Hide"
    assert (
        sim.evaluate(SimulatedDropItem(base_type="Visceral Quiver", item_level=82)).action == "Hide"
    )
