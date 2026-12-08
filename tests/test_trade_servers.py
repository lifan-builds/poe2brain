# SPDX-License-Identifier: GPL-3.0-only
"""Shared intl / Taiwan trade-server setting used by the CLI, MCP and the buyer dashboard."""

from __future__ import annotations

import json

import pytest

from poe2brain.trade import servers
from poe2brain.trade.link_builder import build_prefilled_trade_url
from poe2brain.trade.trade2_client import Trade2Client, build_trade_url

TW_LEAGUES = [
    {"id": "標準模式", "realm": "poe2", "text": "標準模式"},
    {"id": "專家模式", "realm": "poe2", "text": "專家模式"},
    {"id": "瓦爾克拉斯征服者", "realm": "poe2", "text": "瓦爾克拉斯征服者"},
    {"id": "專家 瓦爾克拉斯征服者", "realm": "poe2", "text": "專家 瓦爾克拉斯征服者"},
]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_TRADE_SERVER", raising=False)
    monkeypatch.setattr(servers, "_fetch_leagues", lambda server: TW_LEAGUES)
    return tmp_path


def test_default_is_intl_and_env_overrides(home, monkeypatch):
    assert servers.get_trade_server() == "intl"
    monkeypatch.setenv("POE2BRAIN_TRADE_SERVER", "台服")
    assert servers.get_trade_server() == "tw"


def test_set_server_keeps_dashboard_settings(home):
    (home / "settings.json").write_text(json.dumps({"league": "x", "port": 8780}), "utf-8")
    servers.set_trade_server("tw")
    data = json.loads((home / "settings.json").read_text("utf-8"))
    assert data == {"league": "x", "port": 8780, "server": "tw"}
    assert servers.get_trade_server() == "tw"
    with pytest.raises(ValueError):
        servers.set_trade_server("cn")


def test_tw_urls_and_leagues(home):
    servers.set_trade_server("tw")
    assert servers.trade2_api_base() == "https://pathofexile.tw/api/trade2"
    assert build_trade_url("Standard", "abc").startswith(
        "https://pathofexile.tw/trade2/search/poe2/%E6%A8%99%E6%BA%96%E6%A8%A1%E5%BC%8F/abc"
    )
    url = build_prefilled_trade_url("Conquerors of Wraeclast", {"query": {}})
    assert url.startswith("https://pathofexile.tw/trade2/search/poe2/")
    assert servers.trade_league("Conquerors of Wraeclast") == "瓦爾克拉斯征服者"
    assert servers.trade_league("HC Conquerors of Wraeclast") == "專家 瓦爾克拉斯征服者"
    assert servers.trade_league("Hardcore") == "專家模式"
    assert servers.trade_league("專家模式") == "專家模式"


def test_tw_prefers_dashboard_league_when_listed(home):
    (home / "settings.json").write_text(
        json.dumps({"server": "tw", "league": "標準模式"}), "utf-8"
    )
    assert servers.trade_league("Conquerors of Wraeclast") == "標準模式"


def test_client_follows_setting_at_call_time(home):
    client = Trade2Client()
    try:
        assert client.base_url == "https://www.pathofexile.com/api/trade2"
        servers.set_trade_server("tw")
        assert client.base_url == "https://pathofexile.tw/api/trade2"
        assert client.web_base_url == "https://pathofexile.tw/trade2/search/poe2"
    finally:
        client.close()


def test_intl_league_unchanged(home):
    assert servers.trade_league("Conquerors of Wraeclast") == "Conquerors of Wraeclast"
    assert servers.is_trade_host("pathofexile.tw") and servers.is_trade_host("www.pathofexile.com")
    assert not servers.is_trade_host("poe.ninja")


ZH_RING = """物品種類: 戒指
稀有度: 稀有
災厄 圈環
紅玉戒指
--------
物品等級: 79
--------
+25% 火焰抗性 (implicit)
--------
+68 最大生命
+31% 冰冷抗性
"""


