# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import difflib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from poe2brain.config import POE2_PATCH
from poe2brain.filters.coop import (
    ARMOUR_FILTER_CLASSES,
    OFFHAND_FILTER_CLASSES,
    WEAPON_FILTER_CLASSES,
    _query_top_bases_for_context,
)
from poe2brain.filters.grammar import FilterGamedataIndex, to_filter_class
from poe2brain.models.filters import (
    BuildFilterContext,
    FilterCustomRules,
    SoundPackManifest,
    StrictnessTier,
    TierVisualStyle,
    VisualThemeSpec,
)


@dataclass(frozen=True, slots=True)
class StrictnessPolicy:
    min_currency_ex: float
    min_endgame_waystone_tier: int
    min_gold_stack_endgame: int
    min_uncut_gem_level: int
    min_unid_tier_generic: int
    min_unid_tier_build: int
    hide_endgame_normal_magic_gear: bool
    hide_endgame_untiered_rares: bool
    hide_campaign_clutter: bool
    show_routine_salvage: bool = True
    hide_endgame_trash_flasks_jewellery: bool = False
    generic_unique_tier: str = "b"


STRICTNESS_POLICIES: dict[StrictnessTier, StrictnessPolicy] = {
    StrictnessTier.SOFT: StrictnessPolicy(
        min_currency_ex=0.0,
        min_endgame_waystone_tier=1,
        min_gold_stack_endgame=1,
        min_uncut_gem_level=1,
        min_unid_tier_generic=2,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=False,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="a",
    ),
    StrictnessTier.REGULAR: StrictnessPolicy(
        min_currency_ex=0.15,
        min_endgame_waystone_tier=1,
        min_gold_stack_endgame=50,
        min_uncut_gem_level=5,
        min_unid_tier_generic=2,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="a",
    ),
    StrictnessTier.SEMI_STRICT: StrictnessPolicy(
        min_currency_ex=0.45,
        min_endgame_waystone_tier=5,
        min_gold_stack_endgame=150,
        min_uncut_gem_level=12,
        min_unid_tier_generic=3,
        min_unid_tier_build=2,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=False,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=False,
        generic_unique_tier="b",
    ),
    StrictnessTier.STRICT: StrictnessPolicy(
        min_currency_ex=1.25,
        min_endgame_waystone_tier=10,
        min_gold_stack_endgame=400,
        min_uncut_gem_level=16,
        min_unid_tier_generic=3,
        min_unid_tier_build=3,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=False,
        show_routine_salvage=True,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="b",
    ),
    StrictnessTier.VERY_STRICT: StrictnessPolicy(
        min_currency_ex=3.5,
        min_endgame_waystone_tier=13,
        min_gold_stack_endgame=800,
        min_uncut_gem_level=18,
        min_unid_tier_generic=4,
        min_unid_tier_build=3,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=True,
        show_routine_salvage=False,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="d",
    ),
    StrictnessTier.UBER_STRICT: StrictnessPolicy(
        min_currency_ex=10.0,
        min_endgame_waystone_tier=15,
        min_gold_stack_endgame=1500,
        min_uncut_gem_level=19,
        min_unid_tier_generic=5,
        min_unid_tier_build=4,
        hide_endgame_normal_magic_gear=True,
        hide_endgame_untiered_rares=True,
        hide_campaign_clutter=True,
        show_routine_salvage=False,
        hide_endgame_trash_flasks_jewellery=True,
        generic_unique_tier="d",
    ),
}

STRICTNESS_POLICIES[StrictnessTier.UBER_PLUS_STRICT] = replace(
    STRICTNESS_POLICIES[StrictnessTier.UBER_STRICT], min_currency_ex=20.0
)

# Exalted thresholds below were tuned when 1 Divine Orb = 420 Exalted. They are rescaled by the
# current Divine rate so tiers follow item value as the Exalted Orb inflates or deflates.
CALIBRATION_DIVINE_EX = 420.0


def exalted_scale(prices_ex: Mapping[str, float] | None) -> float:
    div = (prices_ex or {}).get("Divine Orb")
    return float(div) / CALIBRATION_DIVINE_EX if div and div > 0 else 1.0


CHANCING_BASES_055: tuple[str, ...] = (
    "Stellar Amulet",
    "Heavy Belt",
    "Sapphire Ring",
    "Gold Ring",
    "Emerald Ring",
    "Solar Amulet",
)

ENDGAME_JEWELLERY_BASES_055: tuple[str, ...] = (
    "Breach Ring",
    "Amethyst Ring",
    "Prismatic Ring",
    "Stellar Amulet",
    "Solar Amulet",
    "Heavy Belt",
    "Utility Belt",
)

META_CRAFTING_BASES_055: tuple[str, ...] = (
    "Gemini Bow",
    "Warmonger Bow",
    "Attuned Wand",
    "Siphoning Wand",
    "Galvanic Wand",
    "Slicing Quarterstaff",
    "Crackling Quarterstaff",
    "Omen Sceptre",
    "Rattling Sceptre",
)

ULTIMATE_FLASKS_055: tuple[str, ...] = (
    "Ultimate Life Flask",
    "Ultimate Mana Flask",
)

HIGHLIGHT_055_CANDIDATES: tuple[str, ...] = (
    "Zarokh's Reliquary Key: Temporalis",
    "Zarokh's Reliquary Key: Against the Darkness",
    "Azmeri Reliquary Key",
    "Prospero's Coin",
    "Origin Core",
    "Origin Cradle",
    "Primary Calamity Fragment",
    "Secondary Calamity Fragment",
    "Tertiary Calamity Fragment",
    "Ancient Crisis Fragment",
    "Weathered Crisis Fragment",
    "Faded Crisis Fragment",
)

