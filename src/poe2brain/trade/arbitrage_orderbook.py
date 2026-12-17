# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise
from typing import Any, Literal, TypeGuard

from pydantic import Field, computed_field

from poe2brain.config import BUNDLED_DATA_DIR, DEFAULT_LEAGUE
from poe2brain.models.common import Poe2Model
from poe2brain.trade.economy import (
    DIRECT_SLUG_ALIASES,
    EconomyService,
    _LeagueSnapshot,
    _MergedMarketEntry,
    normalize_market_slug,
)
from poe2brain.trade.trade2_client import ExchangeOffer, Trade2Client

DEFAULT_EXCHANGE_TRIANGLE_PAIRS: tuple[tuple[str, str], ...] = (
    ("divine", "exalted"),
    ("divine", "chaos"),
    ("chaos", "exalted"),
)

SPLINTER_OR_SHARD_SLUGS: frozenset[str] = frozenset(
    {
        "simulacrum-splinter",
        "breach-splinter",
        "petition-splinter",
        "runic-splinter",
        "artificers-shard",
        "regal-shard",
        "chance-shard",
        "transmutation-shard",
        "raven-touched-shard",
        "verisium",
    }
)


class ArbitrageMechanism(StrEnum):
    ORDER_BOOK_SPREAD = "order_book_spread"
    TRIANGULAR_CYCLE = "triangular_cycle"
    CROSS_DENOMINATION = "cross_denomination"
    DETERMINISTIC_CONVERSION = "deterministic_conversion"
    FRAGMENT_SET_ASSEMBLY = "fragment_set_assembly"
    FINISHING = "finishing"
    GEM_VAAL = "gem_vaal"


Lane = Literal["light_craft", "pure_exchange"]


class ExecutionEffort(Poe2Model):
    """Active time assumptions per cycle, excluding passive time waiting for a sale."""

    exchange_orders: float = 0
    whispers: int = 0
    reforges: int = 0
    craft_clicks: float = 0

    @computed_field
    @property
    def clicks(self) -> float:
        # Three inputs, combine and collect, once for each bench output.
        return 2 * self.exchange_orders + 3 * self.whispers + 5 * self.reforges + self.craft_clicks

    @computed_field
    @property
    def seconds(self) -> float:
        return 8 * self.exchange_orders + 45 * self.whispers + 6 * self.reforges + self.craft_clicks


class ArbitrageTrapWarning(Poe2Model):
    kind: str
    item_or_pair: str
    naive_apparent_spread_pct: float | None = None
    true_executable_spread_pct: float | None = None
    explanation: str


class OrderBookQuote(Poe2Model):
    pair: str
    base_currency: str
    quote_currency: str
    best_bid_quote_per_base: float | None = None
    best_ask_quote_per_base: float | None = None
    bid_stock: int = 0
    ask_stock: int = 0
    bid_account: str | None = None
    ask_account: str | None = None
    crossed_taker_profit_pct: float | None = None
    maker_spread_pct: float | None = None
    alva_vwap_quote_per_base: float | None = None
    flags: list[str] = Field(default_factory=list)


class QuoteStock(Poe2Model):
    """Stock and whole-fill size in the currency received on this book."""

    available: int
    units_per_cycle: int
    listing_id: str = Field(default="", exclude=True)


class ArbitrageOpportunity(Poe2Model):
    id: str
    title: str
    mechanism: ArbitrageMechanism
    executable_in_hideout: bool = True
    is_deterministic: bool = True
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    input_cost_exalted: float
    output_value_exalted: float
    gross_profit_exalted: float
    gross_profit_divine: float
    roi_pct: float
    units_traded_per_cycle: int
    gold_per_cycle_est: int
    profit_ex_per_10k_gold: float
    min_leg_volume_divine: float | None
    leg_volumes_24h_div: dict[str, float | None] = Field(default_factory=dict)
    quoted_stock: dict[str, QuoteStock] = Field(default_factory=dict)
    min_leg_units_traded: float = 0.0
    primary_denomination: str = "divine"
    buy_denomination: str | None = None
    sell_denomination: str | None = None
    steps: list[str] = Field(default_factory=list)
    risk_notes: list[str] = Field(default_factory=list)
    execution_depth_status: Literal[
        "raw_vwap_unverified_depth",
        "public_stash_quotes",
        "insufficient_stock",
        "listing_floor_unverified_sale",
    ] = "raw_vwap_unverified_depth"
    inflation_guard: bool = False
    verification_receipt: dict[str, Any] = Field(default_factory=dict)
    effort: ExecutionEffort | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def lane(self) -> Lane:
        if self.mechanism in (
            ArbitrageMechanism.ORDER_BOOK_SPREAD,
            ArbitrageMechanism.TRIANGULAR_CYCLE,
            ArbitrageMechanism.CROSS_DENOMINATION,
        ):
            return "pure_exchange"
        return "light_craft"

    @computed_field
    @property
    def execution_effort(self) -> ExecutionEffort:
        if self.effort is not None:
            return self.effort
        if self.lane == "pure_exchange":
            return ExecutionEffort(exchange_orders=2)
        # The 9:1 chain requires three intermediate crafts and a final craft.
        if self.id.startswith(("reforge_", "weighted_catalyst_ev:")):
            return ExecutionEffort(
                exchange_orders=2, reforges=4 if self.id.startswith("reforge_emotion_chain:") else 1
            )
        return ExecutionEffort(
            exchange_orders=len(self.inputs) + 1, craft_clicks=max(1, len(self.steps) - 2)
        )

    @computed_field
    @property
    def profit_per_click_ex(self) -> float:
        return round(self.gross_profit_exalted / self.execution_effort.clicks, 6)

    @computed_field
    @property
    def profit_per_click_div(self) -> float:
        return round(self.gross_profit_divine / self.execution_effort.clicks, 8)

    @computed_field
    @property
    def estimated_div_per_hour(self) -> float:
        return round(3600 * self.gross_profit_divine / self.execution_effort.seconds, 4)

    @computed_field
    @property
    def gold_fee_total(self) -> int:
        return self.gold_per_cycle_est


class ArbitrageScanReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    divine_exalted: float
    chaos_exalted: float | None
    chaos_per_divine: float | None
    scout_divine_exalted: float | None = None
    ninja_divine_exalted: float | None = None
    numeraire_lag_pct: float | None = None
    max_investment_divine: float | None = None
    max_gold_per_cycle: int | None = None
    opportunities: list[ArbitrageOpportunity] = Field(default_factory=list)
    order_books: list[OrderBookQuote] = Field(default_factory=list)
    trap_warnings: list[ArbitrageTrapWarning] = Field(default_factory=list)
    execution_rules: list[str] = Field(default_factory=list)
    rejection_counts: dict[str, int] = Field(default_factory=dict)
    verification_receipt: dict[str, Any] = Field(default_factory=dict)
    inflation_guard: bool = False
    divine_exalted_drift_24h_pct: float | None = None
    daily_drift_available: bool = False


