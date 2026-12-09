# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

pytest.importorskip("aiohttp")

from poe2brain.buyer import settings as st  # noqa: E402
from poe2brain.buyer.item_view import NotAnItem, build_query, parse_item, summarize_item  # noqa: E402
from poe2brain.buyer.live import WatchManager, Wishlist, _ids_from_live  # noqa: E402
from poe2brain.buyer.trade_session import TradeError, TradeSession  # noqa: E402
from test_item_parser_matcher import (  # noqa: E402
    FIXTURE_01_CROSSBOW_ALL_MODS,
    FIXTURE_05_SANCTIFIED_RING,
)

ZH_RING = """物品種類: 戒指
稀有度: 稀有
災厄 圈環
紅玉戒指
--------
需求:
等級: 44
--------
物品等級: 79
--------
+25% 火焰抗性 (implicit)
--------
+68 最大生命
+31% 冰冷抗性
+28% 閃電抗性
"""


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    monkeypatch.setenv("POE2BUYER_NO_RATES", "1")
    monkeypatch.delenv("POE2BUYER_POESESSID", raising=False)
    monkeypatch.setattr(st, "_keyring", lambda: None)


def test_parse_rows_and_query():
    item = parse_item(FIXTURE_01_CROSSBOW_ALL_MODS)
    s = summarize_item(item)
    rows = s["rows"]
    assert any(r["checked"] for r in rows)
    # runes / implicit / granted skill are searchable but unticked by default
    assert not any(r["checked"] for r in rows if r["domain"] in ("rune", "implicit", "skill"))
    q = build_query(s["base_query"], rows, s["options"])
    inner = q["query"]
    assert inner["status"] == {"option": "securable"}
    ids = [f["id"] for f in inner["stats"][0]["filters"]]
    assert "explicit.stat_1940865751" in ids
    # buying should not force corrupted=true from the copied item
    assert "corrupted" not in inner.get("filters", {}).get("misc_filters", {}).get("filters", {})
    assert inner["filters"]["type_filters"]["filters"]["category"] == {"option": "weapon.crossbow"}