FUNGIBLE_FILTER_CLASSES: frozenset[str] = frozenset(
    {
        "Stackable Currency",
        "Omen",
        "Augment",
        "Tablet",
        "Pinnacle Keys",
        "Vault Keys",
        "Breachstones",
        "Map Fragments",
        "Trial Coins",
        "Inscribed Ultimatum",
        "Wombgifts",
    }
)

SSF_CORE_CURRENCIES: frozenset[str] = frozenset(
    {
        "Exalted Orb",
        "Regal Orb",
        "Orb of Alchemy",
        "Vaal Orb",
        "Artificer's Orb",
        "Lesser Jeweller's Orb",
    }
)


def _quote_list(items: Iterable[str]) -> str:
    return " ".join(f'"{x}"' for x in sorted(set(items)))


def _style_lines(
    style: TierVisualStyle,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
    custom_sound: str | None = None,
) -> list[str]:
    lines = [
        f"\tSetFontSize {style.font_size}",
        f"\tSetTextColor {style.text_color.to_filter_tokens()}",
        f"\tSetBorderColor {style.border_color.to_filter_tokens()}",
        f"\tSetBackgroundColor {style.background_color.to_filter_tokens()}",
    ]
    clip = sound_pack.clips.get(style.tier.value) if sound_pack else None
    custom_sound = custom_sound or style.custom_sound
    if custom_sound:
        lines.append(f'\tCustomAlertSound "{custom_sound}" {style.sound_volume}')
    elif style.builtin_sound_id is not None and not (clip and require_custom_sounds):
        lines.append(f"\tPlayAlertSound {style.builtin_sound_id} {style.sound_volume}")
    if clip is not None:
        kw = "CustomAlertSound" if require_custom_sounds else "CustomAlertSoundOptional"
        lines.append(f'\t{kw} "{clip.relative_filter_path}" {style.sound_volume}')
    if style.beam is not None:
        lines.append(f"\t{style.beam.to_filter_line()}")
    if style.minimap_icon is not None:
        lines.append(f"\t{style.minimap_icon.to_filter_line()}")
    return lines


def _render_show_block(
    meta_type: str,
    meta_tier: str,
    conditions: Sequence[str],
    style: TierVisualStyle,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
    section_comment: str | None = None,
    custom_sound: str | None = None,
) -> str:
    out: list[str] = []
    if section_comment:
        out.append(f"# {section_comment}")
    out.append(f"Show # $type->{meta_type} $tier->{meta_tier}")
    for cond in conditions:
        out.append(f"\t{cond}")
    out.extend(
        _style_lines(
            style,
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            custom_sound=custom_sound,
        )
    )
    return "\n".join(out)


def emit_header_banner(
    *,
    filter_name: str,
    strict_tier: StrictnessTier,
    resolved_theme: VisualThemeSpec,
    sound_pack: SoundPackManifest | None,
    price_source: str,
) -> str:
    banner_bar = "#" + "=" * 95
    return "\n".join(
        [
            banner_bar,
            f"# poe2brain Loot Filter — PoE2 Patch {POE2_PATCH} ({price_source})",
            f"# FILTER:     {filter_name}",
            f"# STRICTNESS: {strict_tier.value}",
            f"# THEME:      {resolved_theme.id} ({resolved_theme.name})",
            f"# SOUNDPACK:  {sound_pack.pack_id if sound_pack else 'builtin_poe2'}",
            banner_bar,
        ]
    )


_NON_GEAR_RARITY_CLASSES: frozenset[str] = FUNGIBLE_FILTER_CLASSES | frozenset(
    {
        "Currency",
        "Uncut Skill Gems",
        "Uncut Spirit Gems",
        "Uncut Support Gems",
        "Skill Gems",
        "Support Gems",
        "Waystones",
        "Quest Items",
        "Instance Local Items",
    }
)


def _split_repeatable_values(raw: Sequence[str] | str | None) -> list[str]:
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    out: list[str] = []
    for entry in items:
        for part in str(entry).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in out:
                out.append(cleaned)
    return out


def parse_custom_rules(
    *,
    highlight_bases: Sequence[str] | str | None = None,
    hide_classes: Sequence[str] | str | None = None,
    min_gem_level: int | None = None,
    chancing_bases: Sequence[str] | str | None = None,
) -> FilterCustomRules | None:
    """Parse repeatable/comma-separated declarative custom rule inputs into `FilterCustomRules`."""
    rules = FilterCustomRules(
        highlight_bases=_split_repeatable_values(highlight_bases),
        hide_classes=_split_repeatable_values(hide_classes),
        min_gem_level=min_gem_level,
        chancing_bases=_split_repeatable_values(chancing_bases),
    )
    return None if rules.is_empty else rules