class CompoundingRung(Poe2Model):
    rung_index: int
    opportunity_id: str
    title: str
    mechanism: ArbitrageMechanism
    is_deterministic: bool
    unit_cost_exalted: float
    unit_profit_exalted: float
    unit_gold_est: int
    cycles_executed: int
    starting_bankroll_exalted: float
    starting_bankroll_divine: float
    ending_bankroll_exalted: float
    ending_bankroll_divine: float
    gold_spent_on_rung: int
    remaining_gold_after_rung: int
    profit_ex_per_10k_gold: float
    primary_denomination: str = "divine"
    steps: list[str] = Field(default_factory=list)
    rationale: str = ""
    execution_depth_status: str = "raw_vwap_unverified_depth"


class CompoundingLadderReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    divine_exalted: float
    chaos_exalted: float
    starting_exalted: float
    starting_divine: float
    gold_budget: int
    target_divine: float
    target_exalted: float
    final_bankroll_exalted: float
    final_bankroll_divine: float
    total_profit_exalted: float
    total_profit_divine: float
    total_gold_spent: int
    remaining_gold: int
    target_reached: bool
    estimated_extra_gold_needed: int = 0
    rungs: list[CompoundingRung] = Field(default_factory=list)
    skipped_high_capital_or_gold_plays: list[str] = Field(default_factory=list)
    strategy_notes: list[str] = Field(default_factory=list)


def _positive_rate(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value) and value > 0


def _spread_pct(value: float, reference: float) -> float | None:
    ratio = value / reference
    pct = (ratio - 1.0) * 100.0
    return round(pct, 2) if _positive_rate(ratio) and math.isfinite(pct) else None


def _divine_exalted(snap: _LeagueSnapshot) -> float:
    rate = snap.rates.divine_exalted
    if not _positive_rate(rate):
        raise ValueError("divine_exalted must be finite and positive")
    return rate


def _meets_volume_floor(floor: float, *volumes: float | None) -> bool:
    return all(v is not None and math.isfinite(v) and v >= floor for v in volumes)


def leg_volumes(snap: _LeagueSnapshot, *currencies: str) -> dict[str, float | None]:
    """Daily turnover of the assets on the route, separate from available stash stock."""
    volumes = {}
    for slug in currencies:
        entry = snap.entries_by_id.get(snap.alias_to_id.get(slug, slug))
        volumes[slug] = entry.volume_divine if entry else None
    return volumes


@lru_cache(maxsize=1)
def _load_alva_gold_fees() -> dict[str, int]:
    """Load exact per-unit PoE2 Currency Exchange Gold fees keyed by normalized slug."""
    path = BUNDLED_DATA_DIR / "alva_gold_fees.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    fees = raw.get("fees_by_slug") if isinstance(raw, dict) else None
    if not isinstance(fees, dict):
        return {}
    return {normalize_market_slug(str(k)): int(v) for k, v in fees.items() if int(v) > 0}


def estimate_alva_gold_per_unit(slug: str, unit_exalted: float = 1.0) -> int:
    """Return Alva's Currency Exchange Gold fee per RECEIVED unit in PoE2.

    In PoE2, Alva charges Gold strictly on the item you RECEIVE (left-side / bought item),
    multiplied by the received quantity (`received_qty * gold_per_unit(received_slug)`).
    Uses exact per-currency game fees from `data/alva_gold_fees.json` (e.g. Exalted=120,
    Chaos=160, Vaal Cultivation Orb=250, Divine=800, Annul/Fracturing=1000, Lock=6000,
    Mirror=25000, Splinters=3), falling back to calibrated brackets only for unlisted slugs.
    """
    norm = normalize_market_slug(slug)
    fees = _load_alva_gold_fees()
    exact = fees.get(norm)
    if exact is not None:
        return exact
    if norm in SPLINTER_OR_SHARD_SLUGS or norm.endswith("-splinter") or norm.endswith("-shard"):
        return 3
    if unit_exalted >= 25_000.0:
        return 2500
    if unit_exalted >= 1_000.0:
        return 1000
    if unit_exalted >= 150.0:
        return 500
    if unit_exalted >= 15.0:
        return 250
    return 120


def estimate_leg_gold(
    received_slug: str,
    received_quantity: float,
    received_unit_exalted: float = 1.0,
) -> int:
    """Compute Alva Gold fee for a swap leg based strictly on the RECEIVED item and quantity."""
    if received_quantity <= 0:
        return 0
    return max(
        1,
        int(
            math.ceil(
                received_quantity
                * estimate_alva_gold_per_unit(received_slug, received_unit_exalted)
            )
        ),
    )


def compute_profit_per_10k_gold(profit_exalted: float, gold_cost: int) -> float:
    if gold_cost <= 0:
        return 0.0
    return round((profit_exalted / gold_cost) * 10_000.0, 2)


def unit_exalted(currency: str, snap: _LeagueSnapshot) -> float | None:
    norm = currency.strip().lower()
    if norm in ("exalted", "ex", "exalt", "exalted-orb"):
        return 1.0
    if norm in ("divine", "div", "divine-orb"):
        return snap.rates.divine_exalted
    if norm in ("chaos", "c", "chaos-orb"):
        return snap.rates.chaos_exalted
    cid = snap.alias_to_id.get(normalize_market_slug(norm)) or norm
    entry = snap.entries_by_id.get(cid)
    if entry and entry.quote:
        return entry.quote.exalted
    return snap.rates.rates_in_exalted.get(norm)


def _select_clean_offer(
    offers: Sequence[ExchangeOffer],
    *,
    side: str,
    alva_quote_per_base: float | None,
    min_stock: int,
) -> tuple[ExchangeOffer | None, list[str]]:
    """Filter `/api/trade2/exchange` offers to online, stocked listings while stripping
    obvious misclick tags (e.g. `15 divine -> 1 exalted` when Alva is `448 exalted / divine`).
    """
    flags: list[str] = []
    seen_accounts: set[str] = set()
    valid: list[ExchangeOffer] = []

    for off in offers:
        if (
            not off.online
            or off.stock < min_stock
            or not _positive_rate(off.have_amount)
            or not _positive_rate(off.want_amount)
        ):
            continue
        acct_key = off.account_name.strip().lower()
        if acct_key in seen_accounts:
            continue

        directed_rate = off.want_amount / off.have_amount
        quote_per_base = directed_rate if side == "sell_base" else off.have_amount / off.want_amount
        if not _positive_rate(directed_rate) or not _positive_rate(quote_per_base):
            continue

        if alva_quote_per_base and not (
            0.08 * alva_quote_per_base <= quote_per_base <= 8.0 * alva_quote_per_base
        ):
            flags.append("misclick_outlier_filtered")
            continue

        seen_accounts.add(acct_key)
        valid.append(off)

    if not valid:
        return None, flags

    if side == "sell_base":
        valid.sort(key=lambda o: o.want_amount / o.have_amount, reverse=True)
    else:
        valid.sort(key=lambda o: o.have_amount / o.want_amount)
    return valid[0], flags