def test_user_edits_bounds_and_untick():
    s = summarize_item(parse_item(FIXTURE_01_CROSSBOW_ALL_MODS))
    rows = s["rows"]
    target = next(r for r in rows if r["text"].startswith("Adds 24 to 51 Physical"))
    target["min"] = 40
    target["max"] = 60
    for r in rows:
        if r is not target:
            r["checked"] = False
    opts = {
        **s["options"],
        "max_price": 50,
        "max_price_currency": "divine",
        "instant_buyout_only": False,
        "corrupted": "false",
    }
    q = build_query(s["base_query"], rows, opts)["query"]
    assert q["stats"][0]["filters"] == [
        {"id": "explicit.stat_1940865751", "value": {"min": 40.0, "max": 60.0}}
    ]
    assert q["filters"]["trade_filters"]["filters"]["price"] == {"max": 50.0, "option": "divine"}
    assert q["status"] == {"option": "available"}
    assert q["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "false"}


def test_zh_tw_clipboard_parses():
    s = summarize_item(parse_item(ZH_RING))
    assert s["trade_category"] == "accessory.ring"
    assert sum(1 for r in s["rows"] if r["searchable"]) >= 3


def test_not_an_item():
    with pytest.raises(NotAnItem):
        parse_item("hello world")


def test_sanctified_ring_fixture():
    s = summarize_item(parse_item(FIXTURE_05_SANCTIFIED_RING))
    assert s["rows"]


# --- trade session --------------------------------------------------------


def _session(handler, sid: str | None = None):
    settings = st.BuyerSettings(league="Standard")
    sess = TradeSession(
        get_settings=lambda: settings,
        get_poesessid=lambda: sid,
        transport=httpx.MockTransport(handler),
    )
    import poe2brain.buyer.trade_session as ts

    ts._MIN_SPACING.update({k: 0 for k in ts._MIN_SPACING})
    return sess


def test_search_fetch_and_cookie_only_when_set():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.startswith("/api/trade2/search/"):
            return httpx.Response(
                200,
                json={"id": "Q1", "total": 1, "result": ["a1"]},
                headers={
                    "X-Rate-Limit-Rules": "Ip",
                    "X-Rate-Limit-Ip": "5:10:60",
                    "X-Rate-Limit-Ip-State": "1:10:0",
                },
            )
        return httpx.Response(
            200,
            json={
                "result": [
                    {
                        "id": "a1",
                        "listing": {
                            "price": {"amount": 3, "currency": "exalted"},
                            "fee": 120,
                            "hideout_token": "TOK",
                            "account": {
                                "name": "seller#1",
                                "online": {},
                                "lastCharacterName": "Bob",
                            },
                            "indexed": "2026-12-11T00:00:00Z",
                        },
                        "item": {
                            "typeLine": "Ruby Ring",
                            "ilvl": 80,
                            "explicitMods": ["+50 to maximum Life"],
                            "implicitMods": [{"description": "+27% to Fire Resistance"}],
                        },
                    }
                ]
            },
        )

    async def run():
        sess = _session(handler, sid=None)
        res = await sess.search_and_fetch({"query": {}})
        await sess.aclose()
        return res

    res = asyncio.run(run())
    assert res["listings"][0]["hideout_token"] == "TOK"
    assert res["listings"][0]["instant"] is True
    assert ("固定", "+27% to Fire Resistance") in [
        (m["kind"], m["text"]) for m in res["listings"][0]["mods"]
    ]
    assert res["url"].endswith("/trade2/search/poe2/Standard/Q1")
    assert all("cookie" not in r.headers for r in seen)


def test_rate_limit_429_surfaces_wait():
    def handler(req):
        return httpx.Response(
            429, json={"error": {"message": "Rate limit exceeded"}}, headers={"Retry-After": "30"}
        )

    async def run():
        sess = _session(handler)
        with pytest.raises(TradeError) as ei:
            await sess.search({"query": {}})
        await sess.aclose()
        return ei.value

    err = asyncio.run(run())
    assert err.status == 429 and err.retry_after and err.retry_after >= 30


def test_travel_requires_sid_and_sends_site_request():
    captured = {}

    def handler(req):
        captured["body"] = json.loads(req.content)
        captured["headers"] = req.headers
        return httpx.Response(200, json={"success": True})

    async def run(sid):
        sess = _session(handler, sid=sid)
        try:
            return await sess.travel("TOK")
        finally:
            await sess.aclose()

    with pytest.raises(TradeError):
        asyncio.run(run(None))
    assert asyncio.run(run("abc123")) == {"ok": True}
    assert captured["body"] == {"token": "TOK"}
    assert captured["headers"]["cookie"] == "POESESSID=abc123"
    assert captured["headers"]["x-requested-with"] == "XMLHttpRequest"


def test_live_message_shapes():
    assert _ids_from_live({"new": ["a", "b"]}) == ["a", "b"]
    assert _ids_from_live({"result": "jwt"}) == ["jwt"]
    assert _ids_from_live({"auth": True}) == []


def test_poll_watcher_reports_only_new_ids(monkeypatch):
    calls = {"n": 0}

    def handler(req):
        if "/search/" in req.url.path:
            calls["n"] += 1
            ids = ["a"] if calls["n"] == 1 else ["b", "a"]
            return httpx.Response(200, json={"id": "Q", "total": len(ids), "result": ids})
        return httpx.Response(
            200, json={"result": [{"id": "b", "listing": {"price": {}, "account": {}}, "item": {}}]}
        )

    import poe2brain.buyer.live as live

    real_sleep = asyncio.sleep
    monkeypatch.setattr(live.asyncio, "sleep", lambda s: real_sleep(0))
    events = []

    async def emit(kind, data):
        events.append((kind, data))

    async def run():
        sess = _session(handler)
        wl = Wishlist()
        wl.add(name="ring", query={"query": {}}, mode="poll", poll_seconds=60)
        wm = WatchManager(sess, wl, emit, lambda: st.BuyerSettings(), lambda: None)
        wm.sync()
        for _ in range(50):
            await real_sleep(0.01)
            if any(k == "wish_hit" for k, _ in events):
                break
        await wm.stop_all()
        await sess.aclose()

    asyncio.run(run())
    hits = [d for k, d in events if k == "wish_hit"]
    assert hits and [x["id"] for x in hits[0]["listings"]] == ["b"]


# --- server guards ---------------------------------------------------------


def test_server_local_only_and_never_returns_sid():
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.server import App, build_app

    async def run():
        import socket

        app = App()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            app.settings.port = sock.getsockname()[1]
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.post("/api/poesessid", json={"value": "secretsecret123"})
            assert r.status == 200
            state = await (await client.get("/api/state")).json()
            assert "secretsecret123" not in json.dumps(state)
            assert state["logged_in"] is True
            bad = await client.post(
                "/api/settings", json={"league": "x"}, headers={"Origin": "https://evil.example"}
            )
            assert bad.status == 403
            bad_host = await client.get("/api/state", headers={"Host": "evil.example"})
            assert bad_host.status == 403
            r = await client.post("/api/parse", json={"text": FIXTURE_01_CROSSBOW_ALL_MODS})
            assert (await r.json())["trade_category"] == "weapon.crossbow"
        finally:
            await client.close()

    asyncio.run(run())


def test_zh_tw_base_type_translated_for_trade_site():
    s = summarize_item(parse_item(ZH_RING))
    assert s["options"]["base_type_value"] == "Ruby Ring"
    ids = {r["stat"]["trade_ids"][0] for r in s["rows"] if r.get("stat")}
    assert "explicit.stat_3299347043" in ids  # maximum Life


def test_taiwan_server_uses_tw_site():
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200, json={"id": "Q", "total": 0, "result": []})

    settings = st.BuyerSettings(server="tw", league="Standard")

    async def run():
        sess = TradeSession(
            get_settings=lambda: settings,
            get_poesessid=lambda: None,
            transport=httpx.MockTransport(handler),
        )
        res = await sess.search({"query": {}})
        await sess.aclose()
        return res

    res = asyncio.run(run())
    assert seen[0].startswith("https://pathofexile.tw/api/trade2/search/poe2/Standard")
    assert res["url"].startswith("https://pathofexile.tw/trade2/search/poe2/Standard/")


