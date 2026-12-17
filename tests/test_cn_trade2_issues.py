# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import runpy
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import REPO_ROOT, GameRealm, get_game_realm
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_module, poe2_trade_link
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item, resolve_trade_category
from poe2brain.trade.link_builder import (
    build_trade_link,
    build_weighted_sum_trade_query,
    list_trade_presets,
    search_trade_stats,
)

LEAGUE = "瓦尔克拉斯征服者"
BOW = """物品类别：弓
稀 有 度：稀有
风暴 命运
双子之弓
--------
品质：+20%
物理伤害：100 至 200
元素伤害：10-20，20-30
攻击速度：1.5
暴击率：7.5%
--------
需求：等级 65，敏捷 120
--------
物品等级：82
--------
+80 生命上限（破裂）
火焰抗性 +30% （亵渎）
+10 力量（固定词缀）
+5 敏捷（符文）
--------
无法交易"""


@pytest.fixture(autouse=True)
def cn(monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2_REALM", "cn")
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")

    def forbidden(*args, **kwargs):
        pytest.fail("CN links and pricing must not request listings or international rates")

    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(common, "get_trade2_client", forbidden)
    monkeypatch.setattr(common, "get_economy_service", forbidden)
    monkeypatch.setattr(common, "get_trade_advisor", forbidden)


def decode(url, mode="search", league=LEAGUE):
    parsed = urlsplit(url)
    assert (parsed.scheme, parsed.netloc) == ("https", "poe.game.qq.com")
    assert parsed.path == f"/trade2/{mode}/poe2/{quote(league, safe='')}"
    return json.loads(parse_qs(parsed.query)["q"][0])


def test_localization_sync_keeps_flat_and_split_ee2_matchers():
    sync = runpy.run_path(str(REPO_ROOT / "scripts" / "sync_build_names_zh.py"))
    first = {"ref": "Allocates #", "matchers": [{"string": "配置 A", "value": 1}]}
    second = {"ref": "Allocates #", "matchers": [{"string": "配置 B", "value": 2}]}
    flat = {"ref": "# Mana", "matchers": [{"string": "# 魔力"}]}
    raw = json.dumps(flat) + "\n" + json.dumps({"stats": [first, second, first]})
    assert sync["ee2_stat_matchers"](raw) == {
        "# Mana": flat["matchers"],
        "Allocates #": first["matchers"] + second["matchers"],
    }


@pytest.mark.parametrize("fast", [True, False])
def test_weapon_and_affix_domains(fast):
    item = parse_clipboard_item(BOW, bundle=None if fast else get_default_bundle())
    assert (item.name, item.base_type, item.quality, item.item_level) == (
        "风暴 命运",
        "Gemini Bow",
        20,
        82,
    )
    assert item.physical_dps == 225
    assert item.elemental_dps == 60
    assert item.critical_hit_chance == 7.5
    assert (item.requirements.level, item.requirements.dexterity) == (65, 120)
    assert item.fractured and "无法交易" in item.raw_text
    assert [(m.domain.value, m.trade_stat_ids[0]) for m in item.mods] == [
        ("fractured", "fractured.stat_3299347043"),
        ("desecrated", "desecrated.stat_3372524247"),
        ("implicit", "implicit.stat_4080418644"),
        ("rune", "rune.stat_3261801346"),
    ]


def test_armour_multiline_requirements_and_waystone():
    item = parse_clipboard_item(
        "物品类别：胸甲\n稀有度：稀有\n风暴\n皮革背心\n--------\n护甲：120\n闪避值：320\n"
        "--------\n需求：\n等级：62\n力量：90\n智慧：32\n--------\n物品等级：80"
    )
    assert (item.base_type, item.armour, item.evasion) == ("Leather Vest", 120, 320)
    assert (
        item.requirements.level,
        item.requirements.strength,
        item.requirements.intelligence,
    ) == (62, 90, 32)
    stone = parse_clipboard_item(
        "物品类别：引路石\n稀有度：一般\n引路石（ 15 阶）\n--------\n"
        "可复活次数：2\n引路石掉落几率：+120%"
    )
    assert (
        decode(build_trade_link(base_type="Waystone (Tier 15)").trade_url)["query"]["type"]
        == "引路石（ 15 阶）"
    )
    assert (stone.waystone_tier, stone.waystone_revives, stone.waystone_drop_chance_pct) == (
        15,
        2,
        120,
    )


@pytest.mark.parametrize(
    ("label", "base", "category"),
    [
        ("陷阱", "集束陷阱", "weapon.trap"),
        ("魔符", "易形魔符", "weapon.talisman"),
        ("箭袋", "火灵箭袋", "armour.quiver"),
        ("珠宝", "翡翠", "jewel"),
        ("石板", "裂隙石板", "map.tablet"),
        ("战弩", "战弩", "weapon.crossbow"),
        ("咒符", "融冰咒符", "flask.charm"),
        ("战矛", "战矛", "weapon.spear"),
    ],
)
def test_classes_match_trade_categories(label, base, category):
    item = parse_clipboard_item(f"物品类别：{label}\n稀有度：稀有\n风暴\n{base}")
    assert resolve_trade_category(item) == category
    assert build_trade_link(category=label).category == category


@pytest.mark.parametrize(
    ("league", "slug"),
    [
        ("sc", LEAGUE),
        ("专家", LEAGUE + "（专家）"),
        ("Standard", "永久"),
        ("永久（专家）", "永久（专家）"),
    ],
)
def test_league_and_localized_queries(league, slug):
    result = build_trade_link(league=league, unique_name="Headhunter", base_type="重革腰带")
    assert result.league == slug
    assert result.trade_url == result.prefilled_url
    payload = decode(result.trade_url, league=slug)
    assert payload == result.trade2_query
    assert payload["query"]["name"] == "猎首"
    assert payload["query"]["type"] == "重革腰带"
    assert result.unique_name == "Headhunter"
    assert not result.verified and result.total_matches is None and result.distribution is None
    assert "登录" in "".join(result.cn_filter_guide)


@pytest.mark.parametrize("status", ["online", "available", "securable"])
def test_cn_status_and_stats(status):
    result = build_trade_link(
        base_type="蓝玉戒指",
        status=status,
        stats=["生命上限：80", "火焰抗性 +30%"],
        max_price="2神圣石",
        price_currency="神圣石",
        sort="price_asc",
    )
    query = decode(result.trade_url)["query"]
    assert result.status == query["status"]["option"] == "securable"
    if status != "securable":
        assert status in "".join(result.warnings)
    assert query["type"] == "蓝玉戒指"
    assert query["stats"][0]["filters"] == [
        {"id": "explicit.stat_3299347043", "value": {"min": 80}},
        {"id": "explicit.stat_3372524247", "value": {"min": 30}},
    ]
    assert query["filters"]["trade_filters"]["filters"]["price"] == {"option": "divine", "max": 2}


def test_synced_cn_roll_and_anoint_option():
    result = build_trade_link(stats=["伏击技能的伤害提高 24%", "配置 花式杂耍"])
    assert decode(result.trade_url)["query"]["stats"][0]["filters"] == [
        {"id": "explicit.stat_4245807640", "value": {"min": 24}},
        {"id": "enchant.stat_2954116742", "value": {"option": 14865}},
    ]


def test_exchange_static_tags_and_chinese_names():
    result = build_trade_link(
        exchange_want=["神圣石", "巧匠石", "引路石（ 15 阶）"],
        exchange_have=["崇高石", "gcp", "scrap", "bauble", "whetstone", "etcher"],
        min_stock=5,
        league="hc",
    )
    payload = decode(result.trade_url, "exchange", LEAGUE + "（专家）")
    assert (
        payload
        == result.trade2_query
        == {
            "exchange": {
                "want": ["divine", "artificers", "waystone-15"],
                "have": ["exalted", "gcp", "scrap", "bauble", "whetstone", "etcher"],
                "minimum": 5,
                "status": {"option": "securable"},
            }
        }
    )
    assert result.verified is False and result.total_matches is None
    key = build_trade_link(exchange_want="扎洛卡的圣物厅钥匙：禁域面容", exchange_have="ex")
    assert decode(key.trade_url, "exchange")["exchange"]["want"] == ["sandstorm-visage"]


def test_tencent_unique_labels_roundtrip():
    for name, en in [
        ("浮华", "The Adorned"),
        ("轰天雷", "Thunderfist"),
        ("血色摇篮", "Cradle of Blood"),
        ("君王之缰", "Reins of the Lord"),
        ("悔恨", "Penance"),
        ("玄锋", "Sable Edge"),
    ]:
        for value in (name, en):
            result = build_trade_link(unique_name=value)
            assert decode(result.trade_url)["query"]["name"] == name
            assert name in "".join(result.cn_filter_guide)
    item = parse_clipboard_item("物品类别：珠宝\n稀有度：传奇\n浮华\n宝钻")
    assert item.name == "The Adorned"


def test_tencent_category_groups_and_rarities():
    for label, category in [
        ("任何护甲", "armour"),
        ("任意终局物品", "map"),
        ("任意远程武器", "weapon.ranged"),
        ("任何增幅器", "currency.socketable"),
    ]:
        link = build_trade_link(category=label, rarity="任何非传奇")
        filters = decode(link.trade_url)["query"]["filters"]["type_filters"]["filters"]
        assert filters["category"]["option"] == category
        assert filters["rarity"]["option"] == "nonunique"


def test_presets_and_weights():
    assert not search_trade_stats("explicit.stat_1714706956")
    with pytest.raises(ValueError, match="国服"):
        build_trade_link(stats=["explicit.stat_1714706956"])
    for preset in list_trade_presets():
        link = build_trade_link(preset=preset.name, live=False)
        assert decode(link.trade_url) == link.trade2_query
    weighted = build_weighted_sum_trade_query("戒指", {"生命上限": 2}, max_price_exalted=10)
    assert weighted["league"] == LEAGUE
    assert decode(weighted["trade_url"])["query"] == weighted["query"]
    link = build_trade_link(category="戒指", weighted_stats=["生命上限:2"], live=False)
    assert not any("click Sum" in note for note in link.warnings)


@pytest.mark.parametrize(
    "options",
    [
        {"category": "invalid.slot"},
        {"league": "ssf"},
        {"min_map_exp": 10},
        {"exchange_want": "invalid-tag", "exchange_have": "ex"},
    ],
)
def test_reject_unsupported_filters(options):
    with pytest.raises(ValueError, match="国服"):
        build_trade_link(**options)


@pytest.mark.parametrize(
    ("cmd", "mode"),
    [
        (["trade", "check", "--text", BOW], "search"),
        (["trade", "upgrades", "--equip-slot", "Ring", "--max-exalted", "40"], "search"),
        (["trade", "plan", "--budget", "2d", "--equip-slot", "Ring"], "search"),
        (["econ", "price", "神圣石"], "exchange"),
        (["econ", "rates"], "exchange"),
    ],
)
def test_cli_price_handoff(cmd, mode):
    result = CliRunner().invoke(app, [*cmd, "--json"])
    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["error_type"] == "RealmUnavailableError" and data["verified"] is False
    assert "登录" in data["hint"] and "pathofexile.com" not in result.stdout
    payload = decode(data["browser_url"], mode)
    if cmd[1] == "plan":
        assert "--offers" in data["hint"]
    if cmd[1] == "upgrades":
        assert payload["query"]["filters"]["trade_filters"]["filters"]["price"]["max"] == 40
    if cmd[1] == "price":
        assert payload["exchange"]["want"] == ["divine"]
        assert payload["exchange"]["have"] == ["exalted"]
    if cmd[1] == "check":
        assert "无法交易" in data["hint"]
        assert (
            payload["query"]["filters"]["type_filters"]["filters"]["category"]["option"]
            == "weapon.bow"
        )


def test_cli_realm_is_per_invocation(monkeypatch):
    monkeypatch.setenv("POE2_REALM", "international")
    runner = CliRunner()
    for args in [["--realm", "cn", "trade", "link"], ["trade", "link", "--realm", "cn"]]:
        run = runner.invoke(app, [*args, "--offline", "--json"])
        assert run.exit_code == 0, run.output
        decode(json.loads(run.stdout)["trade_url"])
        assert get_game_realm() == GameRealm.INTERNATIONAL
    assert "pathofexile.com" in build_trade_link(live=False).trade_url


@pytest.mark.parametrize("command", ["link", "search"])
def test_realm_prefix_preserves_bare_corrupted_switch(command):
    result = CliRunner().invoke(
        app, ["--realm", "cn", "trade", command, "--corrupted", "--base", "蓝玉戒指", "--json"]
    )
    assert result.exit_code == 0, result.output
    query = decode(json.loads(result.stdout)["trade_url"])["query"]
    assert query["type"] == "蓝玉戒指"
    assert query["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "true"}


@pytest.mark.parametrize(
    ("alias", "want", "have"),
    [
        ("神圣", "divine", "exalted"),
        ("崇高", "exalted", "divine"),
        ("混沌", "chaos", "exalted"),
        ("d", "divine", "exalted"),
        ("e", "exalted", "divine"),
    ],
)
def test_price_aliases_open_currency_exchange(alias, want, have):
    result = CliRunner().invoke(app, ["econ", "price", alias, "--json"])
    assert result.exit_code == 1
    exchange = decode(json.loads(result.stdout)["browser_url"], "exchange")["exchange"]
    assert exchange["want"] == [want] and exchange["have"] == [have]


def test_currency_clipboard_uses_exchange_instead_of_equipment_search():
    text = "物品类别：可堆叠通货\n稀有度：通货\n神圣石\n--------\n堆叠数量：2/10"
    result = CliRunner().invoke(app, ["trade", "check", "--text", text, "--json"])
    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert decode(data["browser_url"], "exchange")["exchange"]["want"] == ["divine"]
    assert "用崇高石兑换神圣石" in data["hint"]


async def test_mcp_direct_and_module():
    direct = poe2_trade_link(category="陷阱", stats="生命上限>=80")
    assert decode(direct["trade_url"]) == direct["trade2_query"]
    for tool, args in [
        ("poe2_currency_price", {"query": "猎首"}),
        ("poe2_price_check", {"item_text": BOW}),
        ("poe2_find_upgrades", {"equip_slot": "Boots"}),
        ("poe2_plan_upgrades", {"budgets": "2d"}),
    ]:
        data = json.loads(await poe2_module("call", "trade", tool, args))
        assert data["game_realm"] == "cn" and "登录" in data["hint"]
        payload = decode(data["trade_url"])
        if tool == "poe2_currency_price":
            assert payload["query"]["name"] == "猎首"


def test_cn_stash_does_not_read_or_reprice_international_history(monkeypatch):
    runner = CliRunner()
    stored = runner.invoke(
        app, ["trade", "stash", "track", "--text", BOW, "--no-live-trade", "--json"]
    )
    assert stored.exit_code == 0, stored.output
    assert json.loads(stored.stdout)["league"] == LEAGUE
    command = ["trade", "stash", "history", "--json"]
    assert len(json.loads(runner.invoke(app, command).stdout)["history"]) == 1
    monkeypatch.setenv("POE2_REALM", "international")
    assert json.loads(runner.invoke(app, command).stdout)["history"] == []
    diff = runner.invoke(app, ["trade", "stash", "diff", "--json"])
    assert json.loads(diff.stdout)["diff"] is None
