# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Loot filter tiers come from dated market data and scale with the Divine rate."""

from __future__ import annotations

from pathlib import Path

import pytest

from poe2brain.filters.generator import FilterGenerator
from poe2brain.filters.sections import (
    CALIBRATION_DIVINE_EX,
    STRICTNESS_POLICIES,
    bucket_fungible_economy_items,
    exalted_scale,
)
from poe2brain.models.filters import StrictnessTier
from poe2brain.trade.price_snapshot import PRICE_SNAPSHOT_ENV


@pytest.fixture(scope="module")
def generator() -> FilterGenerator:
    return FilterGenerator()


def test_offline_filter_prices_come_from_dated_snapshot(generator: FilterGenerator) -> None:
    prices, uniques, source = generator.collect_market_prices(use_live_economy=False)
    assert source.startswith("pinned_snapshot:") and "as of 2026-11-23" in source
    assert prices["Mirror of Kalandra"] > prices["Divine Orb"] > prices["Exalted Orb"] == 1.0
    assert "Heavy Belt" in uniques


def test_no_market_data_is_reported_not_guessed(
    generator: FilterGenerator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PRICE_SNAPSHOT_ENV, raising=False)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    prices, uniques, source = generator.collect_market_prices(use_live_economy=False)
    assert prices == {} and uniques == {}
    assert source.startswith("no market data")


def test_tiers_follow_divine_value_not_raw_exalted(generator: FilterGenerator) -> None:
    policy = STRICTNESS_POLICIES[StrictnessTier.SEMI_STRICT]
    item = "Orb of Annulment"
    calibrated = {"Divine Orb": CALIBRATION_DIVINE_EX, item: 70.0}
    deflated_ex = {"Divine Orb": CALIBRATION_DIVINE_EX * 4, item: 70.0 * 4}
    assert exalted_scale(deflated_ex) == pytest.approx(4.0)

    def tier_of(prices: dict[str, float]) -> str:
        buckets, _ = bucket_fungible_economy_items(
            generator.index, prices, policy, league="Conquerors of Wraeclast"
        )
        return next(t for t, names in buckets.items() if item in names)

    assert tier_of(calibrated) == tier_of(deflated_ex) == "s"
