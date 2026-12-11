# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for batch knowledge grounding and genuine economy freshness timestamps."""

from __future__ import annotations

import pytest

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.mcp import common as mcp_common
from poe2brain.mcp.knowledge_tools import poe2_explain_mechanic, poe2_search_knowledge
from poe2brain.mcp.trade_tools import poe2_currency_price, poe2_market_scan
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import _build_league_snapshot


def test_batch_search_knowledge_and_explain_mechanic() -> None:
    res = poe2_search_knowledge(
        queries=["Withering Disintegration", "Trarthan Ingenuity", "Arcane Archery"],
        limit=4,
    )
    assert res["batch"] is True
    assert res["count"] == 3
    assert res["truncated"] is False
    titles = [q["results"][0]["title"] for q in res["queries"] if q["results"]]
    assert "Withering Disintegration" in titles
    assert "Trarthan Ingenuity" in titles
    assert "Arcane Archery" in titles

    # Single-query backwards compatibility preserved
    single = poe2_search_knowledge("Withering Disintegration", limit=3)
    assert "batch" not in single
    assert single["count"] >= 1

    # Batch explain_mechanic
    mech_batch = poe2_explain_mechanic(
        topics=["withered", "critical weakness"],
        compact=True,
        limit=2,
    )
    assert mech_batch["batch"] is True
    assert mech_batch["count"] == 2
    assert all(entry["facts"] for entry in mech_batch["topics"])

    # Empty queries rejected cleanly
    err_res = poe2_search_knowledge(queries=["   ", ""])
    assert err_res.get("error")


def test_economy_freshness_metadata_from_real_snapshot_timestamp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1_765_400_000.0]
    svc = EconomyService(now_fn=lambda: clock[0], ttl_seconds=600.0)
    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=1_765_400_000.0,
        scout_refs=[
            {"ApiId": "exalted", "RelativePrice": 1.0},
            {"ApiId": "divine", "RelativePrice": 120.0},
            {"ApiId": "chaos", "RelativePrice": 5.0},
        ],
        scout_items=[
            {
                "ItemId": 1,
                "CategoryApiId": "currency",
                "ApiId": "divine",
                "Text": "Divine Orb",
                "CurrentPrice": 120.0,
                "PriceLogs": [{"Price": 115.0}, {"Price": 120.0}],
                "VolumeTraded": 5000,
            },
            {
                "ItemId": 2,
                "CategoryApiId": "currency",
                "ApiId": "chaos",
                "Text": "Chaos Orb",
                "CurrentPrice": 5.0,
                "PriceLogs": [{"Price": 5.0}, {"Price": 5.0}],
                "VolumeTraded": 8000,
            },
        ],
        ninja_payloads={},
        ninja_item_payloads={},
    )
    svc._snapshots[DEFAULT_LEAGUE] = snap

    # Advance fake clock by 137 seconds -> data_age_seconds must be exact 137!
    clock[0] = 1_765_400_137.0
    monkeypatch.setattr(mcp_common, "get_economy_service", lambda: svc)

    quote = poe2_currency_price("Divine Orb", league=DEFAULT_LEAGUE)
    assert quote["fetched_at"] == "2025-12-10T20:53:20Z"
    assert quote["data_age_seconds"] == 137

    rates = poe2_currency_price("rates", league=DEFAULT_LEAGUE)
    assert rates["fetched_at"] == "2025-12-10T20:53:20Z"
    assert rates["data_age_seconds"] == 137

    scan = poe2_market_scan(league=DEFAULT_LEAGUE, min_volume_divine=0.0, limit=5)
    assert scan["fetched_at"] == "2025-12-10T20:53:20Z"
    assert scan["data_age_seconds"] == 137