def test_listing_mod_tiers_and_ranges_both_shapes():
    from poe2brain.buyer.trade_session import simplify_listing

    obj_form = {
        "id": "x",
        "listing": {"price": {"amount": 1, "currency": "divine"}, "account": {}},
        "item": {
            "frameType": 2,
            "typeLine": "碎顱細杖",
            "explicitMods": [
                {
                    "description": "附加32至73物理傷害",
                    "hash": "explicit.stat_1940865751",
                    "mods": [
                        {
                            "name": "殘酷的",
                            "tier": "P2",
                            "magnitudes": [
                                {"hash": "explicit.stat_1940865751", "min": 28, "max": 37},
                                {"hash": "explicit.stat_1940865751", "min": 64, "max": 75},
                            ],
                        }
                    ],
                }
            ],
            "properties": [
                {"name": "物理傷害", "values": [["149-318", 1]], "type": 9},
                {"name": "每秒攻擊次數", "values": [["1.60", 1]], "type": 13},
            ],
        },
    }
    out = simplify_listing(obj_form, query_id="Q", league="L", realm="poe2")
    m = out["mods"][0]
    assert (m["tier"], m["range"], m["text"]) == ("P2", "28–37, 64–75", "附加32至73物理傷害")
    assert out["rarity"] == "rare"
    assert out["dps"]["phys"] == round((149 + 318) / 2 * 1.6, 1)

    ext_form = {
        "id": "y",
        "listing": {"price": {}, "account": {}},
        "item": {
            "explicitMods": ["+68 to maximum Life", "+31% to Cold Resistance"],
            "extended": {
                "mods": {
                    "explicit": [
                        {
                            "name": "of the Yeti",
                            "tier": "S2",
                            "magnitudes": [
                                {"hash": "explicit.stat_4220027924", "min": 31, "max": 35}
                            ],
                        },
                        {
                            "name": "Vigorous",
                            "tier": "P4",
                            "magnitudes": [
                                {"hash": "explicit.stat_3299347043", "min": 60, "max": 69}
                            ],
                        },
                    ]
                },
                "hashes": {
                    "explicit": [
                        ["explicit.stat_3299347043", [1]],
                        ["explicit.stat_4220027924", [0]],
                    ]
                },
            },
        },
    }
    mods = simplify_listing(ext_form, query_id="Q", league="L", realm="poe2")["mods"]
    assert [(m["tier"], m["range"]) for m in mods] == [("P4", "60–69"), ("S2", "31–35")]


