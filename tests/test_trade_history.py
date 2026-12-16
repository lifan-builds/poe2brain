# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pasted stash history and daily market-data release round trips."""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import DEFAULT_LEAGUE, REPO_ROOT
from poe2brain.http import Poe2HttpClient
from poe2brain.mcp import common, trade_tools
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import _build_league_snapshot
from poe2brain.trade.market_replay import load_market_archive


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GGG_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GGG_OAUTH_CLIENT_SECRET", raising=False)


def cli(*args):
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def currency(name, qty):
    return f"Item Class: Currency\nRarity: Currency\n{name}\n--------\nStack Size: {qty}/10"


def snapshot(league, divine, fetched_at, *, uniques=0):
    return _build_league_snapshot(
        league=league,
        fetched_at=fetched_at,
        scout_refs=[
            {"ApiId": "divine", "RelativePrice": divine},
            {"ApiId": "chaos", "RelativePrice": 2},
        ],
        scout_items=[
            {
                "Name": f"Unique {i}",
                "Text": f"Unique {i}",
                "CategoryApiId": "armour",
                "CurrentPrice": i + 1,
            }
            for i in range(uniques)
        ],
        ninja_payloads={},
    )


def test_stash_prices_and_quantities_across_cli_and_mcp(tmp_path, monkeypatch):
    def unexpected(request):
        pytest.fail(f"Unexpected request to {request.url}")

    with closing(Poe2HttpClient(sync_transport=httpx.MockTransport(unexpected))) as client:
        econ = EconomyService(http_client=client, now_fn=lambda: 120)
        monkeypatch.setattr(common, "_ECONOMY_SVC", econ)
        monkeypatch.setattr(common, "_TRADE_ADVISOR", TradeAdvisor(economy=econ))
        econ._snapshots[DEFAULT_LEAGUE] = snapshot(DEFAULT_LEAGUE, 10, 60)
        items = [currency("Divine Orb", 2), currency("Divine Orb", 1), currency("Chaos Orb", 2)]
        plain = trade_tools.poe2_triage_dump(items=items)
        assert "stash" not in plain
        assert cli("trade", "stash", "history")["history"] == []
        assert not (tmp_path / "stash.sqlite").exists()
        first = trade_tools.poe2_triage_dump(items, track=True)["stash"]
        assert first["diff"] is None
        assert first["fetched_at"] == "1970-01-01T00:01:00Z"
        assert first["total_exalted"] == 34
        assert first["quantity"] == 5
        with closing(sqlite3.connect(tmp_path / "stash.sqlite")) as db:
            assert json.loads(db.execute("SELECT raw_dump FROM dumps").fetchone()[0]) == items

        econ._snapshots[DEFAULT_LEAGUE] = snapshot(DEFAULT_LEAGUE, 12, 120)
        dump = "\n".join([currency("Divine Orb", 4), currency("Exalted Orb", 2)])
        second = cli("trade", "stash", "track", "--text", dump)
        assert second["total_exalted"] == 50
        diff = second["diff"]
        assert diff["quantity_effect_exalted"] == 12 - 4 + 2
        assert diff["price_effect_exalted"] == 6
        assert diff["delta_exalted"] == 16
        assert diff["before"]["timestamp"] == first["timestamp"]
        assert diff["after"]["fetched_at"] == "1970-01-01T00:02:00Z"
        assert {row["name"]: row["quantity_delta"] for row in diff["changes"]} == {
            "Divine Orb": 1,
            "Chaos Orb": -2,
            "Exalted Orb": 2,
        }
        assert cli("trade", "stash", "diff")["diff"] == diff

        zh_divine = "物品类别: 可堆叠通货\n稀 有 度: 通货\n神圣石\n--------\n堆叠数量: 3/20"
        preview = trade_tools.poe2_triage_dump([zh_divine, items[-1]], compare_to="previous")[
            "stash"
        ]
        assert preview["quantity"] == 5
        assert not preview["tracked"]
        assert preview["diff"]["delta_exalted"] == -10
        third = trade_tools.poe2_triage_dump(items, track=True, compare_to=first["timestamp"])[
            "stash"
        ]
        assert third["diff"]["quantity_effect_exalted"] == 0
        assert third["diff"]["price_effect_exalted"] == 6
        assert (
            cli("trade", "stash", "diff", "--compare-to", first["timestamp"])["diff"]
            == third["diff"]
        )
        assert cli("trade", "stash", "history", "--league", "HC")["history"] == []
        with pytest.raises(ValueError, match="timestamp"):
            trade_tools.execute_triage_dump(items=items, track=True, compare_to="invalid")
        history = cli("trade", "stash", "history")["history"]
        assert [r["total_exalted"] for r in history] == [34, 50, 40]


