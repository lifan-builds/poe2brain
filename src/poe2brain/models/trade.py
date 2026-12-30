# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import Field, model_validator

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.common import Poe2Model, SaleType

BudgetObjective = Literal["dps", "defence"]


class BudgetPick(Poe2Model):
    slot: str = Field(min_length=1)
    listing_id: str = Field(min_length=1)
    price_exalted: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    price_amount: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    price_currency: str | None = None
    label: str | None = None
    trade_url: str | None = None
    required_level: int | None = Field(default=None, ge=0)
    gold_fee: int | None = Field(default=None, ge=0)


class BudgetOffer(BudgetPick):
    item_text: str = Field(min_length=1)


class CurrencyQuote(Poe2Model):
    id: str
    name: str
    category: str = "currency"
    league: str = DEFAULT_LEAGUE
    exalted: float
    chaos: float | None = None
    divine: float | None = None
    volume_primary: float | None = None
    change_7d_pct: float | None = None
    source: str = "poe2scout"


class ListingRanking(Poe2Model):
    attribute_score: float | None = Field(default=None, exclude_if=lambda v: v is None)
    score_per_exalted: float | None = Field(default=None, exclude_if=lambda v: v is None)
    pareto_optimal: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    best_value: bool | None = Field(default=None, exclude_if=lambda v: v is None)


class CraftVsBuyVerdict(Poe2Model):
    finished_floor_ex: float | None
    best_semi_base_ex: float | None = None
    craft_material_ex: float | None = None
    success_prob: float | None = None
    expected_total_ex: float | None = None
    savings_ex: float | None = None
    savings_ratio: float | None = None
    verdict: Literal["CRAFT", "BUY_FINISHED"] | None = None
    listing_id: str | None = None
    trade_url: str | None = None
    lever: str | None = None
    omens: list[str] = Field(default_factory=list)


class TradeListing(ListingRanking):
    listing_id: str
    item_name: str | None = None
    base_type: str
    item_level: int | None = None
    required_level: int | None = None
    corrupted: bool = False
    price_amount: float
    price_currency: str
    price_exalted: float
    sale_type: SaleType = SaleType.UNKNOWN
    fee: int | None = None
    whisper: str | None = None
    account_name: str
    online: bool = False
    indexed_at: str | None = None
    pob_item_text: str | None = None
    mod_lines: list[str] = Field(default_factory=list)
    rarity: str | None = Field(default=None, exclude_if=lambda v: v is None)
    quality: int | None = Field(default=None, exclude_if=lambda v: v is None)
    rune_sockets: int | None = Field(default=None, exclude_if=lambda v: v is None)
    gem_level: int | None = Field(default=None, exclude_if=lambda v: v is None)
    gem_sockets: int | None = Field(default=None, exclude_if=lambda v: v is None)
    physical_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    elemental_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    total_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    attacks_per_second: float | None = Field(default=None, exclude_if=lambda v: v is None)
    critical_hit_chance: float | None = Field(default=None, exclude_if=lambda v: v is None)
    armour: int | None = Field(default=None, exclude_if=lambda v: v is None)
    evasion: int | None = Field(default=None, exclude_if=lambda v: v is None)
    energy_shield: int | None = Field(default=None, exclude_if=lambda v: v is None)
    ward: int | None = Field(default=None, exclude_if=lambda v: v is None)
    block_chance: float | None = Field(default=None, exclude_if=lambda v: v is None)
    spirit: int | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _infer_sale_type(self) -> TradeListing:
        if self.sale_type == SaleType.UNKNOWN:
            if self.fee is not None:
                self.sale_type = SaleType.SECURABLE
            elif self.whisper:
                self.sale_type = SaleType.WHISPER
        return self

    @property
    def is_instant_buyout(self) -> bool:
        return self.sale_type == SaleType.SECURABLE or self.fee is not None


class PriceDistribution(Poe2Model):
    count_total: int = 0
    count_deduplicated: int = 0
    count_securable: int = 0
    count_whisper: int = 0
    min_exalted: float | None = None
    p25_exalted: float | None = None
    median_exalted: float | None = None
    p75_exalted: float | None = None
    securable_min_exalted: float | None = None
    securable_p10_exalted: float | None = None
    securable_median_exalted: float | None = None
    securable_median_gold_fee: int | None = None


class PriceCheckResult(Poe2Model):
    valued_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    league: str = DEFAULT_LEAGUE
    query_id: str | None = None
    trade_url: str | None = None
    total_matches: int = 0
    estimated_exalted: float | None = None
    estimated_divine: float | None = None
    recommended_market_value_exalted: float | None = None
    price_basis: str | None = None
    securable_median_gold_fee: int | None = None
    distribution: PriceDistribution = Field(default_factory=PriceDistribution)
    listings: list[TradeListing] = Field(default_factory=list)
    fixer_warnings: list[str] = Field(default_factory=list)
    query_strategy: str | None = None
    matched_filters: list[str] = Field(default_factory=list)
    dropped_filters: list[str] = Field(default_factory=list)
    relaxation_steps: int = 0
    prefix_count: int | None = None
    suffix_count: int | None = None
    open_prefixes: int | None = None
    open_suffixes: int | None = None
    divine_reroll_upside: bool | None = None
    craft_verdict: str | None = None
    # Buyer-market fit, own listings and a price range instead of one number.
    price_range_low_exalted: float | None = None
    price_range_high_exalted: float | None = None
    confidence: str | None = None
    market_fit: list[str] = Field(default_factory=list)
    own_listings: list[TradeListing] = Field(default_factory=list)
    # Fetched offers left out because their base needs an attribute the item does not need.
    other_attribute_offers: int = 0