def test_not_count_weight_groups():
    from poe2brain.buyer.item_view import clean_groups

    s = summarize_item(parse_item(FIXTURE_01_CROSSBOW_ALL_MODS))
    groups = [
        {"type": "not", "filters": [{"id": "explicit.stat_1", "min": None}]},
        {
            "type": "count",
            "filters": [{"id": "explicit.stat_2", "min": 10}, {"id": "explicit.stat_3"}],
        },
        {"type": "weight", "min": 100, "filters": [{"id": "pseudo.x", "weight": 2}]},
        {"type": "and", "disabled": True, "filters": [{"id": "explicit.stat_9"}]},
        {"type": "and", "filters": [{"id": None, "text": "unpicked"}]},
    ]
    q = build_query(s["base_query"], s["rows"], s["options"], groups)["query"]["stats"]
    extra = q[-3:]
    assert extra[0] == {"type": "not", "filters": [{"id": "explicit.stat_1"}]}
    assert extra[1]["type"] == "count" and extra[1]["value"] == {"min": 1}
    assert extra[1]["filters"][0] == {"id": "explicit.stat_2", "value": {"min": 10.0}}
    assert extra[2] == {
        "type": "weight",
        "filters": [{"id": "pseudo.x", "value": {"weight": 2.0}}],
        "value": {"min": 100.0},
    }
    assert len(clean_groups(groups)) == 3


def test_old_ctrl_d_hotkey_migrates():
    st.save_settings(st.BuyerSettings(hotkey="<ctrl>+d"))
    assert st.load_settings().hotkey == "<f2>"


def test_keystats_compare_item_vs_listing():
    from poe2brain.buyer.keystats import compare, listing_keystats

    s = summarize_item(parse_item(ZH_RING))
    cur = s["keystats"]
    assert cur["life"] == 68 and cur["total_cold_res"] == 31 and cur["total_fire_res"] == 25
    listing = {
        "mods": [
            {"stat": "implicit.stat_3372524247", "text": "+25% 火焰抗性"},
            {"stat": "explicit.stat_3299347043", "text": "+80 最大生命"},
            {"stat": "explicit.stat_2901986750", "text": "+10% 全部元素抗性"},
        ],
        "props": [],
    }
    ks = listing_keystats(listing)
    assert ks["total_fire_res"] == 35 and ks["total_cold_res"] == 10
    c = compare(ks, cur)
    d = {x["key"]: x["delta"] for x in c["deltas"]}
    assert d["life"] == 12
    assert d["total_ele_res"] == (35 + 10 + 10) - (25 + 31 + 28)
    assert c["score"] == round(12 * 1.0 + d["total_ele_res"] * 1.0, 1)


def test_gear_and_bookmarks_endpoints():
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.server import App, build_app

    async def run():
        import socket

        app = App()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            app.settings.port = sock.getsockname()[1]
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            item = await (await client.post("/api/parse", json={"text": ZH_RING})).json()
            assert item["slots"] == ["ring1", "ring2"]
            r = await client.post("/api/gear", json={"slot": "ring1", "item": item})
            assert (await r.json())["gear"]["ring1"]["keystats"]["life"] == 68
            bad = await client.post("/api/gear", json={"slot": "nope", "item": item})
            assert bad.status == 400
            r = await client.post("/api/bookmarks", json={"listing": {"id": "L1", "price": {}}})
            assert (await r.json())["bookmark_ids"] == ["L1"]
            r = await client.post("/api/bookmarks", json={"remove": "L1"})
            assert (await r.json())["bookmark_ids"] == []
            st_ = await (await client.get("/api/state")).json()
            assert st_["gear"]["ring1"]["name"] and "life" in st_["weights"]
        finally:
            await client.close()

    asyncio.run(run())


def test_resists_score_only_what_fills_the_cap():
    from poe2brain.buyer.keystats import compare

    current = {"total_fire_res": 30, "total_cold_res": 20, "life": 50}
    cand = {"total_fire_res": 10, "total_cold_res": 45, "life": 50}
    # Sheet: fire overcapped by 15, cold short by 10.
    character = {"fire": 90, "cold": 65}
    c = compare(cand, current, character=character)
    res = {r["el"]: r for r in c["res"]}
    assert res["fire"]["after"] == 70 and res["fire"]["gap"] == 5 and res["fire"]["gain"] == -5
    assert res["cold"]["after"] == 90 and res["cold"]["gain"] == 10 and res["cold"]["over"] == 15
    assert c["score"] == 5.0  # -5 fire + 10 cold, weight 1
    assert all(d["key"] not in ("total_ele_res", "total_fire_res") for d in c["deltas"])


