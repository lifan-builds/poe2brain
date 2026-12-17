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
from poe2brain.config import DEFAULT_LEAGUE, get_gamedata_db_path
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
            42,
            [
                "Soul Core of Azcapa",
                "Flesh Catalyst",
                "Sanguar Thread",
                "Djinn Barya",
                "Sovereign Alloy",
                "Essence of the Body",
            ],
        ),
        ("T3", "2", 220, 2, 39, ["Exalted Orb", "Orb of Alchemy", "Iron Rune", "Sanguar Resin"]),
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
    assert drop("Antler Focus", "Unique").sound.sound == "3"
    assert drop("Golden Hoop", "Unique").action == "Show"
    assert drop("Aged Cuffs", "Unique").action == "Show"
    for base, ex in (("Heavy Belt", 10000), ("Gold Ring", 1), ("Sapphire", 2), ("Emerald", 120)):
        assert result.price_summary["shared_max_ex"][base] == ex
        hit = drop(base, "Unique")
        assert (hit.action, hit.meta_tier) == ("Show", "multi_unique_ambiguous")
        assert (hit.sound.sound, hit.sound.volume) == ("3", 300)
        assert hit.font_size == (45 if ex >= 100 else 42)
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
            hit = drop(base, rarity, item_level=81)
            assert hit.action == "Show", (base, rarity)
            assert (hit.beam.color, hit.minimap_icon.shape) == (beam, shape)
            assert (hit.border_color.to_hex(), hit.font_size) == (border, 42)
            assert (hit.sound.sound, hit.sound.volume) == ("4", 250)
    for rarity in ("Normal", "Magic", "Rare"):
        assert drop("Gold Ring", rarity, item_level=80).action == "Hide"
        assert drop("Crude Bow", rarity, item_level=82).action == "Hide"
        for prop in ({"quality": 21}, {"sockets": 3}, {"fractured_item": True}):
            assert drop("Crude Bow", rarity, **prop).meta_tier == rarity.lower()
    for n in (4, 5):
        assert drop("Crude Bow", "Rare", unidentified_item_tier=n).font_size == 45


def test_endgame_exceptions_and_clutter(drop):
    assert drop("Waystone (Tier 14)").action == "Hide"
    for base, corrupted, size in [
        ("Waystone (Tier 15)", False, 42),
        ("Waystone (Tier 15)", True, 45),
        ("Waystone (Tier 16)", False, 45),
        ("Breach Tablet", False, 42),
    ]:
        hit = drop(base, corrupted=corrupted)
        assert (hit.font_size, hit.sound.sound, hit.sound.volume) == (size, "5", 300)
    for gem in ("Skill", "Spirit"):
        assert drop(f"Uncut {gem} Gem (Level 18)").action == "Hide"
        for level in (19, 20):
            assert drop(f"Uncut {gem} Gem (Level {level})").meta_tier == f"level_{level}"
            assert drop(f"Uncut {gem} Gem", item_level=level).action == "Show"
    for base in ("Ultimate Life Flask", "Ultimate Mana Flask", "Golden Charm"):
        assert drop(base, item_level=82).action == "Show"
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
            assert int(values["SetFontSize"][0]) >= 38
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