def _offer_rate(offer: ExchangeOffer) -> Fraction:
    return Fraction(str(offer.want_amount)) / Fraction(str(offer.have_amount))


def _whole_trade(*offers: ExchangeOffer) -> tuple[int, ...]:
    """Smallest input and successive fills that are whole units on every leg."""
    quantities = [Fraction(1)]
    for offer in offers:
        quantities.append(quantities[-1] * _offer_rate(offer))
    size = math.lcm(*(q.denominator for q in quantities))
    return tuple(int(q * size) for q in quantities)


def _stock_key(book: str, listing_id: str) -> str:
    if not listing_id:
        return book
    return "/".join(sorted(book.split("/"))) + ":" + listing_id


def _quoted_stock(*legs: tuple[ExchangeOffer, int]) -> dict[str, QuoteStock]:
    """Each directed book uses the same top offer throughout a scan."""
    return {
        f"{offer.have_currency}/{offer.want_currency}": QuoteStock(
            available=offer.stock, units_per_cycle=received, listing_id=offer.listing_id
        )
        for offer, received in legs
    }


def evaluate_chain(
    economy: EconomyService,
    trade2: Trade2Client,
    chain: Sequence[str],
    *,
    league: str,
    budget: tuple[float, str] | None,
    gold: int | None,
    live_books: bool,
    force_refresh: bool,
    pair_volumes_24h_div: dict[str, float] | None = None,
    min_leg_volume_div: float = 150.0,
) -> dict[str, Any]:
    """Quote each directed book once. Carry exact ratios through the Gold ceiling."""
    if min_leg_volume_div < 0 or not math.isfinite(min_leg_volume_div):
        raise ValueError("min_leg_volume_div must be finite and nonnegative")
    slugs = [normalize_market_slug(c) for c in chain]
    if len(slugs) < 2 or not all(slugs):
        raise ValueError("Provide at least two currencies.")
    snap = economy._ensure_snapshot(league, force_refresh=force_refresh)
    route = [snap.alias_to_id.get(c, DIRECT_SLUG_ALIASES.get(c, c)) for c in slugs]
    pairs = list(pairwise(route))
    if any(a == b for a, b in pairs):
        raise ValueError("Adjacent currencies must differ.")
    fetched = datetime.fromtimestamp(snap.fetched_at, UTC).isoformat()
    units = {c: unit_exalted(c, snap) for c in route}
    start_ex = units[route[0]]
    if budget is not None:
        value, denom = budget
        scale = unit_exalted(denom, snap)
        start_ex = value * scale if _positive_rate(scale) else None
    first = units[route[0]]
    amount = (
        Fraction(str(start_ex)) / Fraction(str(first))
        if _positive_rate(start_ex) and _positive_rate(first)
        else None
    )
    books = {}
    used: dict[str, Fraction] = defaultdict(Fraction)
    legs = []
    for a, b in pairs:
        src, dst = units[a], units[b]
        flags = []
        rate = None
        stock = None
        timestamp = fetched
        if _positive_rate(src) and _positive_rate(dst):
            if live_books:
                if (a, b) not in books:
                    response = trade2.exchange(
                        have=a, want=b, league=league, status_option="online"
                    )
                    books[a, b] = response.offers, datetime.now(UTC).isoformat()
                offers, timestamp = books[a, b]
                offer, flags = _select_clean_offer(
                    offers, side="sell_base", alva_quote_per_base=src / dst, min_stock=2
                )
                if offer:
                    rate = _offer_rate(offer)
                    stock = offer.stock
                else:
                    flags.append("no_clean_offer")
            else:
                rate = Fraction(str(src)) / Fraction(str(dst))
        else:
            flags.extend(f"unpriced_currency:{c}" for c in (a, b) if not _positive_rate(units[c]))
        received = amount * rate if amount is not None and rate is not None else None
        volume = None
        if pair_volumes_24h_div is not None:
            volume = pair_volumes_24h_div.get(f"{a}/{b}")
            if not _meets_volume_floor(min_leg_volume_div, volume):
                flags.append("missing_leg_volume" if volume is None else "thin_market")
        fee = None
        if received is not None:
            fee = estimate_leg_gold(b, received, dst)
            if stock is not None:
                key = _stock_key(f"{a}/{b}", offer.listing_id)
                used[key] += received / stock
                if used[key] > 1:
                    flags.append("insufficient_stock")
        legs.append(
            {
                "from": a,
                "to": b,
                "fetched_at": timestamp,
                "rate": float(rate) if rate is not None else None,
                "spent": float(amount) if amount is not None else None,
                "received": float(received) if received is not None else None,
                "gold_cost": fee,
                "stock": stock,
                "volume_24h_div": volume,
                "flags": flags,
            }
        )
        amount = received

    cost = sum(leg["gold_cost"] for leg in legs) if amount is not None else None
    end_ex = float(amount * Fraction(str(units[route[-1]]))) if amount is not None else None
    profit = end_ex - start_ex if end_ex is not None else None
    return {
        "league": league,
        "chain": route,
        "source": "trade2" if live_books else "snapshot",
        "fetched_at": fetched,
        "updated_at": snap.updated_at,
        "legs": legs,
        "input_exalted": start_ex,
        "output_exalted": end_ex,
        "net_profit_exalted": profit,
        "roi_pct": 100 * profit / start_ex if profit is not None else None,
        "gold_cost": cost,
        "within_gold_budget": cost <= gold if cost is not None and gold is not None else None,
        "profit_ex_per_10k_gold": (
            compute_profit_per_10k_gold(profit, cost) if profit is not None else None
        ),
    }