def _resolve_valid_basetype(raw_base: str, index: FilterGamedataIndex) -> str:
    cleaned = raw_base.strip()
    if not cleaned:
        raise ValueError("BaseType cannot be empty.")
    dormant_ci = {bt.lower() for bt in index.dormant_or_removed_basetypes}
    if cleaned in index.dormant_or_removed_basetypes or cleaned.lower() in dormant_ci:
        raise ValueError(
            f'BaseType "{cleaned}" is dormant or removed in PoE2 {POE2_PATCH} '
            "and cannot be emitted in a valid filter."
        )
    if cleaned in index.basetype_to_classes:
        return cleaned
    low = cleaned.lower()
    for bt in index.basetype_to_classes:
        if bt.lower() == low:
            return bt
    hints = difflib.get_close_matches(cleaned, list(index.basetype_to_classes), n=3, cutoff=0.6)
    hint_msg = f" Did you mean: {', '.join(hints)}?" if hints else ""
    raise ValueError(f'Unknown PoE2 {POE2_PATCH} BaseType "{cleaned}".{hint_msg}')


def _resolve_valid_filter_class(raw_class: str, index: FilterGamedataIndex) -> str:
    cleaned = raw_class.strip()
    if not cleaned:
        raise ValueError("Filter Class cannot be empty.")
    mapped = to_filter_class(cleaned, index)
    if mapped:
        return mapped
    low = cleaned.lower()
    for fc in index.valid_filter_classes:
        if fc.lower() == low:
            return fc
    for internal_id, fc in index.internal_only_class_ids.items():
        if internal_id.lower() == low:
            return fc
    hints = difflib.get_close_matches(cleaned, sorted(index.valid_filter_classes), n=3, cutoff=0.6)
    hint_msg = f" Did you mean: {', '.join(hints)}?" if hints else ""
    raise ValueError(f'Unknown PoE2 {POE2_PATCH} filter Class "{cleaned}".{hint_msg}')


def _parse_highlight_base_spec(raw: str, index: FilterGamedataIndex) -> tuple[str, int | None]:
    cleaned = raw.strip()
    min_ilvl: int | None = None
    base_part = cleaned
    if ":" in cleaned:
        left, right = cleaned.rsplit(":", 1)
        right_clean = right.strip()
        if right_clean.lstrip("-").isdigit():
            ilvl_val = int(right_clean)
            if not (1 <= ilvl_val <= 100):
                raise ValueError(
                    f"Highlight base item level must be in [1, 100], got {ilvl_val} in {raw!r}."
                )
            min_ilvl = ilvl_val
            base_part = left.strip()
    canon_base = _resolve_valid_basetype(base_part, index)
    return canon_base, min_ilvl


@dataclass(frozen=True, slots=True)
class GearOverrides:
    """The non-unique drops already handled by the user's first-match rules."""

    hidden_classes: frozenset[str] = frozenset()
    highlights: tuple[tuple[str, int | None], ...] = ()
    chancing: frozenset[str] = frozenset()

    @classmethod
    def resolve(cls, index: FilterGamedataIndex, rules: FilterCustomRules | None) -> GearOverrides:
        if not rules:
            return cls()
        return cls(
            hidden_classes=frozenset(
                _resolve_valid_filter_class(c, index) for c in rules.hide_classes
            ),
            highlights=tuple(_parse_highlight_base_spec(b, index) for b in rules.highlight_bases),
            chancing=frozenset(_resolve_valid_basetype(b, index) for b in rules.chancing_bases),
        )

    def covered_bases(self, min_level: int = 1, *, normal_only: bool = False) -> frozenset[str]:
        covered = frozenset(
            b for b, level in self.highlights if level is None or level <= min_level
        )
        return covered | self.chancing if normal_only else covered

    def crafting_candidates(
        self,
        index: FilterGamedataIndex,
        bases: Sequence[str],
        min_level: int = 1,
        *,
        normal_only: bool = False,
    ) -> list[str]:
        covered = self.covered_bases(min_level, normal_only=normal_only)
        candidates = []
        for base in bases:
            if base not in index.live_poe2_basetypes or base in covered:
                continue
            classes = index.basetype_to_classes.get(base)
            if classes and classes <= self.hidden_classes:
                continue
            candidates.append(base)
        return candidates


NO_GEAR_OVERRIDES = GearOverrides()


