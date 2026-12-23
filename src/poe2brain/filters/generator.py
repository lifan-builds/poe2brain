# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH, get_cache_dir, normalize_league_name
from poe2brain.filters.coop import (
    _SKILL_IMPLICIT_WEAPON_CLASSES as _SKILL_IMPLICIT_WEAPON_CLASSES,
)
from poe2brain.filters.coop import (
    ARMOUR_FILTER_CLASSES as ARMOUR_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    OFFHAND_FILTER_CLASSES as OFFHAND_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    WEAPON_FILTER_CLASSES as WEAPON_FILTER_CLASSES,
)
from poe2brain.filters.coop import (
    _build_filter_context_from_parts as _build_filter_context_from_parts,
)
from poe2brain.filters.coop import (
    _dedup_preserve_order as _dedup_preserve_order,
)
from poe2brain.filters.coop import (
    _infer_class_armour_tags as _infer_class_armour_tags,
)
from poe2brain.filters.coop import (
    _infer_class_weapon_and_offhand_defaults as _infer_class_weapon_and_offhand_defaults,
)
from poe2brain.filters.coop import (
    _query_top_bases_for_context as _query_top_bases_for_context,
)
from poe2brain.filters.coop import (
    extract_build_filter_context as extract_build_filter_context,
)
from poe2brain.filters.coop import (
    extract_build_filter_context_from_xml as extract_build_filter_context_from_xml,
)
from poe2brain.filters.coop import (
    merge_build_filter_contexts as merge_build_filter_contexts,
)
from poe2brain.filters.coop import (
    resolve_combined_build_context,
)
from poe2brain.filters.grammar import FilterGamedataIndex, get_filter_gamedata_index
from poe2brain.filters.sections import (
    CHANCING_BASES_055 as CHANCING_BASES_055,
)
from poe2brain.filters.sections import (
    ENDGAME_JEWELLERY_BASES_055 as ENDGAME_JEWELLERY_BASES_055,
)
from poe2brain.filters.sections import (
    META_CRAFTING_BASES_055 as META_CRAFTING_BASES_055,
)
from poe2brain.filters.sections import (
    NO_GEAR_OVERRIDES,
    GearOverrides,
    bucket_fungible_economy_items,
    emit_currency_sections,
    emit_custom_rule_blocks,
    emit_gem_sections,
    emit_gold_sections,
    emit_header_banner,
    emit_jewels_and_crafting_sections,
    emit_override_blocks,
    emit_safety_and_hide_sections,
    emit_unique_sections,
    emit_waystone_sections,
    exalted_scale,
)
from poe2brain.filters.sections import (
    STRICTNESS_POLICIES as STRICTNESS_POLICIES,
)
from poe2brain.filters.sections import (
    ULTIMATE_FLASKS_055 as ULTIMATE_FLASKS_055,
)
from poe2brain.filters.sections import (
    StrictnessPolicy as StrictnessPolicy,
)
from poe2brain.filters.sections import (
    _quote_list as _quote_list,
)
from poe2brain.filters.sections import (
    _render_show_block as _render_show_block,
)
from poe2brain.filters.sections import (
    _style_lines as _style_lines,
)
from poe2brain.filters.soundpacks import prepare_filter_audio
from poe2brain.filters.themes import BUILTIN_THEME_PRESETS, compose_theme, get_visual_theme
from poe2brain.filters.validator import FilterValidator
from poe2brain.models.filters import (
    BuildFilterContext,
    FilterCompileResult,
    FilterCustomRules,
    SoundPackManifest,
    StrictnessTier,
    VisualThemeSpec,
)
from poe2brain.trade.economy_sources import MarketPrices, market_prices
from poe2brain.trade.price_snapshot import _read_json, load_offline_market_payload

if TYPE_CHECKING:
    from poe2brain.filters.cn_very_strict import LiveFilterResult
    from poe2brain.pob.service import BuildService
    from poe2brain.trade.economy import EconomyService