def scan_live_order_books_and_triangles(
    economy: EconomyService,
    trade2: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    *,
    pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
    min_stock: int = 2,
    min_volume_divine: float = 0.0,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[OrderBookQuote], list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    """Inspect online `/api/trade2/exchange` books, crossed spreads, Stash-to-Alva
    discounts, and 3-leg triangular currency cycles.
    """
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)

    quotes: list[OrderBookQuote] = []
    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    books: dict[tuple[str, str], ExchangeOffer] = {}

    currency_unit_exalted: dict[str, float] = {}
    for currency in {currency for pair in pairs for currency in pair}:
        unit = unit_exalted(currency, resolved_snap)
        if _positive_rate(unit):
            currency_unit_exalted[currency] = unit

    for base_c, quote_c in pairs:
        volumes = leg_volumes(resolved_snap, base_c, quote_c)
        daily_min = min(volumes.values()) if None not in volumes.values() else None
        base_unit_ex = currency_unit_exalted.get(base_c)
        quote_unit_ex = currency_unit_exalted.get(quote_c)
        alva_ref = base_unit_ex / quote_unit_ex if base_unit_ex and quote_unit_ex else None
        if not _positive_rate(alva_ref):
            alva_ref = None

        # Sell 1 `base_c` for `quote_c` (`have=base_c, want=quote_c`) -> Bid for base_c
        sell_resp = trade2.exchange(
            have=base_c,
            want=quote_c,
            league=league,
            status_option="online",
        )
        # Buy 1 `base_c` paying `quote_c` (`have=quote_c, want=base_c`) -> Ask for base_c
        buy_resp = trade2.exchange(
            have=quote_c,
            want=base_c,
            league=league,
            status_option="online",
        )

        flags = [
            f"unpriced_currency:{c}" for c in (base_c, quote_c) if c not in currency_unit_exalted
        ]
        bid_offer, bid_flags = _select_clean_offer(
            sell_resp.offers,
            side="sell_base",
            alva_quote_per_base=alva_ref,
            min_stock=min_stock,
        )
        ask_offer, ask_flags = _select_clean_offer(
            buy_resp.offers,
            side="buy_base",
            alva_quote_per_base=alva_ref,
            min_stock=min_stock,
        )
        for fl in (*bid_flags, *ask_flags):
            if fl not in flags:
                flags.append(fl)

        best_bid: float | None = None
        bid_stock = 0
        bid_acct: str | None = None
        if bid_offer is not None:
            best_bid = bid_offer.want_amount / bid_offer.have_amount
            bid_stock = bid_offer.stock
            bid_acct = bid_offer.account_name
            books[base_c, quote_c] = bid_offer

        best_ask: float | None = None
        ask_stock = 0
        ask_acct: str | None = None
        if ask_offer is not None:
            best_ask = ask_offer.have_amount / ask_offer.want_amount
            ask_stock = ask_offer.stock
            ask_acct = ask_offer.account_name
            books[quote_c, base_c] = ask_offer

        if not sell_resp.offers or not buy_resp.offers:
            flags.append("one_or_both_sides_empty_on_public_stash_exchange")

        if bid_acct and ask_acct and bid_acct.lower() == ask_acct.lower():
            flags.append("same_account_two_sided_maker")

        crossed_pct: float | None = None
        maker_pct: float | None = None
        if best_bid is not None and best_ask is not None:
            crossed_pct = _spread_pct(best_bid, best_ask)
            maker_pct = _spread_pct(best_ask, best_bid)

            if alva_ref and best_bid < 0.5 * alva_ref:
                flags.append("shark_bid_trap")
                traps.append(
                    ArbitrageTrapWarning(
                        kind="shark_or_misclick_book",
                        item_or_pair=f"{base_c}/{quote_c}",
                        naive_apparent_spread_pct=maker_pct,
                        true_executable_spread_pct=crossed_pct,
                        explanation=(
                            f"Public /api/trade2/exchange best bid for {base_c}->{quote_c} is "
                            f"only {best_bid:g} {quote_c} (account {bid_acct!r}) vs Alva "
                            f"Currency Exchange VWAP {alva_ref:.2f} {quote_c} — never sell "
                            f"into public stash shark bids; route through Alva."
                        ),
                    )
                )

            # Executable crossed order book (`best_bid > best_ask`)
            if crossed_pct is not None and crossed_pct > 1.5 and alva_ref:
                assert base_unit_ex is not None and quote_unit_ex is not None
                assert ask_offer is not None and bid_offer is not None
                spent, bought, received = _whole_trade(ask_offer, bid_offer)
                cost_ex = spent * quote_unit_ex
                out_ex = received * quote_unit_ex
                prof_ex = out_ex - cost_ex
                gold_est = estimate_leg_gold(base_c, bought, base_unit_ex) + estimate_leg_gold(
                    quote_c, received, quote_unit_ex
                )
                min_liq_div = min(bid_stock * quote_unit_ex, ask_stock * base_unit_ex) / div_ex
                if (
                    _positive_rate(cost_ex)
                    and _positive_rate(prof_ex)
                    and (
                        min_volume_divine <= 0
                        or _meets_volume_floor(min_volume_divine, min_liq_div)
                    )
                ):
                    opportunities.append(
                        ArbitrageOpportunity(
                            id=f"book_cross:{base_c}_{quote_c}",
                            leg_volumes_24h_div=volumes,
                            quoted_stock=_quoted_stock((ask_offer, bought), (bid_offer, received)),
                            effort=ExecutionEffort(whispers=2),
                            execution_depth_status=(
                                "public_stash_quotes"
                                if bid_stock >= received and ask_stock >= bought
                                else "insufficient_stock"
                            ),
                            title=(
                                f"Crossed Live Exchange Book: {quote_c} -> {base_c} -> {quote_c}"
                            ),
                            mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                            executable_in_hideout=True,
                            is_deterministic=True,
                            inputs=[f"{spent}x {quote_c}"],
                            outputs=[f"{received}x {quote_c}"],
                            input_cost_exalted=round(cost_ex, 2),
                            output_value_exalted=round(out_ex, 2),
                            gross_profit_exalted=round(prof_ex, 2),
                            gross_profit_divine=round(prof_ex / div_ex, 4),
                            roi_pct=crossed_pct,
                            units_traded_per_cycle=spent + bought,
                            gold_per_cycle_est=gold_est,
                            profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                            min_leg_volume_divine=daily_min,
                            primary_denomination=base_c,
                            steps=[
                                (
                                    f"Buy {bought} {base_c} for {spent} {quote_c} from "
                                    f"{ask_acct} (stock {ask_stock})."
                                ),
                                (
                                    f"Sell {bought} {base_c} for {received} {quote_c} to "
                                    f"{bid_acct} (stock {bid_stock})."
                                ),
                            ],
                            risk_notes=[
                                "Public stash exchange whispers require online counterparty "
                                "response; verify stock before whispering."
                            ],
                        )
                    )

        if alva_ref and best_ask is not None and best_ask < alva_ref * 0.94:
            assert base_unit_ex is not None and quote_unit_ex is not None
            assert ask_offer is not None
            spent, bought = _whole_trade(ask_offer)
            cost_ex = spent * quote_unit_ex
            out_ex = bought * base_unit_ex
            prof_ex = out_ex - cost_ex
            gold_est = estimate_leg_gold(quote_c, bought * alva_ref, quote_unit_ex)
            min_liq_div = (ask_stock * base_unit_ex) / div_ex
            if (
                _positive_rate(cost_ex)
                and prof_ex > 1.0
                and (min_volume_divine <= 0 or _meets_volume_floor(min_volume_divine, min_liq_div))
            ):
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"stash_to_alva:{base_c}_{quote_c}",
                        leg_volumes_24h_div=volumes,
                        quoted_stock=_quoted_stock((ask_offer, bought)),
                        execution_depth_status=(
                            "raw_vwap_unverified_depth"
                            if ask_stock >= bought
                            else "insufficient_stock"
                        ),
                        effort=ExecutionEffort(whispers=1, exchange_orders=1),
                        title=(
                            f"Stash-to-Alva Discount: Buy {base_c} in {quote_c} -> Sell on Alva"
                        ),
                        mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                        executable_in_hideout=True,
                        is_deterministic=False,
                        inputs=[f"{spent}x {quote_c}"],
                        outputs=[f"{bought * alva_ref:.2f}x {quote_c} (via Alva)"],
                        input_cost_exalted=round(cost_ex, 2),
                        output_value_exalted=round(out_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=round(((out_ex / cost_ex) - 1.0) * 100.0, 2),
                        units_traded_per_cycle=spent + bought,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=daily_min,
                        primary_denomination=quote_c,
                        steps=[
                            (
                                f"Buy {bought} {base_c} for {spent} {quote_c} on trade2/exchange "
                                f"({ask_acct}, stock {ask_stock})."
                            ),
                            (
                                f"Flip {bought} {base_c} on Alva's Currency Exchange at "
                                f"~{bought * alva_ref:.2f} {quote_c}."
                            ),
                        ],
                        risk_notes=[
                            "Confirm seller replies on public trade2/exchange before scaling."
                        ],
                    )
                )

        quotes.append(
            OrderBookQuote(
                pair=f"{base_c}/{quote_c}",
                base_currency=base_c,
                quote_currency=quote_c,
                best_bid_quote_per_base=best_bid,
                best_ask_quote_per_base=best_ask,
                bid_stock=bid_stock,
                ask_stock=ask_stock,
                bid_account=bid_acct,
                ask_account=ask_acct,
                crossed_taker_profit_pct=crossed_pct,
                maker_spread_pct=maker_pct,
                alva_vwap_quote_per_base=round(alva_ref, 4) if alva_ref else None,
                flags=flags,
            )
        )

    # Anchor triangular cycles on the highest-denomination currency.
    currencies = sorted(
        currency_unit_exalted,
        key=currency_unit_exalted.__getitem__,
        reverse=True,
    )
    if len(currencies) >= 3:
        c0, c1, c2 = currencies[0], currencies[1], currencies[2]
        for cycle in ((c0, c1, c2), (c0, c2, c1)):
            a, b, c = cycle
            volumes = leg_volumes(resolved_snap, a, b, c)
            daily_min = min(volumes.values()) if None not in volumes.values() else None
            leg1 = books.get((a, b))
            leg2 = books.get((b, c))
            leg3 = books.get((c, a))
            if not (leg1 and leg2 and leg3):
                continue
            start, fill_b, fill_c, end = _whole_trade(leg1, leg2, leg3)
            stocked = leg1.stock >= fill_b and leg2.stock >= fill_c and leg3.stock >= end
            roi_pct = _spread_pct(end / start, 1.0)
            if roi_pct is None:
                continue
            a_unit_ex = currency_unit_exalted[a]
            b_unit_ex = currency_unit_exalted[b]
            c_unit_ex = currency_unit_exalted[c]
            # Unfillable cycles are diagnostics only. Retain their per-unit comparison.
            amt_a, amt_b, amt_c, amt_a_out = (
                (start, fill_b, fill_c, end)
                if stocked
                else (1, fill_b / start, fill_c / start, end / start)
            )
            gold_est = (
                estimate_leg_gold(b, amt_b, b_unit_ex)
                + estimate_leg_gold(c, amt_c, c_unit_ex)
                + estimate_leg_gold(a, amt_a_out, a_unit_ex)
            )
            units = amt_a + math.ceil(amt_b) + math.ceil(amt_c)
            prof_ex = (amt_a_out - amt_a) * a_unit_ex
            if roi_pct > 1.5 and prof_ex > 0:
                min_liq_div = min(
                    (leg1.stock * b_unit_ex) / div_ex,
                    (leg2.stock * c_unit_ex) / div_ex,
                    (leg3.stock * a_unit_ex) / div_ex,
                )
                if min_volume_divine > 0 and not _meets_volume_floor(
                    min_volume_divine, min_liq_div
                ):
                    continue
                opportunities.append(
                    ArbitrageOpportunity(
                        id=f"triangle:{a}_{b}_{c}",
                        leg_volumes_24h_div=volumes,
                        quoted_stock=_quoted_stock((leg1, fill_b), (leg2, fill_c), (leg3, end)),
                        effort=ExecutionEffort(whispers=3),
                        execution_depth_status=(
                            "public_stash_quotes" if stocked else "insufficient_stock"
                        ),
                        title=f"Triangular Exchange Cycle: {a} -> {b} -> {c} -> {a}",
                        mechanism=ArbitrageMechanism.TRIANGULAR_CYCLE,
                        executable_in_hideout=True,
                        is_deterministic=True,
                        inputs=[f"{amt_a}x {a}"],
                        outputs=[f"{amt_a_out:g}x {a}"],
                        input_cost_exalted=round(amt_a * a_unit_ex, 2),
                        output_value_exalted=round(amt_a_out * a_unit_ex, 2),
                        gross_profit_exalted=round(prof_ex, 2),
                        gross_profit_divine=round(prof_ex / div_ex, 4),
                        roi_pct=roi_pct,
                        units_traded_per_cycle=units,
                        gold_per_cycle_est=gold_est,
                        profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                        min_leg_volume_divine=daily_min,
                        primary_denomination=a,
                        steps=[
                            f"Leg 1: Trade {start} {a} -> {fill_b} {b} ({leg1.account_name}).",
                            f"Leg 2: Trade {fill_b} {b} -> {fill_c} {c} ({leg2.account_name}).",
                            f"Leg 3: Trade {fill_c} {c} -> {end} {a} ({leg3.account_name}).",
                        ],
                        risk_notes=[
                            f"Cycle moves {units} currency units "
                            f"(~{gold_est:,} Gold if routed on Alva)."
                        ],
                    )
                )

    return quotes, opportunities, traps


