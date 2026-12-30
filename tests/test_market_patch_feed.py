# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from datetime import datetime
from functools import partial
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain import http
from poe2brain.cli import app
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.knowledge import patch_feed
from poe2brain.mcp import common, core_tools, knowledge_tools, trade_tools
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import _build_league_snapshot


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(http, "DEFAULT_GGG_RATE_LIMITER", http.GGGRateLimiter())


def _cli(*args: str) -> dict:
    res = CliRunner().invoke(app, [*args, "--json"])
    assert res.exit_code == 0, res.stdout
    return json.loads(res.stdout)


def test_price_history_sources_and_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = "2026-12-11T20:00:00Z"
    items = [
        {"ItemId": 1, "ApiId": "exalted", "Text": "Exalted Orb"},
        {"ItemId": 2, "ApiId": "divine", "Text": "Divine Orb"},
        {"ItemId": 3, "ApiId": "chaos", "Text": "Chaos Orb"},
        {"ItemId": 4, "CategoryApiId": "accessory", "Text": "Headhunter"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        prefix = f"/poe2/Leagues/{DEFAULT_LEAGUE}/"
        assert request.url.path.startswith(prefix)
        path = request.url.path.removeprefix(prefix)
        if path.startswith("Currencies/Pairs/"):
            assert request.url.params["limit"] == "48"
            assert path in {"Currencies/Pairs/22/21/History", "Currencies/Pairs/23/21/History"}
            rows = [{"Time": stamp, "RelativePrice": 123, "Quantity": 7}] if "/22/" in path else []
            return httpx.Response(200, json={"History": rows})
        if path.startswith("Currencies/"):
            cid = {"divine": 22, "exalted": 21, "chaos": 23}[path.split("/")[1]]
            return httpx.Response(200, json={"CurrencyItemId": cid})
        assert request.url.params["logCount"] == "48"
        assert path in {"Items/1/History", "Items/3/History", "Items/4/History"}
        return httpx.Response(
            200,
            json={
                "PriceHistory": [
                    {"Time": stamp, "Price": 5},
                    {"Time": "2026-12-11T19:00:00Z", "Price": 0},
                    {"Time": "2026-12-04T19:00:00Z", "Price": 9},
                ]
            },
        )

    client = http.Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    now = datetime.fromisoformat(stamp).timestamp()
    svc = EconomyService(client=client, now_fn=lambda: now)
    svc._snapshots[DEFAULT_LEAGUE] = _build_league_snapshot(
        league=DEFAULT_LEAGUE, fetched_at=now, scout_refs=[], scout_items=items, ninja_payloads={}
    )
    monkeypatch.setattr(common, "get_economy_service", lambda: svc)
    try:
        pair = trade_tools.poe2_market_economy(
            query="Divine Orb", mode="history", league="sc", days=2
        )
        assert pair["league"] == DEFAULT_LEAGUE
        assert pair["reference_rates"] == {"exalted": 1.0}
        assert pair["source"] == "poe2scout_pair_history"
        assert pair["history"] == [{"timestamp": stamp, "price_exalted": 123, "quantity": 7}]
        assert _cli("econ", "history", "div", "--days", "2")["history"] == pair["history"]
        item = _cli("econ", "history", "Headhunter", "--days", "2")
        assert item["source"] == "poe2scout_item_history"
        assert len(item["history"]) == 2
        assert item["history"][0] == {"timestamp": stamp, "price_exalted": 5, "quantity": None}
        assert item["history"][1]["price_exalted"] is None
        derived = trade_tools.poe2_market_economy(query="chaos", mode="history", days=2)
        assert derived["source"] == item["source"]
        assert derived["history"] == item["history"]
        base = trade_tools.poe2_market_economy(query="Exalted Orb", mode="history", days=2)
        assert base["history"][0]["price_exalted"] == 1.0
        assert base["history"][1]["price_exalted"] is None
        assert trade_tools.poe2_market_economy(query="divine", mode="history", days=0)["error"]
        assert trade_tools.poe2_market_economy(query="no such item", mode="history")["error"]
    finally:
        client.close()


def test_rate_limits_across_processes_and_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _cli("econ", "rate-limits")["rate_limits"] == []
    assert "rate_limits" not in core_tools.poe2_status()
    now = 1800000000
    monkeypatch.setattr(http.time, "time", lambda: now)
    limiter = http.GGGRateLimiter(clock=lambda: now)
    monkeypatch.setattr(http, "DEFAULT_GGG_RATE_LIMITER", limiter)
    limiter.update_from_headers(
        {"X-Rate-Limit-Ip": "5:10:60,15:60:120", "X-Rate-Limit-Ip-State": "2:10:0,14:60:0"},
        url="https://www.pathofexile.com/api/trade2/search/poe2/Test",
    )
    limiter.update_from_headers(
        {"X-Rate-Limit-Ip": "3:20:60", "X-Rate-Limit-Ip-State": "3:20:0", "Retry-After": "25"},
        url="https://api.pathofexile.com/some/path",
    )
    rows = core_tools.poe2_status(rate_limits=True)["rate_limits"]
    assert len(rows) == 2
    blocked, search = rows
    assert search["host"] == "www.pathofexile.com"
    assert search["bucket"] == "trade-search-request-limit"
    assert search["remaining"] == 1
    assert datetime.fromisoformat(search["next_available_at"]).timestamp() == now
    assert blocked["host"] == "api.pathofexile.com"
    assert blocked["remaining"] == 0
    assert datetime.fromisoformat(blocked["next_available_at"]).timestamp() == now + 26
    now += 1
    limiter.record_request(search["bucket"])
    assert limiter.inspect_limits()[1]["remaining"] == 0
    # New process, same cache. Inspection must neither wait nor spend requests.
    monkeypatch.setattr(http, "DEFAULT_GGG_RATE_LIMITER", http.GGGRateLimiter())
    assert _cli("econ", "rate-limits")["rate_limits"][0] == blocked
    now += 27
    assert _cli("econ", "rate-limits")["rate_limits"][0]["remaining"] == 3


def test_rate_limit_unknown_state_and_ban() -> None:
    limiter = http.DEFAULT_GGG_RATE_LIMITER
    url = "https://www.pathofexile.com/api/trade2/fetch/test"
    limiter.update_from_headers({"X-Rate-Limit-Ip": "8:10:60"}, url=url)
    assert limiter.inspect_limits()[0]["remaining"] is None
    limiter.update_from_headers(
        {"X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "2:10:20"}, url=url
    )
    row = limiter.inspect_limits()[0]
    assert row["remaining"] == 0
    assert row["windows"][0]["remaining"] == 6
    delay = datetime.fromisoformat(row["next_available_at"]) - datetime.fromisoformat(
        row["observed_at"]
    )
    assert delay.total_seconds() == pytest.approx(21, abs=0.1)


@pytest.fixture
def patch_api(monkeypatch: pytest.MonkeyPatch) -> tuple[dict, list]:
    fixtures = Path(__file__).parent / "fixtures" / "patch_feed"
    posts = {
        post_id: json.loads((fixtures / f"post_{post_id}.json").read_text(encoding="utf-8"))
        for post_id in (683, 2895)
    }
    listing = json.loads((fixtures / "listing.json").read_text(encoding="utf-8"))
    for post in listing["data"]:
        if post["id"] in posts:
            post.update(posts[post["id"]]["data"])
    pages = {0: listing}
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "pathofexile2.com"
        path = "/internal-api/community/posts"
        if request.url.path == path:
            params = request.url.params
            assert params["limit"] == "40"
            assert params["sort"] == ""
            assert params["tags[]"] == "patch-notes"
            offset = int(params["offset"])
            calls.append(("listing", offset))
            return httpx.Response(200, json=pages[offset])
        post_id = int(request.url.path.removeprefix(f"{path}/"))
        calls.append(("post", post_id))
        return httpx.Response(200, json=posts[post_id])

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        patch_feed, "Poe2HttpClient", lambda: http.Poe2HttpClient(sync_transport=transport)
    )
    return pages, calls


def test_official_patch_feed_and_search(patch_api: tuple[dict, list], tmp_path: Path) -> None:
    _, calls = patch_api
    search = _cli("wiki", "patches", "Freezing Trap")
    assert search["source"] == (
        "https://pathofexile2.com/internal-api/community/posts"
        "?limit=40&offset=0&sort=&tags[]=patch-notes"
    )
    assert search["count"] == 1
    assert search["results"] == [
        {
            "patch": "1.0.0",
            "kind": "patch",
            "title": "Content Update 1.0.0 — Path of Exile 2: Full Release",
            "url": "https://pathofexile2.com/community/post/683",
            "date": "2026-12-08",
            "changes": ["New Class: The Shadow > New Skill: Freezing Trap."],
        }
    ]
    assert (tmp_path / "patch_feed" / "notes.sqlite").is_file()
    alias = knowledge_tools.poe2_search_knowledge("急冻陷阱", patch_feed=True)
    assert alias["results"] == search["results"]
    nested = _cli("wiki", "patches", "High Velocity Rounds")
    assert nested["results"][0]["changes"] == [
        "Skill Changes > Crossbow Skill Changes > Their mana costs are now as follows: > "
        "High Velocity Rounds: 7 Mana at gem level 1, 53 at gem level 20."
    ]
    assert calls == [("listing", 0)]


def test_patch_hotfixes_since_and_version(patch_api: tuple[dict, list]) -> None:
    pages, calls = patch_api
    since = "2026-12-12"
    # Same instant as Hotfix 2 in the listing, expressed west of UTC.
    pages[0]["data"][2]["createTime"] = "2026-12-11T16:33:27-08:00"
    feed = _cli("wiki", "patches", "--since", since)
    assert [r["title"] for r in feed["results"]] == [f"1.0.0 Hotfix {n}" for n in (5, 4, 3, 2)]
    assert all(r["kind"] == "hotfix" and r["date"] == since for r in feed["results"])
    shroud = knowledge_tools.poe2_search_knowledge("Shroud", patch_feed=True, since=since)
    assert shroud["count"] == 1
    assert shroud["results"][0] == {
        **feed["results"][1],
        "patch": "1.0.0",
        "url": "https://pathofexile2.com/community/post/2895",
        "changes": [
            "Shroud is temporarily not able to kill enemies with Hits, "
            "and cannot inflict damaging ailments."
        ],
    }
    version = knowledge_tools.poe2_search_knowledge("1.0.0", patch_feed=True)
    assert version["count"] == 6
    assert version["results"][1]["changes"] == [
        "Reduced the damage Lumerius deals with a number of his abilities in phase 2.",
        *shroud["results"][0]["changes"],
    ]
    assert knowledge_tools.poe2_search_knowledge(patch_feed=True, since="2026-02-30")["error"]
    assert calls == [("listing", 0)]


@pytest.mark.parametrize("empty_end", [False, True])
def test_patch_pagination(patch_api: tuple[dict, list], empty_end: bool) -> None:
    pages, calls = patch_api
    data = pages[0]["data"]
    total = 7 if empty_end else 6
    for offset in range(0, total, 3):
        rows = data[offset : offset + 3]
        pages[offset] = {
            "data": rows,
            "meta": {
                "pagination": {
                    "count": len(rows),
                    "total": total,
                    "currentPage": offset // 3 + 1,
                    "perPage": 3,
                    "totalPages": 3 if empty_end else 2,
                }
            },
        }
    result = knowledge_tools.poe2_search_knowledge("Shroud", patch_feed=True, limit=1)
    assert result["count"] == 1
    assert result["results"][0]["title"] == "1.0.0 Hotfix 4"
    assert _cli("wiki", "patches", "No matching entity")["results"] == []
    assert calls == [("listing", offset) for offset in pages]


def test_patch_cache_refresh(patch_api: tuple[dict, list], monkeypatch: pytest.MonkeyPatch) -> None:
    pages, calls = patch_api
    now = 1800000000
    monkeypatch.setattr(
        patch_feed, "get_cached_json", partial(http.get_cached_json, now_fn=lambda: now)
    )
    release, hotfix = pages[0]["data"][0], pages[0]["data"][4]
    del release["content"]
    document = hotfix.pop("content")
    assert patch_feed.execute_patch_feed("Shroud")["count"] == 2
    assert calls == [("listing", 0), ("post", 683), ("post", 2895)]
    calls.clear()
    now += 899
    assert patch_feed.execute_patch_feed("Shroud")["count"] == 2
    assert calls == []
    now += 2
    assert patch_feed.execute_patch_feed("Shroud")["count"] == 2
    assert calls == [("listing", 0)]
    # Remove the Shroud bullet from the detail response and publish a new revision.
    hotfix["updateTime"] = "2026-12-12T09:00:00+00:00"
    document["content"][1]["content"].pop()
    now += 901
    assert patch_feed.execute_patch_feed("Shroud")["count"] == 1
    assert patch_feed.execute_patch_feed("Lumerius")["count"] == 2
    assert calls == [("listing", 0), ("listing", 0), ("post", 2895)]
