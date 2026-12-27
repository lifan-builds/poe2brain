# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import GameRealm
from poe2brain.mcp import core_tools, knowledge_tools
from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.items import ParsedItem
from poe2brain.trade import build_search
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item, resolve_trade_category
from poe2brain.trade.link_builder import build_trade_link
from poe2brain.trade.ranking import public_budget_body
from poe2brain.trade.stat_matcher import STAT_ID_RE, build_natural_trade_query, match_mod_line


@pytest.fixture(autouse=True)
def international(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL)


def cli(*args):
    result = CliRunner().invoke(app, ["trade", *args, "--offline", "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_relic_percentage_rolls_match_inverted_trade_templates():
    result = build_trade_link(
        category="relic",
        base_type="Tapestry Relic",
        stats=["Bosses take 28% increased Damage", "10% reduced Merchant Prices"],
        live=False,
    )
    assert result.trade2_query["query"]["stats"] == [
        {
            "type": "and",
            "filters": [
                {"id": "sanctum.stat_3226329527", "value": {"min": 28}},
                {"id": "sanctum.stat_3096446459", "value": {"min": 10}},
            ],
        }
    ]


def test_dedicated_filters_all_surfaces():
    by_group = {
        "equipment_filters": "dps pdps edps aps crit ar ev es block spirit rune_sockets",
        "type_filters": "ilvl quality",
        "misc_filters": "gem_level gem_sockets",
        "req_filters": "level",
    }
    args = {"max_str": 87, "max_dex": 155, "max_int": 190}
    expected = {}
    for group, keys in by_group.items():
        expected[group] = {"filters": {}}
        for key in keys.split():
            lo, hi = (1.25, 1.75) if key == "aps" else (1, 3)
            args["min_" + key] = lo
            args["max_" + key] = hi
            wire = "lvl" if key == "level" else key
            expected[group]["filters"][wire] = {"min": lo, "max": hi}
    expected["req_filters"]["filters"].update(str={"max": 87}, dex={"max": 155}, int={"max": 190})
    flags = [part for k, v in args.items() for part in ("--" + k.replace("_", "-"), str(v))]
    result = build_trade_link(**args, live=False).trade2_query
    assert result["query"]["filters"] == expected
    assert cli("search", *flags)["trade2_query"] == result
    assert core_tools.poe2_trade_link(**args, live=False)["trade2_query"] == result


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--corrupted"], "true"),
        (["--corrupted", "yes"], "true"),
        (["--corrupted", "no"], "false"),
        (["--uncorrupted"], "false"),
        (["--corrupted", "any"], None),
    ],
)
def test_explicit_corruption_overrides_budget_and_preset(args, expected):
    result = cli("link", "--preset", "ms_boots", "--max-price", "25ex", *args)
    filters = result["trade2_query"]["query"]["filters"]
    misc = filters.get("misc_filters", {}).get("filters", {})
    assert misc.get("corrupted", {}).get("option") == expected


@pytest.mark.parametrize(
    ("status", "option"),
    [("online", "online"), ("securable", "securable"), ("buyout-only", "securable")],
)
def test_status_type_and_league(status, option):
    result = cli(
        "search",
        "--" + status,
        "--base-type",
        "Breach Ring",
        "--rarity",
        "magic",
        "--league",
        "Standard",
    )
    assert result["league"] == "Standard"
    query = result["trade2_query"]["query"]
    assert query["type"] == "Breach Ring"
    assert query["status"] == {"option": option}
    assert query["filters"]["type_filters"]["filters"]["rarity"] == {"option": "magic"}


def test_all_four_groups_keep_exact_link_and_hard_public_constraints():
    result = cli(
        "search",
        "--category",
        "ring",
        "--stat",
        "explicit:life:55:130",
        "--weight",
        "total res:2.5",
        "--weight",
        "mana:-0.5",
        "--min-weight",
        "80",
        "--count-stat",
        "fire res:25",
        "--count-stat",
        "cold res:20:40",
        "--min-count",
        "1",
        "--not-stat",
        "light radius",
        "--max-price",
        "55ex",
    )
    body = result["trade2_query"]
    assert json.loads(parse_qs(urlparse(result["prefilled_url"]).query)["q"][0]) == body
    assert body["sort"] == {"statgroup.0": "desc"}
    groups = body["query"]["stats"]
    assert [g["type"] for g in groups] == ["weight", "and", "count", "not"]
    assert groups[0]["value"] == {"min": 80}
    assert [t["value"] for t in groups[0]["filters"]] == [{"weight": 2.5}, {"weight": -0.5}]
    assert groups[1]["filters"] == [
        {"id": "explicit.stat_3299347043", "value": {"min": 55, "max": 130}}
    ]
    assert groups[2]["value"] == {"min": 1}
    assert groups[2]["filters"][1]["value"] == {"min": 20, "max": 40}
    assert groups[3]["filters"] == [{"id": "explicit.stat_1263695895"}]
    original = deepcopy(body)
    public = public_budget_body(body)
    assert public["query"]["stats"] == groups[1:]
    assert public["sort"] == {"stat.explicit.stat_3299347043": "desc"}
    assert body == original
    mcp = core_tools.poe2_trade_link(
        category="ring",
        stats="explicit:life:55:130",
        weighted_stats=["total res:2.5", "mana:-0.5"],
        min_weight=80,
        any_stats=["fire res:25", "cold res:20:40"],
        min_any_match=1,
        exclude_stats="light radius",
        max_price="55ex",
        live=False,
    )
    assert mcp["trade2_query"] == body
    for link in (result, mcp):
        assert any("click Sum" in note for note in link["warnings"])