def emit_custom_rule_blocks(
    index: FilterGamedataIndex,
    theme: VisualThemeSpec,
    custom_rules: FilterCustomRules,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    """Emit high-priority declarative user override blocks (FilterBlade Customize parity)."""
    if custom_rules.is_empty:
        return []

    blocks: list[str] = []

    gear = GearOverrides.resolve(index, custom_rules)
    # 1. Highlight Bases (highest priority, grouped by (filter_non_unique, min_ilvl))
    if gear.highlights:
        grouped_highlights: dict[tuple[bool, int | None], list[str]] = {}
        for canon_base, min_ilvl in gear.highlights:
            fcs = index.basetype_to_classes.get(canon_base, frozenset())
            filter_non_unique = bool(fcs) and not (fcs <= _NON_GEAR_RARITY_CLASSES)
            key = (filter_non_unique, min_ilvl)
            bucket = grouped_highlights.setdefault(key, [])
            if canon_base not in bucket:
                bucket.append(canon_base)

        b_style = theme.tiers["build_upgrade"]
        for idx_g, ((filter_non_unique, min_ilvl), bases) in enumerate(grouped_highlights.items()):
            conds: list[str] = []
            if filter_non_unique:
                conds.append("Rarity Normal Magic Rare")
            conds.append(f"BaseType == {_quote_list(bases)}")
            if min_ilvl is not None:
                conds.append(f"ItemLevel >= {min_ilvl}")
            tier_tag = (
                f"highlight_base_ilvl{min_ilvl}" if min_ilvl is not None else "highlight_base"
            )
            blocks.append(
                _render_show_block(
                    "custom_override",
                    tier_tag,
                    conds,
                    b_style,
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                    section_comment=(
                        "Custom Build Overrides — Highlighted Bases" if idx_g == 0 else None
                    ),
                )
            )

    # 2. Chancing Bases (Normal rarity white bases, above hide_class)
    if gear.chancing:
        blocks.append(
            _render_show_block(
                "custom_override",
                "chancing_base",
                ["Rarity Normal", f"BaseType == {_quote_list(gear.chancing)}"],
                theme.tiers["chancing"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment="Custom Build Overrides — Chancing Bases",
            )
        )

    # 3. Minimum Uncut Skill/Spirit Gem Level. Support gems use tiers instead.
    if custom_rules.min_gem_level is not None:
        min_lvl = int(custom_rules.min_gem_level)
        if not (1 <= min_lvl <= 21):
            raise ValueError(f"min_gem_level must be in [1, 21], got {min_lvl}.")
        gem_class_cond = 'Class == "Uncut Skill Gems" "Uncut Spirit Gems"'
        gem_style = theme.tiers["s"] if min_lvl >= 20 else theme.tiers["a"]
        blocks.append(
            _render_show_block(
                "custom_override",
                f"min_gem_level_{min_lvl}_show",
                [gem_class_cond, f"GemLevel >= {min_lvl}"],
                gem_style,
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment=f"Custom Build Overrides — Uncut Skill/Spirit Gems >= Lv {min_lvl}",
            )
        )
        if min_lvl > 1:
            blocks.append(
                "\n".join(
                    [
                        f"Hide # $type->custom_override $tier->min_gem_level_{min_lvl}_hide",
                        f"\t{gem_class_cond}",
                        f"\tGemLevel < {min_lvl}",
                        "\tSetFontSize 18",
                        "\tDisableDropSound True",
                    ]
                )
            )

    # 4. Hide Classes (non-unique items of excluded classes; never hides Uniques)
    if gear.hidden_classes:
        blocks.append(
            "\n".join(
                [
                    "# Custom Build Overrides — Hidden Non-Unique Item Classes",
                    "Hide # $type->custom_override $tier->hide_class",
                    "\tRarity Normal Magic Rare",
                    f"\tClass == {_quote_list(gear.hidden_classes)}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )

    return blocks


def emit_override_blocks(
    index: FilterGamedataIndex,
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
    blocks: list[str] = []
    price_map = prices_ex or {}
    k = exalted_scale(price_map)
    policy = STRICTNESS_POLICIES[strictness]

    key_tiers: dict[str, list[str]] = {"s_plus": [], "s": [], "a": [], "b": []}
    for nm in HIGHLIGHT_055_CANDIDATES if include_economy else ():
        if (
            nm in hide_bases
            or nm not in index.basetype_to_classes
            or nm in index.dormant_or_removed_basetypes
        ):
            continue
        val = float(price_map.get(nm, 35.0 * k))
        if val >= 400.0 * k:
            key_tiers["s_plus"].append(nm)
        elif val >= 90.0 * k:
            key_tiers["s"].append(nm)
        elif val >= 20.0 * k:
            key_tiers["a"].append(nm)
        elif val >= policy.min_currency_ex * k:
            key_tiers["b"].append(nm)

    for tk in ("s_plus", "s", "a", "b"):
        if key_tiers[tk]:
            blocks.append(
                _render_show_block(
                    "poe2brain_055_drops",
                    tk,
                    [f"BaseType == {_quote_list(key_tiers[tk])}"],
                    theme.tiers[tk],
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                    section_comment=f"Patch {POE2_PATCH} Economy Priority ({tk.upper()})",
                )
            )

    if build_context is not None:
        b_style = theme.tiers["build_upgrade"]
        if not build_context.milestone_diff_only:
            top_weapons, top_armours = _query_top_bases_for_context(
                build_context,
                index,
                hidden_classes=gear_overrides.hidden_classes,
                covered_bases=gear_overrides.covered_bases(),
            )
            w_classes = [
                c
                for c in (
                    build_context.weapon_filter_classes + build_context.offhand_filter_classes
                )
                if c in index.valid_filter_classes and c not in gear_overrides.hidden_classes
            ]

            jewellery_classes = {"Rings", "Amulets", "Belts"} - gear_overrides.hidden_classes
            equipped = [
                bt
                for bt in gear_overrides.crafting_candidates(index, build_context.equipped_bases)
                if index.basetype_to_classes.get(bt, frozenset()) & jewellery_classes
            ]
            candidates = list(dict.fromkeys([*top_weapons, *top_armours, *equipped]))
            for tier, condition, bases in (
                ("exceptional", "Quality > 20", candidates),
                ("sockets", "Sockets >= 2", top_weapons + top_armours),
                ("jewellery", "ItemLevel >= 80", equipped),
            ):
                if bases:
                    blocks.append(
                        _render_show_block(
                            "build_upgrade",
                            tier,
                            [
                                "Rarity <= Rare",
                                "Corrupted False",
                                f"BaseType == {_quote_list(bases)}",
                                condition,
                            ],
                            b_style,
                            sound_pack=sound_pack,
                            require_custom_sounds=require_custom_sounds,
                        )
                    )

            if top_weapons:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_top_weapons_ilvl81",
                        [
                            "Rarity Normal Magic Rare",
                            f"BaseType == {_quote_list(top_weapons)}",
                            "ItemLevel >= 81",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment=(
                            "PoB2 Build Priority ("
                            f"{build_context.ascendancy_name or build_context.class_name or 'Slot'}"
                            f" — {build_context.main_skill or 'Main Skill'})"
                        ),
                    )
                )
            if top_armours:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_top_armours_ilvl82",
                        [
                            "Rarity Normal Magic Rare",
                            f"BaseType == {_quote_list(top_armours)}",
                            "ItemLevel >= 82",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                    )
                )
            if w_classes:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_unid_tiered_weapons",
                        [
                            f"Class == {_quote_list(w_classes)}",
                            "Rarity Rare",
                            f"UnidentifiedItemTier >= {policy.min_unid_tier_build}",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                    )
                )
        if build_context.uncapped_resists:
            res_charm_map = {
                "fire": "Ruby Charm",
                "cold": "Sapphire Charm",
                "lightning": "Topaz Charm",
                "chaos": "Amethyst Charm",
            }
            needed_charms = [
                res_charm_map[r]
                for r in build_context.uncapped_resists
                if r in res_charm_map and res_charm_map[r] in index.basetype_to_classes
            ]
            if needed_charms:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_uncapped_resist_charms",
                        [
                            'Class == "Charms"',
                            f"BaseType == {_quote_list(needed_charms)}",
                            "ItemLevel >= 65",
                        ],
                        theme.tiers["b"],
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                    )
                )

        if (
            build_context.target_bases
            or build_context.target_uniques
            or build_context.target_crafting_items
            or build_context.stat_gaps
        ):
            from poe2brain.filters.build_profile import STAT_GAP_BASES, resolve_unique_bases

            eff_ilvl = build_context.min_ilvl if build_context.min_ilvl is not None else 81
            target_bases = gear_overrides.crafting_candidates(
                index, build_context.target_bases, min_level=eff_ilvl
            )
            profile_label = (
                build_context.ascendancy_name or build_context.class_name or "Build"
            )
            milestone_tag = (
                f"Next Milestone Diff ({build_context.milestone_label})"
                if build_context.milestone_diff_only and build_context.milestone_label
                else None
            )
            if target_bases:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "build_profile_target_bases",
                        [
                            "Rarity <= Rare",
                            f"BaseType == {_quote_list(target_bases)}",
                            f"ItemLevel >= {eff_ilvl}",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment=(
                            f"{milestone_tag} — Upgrade Bases"
                            if milestone_tag
                            else f"Build Profile Target Upgrade Bases ({profile_label})"
                        ),
                    )
                )

            unique_bases, _ = resolve_unique_bases(build_context.target_uniques, index)
            if unique_bases:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "build_profile_target_uniques",
                        [
                            "Rarity Unique",
                            f"BaseType == {_quote_list(unique_bases)}",
                        ],
                        theme.tiers["s"],
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment=(
                            f"{milestone_tag} — Target Chase Uniques"
                            if milestone_tag
                            else "Build Profile Target Chase Uniques"
                        ),
                    )
                )
                chance_bases = [
                    b for b in unique_bases if b not in gear_overrides.chancing
                ]
                if chance_bases:
                    blocks.append(
                        _render_show_block(
                            "build_upgrade",
                            "build_profile_target_chancing",
                            [
                                "Rarity Normal",
                                f"BaseType == {_quote_list(chance_bases)}",
                            ],
                            theme.tiers["chancing"],
                            sound_pack=sound_pack,
                            require_custom_sounds=require_custom_sounds,
                        )
                    )

            crafting_bases = [
                b
                for b in build_context.target_crafting_items
                if b in index.live_poe2_basetypes
                and b not in index.dormant_or_removed_basetypes
            ]
            if crafting_bases:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "build_profile_crafting_materials",
                        [f"BaseType == {_quote_list(crafting_bases)}"],
                        theme.tiers["a"],
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment=(
                            f"{milestone_tag} — Priority Omens & Crafting Currency"
                            if milestone_tag
                            else "Build Profile Priority Omens & Crafting Currency"
                        ),
                    )
                )

            stat_bases: list[str] = []
            for gap in build_context.stat_gaps:
                for base in STAT_GAP_BASES.get(gap, ()):
                    if (
                        base in index.live_poe2_basetypes
                        and base not in index.dormant_or_removed_basetypes
                        and base not in stat_bases
                    ):
                        stat_bases.append(base)
            stat_bases = gear_overrides.crafting_candidates(index, stat_bases, min_level=75)
            if stat_bases:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "build_profile_stat_gaps",
                        [
                            "Rarity <= Rare",
                            f"BaseType == {_quote_list(stat_bases)}",
                            "ItemLevel >= 75",
                        ],
                        theme.tiers["b"],
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment="Build Profile Attribute & Spirit Gap Jewellery",
                    )
                )

        asc_hay = (
            f"{build_context.ascendancy_name or ''} {' '.join(build_context.party_members)}"
        ).lower()
        if any(k in asc_hay for k in ("spirit walker", "shaman")):
            azmeri_idols = sorted(
                bt
                for bt in index.live_poe2_basetypes
                if "Idol" in bt
                and "Augment" in index.basetype_to_classes.get(bt, frozenset())
                and bt not in index.dormant_or_removed_basetypes
            )
            if azmeri_idols:
                blocks.append(
                    _render_show_block(
                        "build_upgrade",
                        "pob_azmeri_idols",
                        [
                            'Class == "Augment"',
                            f"BaseType == {_quote_list(azmeri_idols)}",
                        ],
                        b_style,
                        sound_pack=sound_pack,
                        require_custom_sounds=require_custom_sounds,
                        section_comment="Azmeri Companion & Bonded Idol Priority",
                    )
                )

    return blocks


