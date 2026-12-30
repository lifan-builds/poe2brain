# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, normalize_league_name
from poe2brain.http import BrowserVerificationRequired
from poe2brain.models.builds import SlotStatWeights
from poe2brain.models.common import Poe2Model
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem
from poe2brain.models.trade import (
    CurrencyQuote,
    PriceCheckResult,
    PriceDistribution,
    TradeListing,
)
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import (
    extract_stack_size,
    extract_unrevealed_desecrated_sides,
    parse_clipboard_item,
    resolve_slot_or_category,
    resolve_trade_category,
)
from poe2brain.trade.ranking import budget_sort
from poe2brain.trade.stat_matcher import (
    DISCRETE_EXACT_MIN_RE,
    build_natural_trade_query,
    validate_trade_budget,
)

if TYPE_CHECKING:
    from poe2brain.crafting.pool import ModPoolEngine
    from poe2brain.trade.economy import EconomyService
    from poe2brain.trade.trade2_client import Trade2Client

DumpTriageBucket = Literal[
    "sell_instant",
    "craft_finish_ev",
    "high_variance_id_or_unveil",
    "salvage_or_vendor",
]


class DumpTriageEntry(Poe2Model):
    index: int
    item_label: str
    item_class: str | None = None
    rarity: ItemRarity
    base_type: str
    bucket: DumpTriageBucket
    stack_size: int = 1
    unit_exalted: float | None = None
    estimated_total_exalted: float | None = None
    estimated_total_divine: float | None = None
    securable_min_exalted: float | None = None
    price_source: str = "trade2"
    open_prefixes: int = 0
    open_suffixes: int = 0
    recommended_next_step: str
    rationale: str
    trade_url: str | None = None
    fixer_warnings: list[str] = Field(default_factory=list)
    # Range, confidence, buyer-market notes and the player's own asks.
    price_range_low_exalted: float | None = None
    price_range_high_exalted: float | None = None
    confidence: str | None = None
    market_fit: list[str] = Field(default_factory=list)
    own_listing_prices_exalted: list[float] = Field(default_factory=list)


class DumpTriageReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    total_items: int
    total_estimated_exalted: float | None = None
    total_estimated_divine: float | None = None
    counts_by_bucket: dict[str, int] = Field(default_factory=dict)
    entries: list[DumpTriageEntry] = Field(default_factory=list)
    summary_notes: list[str] = Field(default_factory=list)


def _quote_to_price_check(quote_obj: CurrencyQuote, league: str) -> PriceCheckResult:
    ex = round(quote_obj.exalted, 4)
    div = round(quote_obj.divine, 4) if quote_obj.divine is not None else None
    return PriceCheckResult(
        league=league,
        query_id=f"economy:{quote_obj.source}:{quote_obj.id}",
        trade_url=None,
        total_matches=0,
        estimated_exalted=ex,
        estimated_divine=div,
        recommended_market_value_exalted=ex,
        price_basis=f"economy:{quote_obj.source}",
        distribution=PriceDistribution(),
        listings=[],
        fixer_warnings=[],
    )


def _should_route_to_economy(item: ParsedItem, roll_tolerance: float) -> bool:
    """
    Route bulk-exchange items (Currency, Omens, Essences, Runes/Soul Cores, Uncut Gems)
    and uncorrupted Base-Uniques (unidentified, roll_tolerance <= 0, or fixed-roll uniques)
    through `EconomyService` for instant sub-ms pricing.
    """
    if item.rarity == ItemRarity.CURRENCY:
        if item.area_level is not None or item.item_class in ("Trial Coins", "Inscribed Ultimatum"):
            return False
        return True

    if (
        item.rarity == ItemRarity.UNIQUE
        and not item.corrupted
        and not item.sanctified
        and not item.rune_sockets
        and item.name
    ):
        if "Foil Unique" in item.raw_text or item.base_type.startswith(
            ("Runemastered ", "Runeforged ")
        ):
            return False
        if not item.identified or roll_tolerance <= 0.0:
            return True
        has_variable_rolls = any(
            any(r.min != r.max for r in m.roll_ranges)
            for m in item.mods
            if m.domain != ModDomain.RUNE
        )
        if not has_variable_rolls and any(m.roll_ranges for m in item.mods):
            return True

    return False