def test_travel_defaults_to_in_game_and_migrates_old_browser_setting():
    assert st.BuyerSettings().travel_mode == "direct"
    st._Store(st.app_dir() / "settings.json").write({"travel_mode": "browser"})
    s = st.load_settings()
    assert s.travel_mode == "direct" and s.travel_default_v == 2
    st.update_settings(s, {"travel_mode": "browser"})  # user can still switch back
    assert st.load_settings().travel_mode == "browser"


POB_HELMET = """Rarity: RARE
Entropy Star
Freebooter Cap
Unique ID: abc
Item Level: 81
Quality: 20
Sockets: S S
Rune: Iron Rune
LevelReq: 65
Implicits: 1
{enchant}{rune}+20 to maximum Life
+133 to Evasion Rating
+119 to maximum Life
+24% to Cold Resistance
Corrupted
"""


def test_pob_item_becomes_gear_with_keystats():
    from poe2brain.buyer.build import character_from_stats, pob_raw_to_clipboard

    s = summarize_item(parse_item(pob_raw_to_clipboard(POB_HELMET)))
    assert s["trade_category"] == "armour.helmet"
    assert s["keystats"]["total_cold_res"] == 24
    assert s["corrupted"] is True
    ch = character_from_stats(
        {"FireResist": 75, "FireResistOverCap": 13, "ColdResist": 60, "ChaosResist": -10}
    )
    assert ch == {"fire": 88.0, "cold": 60.0, "chaos": -10.0}