def test_weighted_link_respects_explicit_price_sort():
    link = build_trade_link(
        category="ring", weighted_stats=["total res:2"], sort="price_asc", live=False
    )
    assert link.trade2_query["sort"] == {"price": "asc"}
    assert not any("click Sum" in note for note in link.warnings)


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ({"stats": ["speed:5"]}, "Ambiguous.*stat_"),
        ({"stats": ["explicit.stat_98765432100:5"]}, "Unknown Trade2 stat ID"),
        ({"weighted_stats": ["unicorn fire resistance:1"]}, "Unrecognized"),
        ({"stats": ["life:30:10"]}, "exceeds"),
        ({"stats": ["life:bad"]}, "Invalid stat"),
        ({"stats": ["life:80", "life <= 70"]}, "exceeds"),
        ({"weighted_stats": ["life:0"]}, "non-zero"),
        ({"min_weight": 1}, "require"),
        ({"min_any_match": 2, "any_stats": ["life:55", "life:55"]}, "distinct"),
        ({"min_any_match": 1}, "require"),
        ({"min_spirit": 50, "max_spirit": 10}, "exceeds"),
        ({"online": True, "buyout_only": True}, "Choose"),
        ({"sort": "weight_desc"}, "requires"),
        ({"from_build": "unused"}, "equipment category"),
    ],
)
def test_invalid_inputs_fail_before_http(args, error):
    with pytest.raises(ValueError, match=error):
        build_trade_link(**args, trade2_client=MagicMock())


@pytest.mark.parametrize(
    "preset",
    [
        "ms_boots",
        "es_res",
        "ev_life_res",
        "spirit_body",
        "phys_bow",
        "ele_bow",
        "caster_wand",
        "sceptre_spirit",
        "poison_attack",
        "attack_gloves",
        "crit_amulet",
        "proj_quiver",
        "res_fill",
    ],
)
def test_preset_catalog_roundtrip(preset):
    ids = {tid for _, tid, _ in get_default_bundle().official_stats_flat}
    link = build_trade_link(preset=preset, live=False, max_price=150)
    query = link.trade2_query["query"]
    assert link.preset == preset
    assert all(f["id"] in ids for g in query["stats"] for f in g["filters"])
    assert query["filters"]["trade_filters"]["filters"]["price"] == {"max": 150}
    if preset == "sceptre_spirit":
        assert query["filters"]["equipment_filters"]["filters"]["spirit"] == {"min": 120}
    if preset == "spirit_body":
        assert any(
            g["type"] == "count" and g["filters"][0]["value"] == {"min": 30} for g in query["stats"]
        )
    if preset == "phys_bow":
        assert link.trade2_query["sort"] == {"pdps": "desc"}
        assert query["stats"][0]["filters"][0]["id"] == "explicit.stat_1202301673"


def test_stat_domains_and_property_bounds():
    for slot, tid in [("bow", "explicit.stat_210067635"), ("gloves", "explicit.stat_681332047")]:
        link = build_trade_link(category=slot, stats=["attack speed:5", "aps:1.2:1.6"], live=False)
        assert link.trade2_query["query"]["stats"][0]["filters"][0]["id"] == tid
        assert link.trade2_query["query"]["filters"]["equipment_filters"]["filters"]["aps"] == {
            "min": 1.2,
            "max": 1.6,
        }


def test_complex_hard_groups_do_not_issue_public_request():
    client = MagicMock()
    result = build_trade_link(
        stats=["life:40"],
        any_stats=["fire res:20", "cold res:20"],
        count_groups=[{"min": 1, "stats": ["mana:20", "int:10"]}],
        exclude_stats=["light radius"],
        trade2_client=client,
    )
    assert not result.verified
    assert len(result.trade2_query["query"]["stats"]) == 4
    client.search.assert_not_called()