def bucket_fungible_economy_items(
    index: FilterGamedataIndex,
    prices_ex: Mapping[str, float],
    policy: StrictnessPolicy,
    *,
    league: str,
    hide_bases: set[str] | None = None,
) -> tuple[dict[str, list[str]], int]:
    tier_buckets: dict[str, list[str]] = {
        "s_plus": [],
        "s": [],
        "a": [],
        "b": [],
        "c": [],
        "d": [],
        "hide": [],
    }
    economy_count = 0
    is_ssf_league = "ssf" in league.lower()
    k = exalted_scale(prices_ex)
    min_ex = policy.min_currency_ex * k

    for bt_name in sorted(index.live_poe2_basetypes):
        if bt_name in index.dormant_or_removed_basetypes or bt_name == "Gold":
            continue
        fcs = index.basetype_to_classes.get(bt_name, frozenset())
        if not (fcs & FUNGIBLE_FILTER_CLASSES):
            continue
        ex_val = prices_ex.get(bt_name)
        if ex_val is not None:
            economy_count += 1
        else:
            if "Vault Keys" in fcs or "Pinnacle Keys" in fcs:
                ex_val = 65.0 * k
            elif "Omen" in fcs or "Tablet" in fcs or "Breachstones" in fcs:
                ex_val = 8.0 * k
            elif "Augment" in fcs:
                ex_val = (2.5 if "Soul Core" in bt_name or "Greater" in bt_name else 0.8) * k
            else:
                tier_buckets["c"].append(bt_name)
                continue

        if (
            hide_bases
            and bt_name in hide_bases
            and not (is_ssf_league and bt_name in SSF_CORE_CURRENCIES)
        ):
            tier_buckets["hide"].append(bt_name)
        elif ex_val >= 350.0 * k:
            tier_buckets["s_plus"].append(bt_name)
        elif ex_val >= 60.0 * k:
            tier_buckets["s"].append(bt_name)
        elif ex_val >= 12.0 * k:
            tier_buckets["a"].append(bt_name)
        elif ex_val >= 2.0 * k:
            tier_buckets["b"].append(bt_name)
        elif ex_val >= max(0.35 * k, min_ex) or (is_ssf_league and bt_name in SSF_CORE_CURRENCIES):
            tier_buckets["c"].append(bt_name)
        elif ex_val >= min_ex or bt_name not in prices_ex:
            tier_buckets["d"].append(bt_name)
        else:
            tier_buckets["hide"].append(bt_name)

    return tier_buckets, economy_count