def test_chinese_clipboard_mods_are_matched():
    from poe2brain.trade.item_parser import parse_clipboard_item
    from poe2brain.trade.price_plan import build_price_check_plan
    from poe2brain.trade.zh_tw import englishize_item

    item = englishize_item(parse_clipboard_item(ZH_RING))
    assert item.base_type == "Ruby Ring"
    plan = build_price_check_plan(item, status="securable", roll_tolerance=0.9)
    ids = {f["id"] for g in plan.steps[0].payload["query"]["stats"] for f in g["filters"]}
    assert {"explicit.stat_3299347043", "explicit.stat_4220027924"} <= ids


def test_tw_search_body_uses_chinese_names(home):
    from poe2brain.trade.zh_tw import localize_search_body

    body = {"query": {"type": "Sapphire Ring", "name": "Astramentis"}}
    assert localize_search_body(body, "intl") is body
    out = localize_search_body(body, "tw")["query"]
    assert out == {"name": "均衡之符"}
    assert localize_search_body({"query": {"type": "Sapphire Ring"}}, "tw")["query"] == {
        "type": "藍玉戒指"
    }
    assert body["query"]["type"] == "Sapphire Ring"


def test_newest_of_settings_and_mirror_wins(home, tmp_path):
    import os
    import time

    (home / "settings.json").write_text(json.dumps({"server": "intl", "league": "舊"}), "utf-8")
    old = time.time() - 100
    os.utime(home / "settings.json", (old, old))
    servers.write_mirror("tw", "標準模式")
    assert servers.get_trade_server() == "tw"
    assert servers._settings_league() == "標準模式"


def test_player_divine_rate_fills_missing_live_rate(home):
    from types import SimpleNamespace

    ref = SimpleNamespace(
        rates_in_exalted={"exalted": 1.0}, divine_exalted=450.0, chaos_exalted=10.0
    )
    client = Trade2Client()
    try:
        client._economy = SimpleNamespace(get_reference_rates=lambda league: ref)
        rates, div = client._resolve_currency_rates("x")
        assert "divine" not in rates and div is None
        servers.write_mirror("tw", "標準模式", 300.0)
        rates, div = client._resolve_currency_rates("x")
        assert div == 300.0
    finally:
        client.close()


def _offer(have_amt, want_amt, *, have="exalted", want="divine", online=True):
    from poe2brain.trade.trade2_client import ExchangeOffer

    return ExchangeOffer(
        listing_id="x",
        account_name="a",
        online=online,
        have_currency=have,
        have_amount=have_amt,
        want_currency=want,
        want_amount=want_amt,
        have_per_want=have_amt / want_amt,
    )


def test_tw_live_divine_rate_from_site_exchange(home, monkeypatch):
    from types import SimpleNamespace

    from poe2brain.trade import trade2_client as t2
    from poe2brain.trade.trade2_client import TradeExchangeResponse

    t2._LIVE_RATE_CACHE.clear()
    servers.write_mirror("tw", "標準模式")
    buy = [_offer(300 + i, 1) for i in range(6)]  # 300..305 ex per divine
    sell = [_offer(1, 290, have="divine", want="exalted") for _ in range(4)]
    calls = []

    def fake_exchange(have, want, **kw):
        calls.append((have, want))
        return TradeExchangeResponse(id="q", offers=buy if have == "exalted" else sell)

    client = Trade2Client()
    try:
        client._economy = SimpleNamespace(
            get_reference_rates=lambda league: SimpleNamespace(
                rates_in_exalted={"exalted": 1.0, "divine": 1470.0}
            )
        )
        monkeypatch.setattr(client, "exchange", fake_exchange)
        rates, div = client._resolve_currency_rates("標準模式")
        assert 290 < div < 303 and "通貨交換" in client.last_rate_note
        # dead market: no made-up rate, and the international one is not used on tw
        t2._LIVE_RATE_CACHE.clear()
        buy[:] = buy[:1]
        sell[:] = []
        rates, div = client._resolve_currency_rates("標準模式")
        assert div is None and "divine" not in rates
    finally:
        client.close()