class TradeAdvisor:
    """
    High-level PoE2 Trade & Pricing orchestrator uniting:
    - Clipboard `Ctrl+C` / `Ctrl+Alt+C` item parsing (`parse_clipboard_item`)
    - Fast bulk `EconomyService` lookup (`poe2scout` + `poe.ninja`)
    - Official `trade2` live search + fetch (`Trade2Client`)
    - PoB2 `Item.lua` conversion (`trade2_fetch_to_pob2_text`) for `GetMiscCalculator()`
    """

    def __init__(
        self,
        *,
        economy: EconomyService | None = None,
        trade2: Trade2Client | None = None,
        bundle: EE2Bundle | None = None,
    ) -> None:
        self._economy = economy
        self._trade2 = trade2
        self._bundle = bundle or get_default_bundle()
        self._pool_engine: ModPoolEngine | None = None

    def _get_pool_engine(self) -> ModPoolEngine:
        if self._pool_engine is None:
            from poe2brain.crafting.pool import ModPoolEngine

            self._pool_engine = ModPoolEngine()
        return self._pool_engine

    def _get_economy(self) -> EconomyService:
        if self._economy is None:
            from poe2brain.trade.economy import EconomyService

            self._economy = EconomyService()
        return self._economy

    def _get_trade2(self) -> Trade2Client:
        if self._trade2 is None:
            from poe2brain.trade.trade2_client import Trade2Client

            self._trade2 = Trade2Client(economy=self._get_economy())
        return self._trade2

    def _divine_rate_exalted(self, league: str) -> float | None:
        try:
            rates = self._get_economy().get_reference_rates(league)
        except (httpx.HTTPError, OSError):
            return None
        return float(rates.divine_exalted) if rates.divine_exalted > 0 else None

    def _execute_trade2_query(
        self,
        payload: dict[str, Any],
        *,
        league: str,
        securable_only: bool = True,
        limit: int = 20,
        exclude_accounts: Sequence[str] | None = None,
        allowed_attributes: frozenset[str] | None = None,
    ) -> PriceCheckResult:
        status_opt = "securable" if securable_only else "available"
        return self._get_trade2().price_check(
            payload,
            league=league,
            status_option=status_opt,
            securable_only=securable_only,
            max_fetch=max(limit, 15),
            limit=limit,
            exclude_accounts=exclude_accounts,
            allowed_attributes=allowed_attributes,
        )

    def price_check_item(
        self,
        raw_text: str,
        league: str = DEFAULT_LEAGUE,
        roll_tolerance: float = 0.9,
        securable_only: bool = True,
        *,
        match_level: bool = True,
        match_attributes: bool = True,
        own_account: str | Sequence[str] | None = None,
    ) -> PriceCheckResult:
        """
        Price-check any PoE2 `Ctrl+C` or `Ctrl+Alt+C` clipboard item:
        - Fast-routes Currencies, Omens, Essences, Runes/Soul Cores, Uncut Gems, and Base-Uniques
          via `EconomyService`.
        - Routes Rares, Waystones, Precursor Tablets, Cut/Corrupted Gems, Sanctum Relics, and
          variable-roll Uniques via official `Trade2Client` (attaching PoB2 item text to listings).

        Gear is compared within its buyer market (`match_level`: leveling items only
        against items a similar-level character can wear; `match_attributes`: only bases that
        need the same attributes), the player's own listings (`own_account`, default env
        POE2BRAIN_PLAYER_ACCOUNT) are left out of the price, and the result carries a range.
        """
        from poe2brain.trade.market_fit import (
            fitting_attributes,
            market_fit_filters,
            resolve_own_accounts,
        )

        item = parse_clipboard_item(raw_text, bundle=self._bundle)
        own_accounts = resolve_own_accounts(own_account)

        if _should_route_to_economy(item, roll_tolerance=roll_tolerance):
            econ = self._get_economy()
            lookup_name = item.name or item.base_type
            quote_obj = econ.get_price(lookup_name, league=league)
            if quote_obj is not None and (
                item.rarity != ItemRarity.UNIQUE
                or quote_obj.name.casefold() == lookup_name.casefold()
            ):
                res = _quote_to_price_check(quote_obj, league=league)
                res.query_strategy = "economy"
                res.matched_filters = [lookup_name]
                return res

        from poe2brain.trade.price_plan import build_price_check_plan
        from poe2brain.trade.trade2_client import PAGING_WARNING

        status = "securable" if securable_only else "available"
        plan = build_price_check_plan(
            item,
            status=status,
            roll_tolerance=roll_tolerance,
            bundle=self._bundle,
        )
        fit_filters, fit_notes = market_fit_filters(
            item,
            resolve_trade_category(item, self._bundle),
            match_level=match_level,
            match_attributes=match_attributes,
        )
        if fit_filters:
            from poe2brain.trade.market_fit import apply_req_filters

            for step in plan.steps:
                apply_req_filters(step.payload, fit_filters)

        best_res: PriceCheckResult | None = None
        best_step_idx = 0
        best_rank: tuple[int, int, int] = (-1, -1, 0)
        min_comparables = 3
        own_rows: dict[str, TradeListing] = {}
        interrupted: list[str] = []

        for idx, step in enumerate(plan.steps):
            try:
                res = self._execute_trade2_query(
                    step.payload,
                    league=league,
                    securable_only=securable_only,
                    limit=15,
                    exclude_accounts=own_accounts,
                    allowed_attributes=fitting_attributes(fit_filters),
                )
            except (httpx.HTTPError, BrowserVerificationRequired) as exc:
                if best_res is None or best_rank[0] < 1:
                    raise
                # A stricter search already found offers: keep that price.
                best_res.fixer_warnings.append(f"Could not search for more offers: {exc}")
                break
            usable = (
                res.distribution.count_securable
                if securable_only
                else max(res.distribution.count_deduplicated, res.distribution.count_securable)
            )
            own_rows.update((row.listing_id, row) for row in res.own_listings)
            interrupted += [w for w in res.fixer_warnings if w.startswith(PAGING_WARNING)]
            # Once offers had to be left out, the search total says nothing about how many of the
            # unread ones are comparable: only the offers actually kept count.
            left_out = bool(res.own_listings or res.other_attribute_offers)
            comparable_matches = usable if left_out else res.total_matches
            rank = (usable, comparable_matches, -idx)
            if best_res is None or rank > best_rank:
                best_res = res
                best_step_idx = idx
                best_rank = rank
            if (
                usable >= min_comparables
                or (usable >= 1 and comparable_matches >= min_comparables)
                or (not securable_only and res.distribution.count_total >= min_comparables)
            ):
                break

        assert best_res is not None
        winning_step = plan.steps[best_step_idx]
        best_res.query_strategy = winning_step.strategy
        best_res.matched_filters = list(winning_step.matched_filters)
        best_res.dropped_filters = list(winning_step.dropped_filters)
        best_res.relaxation_steps = best_step_idx
        best_res.prefix_count = item.prefix_count
        best_res.suffix_count = item.suffix_count
        best_res.open_prefixes = item.open_prefixes
        best_res.open_suffixes = item.open_suffixes
        best_res.divine_reroll_upside = (
            item.divine_reroll_upside if item.craft_verdict is not None else None
        )
        best_res.craft_verdict = item.craft_verdict
        best_res.market_fit = list(fit_notes)
        best_res.own_listings = list(own_rows.values())
        if best_res.confidence == "low":
            best_res.fixer_warnings.append(
                f"Only {best_res.distribution.count_securable} instant-buyout comparable(s): "
                "the price is uncertain, check the trade link yourself."
            )
        if best_res.own_listings:
            asks = ", ".join(f"{row.price_exalted:g} Ex" for row in best_res.own_listings[:3])
            best_res.fixer_warnings.append(
                f"Your own listing(s) ({asks}) were left out of the price."
            )
        for warn in (*interrupted, *plan.extra_warnings):
            if warn not in best_res.fixer_warnings:
                best_res.fixer_warnings.append(warn)
        return best_res

    def find_trade_candidates(
        self,
        league: str = DEFAULT_LEAGUE,
        slot_or_category: str | None = None,
        stat_filters_or_weights: (
            SlotStatWeights | Sequence[Any] | Mapping[str, Any] | None
        ) = None,
        max_price_exalted: float | None = None,
        min_spirit: int | None = None,
        securable_only: bool = True,
        limit: int = 10,
        sort: str | None = None,
    ) -> PriceCheckResult:
        """
        Search official PoE2 trade for equipment/gem upgrades matching natural-language
        constraints or PoB2 `SlotStatWeights`, returning priced `TradeListing` entries
        with ready-to-evaluate `.pob_item_text` for `GetMiscCalculator()`.
        """
        validate_trade_budget(max_price_exalted)
        league = normalize_league_name(league)
        status = "securable" if securable_only else "available"

        if (
            isinstance(stat_filters_or_weights, Mapping)
            and "query" in stat_filters_or_weights
            and isinstance(stat_filters_or_weights["query"], Mapping)
        ):
            payload = deepcopy(dict(stat_filters_or_weights))
        elif isinstance(stat_filters_or_weights, SlotStatWeights):
            cat = resolve_slot_or_category(
                slot_or_category or stat_filters_or_weights.equipment_slot
            )
            if stat_filters_or_weights.trade2_weighted_filter and "query" in (
                stat_filters_or_weights.trade2_weighted_filter
            ):
                payload = deepcopy(stat_filters_or_weights.trade2_weighted_filter)
            else:
                payload = build_natural_trade_query(
                    category=cat,
                    weighted_stats=stat_filters_or_weights,
                    min_spirit_prop=min_spirit,
                    max_price_exalted=max_price_exalted,
                    status=status,
                    bundle=self._bundle,
                )
        else:
            payload = build_natural_trade_query(
                category=slot_or_category,
                stat_constraints=stat_filters_or_weights,
                min_spirit_prop=min_spirit,
                max_price_exalted=max_price_exalted,
                status=status,
                bundle=self._bundle,
            )

        query = payload["query"]
        if max_price_exalted is not None:
            filters = query.setdefault("filters", {})
            trade = filters.setdefault("trade_filters", {"filters": {}})["filters"]
            price = trade.setdefault("price", {})
            if price.get("option") not in (None, "exalted"):
                raise ValueError("Cannot combine an Exalted cap and another currency filter.")
            price["max"] = min(price.get("max", max_price_exalted), max_price_exalted)
            if "sort" not in payload or isinstance(stat_filters_or_weights, SlotStatWeights):
                payload["sort"] = budget_sort(query, bundle=self._bundle)
        if sort is not None:
            from poe2brain.trade.upgrade_queries import upgrade_sort

            payload["sort"] = upgrade_sort(query, sort)
        return self._execute_trade2_query(
            payload, league=league, securable_only=securable_only, limit=limit
        )

    def _format_triage_label(self, item: ParsedItem, stack_size: int) -> str:
        if not item.identified:
            tier_str = f" (Tier {item.unidentified_tier})" if item.unidentified_tier else ""
            ilvl_str = f" [ilvl {item.item_level}]" if item.item_level else ""
            return f"Unidentified{tier_str} {item.rarity.value.title()} {item.base_type}{ilvl_str}"
        if item.rarity == ItemRarity.GEM:
            parts = []
            if item.gem_level:
                parts.append(f"Lv{item.gem_level}")
            if item.gem_sockets:
                parts.append(f"{item.gem_sockets}S")
            if item.quality:
                parts.append(f"{item.quality}%Q")
            if item.corrupted:
                parts.append("Corrupted")
            meta = f" ({', '.join(parts)})" if parts else ""
            return f"{item.name or item.base_type}{meta}"
        if stack_size > 1:
            return f"{stack_size}x {item.name or item.base_type}"
        if item.name and item.name != item.base_type:
            return f"{item.name} ({item.base_type})"
        return item.base_type

    def triage_clipboard_dump(
        self,
        items_raw_list: Sequence[str] | str,
        *,
        league: str = DEFAULT_LEAGUE,
        min_sell_exalted: float = 5.0,
        roll_tolerance: float = 0.9,
        securable_only: bool = True,
        live_trade: bool = True,
        match_level: bool = True,
        match_attributes: bool = True,
        own_account: str | Sequence[str] | None = None,
    ) -> DumpTriageReport:
        """Batch price-check and triage a dump tab of mixed PoE2 `Ctrl+C` / `Ctrl+Alt+C` items.

        Classifies every item into one of four actionable buckets:
        - `sell_instant`: Ready to sell on Alva's Currency Exchange or live trade2.
        - `craft_finish_ev`: Uncorrupted Rare with fractured/high-tier core and open affix slot(s)
          where Desecrating or slamming adds positive expected value before selling.
        - `high_variance_id_or_unveil`: Unidentified Tier 3–5 high-ilvl gear or unrevealed
          `Desecrated Prefix`/`Suffix` item awaiting Well of Souls unveil.
        - `salvage_or_vendor`: Sub-threshold items best routed to Salvage Bench, Disenchant
          (Chance Shards), or 3-to-1 Forgemaster's Bench rather than listing.
        """
        from poe2brain.crafting.planner import _bone_family_for_base
        from poe2brain.trade.item_parser import split_multi_item_clipboard_dump

        if isinstance(items_raw_list, str):
            items_raw_list = split_multi_item_clipboard_dump(items_raw_list)

        div_rate = self._divine_rate_exalted(league) if live_trade else None
        pool_eng = self._get_pool_engine()

        entries: list[DumpTriageEntry] = []
        counts: dict[str, int] = {
            "sell_instant": 0,
            "craft_finish_ev": 0,
            "high_variance_id_or_unveil": 0,
            "salvage_or_vendor": 0,
        }
        total_ex_sum = 0.0

        for idx, raw_text in enumerate(items_raw_list):
            item = parse_clipboard_item(raw_text, bundle=self._bundle)
            stack_qty, _ = extract_stack_size(item.raw_text)
            label = self._format_triage_label(item, stack_qty)
            trade_cat = resolve_trade_category(item, self._bundle)

            open_p = 0
            open_s = 0
            strong_mods = 0
            has_desecrated = any(m.domain == ModDomain.DESECRATED for m in item.mods)
            bone_family: str | None = None

            is_craftable_gear = (
                item.identified
                and item.rarity in (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE)
                and trade_cat is not None
                and not trade_cat.startswith(("map", "gem", "currency", "flask", "card", "sanctum"))
            )
            if is_craftable_gear:
                try:
                    st = pool_eng.parse_state_from_item(item)
                    open_p = max(0, st.base.max_prefixes - st.prefix_count)
                    open_s = max(0, st.base.max_suffixes - st.suffix_count)
                    strong_mods = sum(
                        1
                        for m in st.mods
                        if m.display_tier <= 2
                        or m.fractured
                        or DISCRETE_EXACT_MIN_RE.search(m.stat_text)
                    )
                    has_desecrated = st.has_desecrated
                    bone_family = _bone_family_for_base(st.base)
                except (KeyError, LookupError, ValueError):
                    pass

            unit_ex: float | None = None
            sec_min_ex: float | None = None
            price_source = "heuristic_offline" if not live_trade else "unpriced_scarce"
            trade_url: str | None = None
            fixer_warnings: list[str] = []
            range_low: float | None = None
            range_high: float | None = None
            confidence: str | None = None
            fit_notes: list[str] = []
            own_prices: list[float] = []

            if live_trade and _should_route_to_economy(item, roll_tolerance=roll_tolerance):
                econ = self._get_economy()
                lookup_name = item.name or item.base_type
                try:
                    q_obj = econ.get_price(lookup_name, league=league)
                except (httpx.HTTPError, OSError):
                    q_obj = None
                if q_obj is not None:
                    unit_ex = round(q_obj.exalted, 4)
                    sec_min_ex = unit_ex
                    price_source = f"economy:{q_obj.source}"

            if unit_ex is None and live_trade:
                pc = self.price_check_item(
                    raw_text,
                    league=league,
                    roll_tolerance=roll_tolerance,
                    securable_only=securable_only,
                    match_level=match_level,
                    match_attributes=match_attributes,
                    own_account=own_account,
                )
                trade_url = pc.trade_url
                fixer_warnings = list(pc.fixer_warnings)
                range_low = pc.price_range_low_exalted
                range_high = pc.price_range_high_exalted
                confidence = pc.confidence
                fit_notes = list(pc.market_fit)
                own_prices = [row.price_exalted for row in pc.own_listings]
                sec_min_ex = pc.distribution.securable_min_exalted
                unit_ex = pc.distribution.securable_median_exalted or sec_min_ex
                if not securable_only or (pc.query_id or "").startswith("economy:"):
                    unit_ex = pc.recommended_market_value_exalted or unit_ex or pc.estimated_exalted
                if unit_ex is not None:
                    price_source = (
                        "economy" if (pc.query_id or "").startswith("economy:") else "trade2"
                    )

            est_total_ex = round(unit_ex * stack_qty, 4) if unit_ex is not None else None
            est_total_div = (
                round(est_total_ex / div_rate, 4)
                if (est_total_ex is not None and div_rate and div_rate > 0)
                else None
            )
            if est_total_ex is not None:
                total_ex_sum += est_total_ex
            price_tag = f"~{est_total_ex:.1f} Ex" if est_total_ex is not None else "unpriced"

            bucket: DumpTriageBucket
            next_step: str
            rationale: str

            structural_sell = est_total_ex is None and (
                (item.waystone_tier or 0) >= 16
                or ((item.gem_level or 0) >= 20 and (item.gem_sockets or 0) >= 5)
                or (item.fractured and strong_mods >= 1)
                or strong_mods >= 3
            )

            if item.veiled_desecrated:
                bucket = "high_variance_id_or_unveil"
                dp, ds = extract_unrevealed_desecrated_sides(raw_text)
                side_lbl = "Prefix" if dp and not ds else ("Suffix" if ds and not dp else "Affix")
                next_step = (
                    f"Unveil Desecrated {side_lbl} at the Well of Souls (3-choice selection; "
                    "activate Omen of Abyssal Echoes before unveiling if existing mods are T1/T2), "
                    "then re-price."
                )
                rationale = (
                    f"Unrevealed Desecrated {side_lbl} hides a 3-choice Abyssal unveil on top of "
                    f"{len(item.mods)} existing modifiers ({price_tag})."
                )
            elif not item.identified and (
                (item.unidentified_tier or 0) >= 3
                or (
                    item.rarity in (ItemRarity.RARE, ItemRarity.UNIQUE)
                    and (item.item_level or 0) >= 81
                )
            ):
                bucket = "high_variance_id_or_unveil"
                t_info = (
                    f"Tier {item.unidentified_tier} culls low-rank affix tiers on ID"
                    if item.unidentified_tier
                    else "High-ilvl unidentified base"
                )
                next_step = (
                    f"List un-ID'd on trade2 ({price_tag}) for guaranteed bulk "
                    f"return, or Scroll of Wisdom ID to gamble T1 rolls on {item.base_type}."
                )
                rationale = (
                    f"{t_info} (ilvl {item.item_level or '?'}); "
                    "high variance between ID vs bulk sale."
                )
            elif (
                is_craftable_gear
                and item.rarity == ItemRarity.RARE
                and not item.corrupted
                and not item.mirrored
                and not item.sanctified
                and (open_p + open_s) >= 1
                and (
                    item.fractured
                    or strong_mods >= 3
                    or (
                        strong_mods >= 2
                        and est_total_ex is not None
                        and est_total_ex >= max(25.0, min_sell_exalted * 3)
                    )
                )
            ):
                bucket = "craft_finish_ev"
                open_desc = f"{open_p}P/{open_s}S open"
                if not has_desecrated and bone_family:
                    target_omen = (
                        "Omen of Sinistral Necromancy"
                        if open_p > 0 and open_s == 0
                        else (
                            "Omen of Dextral Necromancy"
                            if open_s > 0 and open_p == 0
                            else "directional Necromancy / Boss Omen"
                        )
                    )
                    next_step = (
                        f"Finish ({open_desc}) before selling: Desecrate with Preserved/Ancient "
                        f"{bone_family} (+ {target_omen}) for a 3-choice Well of Souls unveil, or "
                        "slam with Greater Exalted Orb."
                    )
                else:
                    next_step = (
                        f"Finish ({open_desc}) before selling: slam open slot with Greater/Perfect "
                        "Exalted Orb (+ Sinistral/Dextral Exaltation Omen if isolating side)."
                    )
                rationale = (
                    f"Uncorrupted Rare {item.base_type} with {strong_mods} strong/fractured "
                    f"affix(es) and {open_desc} ({price_tag} as-is; finishing open "
                    "slot captures full finished-item premium)."
                )
            elif trade_cat == "map.waystone" and (
                (est_total_ex is None or est_total_ex < max(min_sell_exalted, 8.0))
                and (item.waystone_tier or 0) <= 15
            ):
                bucket = "salvage_or_vendor"
                rev_warn = (
                    " (0 revives — 1 death bricks map!)" if item.waystone_revives == 0 else ""
                )
                next_step = (
                    "Reforge 3-to-1 at the hideout Forgemaster's Bench into a Tier 16 Waystone "
                    f"(or run if build-safe{rev_warn}); skip individual trade listing."
                )
                rationale = (
                    f"T{item.waystone_tier or '?'} Waystone ({price_tag}) is not worth "
                    "individual stash-tab management / buyer Gold fee unless T16 or high-Delirious."
                )
            elif (est_total_ex is not None and est_total_ex >= min_sell_exalted) or structural_sell:
                bucket = "sell_instant"
                if (
                    item.rarity == ItemRarity.CURRENCY
                    and unit_ex is not None
                    and est_total_ex is not None
                ):
                    is_cheap_cat = "Catalyst" in item.base_type and unit_ex < 12.0
                    cat_tip = (
                        " (or 3-to-1 at Forgemaster's Bench if cheap "
                        "Flesh/Carapace/Neural Catalyst)"
                        if is_cheap_cat
                        else ""
                    )
                    next_step = (
                        f"Sell {stack_qty}x {item.base_type} on Alva's Currency Exchange "
                        f"(~{unit_ex:.1f} Ex/ea = {est_total_ex:.1f} Ex total){cat_tip}."
                    )
                    rationale = (
                        f"Liquid Alva exchange stackable worth {est_total_ex:.1f} Ex "
                        f"({stack_qty}x @ {unit_ex:.1f} Ex)."
                    )
                elif est_total_ex is not None:
                    price_ref = (
                        sec_min_ex
                        if (sec_min_ex is not None and sec_min_ex >= min_sell_exalted)
                        else est_total_ex
                    )
                    div_suffix = (
                        f" ({price_ref / div_rate:.2f} Div)" if (div_rate and div_rate > 0) else ""
                    )
                    next_step = f"List on trade2 at ~{price_ref:.1f} Ex{div_suffix}."
                    rationale = (
                        f"Ready-to-sell item (~{est_total_ex:.1f} Ex >= {min_sell_exalted:.1f} Ex "
                        "threshold)."
                    )
                else:
                    next_step = "Price-check live on trade2 before listing."
                    rationale = (
                        "High-tier base/affix profile; run with --live-trade for buyout comps."
                    )
            else:
                bucket = "salvage_or_vendor"
                if item.rarity == ItemRarity.UNIQUE:
                    next_step = (
                        "Disenchant at vendor for Chance Shards (salvage sockets/quality first if "
                        "needed)."
                    )
                elif item.rune_sockets > 0 or item.quality > 0:
                    next_step = (
                        "Salvage at the Salvage Bench for Artificer's Shards / quality currency."
                    )
                else:
                    next_step = "Vendor for Gold / Regal Shards; below listing threshold."
                rationale = (
                    f"Estimated value ({price_tag}) is below {min_sell_exalted:.1f} Ex "
                    "listing threshold."
                )

            counts[bucket] = counts.get(bucket, 0) + 1
            entries.append(
                DumpTriageEntry(
                    index=idx,
                    item_label=label,
                    item_class=item.item_class,
                    rarity=item.rarity,
                    base_type=item.base_type,
                    bucket=bucket,
                    stack_size=stack_qty,
                    unit_exalted=round(unit_ex, 4) if unit_ex is not None else None,
                    estimated_total_exalted=est_total_ex,
                    estimated_total_divine=est_total_div,
                    securable_min_exalted=sec_min_ex,
                    price_source=price_source,
                    open_prefixes=open_p,
                    open_suffixes=open_s,
                    recommended_next_step=next_step,
                    rationale=rationale,
                    trade_url=trade_url,
                    fixer_warnings=fixer_warnings,
                    price_range_low_exalted=range_low,
                    price_range_high_exalted=range_high,
                    confidence=confidence,
                    market_fit=fit_notes,
                    own_listing_prices_exalted=own_prices,
                )
            )

        complete = bool(entries) and all(e.unit_exalted is not None for e in entries)
        total_div = round(total_ex_sum / div_rate, 4) if complete and div_rate else None
        value = f"~{total_ex_sum:.1f} Ex" if complete else "unknown total"
        div_summary = f" ({total_div:.2f} Div)" if total_div is not None else ""
        notes = [
            f"Triaged {len(entries)} items, {value}{div_summary}: "
            f"{counts['sell_instant']} sell_instant, {counts['craft_finish_ev']} craft_finish_ev, "
            f"{counts['high_variance_id_or_unveil']} high_variance_id_or_unveil, "
            f"{counts['salvage_or_vendor']} salvage_or_vendor.",
            "List stackables (Soul Cores, Catalysts, Runes, Omens) on Alva's Currency Exchange "
            "and gear/gems/tablets directly on trade2.",
        ]
        return DumpTriageReport(
            league=league,
            total_items=len(entries),
            total_estimated_exalted=round(total_ex_sum, 4) if complete else None,
            total_estimated_divine=total_div,
            counts_by_bucket=counts,
            entries=entries,
            summary_notes=notes,
        )