def scan_alva_spread_making(
    economy: EconomyService,
    league: str = DEFAULT_LEAGUE,
    *,
    min_volume_divine: float = 150.0,
    assumed_maker_capture_pct: float = 6.0,
    include_low_capital: bool = False,
    snap: _LeagueSnapshot | None = None,
) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
    """Evaluate Gold-efficient asynchronous limit-order market-making on Alva's Currency
    Exchange, contrasting high-denomination items (`Divine`/`Chaos` pairs) against the
    high-Gold-burn `Divine <-> Exalted` trap.
    """
    resolved_snap = snap or economy._ensure_snapshot(league)
    div_ex = _divine_exalted(resolved_snap)

    opportunities: list[ArbitrageOpportunity] = []
    traps: list[ArbitrageTrapWarning] = []

    # Explicitly quantify the Exalted Gold-burn trap on 1 Divine <-> N Exalted
    ex_roundtrip_gold = estimate_leg_gold("exalted", div_ex, 1.0) + estimate_leg_gold(
        "divine", 1.0, div_ex
    )
    ex_spread_profit = div_ex * 0.02  # typical tight ~2% spread on Div/Ex
    ex_per_10k = compute_profit_per_10k_gold(ex_spread_profit, ex_roundtrip_gold)
    traps.append(
        ArbitrageTrapWarning(
            kind="gold_burn_trap",
            item_or_pair="divine/exalted",
            naive_apparent_spread_pct=2.0,
            explanation=(
                f"Flipping 1 Divine <-> {div_ex:.0f} Exalted moves ~{int(round(div_ex)) + 1} "
                f"currency units and burns ~{ex_roundtrip_gold:,} Gold per round-trip "
                f"(only ~{ex_per_10k:.1f} Ex per 10k Gold at a 2% spread). Flip Divine <-> "
                "Chaos or 5–30 Div Ritual Omens / Abyssal Bones "
                f"/ Refined Catalysts instead."
            ),
        )
    )

    # High-liquidity single-unit items priced between 3 Div and 60 Div traded in Divine/Chaos
    candidates: list[_MergedMarketEntry] = []
    micro_candidates: list[_MergedMarketEntry] = []
    for entry in resolved_snap.entries_by_id.values():
        if (
            entry.quote is None
            or not _meets_volume_floor(min_volume_divine, entry.volume_divine)
            or entry.max_volume_currency not in ("divine", "chaos", "exalted")
            or entry.id in ("divine", "chaos", "exalted")
        ):
            continue
        val_div = entry.quote.divine or (entry.quote.exalted / div_ex)
        if 3.0 <= val_div <= 60.0 and entry.max_volume_currency in ("divine", "chaos"):
            candidates.append(entry)
        elif include_low_capital and 0.12 <= val_div < 3.0:
            micro_candidates.append(entry)

    candidates.sort(key=lambda e: e.volume_divine or 0.0, reverse=True)
    micro_candidates.sort(key=lambda e: e.volume_divine or 0.0, reverse=True)
    selected_entries = [*candidates, *micro_candidates]
    divine = resolved_snap.entries_by_id.get("divine")
    if divine and divine.quote and _meets_volume_floor(min_volume_divine, divine.volume_divine):
        selected_entries.append(divine)
    for entry in selected_entries:
        assert entry.quote is not None
        val_ex = entry.quote.exalted
        val_div = entry.quote.divine or (val_ex / div_ex)
        raw_mvc = "chaos" if entry.id == "divine" else entry.max_volume_currency or "divine"
        denom = (
            "chaos"
            if (val_div < 1.0 and raw_mvc in ("divine", "exalted"))
            else (raw_mvc if raw_mvc in ("divine", "chaos") else "chaos")
        )
        volumes = leg_volumes(resolved_snap, entry.id, denom)
        if min_volume_divine > 0 and not _meets_volume_floor(min_volume_divine, *volumes.values()):
            continue
        denom_unit_ex = div_ex if denom == "divine" else resolved_snap.rates.chaos_exalted
        if not _positive_rate(denom_unit_ex):
            continue
        denom_qty = val_ex / denom_unit_ex
        if not _positive_rate(denom_qty):
            continue
        # Posting fractional integer ratio bid (e.g. -3%) and ask (+3%) on Alva limit book
        buy_ex = val_ex * (1.0 - assumed_maker_capture_pct / 200.0)
        sell_ex = val_ex * (1.0 + assumed_maker_capture_pct / 200.0)
        prof_ex = sell_ex - buy_ex
        sell_qty = sell_ex / denom_unit_ex
        gold_est = estimate_leg_gold(entry.id, 1.0, val_ex) + estimate_leg_gold(
            denom, sell_qty, denom_unit_ex
        )
        units = int(math.ceil(denom_qty)) + 1
        opportunities.append(
            ArbitrageOpportunity(
                id=f"alva_mm:{entry.id}",
                leg_volumes_24h_div=volumes,
                title=f"Modeled Alva limit orders: {entry.name} <-> {denom.title()}",
                mechanism=ArbitrageMechanism.ORDER_BOOK_SPREAD,
                executable_in_hideout=True,
                is_deterministic=False,
                inputs=[f"~{buy_ex / denom_unit_ex:.2f}x {denom} (limit bid)"],
                outputs=[f"~{sell_ex / denom_unit_ex:.2f}x {denom} (limit ask)"],
                input_cost_exalted=round(buy_ex, 2),
                output_value_exalted=round(sell_ex, 2),
                gross_profit_exalted=round(prof_ex, 2),
                gross_profit_divine=round(prof_ex / div_ex, 4),
                roi_pct=round((prof_ex / buy_ex) * 100.0, 2),
                units_traded_per_cycle=units,
                gold_per_cycle_est=gold_est,
                profit_ex_per_10k_gold=compute_profit_per_10k_gold(prof_ex, gold_est),
                min_leg_volume_divine=min(volumes.values())
                if None not in volumes.values()
                else None,
                primary_denomination=denom,
                steps=[
                    (
                        f"Open Alva Currency Exchange: post limit BUY for 1x {entry.name} at "
                        f"~{buy_ex / denom_unit_ex:.2f} {denom} (below {val_div:.2f} Div mid)."
                    ),
                    (
                        f"Once filled asynchronously, post limit SELL for 1x {entry.name} at "
                        f"~{sell_ex / denom_unit_ex:.2f} {denom} (capturing "
                        f"~{assumed_maker_capture_pct:.1f}% integer-ratio maker spread)."
                    ),
                ],
                risk_notes=[
                    f"The {assumed_maker_capture_pct:g}% maker margin is assumed. "
                    "Check available stock and integer ratios on both sides before placing orders."
                ],
            )
        )

    return opportunities, traps


