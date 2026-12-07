# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Dated crafting price snapshots replace the retired hand-typed reference table."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from poe2brain.crafting.planner import PriceBook
from poe2brain.trade.price_snapshot import (
    INTERNATIONAL_PROXY,
    PRICE_SNAPSHOT_ENV,
    PriceSnapshot,
    load_offline_price_snapshot,
    price_meta,
    resolve_crafting_price_snapshot,
    snapshot_from_bundle_slice,
)


def _write_cached_bundle(cache_dir: Path, league: str, payload: dict) -> None:
    bundle_dir = cache_dir / "http" / "market_bundle"
    bundle_dir.mkdir(parents=True)
    sha = "ab" * 32
    blob = gzip.compress(json.dumps(payload).encode())
    (bundle_dir / f"slice_{sha[:24]}.json.gz").write_bytes(blob)
    manifest = {"slices": [{"league": league, "sha256": sha}]}
    (bundle_dir / "manifest_test.json").write_text(json.dumps({"manifest": manifest}))


def test_snapshot_reports_age_and_provenance() -> None:
    snap = PriceSnapshot(
        {"Exalted Orb": 1.0}, "live_economy:Forbidden Rites", "2026-12-06T12:00:00Z"
    )
    assert snap.age_hours(datetime(2026, 12, 6, 18, 30, tzinfo=UTC)) == 6.5
    meta = snap.for_region(INTERNATIONAL_PROXY).meta()
    assert meta["price_source"] == "live_economy:Forbidden Rites"
    assert meta["prices_as_of"] == "2026-12-06T12:00:00Z"
    assert meta["price_region"] == INTERNATIONAL_PROXY
    assert price_meta(None)["price_source"] == "unpriced"


def test_bundle_slice_prefers_sanitized_prices_and_keeps_rates() -> None:
    payload = {
        "updated_at": "2026-12-06T19:10:51Z",
        "rates": {"divine_exalted": 391.5, "chaos_exalted": 31.5},
        "crafting_prices_ex": {"Omen of Whittling": 7125.3},
        "entries": [{"id": "x", "name": "Raw Only", "quote": {"exalted": 9.0}}],
    }
    snap = snapshot_from_bundle_slice(payload, source="cached_market_snapshot:Forbidden Rites")
    assert snap.prices_ex["Omen of Whittling"] == 7125.3
    assert "Raw Only" not in snap.prices_ex
    assert snap.prices_ex["Divine Orb"] == 391.5
    assert snap.as_of == "2026-12-06T19:10:51Z"


def test_offline_snapshot_uses_last_downloaded_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PRICE_SNAPSHOT_ENV, raising=False)
    assert load_offline_price_snapshot("Forbidden Rites", tmp_path) is None
    _write_cached_bundle(
        tmp_path,
        "Forbidden Rites",
        {"updated_at": "2026-12-06T19:10:51Z", "crafting_prices_ex": {"Chaos Orb": 31.5}},
    )
    snap = load_offline_price_snapshot("Forbidden Rites", tmp_path)
    assert snap is not None
    assert snap.source == "cached_market_snapshot:Forbidden Rites"
    assert snap.prices_ex["Chaos Orb"] == 31.5


def test_cn_realm_gets_international_prices_labelled_as_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.config import GameRealm

    monkeypatch.setattr("poe2brain.config.get_game_realm", lambda: GameRealm.CN)
    snap = resolve_crafting_price_snapshot("Forbidden Rites", offline_only=True)
    assert snap is not None
    assert snap.region == INTERNATIONAL_PROXY
    assert snap.source.startswith("pinned_snapshot:")


def test_pricebook_leaves_unknown_items_unpriced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.crafting.pool_catalog import PoolCatalog

    monkeypatch.delenv(PRICE_SNAPSHOT_ENV, raising=False)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    book = PriceBook.build({"Exalted Orb": 1.0})
    vertebrae = PoolCatalog().resolve_lever("preserved_vertebrae")
    assert book.price_of(vertebrae) is None
    assert book.snapshot is None and book.fallback_note() is None