class FilterGenerator:
    """Compiles validated PoE2 `.filter` files from economy, PoB2, themes, and soundpacks."""

    def __init__(
        self,
        *,
        economy_service: EconomyService | None = None,
        build_service: BuildService | None = None,
        index: FilterGamedataIndex | None = None,
    ) -> None:
        self.economy_service = economy_service
        self.build_service = build_service
        self.index = index or get_filter_gamedata_index()
        self.validator = FilterValidator(self.index)

    def collect_market_prices(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        use_live_economy: bool = True,
        bypass_cache: bool = False,
        offline_snapshot: Path | None = None,
        price_overrides_exalted: Mapping[str, float] | None = None,
    ) -> tuple[dict[str, float], dict[str, tuple[float, float]], str]:
        """Returns `(stackable_prices_ex, unique_base_min_max_ex, price_source_label)`.

        Merged prices first, else the pinned or last downloaded market snapshot;
        with neither, prices stay empty and the filter uses class-default tiers.
        """
        payload, source = self.market_slice(
            league,
            use_live_economy=use_live_economy,
            bypass_cache=bypass_cache,
            offline_snapshot=offline_snapshot,
        )
        market, unique_min_max = self._market_quotes(payload, price_overrides_exalted)
        return market.currency, unique_min_max, source

    def _market_quotes(
        self,
        payload: Mapping[str, Any],
        price_overrides_exalted: Mapping[str, float] | None,
    ) -> tuple[MarketPrices, dict[str, tuple[float, float]]]:
        market = market_prices(payload)
        if not payload:
            market.currency.clear()
        unique_base_prices = {}
        for _, base, value in market.uniques:
            if value:
                unique_base_prices.setdefault(base, []).append(value)
        if price_overrides_exalted:
            for k, v in price_overrides_exalted.items():
                market.currency[k] = float(v)

        unique_min_max = {
            bt: (min(vals), max(vals))
            for bt, vals in unique_base_prices.items()
            if vals and bt in self.index.live_poe2_basetypes
        }
        return market, unique_min_max

    def market_slice(
        self,
        league: str,
        *,
        use_live_economy: bool,
        bypass_cache: bool = False,
        offline_snapshot: Path | None = None,
    ) -> tuple[Mapping[str, Any], str]:
        """Keep unique names and base types together until the preset decides how to group them."""
        league = normalize_league_name(league)
        if offline_snapshot is not None:
            payload = _read_json(offline_snapshot)
            if not isinstance(payload, dict) or not (
                "entries" in payload or "crafting_prices_ex" in payload
            ):
                raise ValueError("Expected a market slice with entries or crafting_prices_ex")
            if normalize_league_name(payload.get("league", league)) != league:
                raise ValueError(f"Snapshot league does not match {league!r}")
            return payload, f"offline snapshot as of {payload.get('updated_at') or 'unknown date'}"
        if use_live_economy:
            from poe2brain.trade.economy import EconomyService

            economy = self.economy_service or EconomyService()
            try:
                snap = (
                    economy._ensure_snapshot(league, force_refresh=True)
                    if bypass_cache
                    else economy._ensure_snapshot(league)
                )
                return (
                    economy.export_market_slice(snap),
                    f"{league} market as of {snap.updated_at}",
                )
            except (httpx.HTTPError, OSError):
                if bypass_cache:
                    raise
            finally:
                if self.economy_service is None:
                    economy.close()

        loaded = load_offline_market_payload(league, get_cache_dir())
        if loaded is not None:
            payload, label = loaded
            return payload, f"{label} as of {payload.get('updated_at') or 'unknown date'}"
        return {}, "no market data (class-default tiers)"

    def generate_cn_very_strict(
        self,
        *,
        league: str = DEFAULT_LEAGUE,
        min_currency_ex: float = 1.0,
        min_unique_ex: float = 3.0,
        sound_mode: str = "native",
        use_live_economy: bool = True,
        bypass_cache: bool = False,
        offline_snapshot: Path | None = None,
        output_path: Path | None = None,
        filter_name: str | None = None,
        install_dir: Path | None = None,
        build_context: BuildFilterContext | None = None,
        custom_rules: FilterCustomRules | None = None,
        theme: VisualThemeSpec | None = None,
        sound_pack: SoundPackManifest | None = None,
    ) -> LiveFilterResult:
        from poe2brain.filters.cn_very_strict import DEFAULT_NAME, PRESET, LiveFilterResult, render
        from poe2brain.filters.live_pricing import tier_prices

        payload, source = self.market_slice(
            league,
            use_live_economy=use_live_economy,
            bypass_cache=bypass_cache,
            offline_snapshot=offline_snapshot,
        )
        prices = tier_prices(
            self.index, payload, min_currency_ex=min_currency_ex, min_unique_ex=min_unique_ex
        )
        override_theme = theme or get_visual_theme("forbidden_abyss")
        if sound_mode == "neversink-custom":
            from poe2brain.filters.themes import with_neversink_sounds

            override_theme = with_neversink_sounds(override_theme)
        gear_overrides = GearOverrides.resolve(self.index, custom_rules)
        overrides = self.build_custom_rule_blocks(
            override_theme, custom_rules=custom_rules, sound_pack=sound_pack
        )
        overrides.extend(
            self.build_poe2_override_blocks(
                override_theme,
                strictness=StrictnessTier.VERY_STRICT,
                build_context=build_context,
                sound_pack=sound_pack,
                include_economy=False,
                gear_overrides=gear_overrides,
            )
        )
        text = render(
            self.index,
            prices,
            sound_mode=sound_mode,
            overrides=overrides,
            gear_overrides=gear_overrides,
            theme=theme,
            sound_pack=sound_pack,
        )
        directory = prepare_filter_audio(output_path.parent if output_path else None, sound_pack)
        report = self.validator.validate_text(text, filter_dir=directory)
        if install_dir and sound_pack is None and report.valid and install_dir != directory:
            report = self.validator.validate_text(text, filter_dir=install_dir)
        if report.diagnostics:
            first = report.diagnostics[0]
            raise ValueError(f"Filter L{first.line} ({first.code}): {first.message}")
        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(text, encoding="utf-8", newline="\n")
        return LiveFilterResult(
            filter_name=filter_name or (output_path.stem if output_path else DEFAULT_NAME),
            league=league,
            strictness=StrictnessTier.VERY_STRICT,
            theme_id=theme.id if theme else PRESET,
            build_context=build_context,
            custom_rules=custom_rules if custom_rules and not custom_rules.is_empty else None,
            injected_override_blocks=len(overrides),
            sound_mode=sound_mode,
            sound_pack_id=sound_pack.pack_id
            if sound_pack
            else sound_mode
            if sound_mode != "native"
            else None,
            filter_text=text,
            filter_path=str(output_path) if output_path else None,
            validation=report,
            economy_tiered_items=sum(
                len(bases) for tier, bases in prices.currency.items() if tier != "chase_unpriced"
            ),
            price_league=payload.get("league") or league,
            price_source=source,
            prices_as_of=payload.get("updated_at"),
            price_summary=prices.summary(),
        )

    def build_custom_rule_blocks(
        self,
        theme: VisualThemeSpec,
        *,
        custom_rules: FilterCustomRules | None = None,
        sound_pack: SoundPackManifest | None = None,
        require_custom_sounds: bool = False,
    ) -> list[str]:
        """Generates declarative FilterBlade-style custom override blocks."""
        if custom_rules is None or custom_rules.is_empty:
            return []
        return emit_custom_rule_blocks(
            self.index,
            theme,
            custom_rules,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )

    def build_poe2_override_blocks(
        self,
        theme: VisualThemeSpec,
        *,
        strictness: StrictnessTier = StrictnessTier.SEMI_STRICT,
        build_context: BuildFilterContext | None = None,
        sound_pack: SoundPackManifest | None = None,
        require_custom_sounds: bool = False,
        prices_ex: Mapping[str, float] | None = None,
        include_economy: bool = True,
        hide_bases: Sequence[str] = (),
        gear_overrides: GearOverrides = NO_GEAR_OVERRIDES,
    ) -> list[str]:
        """Generates PoE2 economy + PoB2 override blocks for native or NeverSink filters."""
        return emit_override_blocks(
            self.index,
            theme,
            strictness=strictness,
            build_context=build_context,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            prices_ex=prices_ex,
            include_economy=include_economy,
            hide_bases=hide_bases,
            gear_overrides=gear_overrides,
        )

    def _resolve_combined_build_context(
        self,
        *,
        build_context: BuildFilterContext | None = None,
        build_contexts: Sequence[BuildFilterContext] | None = None,
        pob_code: str | None = None,
        pob_codes: Sequence[str] | None = None,
        pob_slot: str | None = None,
        pob_slots: Sequence[str] | None = None,
    ) -> BuildFilterContext | None:
        return resolve_combined_build_context(
            self.build_service,
            self.index,
            build_context=build_context,
            build_contexts=build_contexts,
            pob_code=pob_code,
            pob_codes=pob_codes,
            pob_slot=pob_slot,
            pob_slots=pob_slots,
        )

    def generate(
        self,
        *,
        filter_name: str | None = None,
        strictness: StrictnessTier | str = StrictnessTier.SEMI_STRICT,
        theme: VisualThemeSpec | str = "forbidden_abyss",
        style_prompt: str | None = None,
        theme_overrides: Mapping[str, Mapping[str, Any]] | None = None,
        sound_pack: SoundPackManifest | None = None,
        require_custom_sounds: bool = False,
        league: str = DEFAULT_LEAGUE,
        use_live_economy: bool = True,
        bypass_cache: bool = False,
        offline_snapshot: Path | None = None,
        price_overrides_exalted: Mapping[str, float] | None = None,
        min_currency_ex: float | None = None,
        min_unique_ex: float | None = None,
        pob_code: str | None = None,
        pob_codes: Sequence[str] | None = None,
        pob_slot: str | None = None,
        pob_slots: Sequence[str] | None = None,
        build_context: BuildFilterContext | None = None,
        build_contexts: Sequence[BuildFilterContext] | None = None,
        custom_rules: FilterCustomRules | None = None,
        output_path: Path | None = None,
    ) -> FilterCompileResult:
        strict_tier = StrictnessTier(strictness) if isinstance(strictness, str) else strictness
        if filter_name is None:
            filter_name = f"poe2brain_{strict_tier.value}"
        policy = STRICTNESS_POLICIES[strict_tier]

        if isinstance(theme, VisualThemeSpec):
            resolved_theme = theme
        elif style_prompt or theme_overrides:
            base_p = theme if theme in BUILTIN_THEME_PRESETS else None
            resolved_theme = compose_theme(
                style_prompt,
                base_preset=base_p,
                overrides=theme_overrides,
            )
        else:
            resolved_theme = get_visual_theme(theme)

        resolved_build_ctx = self._resolve_combined_build_context(
            build_context=build_context,
            build_contexts=build_contexts,
            pob_code=pob_code,
            pob_codes=pob_codes,
            pob_slot=pob_slot,
            pob_slots=pob_slots,
        )

        payload, price_source = self.market_slice(
            league,
            use_live_economy=use_live_economy,
            bypass_cache=bypass_cache,
            offline_snapshot=offline_snapshot,
        )
        market, unique_min_max = self._market_quotes(payload, price_overrides_exalted)
        prices_ex = market.currency
        hidden_uniques = ()
        hidden_currency = set()
        if min_unique_ex is not None or min_currency_ex is not None:
            from poe2brain.filters.live_pricing import tier_prices

            cuts = tier_prices(
                self.index,
                payload,
                min_currency_ex=min_currency_ex or 0,
                min_unique_ex=min_unique_ex or 0,
                market=market,
            )
            hidden_uniques = cuts.unique.get("hide", ())
            if min_currency_ex is not None:
                # User cutoffs are absolute Ex amounts, independent of the league scale.
                policy = replace(policy, min_currency_ex=0)
                hidden_currency.update(cuts.currency.get("hide", ()))

        tier_buckets, economy_count = bucket_fungible_economy_items(
            self.index,
            prices_ex,
            policy,
            league=league,
            hide_bases=hidden_currency,
        )

        gear_overrides = GearOverrides.resolve(self.index, custom_rules)
        custom_blocks = self.build_custom_rule_blocks(
            resolved_theme,
            custom_rules=custom_rules,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )

        override_blocks = self.build_poe2_override_blocks(
            resolved_theme,
            strictness=strict_tier,
            build_context=resolved_build_ctx,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            prices_ex=prices_ex,
            hide_bases=tier_buckets["hide"],
            gear_overrides=gear_overrides,
        )

        sections: list[str] = [
            emit_header_banner(
                filter_name=filter_name,
                strict_tier=strict_tier,
                resolved_theme=resolved_theme,
                sound_pack=sound_pack,
                price_source=price_source,
            ),
            *custom_blocks,
            *override_blocks,
            *emit_currency_sections(
                tier_buckets,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_unique_sections(
                unique_min_max,
                policy,
                resolved_theme,
                exalted_scale=exalted_scale(prices_ex),
                hide_bases=hidden_uniques,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_waystone_sections(
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_gem_sections(
                strict_tier,
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_jewels_and_crafting_sections(
                self.index,
                strict_tier,
                policy,
                resolved_theme,
                gear_overrides=gear_overrides,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_gold_sections(
                policy,
                resolved_theme,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            ),
            *emit_safety_and_hide_sections(
                policy, resolved_theme, hidden_classes=gear_overrides.hidden_classes
            ),
        ]

        filter_text = "\n\n".join(sections) + "\n"

        out_dir = prepare_filter_audio(output_path.parent if output_path else None, sound_pack)
        report = self.validator.validate_text(filter_text, filter_dir=out_dir)
        if not report.valid:
            first_err = report.diagnostics[0]
            raise RuntimeError(
                f"Compiler invariant violated at L{first_err.line} "
                f"({first_err.code}): {first_err.message}"
            )

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(filter_text, encoding="utf-8", newline="\n")

        return FilterCompileResult(
            filter_name=filter_name,
            patch=POE2_PATCH,
            league=league,
            strictness=strict_tier,
            theme_id=resolved_theme.id,
            sound_pack_id=sound_pack.pack_id if sound_pack else None,
            filter_text=filter_text,
            filter_path=str(output_path) if output_path else None,
            validation=report,
            build_context=resolved_build_ctx,
            economy_tiered_items=economy_count,
            price_source=price_source,
            injected_override_blocks=len(custom_blocks) + len(override_blocks),
            custom_rules=custom_rules if (custom_rules and not custom_rules.is_empty) else None,
        )