def build_compounding_ladder(
    opportunities: Sequence[ArbitrageOpportunity],
    *,
    starting_exalted: float,
    gold_budget: int,
    target_divine: float,
    divine_exalted: float,
    chaos_exalted: float,
    league: str = DEFAULT_LEAGUE,
    deterministic_only: bool = False,
    max_rungs: int = 10,
) -> CompoundingLadderReport:
    """Chain executable hideout arbitrage & conversion rungs from a small starting bankroll
    (e.g. `250 Ex` = `~0.55 Div` + `80,000 Gold`) up to `target_divine` (e.g. `50+ Div`)
    while strictly respecting both per-step capital affordability AND Alva Gold tax limits.
    """
    if starting_exalted <= 0:
        raise ValueError("starting_exalted must be > 0")
    if gold_budget < 0:
        raise ValueError("gold_budget must be >= 0")
    if target_divine <= 0:
        raise ValueError("target_divine must be > 0")
    if not _positive_rate(divine_exalted):
        raise ValueError("divine_exalted must be finite and positive")

    div_ex = divine_exalted
    chaos_ex = chaos_exalted
    target_ex = target_divine * div_ex

    by_id: dict[str, ArbitrageOpportunity] = {}
    for opp in opportunities:
        if (
            not opp.executable_in_hideout
            or opp.execution_depth_status == "insufficient_stock"
            or any(q.available < q.units_per_cycle for q in opp.quoted_stock.values())
            or opp.gross_profit_exalted <= 0
            or opp.min_leg_volume_divine is None
            or opp.inflation_guard
        ):
            continue
        if deterministic_only and not opp.is_deterministic:
            continue
        by_id[opp.id] = opp

    all_opps = sorted(by_id.values(), key=lambda o: o.input_cost_exalted)

    # Document why high-ticket flips & Exalted-stack churn are blocked at t=0
    skipped: list[str] = []
    ex_roundtrip_gold = estimate_leg_gold("exalted", div_ex, 1.0) + estimate_leg_gold(
        "divine", 1.0, div_ex
    )
    skipped.append(
        f"Blocked 1 Divine <-> {div_ex:.0f} Exalted churn (~{ex_roundtrip_gold:,} Gold/cycle "
        f"burns {ex_roundtrip_gold / max(1, gold_budget) * 100:.0f}% of total Gold budget per "
        f"round-trip)."
    )
    for un_opp in sorted(
        [o for o in all_opps if o.input_cost_exalted > starting_exalted * 2.0],
        key=lambda o: o.input_cost_exalted,
        reverse=True,
    )[:3]:
        skipped.append(
            f"Deferred {un_opp.title} at t=0: requires {un_opp.input_cost_exalted:.0f} Ex "
            f"({un_opp.input_cost_exalted / div_ex:.2f} Div) > "
            f"starting {starting_exalted:.0f} Ex."
        )

    # A triangle, a crossed book and a stash-to-Alva flip can draw on the same quote.
    # Reversed books express stock in different currencies. Charge the fraction
    # of the listing consumed, including repeated legs within one cycle.
    consumed: dict[str, Fraction] = defaultdict(Fraction)
    usage = {}
    for opp in all_opps:
        shares: dict[str, Fraction] = defaultdict(Fraction)
        for book, leg in opp.quoted_stock.items():
            key = _stock_key(book, leg.listing_id)
            shares[key] += Fraction(leg.units_per_cycle, leg.available)
        usage[opp.id] = shares

    def _max_sustainable_cycles(opp: ArbitrageOpportunity) -> int:
        vol_ex = max(opp.min_leg_volume_divine * div_ex, opp.input_cost_exalted * 4.0)
        cap = max(3, min(40, math.ceil((vol_ex * 0.45) / max(1.0, opp.input_cost_exalted))))
        for key, share in usage[opp.id].items():
            cap = min(cap, (1 - consumed[key]) // share)
        return cap

    all_opps = [o for o in all_opps if _max_sustainable_cycles(o) > 0]

    def _min_bankroll_multiple(opp: ArbitrageOpportunity) -> float:
        if opp.is_deterministic:
            return 1.0
        # Weighted 3-to-1 Catalyst reforging outputs a tradeable Catalyst (~30% max loss)
        return 1.35

    def _opp_utility(
        opp: ArbitrageOpportunity, bankroll_ex: float, rem_gold_now: int, rem_need_ex: float
    ) -> float:
        if bankroll_ex + 1e-6 < _min_bankroll_multiple(opp) * opp.input_cost_exalted:
            return -1.0
        req_ex_per_10k = max(25.0, (rem_need_ex / max(1, rem_gold_now)) * 10_000.0)
        liq_weight = min(1.0, math.log10(max(1.4, opp.min_leg_volume_divine + 1.0)) / 1.3)
        det_mult = 1.15 if opp.is_deterministic else 0.90
        # Penalize Gold-inefficient churn when Gold is the binding constraint to target
        gold_eff_ratio = opp.profit_ex_per_10k_gold / req_ex_per_10k
        gold_factor = min(2.5, gold_eff_ratio**1.35)
        return (
            (opp.gross_profit_exalted * 0.55 + opp.profit_ex_per_10k_gold * 0.45)
            / opp.execution_effort.clicks
            * max(0.30, liq_weight)
            * det_mult
            * max(0.01, gold_factor)
        )

    cur_ex = float(starting_exalted)
    rem_gold = int(gold_budget)
    exhausted_ids: set[str] = set()
    rungs: list[CompoundingRung] = []

    while cur_ex + 1e-6 < target_ex and rem_gold > 0 and len(rungs) < max_rungs:
        need_ex = target_ex - cur_ex
        req_eff = (need_ex / max(1, rem_gold)) * 10_000.0
        affordable = [
            o
            for o in all_opps
            if o.id not in exhausted_ids
            and o.input_cost_exalted <= cur_ex + 1e-6
            and o.gold_per_cycle_est <= rem_gold
            and _opp_utility(o, cur_ex, rem_gold, need_ex) > 0
        ]
        # Do not force rotation into a Gold-burning filler if all unexhausted options are <35%
        # of required Gold efficiency while a previously used high-efficiency play is available.
        if not affordable or max(o.profit_ex_per_10k_gold for o in affordable) < 0.35 * req_eff:
            all_affordable = [
                o
                for o in all_opps
                if o.input_cost_exalted <= cur_ex + 1e-6
                and o.gold_per_cycle_est <= rem_gold
                and _opp_utility(o, cur_ex, rem_gold, need_ex) > 0
            ]
            if all_affordable and (
                not affordable
                or max(o.profit_ex_per_10k_gold for o in all_affordable)
                > 2.0 * max(o.profit_ex_per_10k_gold for o in affordable)
            ):
                affordable = all_affordable
        if not affordable:
            break

        chosen = max(affordable, key=lambda o: _opp_utility(o, cur_ex, rem_gold, need_ex))
        chosen_util = _opp_utility(chosen, cur_ex, rem_gold, need_ex)

        # Find the lowest capital threshold above `cur_ex` that unlocks a strictly stronger play
        higher_unlocks = [
            o.input_cost_exalted * _min_bankroll_multiple(o)
            for o in all_opps
            if o.input_cost_exalted * _min_bankroll_multiple(o) > cur_ex + 1e-6
            and o.input_cost_exalted <= target_ex
            and o.gold_per_cycle_est <= rem_gold
            and _opp_utility(
                o,
                max(cur_ex * 2.0, o.input_cost_exalted * _min_bankroll_multiple(o) * 1.1),
                rem_gold,
                need_ex,
            )
            > chosen_util * 1.20
        ]
        rung_goal_ex = min([target_ex, *higher_unlocks]) if higher_unlocks else target_ex

        cycles_to_goal = max(
            1, int(math.ceil((rung_goal_ex - cur_ex) / chosen.gross_profit_exalted))
        )
        # Reserve Gold for higher-efficiency upper rungs when stepping across bridge tiers
        gold_cap_for_rung = (
            max(chosen.gold_per_cycle_est, int(rem_gold * 0.40)) if higher_unlocks else rem_gold
        )
        max_gold_cycles = max(1, gold_cap_for_rung // max(1, chosen.gold_per_cycle_est))
        liq_cap = _max_sustainable_cycles(chosen)
        cycles = min(cycles_to_goal, max_gold_cycles, liq_cap)
        for key, share in usage[chosen.id].items():
            consumed[key] += cycles * share
        if chosen.quoted_stock:
            # The rotation fallback may revisit an earlier rung, but never an empty book.
            all_opps = [o for o in all_opps if _max_sustainable_cycles(o) > 0]

        start_ex = cur_ex
        gold_used = cycles * chosen.gold_per_cycle_est
        profit_gained = cycles * chosen.gross_profit_exalted
        cur_ex = start_ex + profit_gained
        rem_gold -= gold_used
        exhausted_ids.add(chosen.id)

        if cur_ex >= target_ex:
            unlocked_note = f"reaches {target_divine:.1f} Div goal!"
        elif chosen.quoted_stock and _max_sustainable_cycles(chosen) == 0:
            unlocked_note = "uses all available whole fills. Refresh quotes before repeating."
        else:
            unlocked_note = f"unlocks next capital tier (~{cur_ex / div_ex:.2f} Div bankroll)."
        rungs.append(
            CompoundingRung(
                rung_index=len(rungs) + 1,
                opportunity_id=chosen.id,
                execution_depth_status=chosen.execution_depth_status,
                title=chosen.title,
                mechanism=chosen.mechanism,
                is_deterministic=chosen.is_deterministic,
                unit_cost_exalted=chosen.input_cost_exalted,
                unit_profit_exalted=chosen.gross_profit_exalted,
                unit_gold_est=chosen.gold_per_cycle_est,
                cycles_executed=cycles,
                starting_bankroll_exalted=round(start_ex, 2),
                starting_bankroll_divine=round(start_ex / div_ex, 4),
                ending_bankroll_exalted=round(cur_ex, 2),
                ending_bankroll_divine=round(cur_ex / div_ex, 4),
                gold_spent_on_rung=gold_used,
                remaining_gold_after_rung=rem_gold,
                profit_ex_per_10k_gold=chosen.profit_ex_per_10k_gold,
                primary_denomination=chosen.primary_denomination,
                steps=list(chosen.steps),
                rationale=(
                    f"Affordable at {start_ex:.1f} Ex ({start_ex / div_ex:.2f} Div) with "
                    f"{chosen.profit_ex_per_10k_gold:.1f} Ex / 10k Gold efficiency; "
                    f"{cycles}x cycles (+{profit_gained:.1f} Ex, -{gold_used:,} Gold) "
                    f"{unlocked_note}"
                ),
            )
        )

    reached = cur_ex + 1e-6 >= target_ex
    extra_gold = 0
    if not reached and all_opps:
        best_gold_eff = (
            max(o.profit_ex_per_10k_gold for o in all_opps if o.input_cost_exalted <= cur_ex)
            if any(o.input_cost_exalted <= cur_ex for o in all_opps)
            else 500.0
        )
        shortfall_ex = max(0.0, target_ex - cur_ex)
        extra_gold = max(
            0, int(math.ceil((shortfall_ex / max(1.0, best_gold_eff)) * 10_000.0)) - rem_gold
        )

    notes = [
        (
            f"Compounded {starting_exalted:.0f} Ex ({starting_exalted / div_ex:.2f} Div) -> "
            f"{cur_ex:.0f} Ex ({cur_ex / div_ex:.2f} Div) across {len(rungs)} hideout rung(s), "
            f"spending {gold_budget - rem_gold:,} / {gold_budget:,} Gold "
            f"({rem_gold:,} Gold remaining)."
        ),
        (
            f"Switch quote denomination from Exalted -> Chaos ({chaos_ex:.1f} Ex) -> Divine "
            f"({div_ex:.1f} Ex) as bankroll crosses 1 Div and 6 Div to keep Gold tax under "
            "~6k–13k Gold per cycle."
        ),
    ]
    if extra_gold > 0:
        notes.append(
            f"Gold budget exhausted before {target_divine:.1f} Div: farm ~{extra_gold:,} "
            "additional Gold (~1–2 juiced T15 Waystones) to finish the final rung."
        )

    return CompoundingLadderReport(
        league=league,
        divine_exalted=round(div_ex, 4),
        chaos_exalted=round(chaos_ex, 4),
        starting_exalted=round(starting_exalted, 2),
        starting_divine=round(starting_exalted / div_ex, 4),
        gold_budget=gold_budget,
        target_divine=round(target_divine, 4),
        target_exalted=round(target_ex, 2),
        final_bankroll_exalted=round(cur_ex, 2),
        final_bankroll_divine=round(cur_ex / div_ex, 4),
        total_profit_exalted=round(cur_ex - starting_exalted, 2),
        total_profit_divine=round((cur_ex - starting_exalted) / div_ex, 4),
        total_gold_spent=gold_budget - rem_gold,
        remaining_gold=rem_gold,
        target_reached=reached,
        estimated_extra_gold_needed=extra_gold,
        rungs=rungs,
        skipped_high_capital_or_gold_plays=skipped,
        strategy_notes=notes,
    )