def test_build_weights_measure_damage_and_fill_real_deficits(monkeypatch):
    service = MagicMock()
    monkeypatch.setattr(build_search, "BuildService", service)
    svc = service.return_value.__enter__.return_value
    svc.load_build.return_value = SimpleNamespace(level=83, main_skill="Ice Shot")
    stats = {
        "Str": 100,
        "Dex": 160,
        "Int": 90,
        "SpiritCalculated": True,
        "SpiritUnreserved": -35,
        "MissingFireResist": 30,
        "MissingColdResist": 0,
        "MissingChaosResist": 60,
        "ChaosInoculation": True,
        "MainHitDamageType": "Cold",
    }
    svc.inspect_build.return_value = {"raw_pob_stats": stats}
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Body Armour",
        equipped_physical_dps=311,
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_3299347043", stat_label="# to maximum Life", weight=1.5
            )
        ],
    )
    link = cli(
        "search",
        "--from-build",
        "fixture.xml",
        "--category",
        "chest",
        "--max-price",
        "50ex",
        "--max-dex",
        "150",
        "--weight",
        "life:2",
    )
    svc.load_build.assert_called_with("fixture.xml")
    svc.compute_slot_trade_weights.assert_called_with("Body Armour", metric="balanced")
    assert link["build_context"]["spirit_deficit"] == 35
    assert link["build_context"]["damage_type"] == "Cold"
    query = link["trade2_query"]["query"]
    assert query["filters"]["req_filters"]["filters"] == {
        "lvl": {"max": 83},
        "str": {"max": 100},
        "dex": {"max": 150},
        "int": {"max": 90},
    }
    weights = {f["id"]: f["value"]["weight"] for f in query["stats"][0]["filters"]}
    assert weights["explicit.stat_3299347043"] == 2
    assert weights["pseudo.pseudo_total_fire_resistance"] == 1.2
    assert "pseudo.pseudo_total_cold_resistance" not in weights
    assert "pseudo.pseudo_total_chaos_resistance" not in weights
    assert weights["explicit.stat_3981240776"] > 0
    stats["MainHitDamageType"] = "Physical"
    bow = core_tools.poe2_trade_link(category="bow", from_build="export", live=False, max_price=40)
    assert bow["trade2_query"]["query"]["filters"]["equipment_filters"]["filters"]["pdps"] == {
        "min": 311
    }
    ring = build_trade_link(category="ring", from_build="export", live=False)
    assert ring.trade2_query["query"]["filters"]["req_filters"]["filters"] == {"lvl": {"max": 83}}


def test_exact_gem_fields_and_conflicting_range():
    result = cli("search", "--category", "gem", "--gem-level", "19", "--gem-sockets", "5")
    expected = {"gem_level": {"min": 19, "max": 19}, "gem_sockets": {"min": 5, "max": 5}}
    assert result["trade2_query"]["query"]["filters"]["misc_filters"]["filters"] == expected
    mcp = core_tools.poe2_trade_link(category="gem", gem_level=19, gem_sockets=5, live=False)
    assert mcp["trade2_query"] == result["trade2_query"]
    with pytest.raises(ValueError, match="exceeds"):
        build_trade_link(gem_level=19, max_gem_level=17, live=False)


@pytest.mark.parametrize(
    ("category", "expected"),
    [("helmet", "explicit.stat_4052037485"), ("ring", "explicit.stat_3489782002")],
)
def test_local_defensive_mod_resolution(category, expected):
    link = build_trade_link(category=category, stats=["es:25"], live=False)
    assert link.resolved_filters[0].trade_ids == [expected]


def test_crest_shield_base_uses_shield_defence_weights():
    base = "Blacksteel Crest Shield"
    assert resolve_trade_category(ParsedItem(base_type=base)) == "armour.shield"
    body = build_trade_link(base_type=base, max_price=10, live=False).trade2_query
    assert body["sort"] == {"statgroup.0": "desc"}
    group = body["query"]["stats"][0]
    assert group["type"] == "weight"
    assert {f["id"]: f["value"]["weight"] for f in group["filters"]} == {
        "pseudo.pseudo_total_life": 1,
        "pseudo.pseudo_total_resistance": 2,
    }


@pytest.mark.parametrize("alias", ["body", "body_armour", "body-armour", "chest"])
def test_body_trade_category(alias):
    query = cli("link", "--category", alias)["trade2_query"]["query"]
    assert query["filters"]["type_filters"]["filters"]["category"]["option"] == "armour.chest"