def emit_currency_sections(
    tier_buckets: Mapping[str, Sequence[str]],
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = []
    for tk in ("s_plus", "s", "a", "b", "c", "d"):
        items = tier_buckets[tk]
        if not items:
            continue
        sections.append(
            _render_show_block(
                "currency",
                tk,
                [f"BaseType == {_quote_list(items)}"],
                theme.tiers[tk],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment=f"Economy Fungibles — Tier {tk.upper()} ({len(items)} bases)",
            )
        )

    if tier_buckets["hide"]:
        sections.append(
            "\n".join(
                [
                    "# Hide below-threshold low-value currency in Endgame (shown in Campaign)",
                    "Hide # $type->currency $tier->exhide",
                    "\tAreaLevel >= 65",
                    f"\tBaseType == {_quote_list(tier_buckets['hide'])}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_unique_sections(
    unique_min_max: Mapping[str, tuple[float, float]],
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    exalted_scale: float = 1.0,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
    chase_only: bool = False,
    hide_bases: Sequence[str] = (),
) -> list[str]:
    sections: list[str] = []
    chase_ex, cheap_ex = 200.0 * exalted_scale, 50.0 * exalted_scale
    pure_chase_uniques = [
        bt for bt, (mn, mx) in unique_min_max.items() if mx >= chase_ex and mn >= cheap_ex
    ]
    multibase_jackpots = [
        bt for bt, (mn, mx) in unique_min_max.items() if mx >= chase_ex and mn < cheap_ex
    ]

    sections.append(
        _render_show_block(
            "uniques",
            "vaal_or_twice_corrupted",
            ["Rarity Unique", "TwiceCorrupted True"],
            theme.tiers["s_plus"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Uniques — Twice-Corrupted & Chase Tiering",
        )
    )
    if hide_bases:
        sections.append(
            "Hide # $type->uniques $tier->hide\n\tRarity Unique\n\tBaseType == "
            + _quote_list(hide_bases)
        )
    if pure_chase_uniques:
        sections.append(
            _render_show_block(
                "uniques",
                "s_plus",
                ["Rarity Unique", f"BaseType == {_quote_list(pure_chase_uniques)}"],
                theme.tiers["s_plus"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if multibase_jackpots:
        sections.append(
            _render_show_block(
                "uniques",
                "multispecialhigh",
                ["Rarity Unique", f"BaseType == {_quote_list(multibase_jackpots)}"],
                theme.tiers["s"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment="Multi-Base Boss/Chase Unique Check (never hide shared base!)",
            )
        )
    if chase_only:
        return sections
    sections.append(
        _render_show_block(
            "uniques",
            "any_unique",
            ["Rarity Unique"],
            theme.tiers[policy.generic_unique_tier],
            sound_pack=sound_pack if policy.generic_unique_tier != "d" else None,
            require_custom_sounds=require_custom_sounds,
        )
    )
    return sections


def emit_waystone_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "waystones",
            "waystone_t15_t16",
            ['Class == "Waystones"', "WaystoneTier >= 15"],
            theme.tiers["waystone_high"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Atlas Waystones (T15+ Pinnacle Sustain & Progression)",
        )
    ]
    if policy.min_endgame_waystone_tier < 15:
        sections.append(
            _render_show_block(
                "waystones",
                "waystone_prog",
                [
                    'Class == "Waystones"',
                    f"WaystoneTier >= {policy.min_endgame_waystone_tier}",
                    "WaystoneTier <= 14",
                ],
                theme.tiers["waystone_prog"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if policy.min_endgame_waystone_tier > 1:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->waystones $tier->exhide",
                    '\tClass == "Waystones"',
                    "\tAreaLevel >= 78",
                    f"\tWaystoneTier < {policy.min_endgame_waystone_tier}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_gem_sections(
    strict_tier: StrictnessTier,
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "gems",
            "level_20_gems",
            [
                'Class == "Uncut Skill Gems" "Uncut Spirit Gems" "Skill Gems" "Support Gems"',
                "GemLevel >= 20",
            ],
            theme.tiers["s"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Uncut Skill/Spirit Gems (Lv20 S-Tier, Lv19 A-Tier) & Support Gems",
        ),
        _render_show_block(
            "gems",
            "level_19_uncut",
            [
                'Class == "Uncut Skill Gems" "Uncut Spirit Gems"',
                "ItemLevel == 19",
            ],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        ),
    ]
    if policy.min_uncut_gem_level < 19:
        sections.append(
            _render_show_block(
                "gems",
                "uncut_progression",
                [
                    'Class == "Uncut Skill Gems" "Uncut Spirit Gems"',
                    f"ItemLevel >= {policy.min_uncut_gem_level}",
                    "ItemLevel <= 18",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    if strict_tier in (
        StrictnessTier.VERY_STRICT,
        StrictnessTier.UBER_STRICT,
        StrictnessTier.UBER_PLUS_STRICT,
    ):
        sections.append(
            _render_show_block(
                "gems",
                "uncut_support_top",
                ['Class == "Uncut Support Gems"', "ItemLevel >= 4"],
                theme.tiers["c"],
            )
        )
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gems $tier->uncut_support_low",
                    '\tClass == "Uncut Support Gems"',
                    "\tAreaLevel >= 72",
                    "\tItemLevel < 4",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    else:
        sections.append(
            _render_show_block(
                "gems",
                "uncut_support",
                ['Class == "Uncut Support Gems"'],
                theme.tiers["c"],
            )
        )
    if policy.min_uncut_gem_level > 1:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gems $tier->uncut_low",
                    '\tClass == "Uncut Skill Gems" "Uncut Spirit Gems"',
                    "\tAreaLevel >= 70",
                    f"\tItemLevel < {policy.min_uncut_gem_level}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    return sections


def emit_jewels_and_crafting_sections(
    index: FilterGamedataIndex,
    strict_tier: StrictnessTier,
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    gear_overrides: GearOverrides = NO_GEAR_OVERRIDES,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "jewels_relics",
            "endgame",
            ['Class == "Jewels" "Relics" "Expedition Logbook"'],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Jewels, Sanctum Relics & Logbooks",
        )
    ]

    live_chancing = gear_overrides.crafting_candidates(index, CHANCING_BASES_055, normal_only=True)
    if live_chancing and strict_tier not in (
        StrictnessTier.UBER_STRICT,
        StrictnessTier.UBER_PLUS_STRICT,
    ):
        sections.append(
            _render_show_block(
                "chancing",
                "chance_bases",
                ["Rarity Normal", f"BaseType == {_quote_list(live_chancing)}"],
                theme.tiers["chancing"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment="Orb of Chance Jackpot White Bases",
            )
        )

    sections.append(
        _render_show_block(
            "exceptional_gear",
            "over_quality_21",
            ["Quality >= 21", "Rarity Normal Magic Rare"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment=(
                "Exceptional Over-Quality (21%+), Over-Socket (3+), Fractured & Tiered Gear"
            ),
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "over_sockets_3",
            ["Sockets >= 3", "Rarity Normal Magic Rare"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "fractured",
            ["FracturedItem True"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    sections.append(
        _render_show_block(
            "exceptional_gear",
            "unid_tier_high",
            ["Rarity Rare", f"UnidentifiedItemTier >= {max(4, policy.min_unid_tier_generic)}"],
            theme.tiers["a"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
        )
    )
    if policy.min_unid_tier_generic < 4:
        sections.append(
            _render_show_block(
                "exceptional_gear",
                "unid_tier_mid",
                [
                    "Rarity Rare",
                    f"UnidentifiedItemTier >= {policy.min_unid_tier_generic}",
                    "UnidentifiedItemTier <= 3",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )

    jewel_ilvl = (
        82 if strict_tier in (StrictnessTier.UBER_STRICT, StrictnessTier.UBER_PLUS_STRICT) else 81
    )
    live_jewellery = gear_overrides.crafting_candidates(
        index, ENDGAME_JEWELLERY_BASES_055, jewel_ilvl
    )
    if live_jewellery:
        sections.append(
            _render_show_block(
                "crafting_bases",
                "jewellery_ilvl81",
                [
                    "Rarity Normal Magic Rare",
                    f"BaseType == {_quote_list(live_jewellery)}",
                    f"ItemLevel >= {jewel_ilvl}",
                ],
                theme.tiers["b"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
                section_comment=(
                    f"High-ilvl Endgame Jewellery & Meta Crafting Bases (ilvl {jewel_ilvl}+)"
                ),
            )
        )

    live_meta_weapons = gear_overrides.crafting_candidates(index, META_CRAFTING_BASES_055, 82)
    if live_meta_weapons and strict_tier not in (
        StrictnessTier.UBER_STRICT,
        StrictnessTier.UBER_PLUS_STRICT,
    ):
        sections.append(
            _render_show_block(
                "crafting_bases",
                "meta_weapons_ilvl82",
                [
                    "Rarity Normal Magic Rare",
                    f"BaseType == {_quote_list(live_meta_weapons)}",
                    "ItemLevel >= 82",
                ],
                theme.tiers["b"],
            )
        )

    live_ult_flasks = [b for b in ULTIMATE_FLASKS_055 if b in index.live_poe2_basetypes]
    if live_ult_flasks and policy.show_routine_salvage:
        sections.append(
            _render_show_block(
                "flasks",
                "ultimate_quality",
                [
                    f"BaseType == {_quote_list(live_ult_flasks)}",
                    "Quality >= 15",
                ],
                theme.tiers["c"],
                section_comment="Quality Ultimate Flasks & Routine Salvage (Strict and below)",
            )
        )
    if policy.show_routine_salvage:
        sections.append(
            _render_show_block(
                "salvage",
                "multi_sockets",
                ["Sockets >= 2", "Rarity Normal Magic Rare"],
                theme.tiers["c"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
        sections.append(
            _render_show_block(
                "salvage",
                "high_quality",
                ["Quality >= 15", "Rarity Normal Magic Rare"],
                theme.tiers["c"],
                sound_pack=sound_pack,
                require_custom_sounds=require_custom_sounds,
            )
        )
    return sections


def emit_gold_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "gold",
            "gold_high",
            ['BaseType == "Gold"', "StackSize >= 1500"],
            theme.tiers["gold_high"],
            sound_pack=sound_pack,
            require_custom_sounds=require_custom_sounds,
            section_comment="Gold Piles",
        )
    ]
    if policy.min_gold_stack_endgame > 1:
        if policy.min_gold_stack_endgame < 1500:
            sections.append(
                _render_show_block(
                    "gold",
                    "gold_mid",
                    [
                        'BaseType == "Gold"',
                        f"StackSize >= {policy.min_gold_stack_endgame}",
                        "StackSize < 1500",
                    ],
                    theme.tiers["gold_low"],
                )
            )
        sections.append(
            "\n".join(
                [
                    "Hide # $type->gold $tier->dust",
                    '\tBaseType == "Gold"',
                    "\tAreaLevel >= 68",
                    f"\tStackSize < {policy.min_gold_stack_endgame}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    else:
        sections.append(
            _render_show_block(
                "gold",
                "gold_low",
                ['BaseType == "Gold"', "StackSize < 1500"],
                theme.tiers["gold_low"],
            )
        )
    return sections


def emit_safety_and_hide_sections(
    policy: StrictnessPolicy,
    theme: VisualThemeSpec,
    *,
    hidden_classes: frozenset[str] = frozenset(),
) -> list[str]:
    sections: list[str] = [
        _render_show_block(
            "quest",
            "safety",
            ['Class == "Quest Items" "Instance Local Items"'],
            theme.tiers["a"],
            section_comment="Quest & Instance Items (Never Hide)",
        )
    ]

    gear_classes = (
        WEAPON_FILTER_CLASSES | OFFHAND_FILTER_CLASSES | set(ARMOUR_FILTER_CLASSES)
    ) - hidden_classes
    if gear_classes and policy.hide_endgame_untiered_rares:
        sections.append(
            "\n".join(
                [
                    "# Endgame Clutter Filter — Hide Untiered Rares & Normal/Magic Bases",
                    "Hide # $type->hidelayer $tier->raresendgame",
                    "\tAreaLevel >= 68",
                    "\tRarity Rare",
                    f"\tClass == {_quote_list(gear_classes)}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    if gear_classes and policy.hide_endgame_normal_magic_gear:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->hidelayer $tier->normalmagicendgame",
                    "\tAreaLevel >= 65",
                    "\tRarity Normal Magic",
                    f"\tClass == {_quote_list(gear_classes)}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    if policy.hide_endgame_trash_flasks_jewellery:
        sections.append(
            "\n".join(
                [
                    "# Hide non-priority endgame Flasks, Charms & low Normal/Magic Jewellery",
                    "Hide # $type->hidelayer $tier->flasks_charms_endgame",
                    "\tAreaLevel >= 68",
                    '\tClass == "Life Flasks" "Mana Flasks" "Charms"',
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )
    jewellery = " ".join(f'"{c}"' for c in ("Rings", "Amulets", "Belts") if c not in hidden_classes)
    if jewellery and policy.hide_endgame_trash_flasks_jewellery:
        sections.append(
            "\n".join(
                [
                    "Hide # $type->hidelayer $tier->jewellery_normal_magic_endgame",
                    "\tAreaLevel >= 68",
                    "\tRarity Normal Magic",
                    f"\tClass == {jewellery}",
                    "\tSetFontSize 18",
                    "\tDisableDropSound True",
                ]
            )
        )

    sections.append(
        _render_show_block(
            "safety_fallback",
            "anyremaining",
            [],
            theme.tiers["d"],
            section_comment="Campaign & Unknown New-Item Safety Fallback",
        )
    )
    return sections