def test_build_import_fills_character_and_gear(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.build import BuildLink, BuildUnavailable
    from poe2brain.buyer.server import App, build_app

    gear = {"helmet": summarize_item(parse_item(ZH_RING)) | {"trade_category": "armour.helmet"}}

    def fake_import(self, source, keep_gear=None):
        if source == "bad":
            raise BuildUnavailable("還沒安裝 PoB2 執行環境")
        self.info = {"source": source, "imported_at": 1.0, "class_name": "Huntress", "level": 90}
        return {**self.info, "character": {"fire": 70.0, "cold": 80.0}, "gear": gear}

    monkeypatch.setattr(BuildLink, "_import", fake_import)

    async def run():
        app = App()
        app.settings.character = {"cap_fire": 80.0}
        app.gear.set("boots", {"name": "old"})
        app.gear.set("jewel", {"name": "keep"})
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.post("/api/build/import", json={"source": "bad"})
            assert r.status == 400 and "PoB2" in (await r.json())["error"]
            r = await client.post("/api/build/import", json={"source": "eNrtCODE"})
            st_ = await r.json()
            assert st_["settings"]["character"] == {"fire": 70.0, "cold": 80.0, "cap_fire": 80.0}
            assert set(st_["gear"]) == {"helmet", "jewel"}
            assert st_["build"]["class_name"] == "Huntress"
        finally:
            await client.close()

    asyncio.run(run())


def test_zh_item_becomes_english_pob_text():
    from poe2brain.buyer.build import pob_text_for

    t = pob_text_for(parse_item(ZH_RING))
    assert "Ruby Ring" in t
    assert t.splitlines()[1] == "Game Item"  # random rare name has no English form
    assert "+68 to maximum Life" in t
    assert "{implicit}+25% to Fire Resistance" in t


def test_new_character_and_gear_goes_into_pob(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.build import BuildLink
    from poe2brain.buyer.server import App, build_app

    calls = []

    def fake_new(self, cls, asc, level, gear):
        calls.append(("new", cls, level, sorted(gear)))
        self.info = {"mode": "game", "class_name": cls, "level": level, "life": 1000.0}
        return self.info

    def fake_equip(self, slot, text, gear):
        calls.append(("equip", slot, "Ruby Ring" in text))
        self.info = {**self.info, "life": 1068.0}
        return self.info

    monkeypatch.setattr(BuildLink, "_new", fake_new)
    monkeypatch.setattr(BuildLink, "_equip", fake_equip)
    monkeypatch.setattr(BuildLink, "_export", lambda self, gear: "eNrCODE")

    async def run():
        app = App()
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.post("/api/build/new", json={"class_name": "", "level": 90})
            assert r.status == 400
            r = await client.post("/api/build/new", json={"class_name": "Huntress", "level": 90})
            assert (await r.json())["build"]["mode"] == "game"
            item = await (await client.post("/api/parse", json={"text": ZH_RING})).json()
            assert "pob_text" in item
            r = await (await client.post("/api/gear", json={"slot": "ring1", "item": item})).json()
            assert r["build"]["life"] == 1068.0 and r["warning"] is None
            assert (await (await client.get("/api/build/export")).json())["code"] == "eNrCODE"
        finally:
            await client.close()

    asyncio.run(run())
    assert calls == [("new", "Huntress", 90, []), ("equip", "ring1", True)]


def test_client_log_level_line_en_and_zh(tmp_path):
    from poe2brain.buyer.client_log import detect, parse_last_level

    en = "2026/12/04 18:00:00 1 a [INFO Client 1] : MyChar (Amazon) is now level 92\n"
    assert parse_last_level(en) == {
        "character": "MyChar",
        "class_raw": "Amazon",
        "class_en": "Amazon",
        "level": 92,
    }
    zh = "2026/06/17 00:22:13 452161015 3ef23347 [INFO Client 37900] : 小明（武聖）目前等級： 15\n"
    assert parse_last_level(zh) == {
        "character": "小明",
        "class_raw": "武聖",
        "class_en": "Martial Artist",
        "level": 15,
    }
    game = tmp_path / "Path of Exile 2"
    (game / "logs").mkdir(parents=True)
    noise = "2026/06/18 00:00:00 1 a [INFO Client 1] : feature level 11_0 (D3D)\n" * 5000
    (game / "logs" / "Client.txt").write_text(en + zh + noise, encoding="utf-8")
    r = detect(str(game), chunk=1000)
    assert r["found"] and r["level"] == 15


def test_import_can_keep_game_gear(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.build import BuildLink
    from poe2brain.buyer.server import App, build_app

    seen = {}

    def fake_import(self, source, keep_gear=None):
        seen["keep"] = keep_gear
        self.info = {"mode": "import", "keep_gear": keep_gear is not None, "source": source}
        return {**self.info, "character": {"fire": 76.0}, "gear": None}

    monkeypatch.setattr(BuildLink, "_import", fake_import)

    async def run():
        app = App()
        app.gear.set("ring1", {"name": "mine", "pob_text": "Rarity: RARE"})
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.post("/api/build/import", json={"source": "eNr", "keep_gear": True})
            st_ = await r.json()
            assert st_["gear"]["ring1"]["name"] == "mine"
            assert st_["settings"]["character"]["fire"] == 76.0
        finally:
            await client.close()

    asyncio.run(run())
    assert "ring1" in seen["keep"]


def test_check_login_reads_site_status():
    def handler(req):
        if req.url.path == "/login":
            return httpx.Response(200, text="<form>login</form>")
        if "good" in req.headers.get("cookie", ""):
            return httpx.Response(200, text='<a href="/account/view-profile/me-1234">me</a>')
        return httpx.Response(302, headers={"Location": "/login"})

    async def run(sid):
        sess = _session(handler, sid=sid)
        try:
            return await sess.check_login()
        finally:
            await sess.aclose()

    assert asyncio.run(run(None)) is False
    assert asyncio.run(run("good123")) is True
    assert asyncio.run(run("stale123")) is False


def test_login_window_result_is_verified_and_stored(monkeypatch):
    import sys

    from poe2brain.buyer.server import App

    async def fake_exec(*args, **kw):
        code = 'import json; print(json.dumps({"poesessid": "fresh123"}))'
        return await real_exec(sys.executable, "-c", code, stdout=kw["stdout"])

    real_exec = asyncio.create_subprocess_exec
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    events = []

    async def run(live):
        app = App()

        async def fake_check():
            return live

        app.session.check_login = fake_check

        async def emit(kind, data):
            events.append((kind, data))

        app.emit = emit
        st.set_poesessid("old456")
        await app.open_login_window()
        await app.session.aclose()
        return st.get_poesessid(), app.login["state"]

    assert asyncio.run(run(True)) == ("fresh123", "ok")
    assert events[-1][0] == "login"
    # a guest cookie (site says not logged in) must not replace a stored login
    assert asyncio.run(run(False))[0] == "old456"


def test_sweep_results_fill_slots_and_positions_are_learned():
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.server import App, build_app

    async def run():
        app = App()
        events = []

        async def emit(kind, data):
            events.append((kind, data))

        app.emit = emit
        res = await app.apply_sweep([("ring1", ZH_RING), ("helmet", ZH_RING), ("boots", None)])
        res.pop("unknown")
        assert res == {"read": ["ring1"], "missing": ["boots"], "mismatch": ["helmet"], "emptied": []}  # noqa: E501
        assert app.gear.slots["ring1"]["name"]
        # A slot whose spot is known but reads nothing (nothing worn there) is cleared.
        app.positions.set("boots", (900, 500))
        app.gear.set("boots", {"name": "old boots"})
        res = await app.apply_sweep([("ring1", ZH_RING), ("boots", None)])
        assert res["emptied"] == ["boots"] and "boots" not in app.gear.slots
        app.positions.clear()
        assert events[-1][0] == "gear"

        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            app.on_clipboard_item(ZH_RING, (812, 344))
            item = app.last_item
            await client.post("/api/gear", json={"slot": "ring2", "item": item})
            other = {**item, "pob_text": "Rarity: RARE\nPasted\nRuby Ring\n"}
            await client.post(
                "/api/gear", json={"slot": "ring1", "item": other}
            )  # pasted: no learn
            st_ = await (await client.get("/api/state")).json()
            assert st_["slot_positions"] == ["ring2"]
            assert app.positions.pos["ring2"] == [812, 344]
        finally:
            await client.close()

    asyncio.run(run())


def test_poe2db_extract_code_and_time():
    from poe2brain.buyer import poe2db

    code = poe2db.xml_to_code(
        "<PathOfBuilding2>"
        + "".join(f"<I n='{i * 7919 % 10007}'/>" for i in range(300))
        + "</PathOfBuilding2>"
    )
    assert code.startswith("eN") and poe2db.decode(code)
    junk = "eN" + "x" * 300  # looks like a code but isn't one
    page = (
        '<img src="data:image/png;base64,' + "A" * 250 + "eN" + "q" * 250 + '">'
        '<i data-x="' + junk + '"></i>'
    ) + (
        '<div>2026-12-04 19:06:32</div><button data-clipboard-text="'
        + code
        + '">PoB Code Copy</button>'
    )
    got = poe2db.extract(page)
    assert got == {"updated": "2026-12-04 19:06:32", "code": code}
    xml = "<PathOfBuilding2><Build/></PathOfBuilding2>"
    got = poe2db.extract("&lt;PathOfBuilding2&gt;&lt;Build/&gt;&lt;/PathOfBuilding2&gt;")
    import base64
    import zlib

    assert zlib.decompress(base64.urlsafe_b64decode(got["code"])).decode() == xml
    assert poe2db.extract('<a href="/tw/x.build">Download .build</a>') == {
        "download": "/tw/x.build"
    }
    assert poe2db.build_url("德意魯").endswith("name=%E5%BE%B7%E6%84%8F%E9%AD%AF")
    assert poe2db.is_poe2db("https://poe2db.tw/tw/poe_build?name=apou")


def test_tw_char_route_imports_or_opens_window(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer import client_log, poe2db
    from poe2brain.buyer.build import BuildLink
    from poe2brain.buyer.server import App, build_app

    code = "eN" + "y" * 300
    pages = {"JJCCAA": {"url": "u", "code": code, "updated": "2026-12-04"}}

    async def fake_fetch(name, client=None):
        return pages.get(name) or {"url": "u", "error": "none"}

    seen = {}

    def fake_import(self, source, keep_gear=None):
        seen["source"] = source
        self.info = {"source": source, "class_name": "Monk", "level": 92}
        return {**self.info, "character": {"fire": 75.0}, "gear": {}}

    monkeypatch.setattr(poe2db, "fetch_code", fake_fetch)
    monkeypatch.setattr(BuildLink, "_import", fake_import)
    monkeypatch.setattr(client_log, "detect", lambda cfg: {"character": "JJCCAA"})

    async def run():
        app = App()
        opened = []

        async def fake_window(name):
            opened.append(name)

        app._poe2db_window = fake_window
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.post("/api/build/tw_char", json={})
            j = await r.json()
            assert r.status == 200 and j["name"] == "JJCCAA" and seen["source"] == code
            assert j["build"]["class_name"] == "Monk"
            r = await client.post("/api/build/tw_char", json={"name": "nobody"})
            assert (await r.json())["pending"] is True
            await asyncio.sleep(0)
            assert opened == ["nobody"]
        finally:
            await client.close()

    asyncio.run(run())


def test_updater_check_pull_and_restart_command(tmp_path):
    import subprocess

    from poe2brain.buyer import updater

    def git(cwd, *a):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)

    up = tmp_path / "up.git"
    git(tmp_path, "init", "-q", "--bare", str(up))
    src = tmp_path / "src"
    git(tmp_path, "clone", "-q", str(up), str(src))
    for d in (src,):
        git(d, "config", "user.email", "t@t")
        git(d, "config", "user.name", "t")
    (src / "pyproject.toml").write_text("a")
    git(src, "add", "-A")
    git(src, "commit", "-qm", "one")
    git(src, "push", "-q", "origin", "HEAD")
    me = tmp_path / "me"
    git(tmp_path, "clone", "-q", str(up), str(me))
    assert updater.check(me) == {"available": True, "behind": 0, "changes": []}
    (src / "uv.lock").write_text("deps")
    git(src, "add", "-A")
    git(src, "commit", "-qm", "two")
    git(src, "push", "-q", "origin", "HEAD")
    info = updater.check(me)
    assert info["behind"] == 1 and info["changes"] == ["two"]
    assert updater.pull(me) == {"ok": True, "deps_changed": True}
    assert updater.check(me)["behind"] == 0

    assert updater.relaunch_args(["--server", "tw", "--no-browser"]) == [
        "--server",
        "tw",
        "--no-browser",
    ]
    cmd = updater.restart_command(me, ["--server", "tw", "--no-browser"], True, 4242)
    joined = " ".join(cmd)
    assert "4242" in joined and "sync --extra buyer" in joined and "poe2-buyer" in joined


def test_gear_open_rebuilds_old_entries():
    from aiohttp.test_utils import TestClient, TestServer

    from poe2brain.buyer.server import App, build_app

    async def run():
        app = App()
        app.gear.set("ring1", {"name": "old", "pob_text": ZH_RING})
        app.gear.set("belt", {"name": "empty", "pob_text": ""})
        client = TestClient(TestServer(build_app(app), host="127.0.0.1", port=app.settings.port))
        await client.start_server()
        try:
            r = await client.get("/api/gear/open?slot=ring1")
            j = await r.json()
            assert r.status == 200 and j["rows"] and j["base_query"] and j["name"] == "old"
            assert app.gear.slots["ring1"]["rows"]
            r = await client.get("/api/gear/open?slot=belt")
            assert r.status == 422
            r = await client.get("/api/gear/open?slot=boots")
            assert r.status == 404
        finally:
            await client.close()

    asyncio.run(run())


def test_windows_restart_script(tmp_path):
    from poe2brain.buyer import updater

    s = updater.restart_script_windows(tmp_path, ["--server", "tw"], False, 77, tmp_path / "l.log")
    assert "Wait-Process -Id 77" in s and "sync" not in s
    assert "-ArgumentList 'run','poe2-buyer','--server','tw'" in s
    assert "sync --extra buyer" in updater.restart_script_windows(
        tmp_path, [], True, 1, tmp_path / "l.log"
    )


def test_item_name_to_chinese(monkeypatch):
    from poe2brain.buyer import zh_stats

    monkeypatch.setattr(zh_stats, "_rare_words", lambda: {"Torment": "苦痛", "Roar": "巨吼"})
    assert zh_stats.item_name_to_chinese("Faridun Mask") == "法里登之面"
    assert zh_stats.item_name_to_chinese("Torment Roar") == "苦痛 巨吼"
    assert zh_stats.item_name_to_chinese("Torment Star") == "Torment Star"  # never a guess
    assert zh_stats.item_name_to_chinese("苦痛 巨吼") == "苦痛 巨吼"


def test_updater_pull_over_identical_untracked_file(tmp_path):
    import subprocess

    from poe2brain.buyer import updater

    def git(cwd, *a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=cwd,
            check=True,
            capture_output=True,
        )

    up = tmp_path / "up.git"
    git(tmp_path, "init", "-q", "--bare", str(up))
    a, b = tmp_path / "a", tmp_path / "b"
    git(tmp_path, "clone", "-q", str(up), str(a))
    git(a, "commit", "-q", "--allow-empty", "-m", "one")
    git(a, "push", "-q", "origin", "HEAD")
    git(tmp_path, "clone", "-q", str(up), str(b))
    (a / "words.json").write_text("{}")
    git(a, "add", "-A")
    git(a, "commit", "-qm", "two")
    git(a, "push", "-q", "origin", "HEAD")
    (b / "words.json").write_text("{}")  # generated here before it was committed
    updater.check(b)
    assert updater.pull(b)["ok"] is True
    assert updater.check(b)["behind"] == 0