@pytest.mark.parametrize(
    "conqueror,option,jewel",
    [
        ("Vorana", 21, "英雄的悲歌"),
        ("Medved", 22, "英雄悲劇"),
        ("Olroth", 23, "Heroic Tragedy"),
        ("Amanamu", 24, "不朽之恨"),
        ("Kulemak", 25, "不朽恨意"),
        ("Kurgal", 26, "Undying Hate"),
        ("Tecrod", 27, "Undying Hate"),
        ("Ulaman", 28, "Undying Hate"),
    ],
)
def test_timeless_conqueror_trade_options(conqueror, option, jewel):
    query = cli("link", "--unique", jewel, "--stat", f"timeless {conqueror}:1234:1234")[
        "trade2_query"
    ]["query"]
    assert query["name"] == ("Heroic Tragedy" if option <= 23 else "Undying Hate")
    assert query["status"] == {"option": "securable"}
    assert query["stats"][0]["filters"] == [
        {"id": "explicit.stat_3418580811", "value": {"option": option, "min": 1234, "max": 1234}}
    ]
    by_id = build_trade_link(stats=[f"explicit.stat_3418580811|{option}"], live=False).trade2_query[
        "query"
    ]
    assert by_id["stats"][0]["filters"][0]["value"] == {"option": option}


@pytest.mark.parametrize("suffix", ["(Amethyst-Topaz)", "(...)", ""])
def test_mageblood_legacy_clipboard_and_trade_option(suffix):
    label = "Legacy of Gold" + suffix
    raw = (
        "Item Class: Belts\nRarity: Unique\nMageblood\nUtility Belt\n--------\nItem Level: 81\n"
        f"--------\n{{ Unique Modifier }}\n{label} — Unscalable Value"
    )
    for bundle in (None, get_default_bundle()):
        (mod,) = parse_clipboard_item(raw, bundle).mods
        assert mod.raw_text == label
        assert mod.trade_stat_ids == ["explicit.stat_264262054|5"]
    for body in (
        build_trade_link(stats=[label], live=False).trade2_query,
        build_natural_trade_query(stat_constraints=[label]),
    ):
        assert body["query"]["stats"][0]["filters"] == [
            {"id": "explicit.stat_264262054", "value": {"option": 5}}
        ]


def test_mageblood_legacy_does_not_remove_unknown_suffix():
    assert match_mod_line("Legacy of Gold(unknown)") is None


def test_natural_trade_query_stat_options():
    body = build_natural_trade_query(
        stat_constraints=[
            "fractured.forgemarked|1",
            "explicit.forgemarked|1",
            ("explicit.stat_3418580811|24", 1200, 1500),
        ]
    )
    assert body["query"]["stats"][0]["filters"] == [
        {"id": "fractured.forgemarked", "value": {"option": 1}},
        {"id": "explicit.forgemarked", "value": {"option": 1}},
        {"id": "explicit.stat_3418580811", "value": {"option": 24, "min": 1200, "max": 1500}},
    ]


def test_trade_stat_schema_covers_official_metadata():
    bundle = get_default_bundle()
    assert len(bundle.official_stats_flat) == bundle.manifest["official_trade2_stat_count"]
    ids = {tid for _, tid, _ in bundle.official_stats_flat}
    assert all(STAT_ID_RE.fullmatch(tid) for tid in ids)
    assert {f"explicit.stat_3418580811|{option}" for option in range(21, 29)} <= ids
    for tid in ("explicit.forgemarked|1", "skill.reap", "sanctum.sanctum_effect_62326"):
        assert tid in ids
        query = build_trade_link(stats=[tid], live=False).trade2_query["query"]
        assert query["stats"][0]["filters"][0]["id"] == tid.partition("|")[0]
    for tid, option, label in (
        ("fractured.forgemarked|1", 1, "Forgemark (Weapons)"),
        ("fractured.forgemarked|11", 11, "Bloodmarked by Komaki"),
    ):
        assert tid in ids
        link = build_trade_link(stats=[tid], live=False)
        assert link.resolved_filters[0].label == label
        assert link.trade2_query["query"]["stats"][0]["filters"] == [
            {"id": "fractured.forgemarked", "value": {"option": option}}
        ]
    for bad in (
        "explicit.stat_",
        "crafted.stat_x",
        "explicit.forgemarked|",
        "fractured.forgemarked|",
        "explicit.stat_3418580811|24|1",
        "skill.stat_no",
        "skill.fake_spell",
        "skill." + "a" * 65,
        "sanctum.sanctum_effect_1x",
    ):
        assert not STAT_ID_RE.match(bad)
    with pytest.raises(ValueError, match="Unknown Trade2"):
        build_trade_link(stats=["explicit.stat_3418580811|99"], live=False)
    with pytest.raises(ValueError, match="Unrecognized"):
        build_trade_link(stats=["timeless unknown"], live=False)
