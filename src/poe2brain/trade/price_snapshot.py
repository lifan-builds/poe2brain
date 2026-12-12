# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Dated crafting price snapshots: live market bundle, last cached bundle, or a pinned file.

Every crafting price carries where it came from and when the market was sampled, so callers
can report `price_age_hours` instead of silently mixing stale quotes into plans. Stdlib-only
so the zero-import CLI fast path can read cached snapshots too.
"""

from __future__ import annotations

import gzip
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PRICE_SNAPSHOT_ENV = "POE2BRAIN_PRICE_SNAPSHOT"
INTERNATIONAL = "international"
# PoE2 CN (Tencent) has no public price feed; CN users get international quotes, labelled as such.
INTERNATIONAL_PROXY = "international_proxy_for_cn"


@dataclass(frozen=True, slots=True)
class PriceSnapshot:
    prices_ex: dict[str, float]
    source: str
    as_of: str | None
    region: str = INTERNATIONAL
    notes: tuple[str, ...] = ()

    def age_hours(self, now: datetime | None = None) -> float | None:
        if not self.as_of:
            return None
        try:
            sampled = datetime.fromisoformat(self.as_of.replace("Z", "+00:00"))
        except ValueError:
            return None
        return round(((now or datetime.now(UTC)) - sampled).total_seconds() / 3600.0, 1)

    def meta(self) -> dict[str, Any]:
        return {
            "price_source": self.source,
            "prices_as_of": self.as_of,
            "price_age_hours": self.age_hours(),
            "price_region": self.region,
        }

    def for_region(self, region: str) -> PriceSnapshot:
        return PriceSnapshot(self.prices_ex, self.source, self.as_of, region, self.notes)


UNPRICED_META: dict[str, Any] = {
    "price_source": "unpriced",
    "prices_as_of": None,
    "price_age_hours": None,
    "price_region": None,
}


def price_meta(snapshot: PriceSnapshot | None) -> dict[str, Any]:
    return snapshot.meta() if snapshot is not None else dict(UNPRICED_META)


def snapshot_from_bundle_slice(payload: Mapping[str, Any], *, source: str) -> PriceSnapshot:
    """Extract Exalted prices from a `market-data` league slice (`export_snapshot_dict` schema).

    Prefers the publisher's sanitized `crafting_prices_ex`; older slices fall back to raw quotes.
    """
    sanitized = payload.get("crafting_prices_ex")
    prices: dict[str, float] = (
        {str(k): float(v) for k, v in sanitized.items() if isinstance(v, (int, float)) and v > 0}
        if isinstance(sanitized, Mapping)
        else {}
    )
    for row in [] if prices else payload.get("entries") or []:
        if not isinstance(row, Mapping):
            continue
        quote = row.get("quote")
        ex = quote.get("exalted") if isinstance(quote, Mapping) else None
        if isinstance(ex, (int, float)) and ex > 0:
            prices[str(row.get("name") or row.get("id"))] = float(ex)
            prices[str(row.get("id"))] = float(ex)
    rates = payload.get("rates") if isinstance(payload.get("rates"), Mapping) else {}
    for name, key in (("Divine Orb", "divine_exalted"), ("Chaos Orb", "chaos_exalted")):
        rate = rates.get(key)
        if isinstance(rate, (int, float)) and rate > 0:
            prices[name] = float(rate)
    prices["Exalted Orb"] = 1.0
    return PriceSnapshot(prices, source, payload.get("updated_at"))


def _read_json(path: Path) -> Any:
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)


def _cached_bundle_slice(cache_dir: Path, league: str) -> Path | None:
    bundle_dir = cache_dir / "http" / "market_bundle"
    manifests = sorted(
        bundle_dir.glob("manifest_*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    target = league.strip().lower()
    for manifest_path in manifests:
        try:
            manifest = _read_json(manifest_path).get("manifest") or {}
        except (OSError, ValueError, AttributeError):
            continue
        for sl in manifest.get("slices") or []:
            if str(sl.get("league") or "").strip().lower() != target:
                continue
            sha = str(sl.get("sha256") or "").lower()
            path = bundle_dir / f"slice_{sha[:24]}.json.gz"
            if sha and path.is_file():
                return path
    return None


def load_offline_market_payload(
    league: str, cache_dir: Path
) -> tuple[Mapping[str, Any], str] | None:
    """Raw market slice + source label: pinned `POE2BRAIN_PRICE_SNAPSHOT`, else last bundle."""
    pinned = os.environ.get(PRICE_SNAPSHOT_ENV)
    if pinned:
        path = Path(pinned).expanduser()
        return _read_json(path), f"pinned_snapshot:{path.name}"
    slice_path = _cached_bundle_slice(cache_dir, league)
    if slice_path is None:
        return None
    try:
        return _read_json(slice_path), f"cached_market_snapshot:{league}"
    except (OSError, ValueError):
        return None


def load_offline_price_snapshot(league: str, cache_dir: Path) -> PriceSnapshot | None:
    """Pinned `POE2BRAIN_PRICE_SNAPSHOT` file, else the last downloaded market bundle."""
    loaded = load_offline_market_payload(league, cache_dir)
    if loaded is None:
        return None
    payload, source = loaded
    return snapshot_from_bundle_slice(payload, source=source)


def resolve_crafting_price_snapshot(
    league: str, *, offline_only: bool = False
) -> PriceSnapshot | None:
    """Freshest available crafting prices: live market bundle, else cached/pinned snapshot."""
    from poe2brain.config import GameRealm, get_cache_dir, get_game_realm

    region = INTERNATIONAL_PROXY if get_game_realm() == GameRealm.CN else INTERNATIONAL
    snapshot: PriceSnapshot | None = None
    if region == INTERNATIONAL and not offline_only and not os.environ.get(PRICE_SNAPSHOT_ENV):
        import httpx

        from poe2brain.mcp.common import get_economy_service

        try:
            snapshot = get_economy_service().get_crafting_price_snapshot(league)
        except (httpx.HTTPError, OSError):
            snapshot = None
    if snapshot is None:
        snapshot = load_offline_price_snapshot(league, get_cache_dir())
    return snapshot.for_region(region) if snapshot is not None else None


def resolve_crafting_prices(
    league: str, *, offline_only: bool = False
) -> tuple[dict[str, float] | None, dict[str, Any]]:
    """`(prices, provenance)` where provenance has source, as-of, age and region."""
    snapshot = resolve_crafting_price_snapshot(league, offline_only=offline_only)
    return (snapshot.prices_ex if snapshot else None), price_meta(snapshot)


__all__ = [
    "INTERNATIONAL",
    "INTERNATIONAL_PROXY",
    "PRICE_SNAPSHOT_ENV",
    "UNPRICED_META",
    "PriceSnapshot",
    "load_offline_market_payload",
    "load_offline_price_snapshot",
    "price_meta",
    "resolve_crafting_price_snapshot",
    "resolve_crafting_prices",
    "snapshot_from_bundle_slice",
]