def test_stash_offline_gaps_and_gear_identity(tmp_path):
    gear = "Item Class: Rings\nRarity: Rare\nTest Band\nGold Ring\n--------\n+10 to Strength"
    path = tmp_path / "dump.txt"
    path.write_text(gear)
    first = cli("trade", "stash", "track", "--file", str(path), "--no-live-trade")
    assert first["total_exalted"] is first["fetched_at"] is None
    assert first["unpriced_quantity"] == 1
    result = trade_tools.poe2_triage_dump(gear.replace("+10", "+11"), track=True, live_trade=False)
    assert result["total_estimated_exalted"] is None
    diff = result["stash"]["diff"]
    assert diff["delta_exalted"] is diff["quantity_effect_exalted"] is None
    assert sorted(row["quantity_delta"] for row in diff["changes"]) == [-1, 1]


def test_market_release_to_replay(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    import sync_market_snapshot as publisher

    out = tmp_path / "release"
    monkeypatch.setattr(publisher, "_build_web_economy_payload", lambda *a, **kw: {})

    def ensure(self, league, *, force_refresh):
        assert force_refresh
        return snapshot(league, divine if league == DEFAULT_LEAGUE else 50, 1, uniques=110)

    monkeypatch.setattr(EconomyService, "_ensure_snapshot", ensure)
    for stamp, price in (
        ("2026-01-01T06:00:00Z", 10),
        ("2026-01-01T18:00:00Z", 12),
        ("2026-01-03T00:00:00Z", 9),
    ):
        divine = price
        monkeypatch.setattr(publisher, "utc_now_iso", lambda stamp=stamp: stamp)
        manifest = json.loads(
            publisher.sync_market_snapshot(
                out_dir=out, league=DEFAULT_LEAGUE, skip_neversink=True
            ).read_text()
        )
    assert manifest["archive_asset"] == "economy_archive.json.gz"
    blob = (out / manifest["archive_asset"]).read_bytes()
    assert hashlib.sha256(blob).hexdigest() == manifest["archive_sha256"]
    days = json.loads(gzip.decompress(blob))["leagues"][DEFAULT_LEAGUE]
    assert sorted(days) == ["2026-01-01", "2026-01-03"]
    prices = days["2026-01-01"]["prices"]
    assert prices["divine"]["exalted"] == 12
    assert prices["exalted"]["exalted"] == 1
    assert "unique-109" in prices and "unique-0" not in prices
    assert len(prices) == 43

    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, content=(out / Path(request.url.path).name).read_bytes())

    with closing(Poe2HttpClient(sync_transport=httpx.MockTransport(handler))) as client:
        econ = EconomyService(
            http_client=client,
            remote_snapshot_manifest_url="https://bundle.local/market-data/manifest.json",
        )
        monkeypatch.setattr(common, "_ECONOMY_SVC", econ)
        result = cli("econ", "replay", "--since", "2026-01-01", "Divine")
        assert result["date"] == "2026-01-03"
        assert result["items"][0]["since_exalted"] == 12
        assert result["items"][0]["exalted"] == 9
        assert result["items"][0]["change_pct"] == -25
        assert cli("econ", "replay")["items"][0] == result["items"][0]
        replay = trade_tools.poe2_market_scan(since="2026-01-01", date="2026-01-03", limit=1)
        assert replay["items"] == result["items"]
        assert replay["since_updated_at"] == "2026-01-01T18:00:00Z"
        day = trade_tools.poe2_market_scan(item="div", date="2026-01-01", league="HC")
        assert day["items"][0]["exalted"] == 50
        gap = trade_tools.poe2_market_scan(item="Divine Orb", since="2026-01-02")
        assert gap["since_updated_at"] is gap["items"][0]["change_pct"] is None
        missing = trade_tools.poe2_market_scan(item="Unique 0")["items"][0]
        assert missing["since_exalted"] is missing["exalted"] is None
        assert calls == ["/market-data/manifest.json", "/market-data/economy_archive.json.gz"]


def test_replay_rejects_corrupt_asset(tmp_path):
    def handler(request):
        if request.url.path.endswith("manifest.json"):
            return httpx.Response(200, json={"archive_asset": "data.gz", "archive_sha256": "bad"})
        return httpx.Response(200, content=gzip.compress(b"{}"))

    with closing(Poe2HttpClient(sync_transport=httpx.MockTransport(handler))) as client:
        with pytest.raises(ValueError, match="SHA256"):
            load_market_archive(client, "https://bundle.local/manifest.json")
    assert not list((tmp_path / "http").rglob("*.json"))
