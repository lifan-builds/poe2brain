# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic PoE2 `.filter` loot drop simulator (FilterBlade "Simulate Drop" parity)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from poe2brain.config import POE2_PATCH
from poe2brain.filters.grammar import (
    POE2_VALID_ACTIONS,
    POE2_VALID_CONDITIONS,
    RARITY_ORDINAL,
    FilterGamedataIndex,
    ParsedFilter,
    ParsedFilterBlock,
    ParsedStatement,
    get_filter_gamedata_index,
    parse_filter_text,
    to_filter_class,
)
from poe2brain.models.filters import (
    BeamSpec,
    FilterCascadeStep,
    FilterSimulationBatchResult,
    FilterSimulationResult,
    MinimapIconSpec,
    RgbaColor,
    SimulatedDropItem,
    SimulatedSoundSpec,
)

_SECTION_BRACKET_RE = re.compile(r"#\s*\[\[\d+\]\]\s*(.+)")
_WAYPOINT_RE = re.compile(r'#\s*!!\s*Waypoint\s+[^:]+:\s*"([^"]+)"')
_FULL_META_TYPE_RE = re.compile(r"\$type->([A-Za-z0-9_.>-]+)")
_WAYSTONE_TIER_RE = re.compile(r"Waystone\s*\(Tier\s*(\d+)\)", re.IGNORECASE)
_UNCUT_GEM_LVL_RE = re.compile(
    r"(Uncut\s+(?:Skill|Spirit|Support)\s+Gem)\s*\(Level\s*(\d+)\)", re.IGNORECASE
)

_DEFAULT_CLASS_DIMENSIONS: dict[str, tuple[int, int]] = {
    "Amulets": (1, 1),
    "Rings": (1, 1),
    "Jewels": (1, 1),
    "Abyss Jewels": (1, 1),
    "Belts": (2, 1),
    "Charms": (1, 2),
    "Life Flasks": (1, 2),
    "Mana Flasks": (1, 2),
    "Gloves": (2, 2),
    "Boots": (2, 2),
    "Helmets": (2, 2),
    "Bucklers": (2, 2),
    "Foci": (2, 2),
    "Body Armours": (2, 3),
    "Shields": (2, 3),
    "Tower Shields": (2, 4),
    "Crest Shields": (2, 3),
    "Targes": (2, 2),
    "Round Shields": (2, 2),  # soft alias for official 1.0 Targes
    "Quivers": (2, 3),
    "Bows": (2, 4),
    "Crossbows": (2, 4),
    "Staves": (2, 4),
    "Quarterstaves": (2, 4),
    "Two Hand Swords": (2, 4),
    "Two Hand Axes": (2, 4),
    "Two Hand Maces": (2, 4),
    "Spears": (2, 4),
    "Wands": (1, 3),
    "Sceptres": (2, 3),
    "One Hand Swords": (2, 3),
    "One Hand Axes": (2, 3),
    "One Hand Maces": (2, 3),
    "Daggers": (1, 3),
    "Claws": (2, 2),
    "Flails": (2, 3),
    "Talismans": (1, 1),
    "Traps": (2, 2),
    "Stackable Currency": (1, 1),
    "Currency": (1, 1),
    "Omen": (1, 1),
    "Augment": (1, 1),
    "Waystones": (1, 1),
    "Tablet": (1, 1),
    "Map Fragments": (1, 1),
    "Pinnacle Keys": (1, 1),
    "Vault Keys": (1, 1),
    "Breachstones": (1, 1),
    "Trial Coins": (1, 1),
    "Inscribed Ultimatum": (1, 1),
    "Uncut Skill Gems": (1, 1),
    "Uncut Spirit Gems": (1, 1),
    "Uncut Support Gems": (1, 1),
    "Skill Gems": (1, 1),
    "Support Gems": (1, 1),
}

_RARITY_ALIAS_MAP: dict[str, Literal["Normal", "Magic", "Rare", "Unique"]] = {
    "normal": "Normal",
    "white": "Normal",
    "currency": "Normal",
    "gem": "Normal",
    "quest": "Normal",
    "magic": "Magic",
    "blue": "Magic",
    "rare": "Rare",
    "yellow": "Rare",
    "unique": "Unique",
    "orange": "Unique",
}

_UNCUT_CLASS_MAP: dict[str, str] = {
    "uncut skill gem": "Uncut Skill Gems",
    "uncut spirit gem": "Uncut Spirit Gems",
    "uncut support gem": "Uncut Support Gems",
}


def normalize_rarity(raw: str | None) -> Literal["Normal", "Magic", "Rare", "Unique"]:
    if not raw or not raw.strip():
        return "Normal"
    key = raw.strip().lower()
    if key in _RARITY_ALIAS_MAP:
        return _RARITY_ALIAS_MAP[key]
    raise ValueError(f"Unsupported rarity {raw!r} (expected Normal, Magic, Rare, or Unique).")


def _normalize_filter_class(raw: str | None, index: FilterGamedataIndex) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    mapped = to_filter_class(cleaned, index)
    if mapped:
        return mapped
    low = cleaned.lower()
    for fc in index.valid_filter_classes:
        if fc.lower() == low:
            return fc
    for k, v in index.internal_only_class_ids.items():
        if k.lower() == low:
            return v
    return cleaned


def _canonicalize_base_type(raw: str, index: FilterGamedataIndex) -> str:
    cleaned = raw.strip()
    if cleaned in index.basetype_to_classes:
        return cleaned
    low = cleaned.lower()
    for bt in index.basetype_to_classes:
        if bt.lower() == low:
            return bt
    return cleaned


def resolve_drop_item(
    item: SimulatedDropItem,
    *,
    index: FilterGamedataIndex | None = None,
    explicit_item_level: bool = True,
) -> SimulatedDropItem:
    """Enrich a `SimulatedDropItem` with canonical PoE2 class, drop level, tier, and grid size."""
    idx = index or get_filter_gamedata_index()
    base = _canonicalize_base_type(item.base_type, idx)
    item_class = _normalize_filter_class(item.item_class, idx)
    waystone_tier = item.waystone_tier
    gem_level = item.gem_level
    item_level = item.item_level

    # Waystone normalization: "Waystone" + tier=15 <-> "Waystone (Tier 15)"
    m_ws = _WAYSTONE_TIER_RE.search(base)
    if m_ws:
        if waystone_tier is None:
            waystone_tier = int(m_ws.group(1))
        if item_class is None:
            item_class = "Waystones"
    elif waystone_tier is not None and base.lower() in ("waystone", "waystones"):
        base = f"Waystone (Tier {waystone_tier})"
        if item_class is None:
            item_class = "Waystones"

    # Uncut gem normalization: "Uncut Skill Gem" + gem_level=20 <-> "Uncut Skill Gem (Level 20)"
    m_gem = _UNCUT_GEM_LVL_RE.match(base)
    if m_gem:
        prefix_low = m_gem.group(1).lower()
        parsed_lvl = int(m_gem.group(2))
        if gem_level is None:
            gem_level = parsed_lvl
        if item_class is None:
            item_class = _UNCUT_CLASS_MAP.get(prefix_low)
        if not explicit_item_level:
            item_level = gem_level
    elif base.lower() in _UNCUT_CLASS_MAP:
        if item_class is None:
            item_class = _UNCUT_CLASS_MAP[base.lower()]
        eff_gem_lvl = gem_level if gem_level is not None else item_level
        if eff_gem_lvl is not None:
            gem_level = eff_gem_lvl
            base = f"{base.title()} (Level {eff_gem_lvl})"
            if not explicit_item_level:
                item_level = eff_gem_lvl

    if item_class is None:
        classes = idx.basetype_to_classes.get(base)
        if classes:
            item_class = sorted(classes)[0]
        elif waystone_tier is not None:
            item_class = "Waystones"

    # Sync item_level for uncut gems when gem_level was set and item_level wasn't explicitly set
    if (
        item_class in ("Uncut Skill Gems", "Uncut Spirit Gems", "Uncut Support Gems")
        and gem_level is not None
        and not explicit_item_level
    ):
        item_level = gem_level
    elif (
        item_class in ("Uncut Skill Gems", "Uncut Spirit Gems", "Uncut Support Gems")
        and gem_level is None
    ):
        gem_level = item_level

    drop_level = item.drop_level
    if drop_level is None:
        drop_level = idx.basetype_drop_levels.get(base, 1)

    width = item.width
    height = item.height
    if (width is None or height is None) and item_class in _DEFAULT_CLASS_DIMENSIONS:
        def_w, def_h = _DEFAULT_CLASS_DIMENSIONS[item_class]
        width = def_w if width is None else width
        height = def_h if height is None else height

    return item.model_copy(
        update={
            "base_type": base,
            "item_class": item_class,
            "item_level": item_level,
            "drop_level": drop_level,
            "waystone_tier": waystone_tier,
            "gem_level": gem_level,
            "width": width,
            "height": height,
        }
    )


def get_preset_items(
    preset: str = "standard",
    *,
    area_level: int = 80,
    index: FilterGamedataIndex | None = None,
) -> list[SimulatedDropItem]:
    """Return a deterministic list of realistic PoE2 drops for a named preset."""
    norm = preset.strip().lower().replace("-", "_")
    if norm != "standard":
        raise ValueError(f"Unsupported simulation preset {preset!r} (expected 'standard').")

    raw_items = [
        SimulatedDropItem(
            label="Divine Orb",
            base_type="Divine Orb",
            item_class="Stackable Currency",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            stack_size=1,
        ),
        SimulatedDropItem(
            label="Exalted Orb",
            base_type="Exalted Orb",
            item_class="Stackable Currency",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            stack_size=1,
        ),
        SimulatedDropItem(
            label="Scroll of Wisdom",
            base_type="Scroll of Wisdom",
            item_class="Stackable Currency",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            stack_size=1,
        ),
        SimulatedDropItem(
            label="ilvl 82 Zealot Bow",
            base_type="Zealot Bow",
            item_class="Bows",
            rarity="Rare",
            item_level=82,
            area_level=area_level,
        ),
        SimulatedDropItem(
            label="T15 Waystone",
            base_type="Waystone (Tier 15)",
            item_class="Waystones",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            waystone_tier=15,
        ),
        SimulatedDropItem(
            label="Omen of Whittling",
            base_type="Omen of Whittling",
            item_class="Omen",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            stack_size=1,
        ),
        SimulatedDropItem(
            label="Greater Iron Rune",
            base_type="Greater Iron Rune",
            item_class="Augment",
            rarity="Normal",
            item_level=area_level,
            area_level=area_level,
            stack_size=1,
        ),
        SimulatedDropItem(
            label="Uncut Skill Gem Lv 20",
            base_type="Uncut Skill Gem (Level 20)",
            item_class="Uncut Skill Gems",
            rarity="Normal",
            item_level=20,
            area_level=area_level,
            gem_level=20,
        ),
    ]
    return [resolve_drop_item(it, index=index, explicit_item_level=True) for it in raw_items]


def drop_item_from_clipboard(
    raw_text: str,
    *,
    area_level: int | None = None,
    index: FilterGamedataIndex | None = None,
) -> SimulatedDropItem:
    """Convert PoE2 `Ctrl+C` clipboard item text into a `SimulatedDropItem`."""
    from poe2brain.models.items import (
        ModDomain,
        extract_stack_size,
    )
    from poe2brain.models.items import (
        parse_clipboard_item_basic as parse_clipboard_item,
    )

    parsed = parse_clipboard_item(raw_text)
    stack_sz, _ = extract_stack_size(raw_text)
    rarity = normalize_rarity(parsed.rarity.value)
    eff_ilvl = parsed.item_level if parsed.item_level is not None else (parsed.gem_level or 80)
    eff_area = area_level if area_level is not None else (parsed.area_level or eff_ilvl)

    explicit_mods: list[str] = []
    enchantments: list[str] = []
    has_implicit = False
    for mod in parsed.mods:
        if mod.domain == ModDomain.ENCHANT:
            if mod.raw_text:
                enchantments.append(mod.raw_text)
        elif mod.domain == ModDomain.IMPLICIT:
            has_implicit = True
        elif mod.domain in (
            ModDomain.EXPLICIT,
            ModDomain.FRACTURED,
            ModDomain.DESECRATED,
            ModDomain.CRAFTED,
            ModDomain.CORRUPTED,
        ):
            if mod.affix_name:
                explicit_mods.append(mod.affix_name)
            elif mod.raw_text:
                explicit_mods.append(mod.raw_text)

    raw_item = SimulatedDropItem(
        label=parsed.name or parsed.base_type,
        base_type=parsed.base_type,
        item_class=parsed.item_class,
        rarity=rarity,
        item_level=eff_ilvl,
        area_level=eff_area,
        quality=parsed.quality,
        stack_size=max(1, stack_sz),
        waystone_tier=parsed.waystone_tier,
        gem_level=parsed.gem_level,
        unidentified_item_tier=parsed.unidentified_tier,
        sockets=parsed.rune_sockets,
        base_armour=parsed.armour or 0,
        base_evasion=parsed.evasion or 0,
        base_energy_shield=parsed.energy_shield or 0,
        base_ward=parsed.ward or 0,
        corrupted=parsed.corrupted,
        twice_corrupted=parsed.twice_corrupted,
        mirrored=parsed.mirrored,
        identified=parsed.identified,
        fractured_item=parsed.fractured,
        any_enchantment=bool(enchantments),
        has_implicit_mod=has_implicit,
        explicit_mods=explicit_mods,
        enchantments=enchantments,
    )
    return resolve_drop_item(
        raw_item,
        index=index,
        explicit_item_level=parsed.item_level is not None,
    )


def _compare_numeric(lhs: int, op: str | None, rhs: int) -> bool:
    norm = op or "=="
    if norm in ("=", "=="):
        return lhs == rhs
    if norm in ("!=", "!"):
        return lhs != rhs
    if norm == "<":
        return lhs < rhs
    if norm == "<=":
        return lhs <= rhs
    if norm == ">":
        return lhs > rhs
    if norm == ">=":
        return lhs >= rhs
    return False


def _match_string_list(item_val: str | None, op: str | None, patterns: Sequence[str]) -> bool:
    if item_val is None or not patterns:
        return False
    is_exact = op in ("==", "=")
    is_negated = op in ("!=", "!")
    if is_exact:
        hit = any(item_val == pat for pat in patterns)
    elif is_negated:
        hit = not any(item_val == pat for pat in patterns)
    else:
        hit = any(pat in item_val for pat in patterns)
    return hit


def _match_rarity(item_rarity: str, op: str | None, values: Sequence[str]) -> bool:
    if not values:
        return False
    item_ord = RARITY_ORDINAL.get(item_rarity)
    if item_ord is None:
        return False
    norm = op or "=="
    if norm in ("=", "=="):
        return any(item_rarity == v for v in values)
    if norm in ("!=", "!"):
        return all(item_rarity != v for v in values)
    target_ord = RARITY_ORDINAL.get(values[0])
    if target_ord is None:
        return False
    return _compare_numeric(item_ord, norm, target_ord)


def _match_explicit_mod(
    explicit_mods: Sequence[str], op: str | None, values: Sequence[str]
) -> bool:
    if not values:
        return False
    if op is not None and values[0].isdigit():
        target_count = int(values[0])
        patterns = values[1:]
        if not patterns:
            return _compare_numeric(len(explicit_mods), op, target_count)
        matched_count = sum(
            1
            for mod in explicit_mods
            if any(pat.lower() in mod.lower() for pat in patterns)
        )
        return _compare_numeric(matched_count, op, target_count)

    is_exact = op in ("==", "=")
    is_negated = op in ("!=", "!")
    if is_exact:
        hit = any(mod.lower() == pat.lower() for mod in explicit_mods for pat in values)
    else:
        hit = any(pat.lower() in mod.lower() for mod in explicit_mods for pat in values)
    return (not hit) if is_negated else hit


def _evaluate_condition(st: ParsedStatement, item: SimulatedDropItem) -> bool:
    kw = st.keyword
    if kw == "Class":
        return _match_string_list(item.item_class, st.operator, st.values)
    if kw == "BaseType":
        return _match_string_list(item.base_type, st.operator, st.values)
    if kw == "HasEnchantment":
        if not item.enchantments:
            return st.operator in ("!=", "!")
        return any(
            _match_string_list(ench, st.operator, st.values) for ench in item.enchantments
        )
    if kw == "Rarity":
        return _match_rarity(item.rarity, st.operator, st.values)
    if kw == "HasExplicitMod":
        return _match_explicit_mod(item.explicit_mods, st.operator, st.values)

    spec = POE2_VALID_CONDITIONS.get(kw)
    if spec is None:
        return False

    if spec.kind == "boolean":
        expected = True if (not st.values or st.values[0].lower() == "true") else False
        bool_map: dict[str, bool] = {
            "Corrupted": item.corrupted,
            "TwiceCorrupted": item.twice_corrupted,
            "Mirrored": item.mirrored,
            "Identified": item.identified,
            "FracturedItem": item.fractured_item,
            "AnyEnchantment": item.any_enchantment,
            "AlwaysShow": item.always_show,
            "HasVaalUniqueMod": item.has_vaal_unique_mod,
            "IsVaalUnique": item.is_vaal_unique,
            "HasImplicitMod": item.has_implicit_mod,
        }
        return bool_map.get(kw, False) is expected

    if spec.kind == "number":
        if not st.values:
            return False
        try:
            rhs = int(st.values[0])
        except ValueError:
            return False
        num_map: dict[str, int | None] = {
            "ItemLevel": item.item_level,
            "AreaLevel": item.area_level,
            "DropLevel": item.drop_level,
            "WaystoneTier": item.waystone_tier,
            "UnidentifiedItemTier": item.unidentified_item_tier,
            "Sockets": item.sockets,
            "Quality": item.quality,
            "StackSize": item.stack_size,
            "GemLevel": item.gem_level,
            "Width": item.width,
            "Height": item.height,
            "BaseArmour": item.base_armour,
            "BaseEvasion": item.base_evasion,
            "BaseEnergyShield": item.base_energy_shield,
            "BaseWard": item.base_ward,
            "BaseDefencePercentile": item.base_defence_percentile,
            "CorruptedMods": item.corrupted_mods,
        }
        lhs = num_map.get(kw)
        if lhs is None:
            return False
        return _compare_numeric(lhs, st.operator, rhs)

    return False


@dataclass(slots=True)
class _StyleAccumulator:
    font_size: int | None = None
    text_color: RgbaColor | None = None
    border_color: RgbaColor | None = None
    background_color: RgbaColor | None = None
    beam: BeamSpec | None = None
    minimap_icon: MinimapIconSpec | None = None
    builtin_sound: SimulatedSoundSpec | None = None
    custom_sound: SimulatedSoundSpec | None = None
    disable_drop_sound: bool | None = None

    def apply(self, st: ParsedStatement) -> None:
        kw = st.keyword
        vals = st.values
        if kw == "SetFontSize" and vals and vals[0].lstrip("-").isdigit():
            self.font_size = int(vals[0])
        elif kw in ("SetTextColor", "SetBorderColor", "SetBackgroundColor"):
            if len(vals) in (3, 4) and all(v.lstrip("-").isdigit() for v in vals):
                rgba = RgbaColor(
                    r=max(0, min(255, int(vals[0]))),
                    g=max(0, min(255, int(vals[1]))),
                    b=max(0, min(255, int(vals[2]))),
                    a=max(0, min(255, int(vals[3]))) if len(vals) == 4 else 255,
                )
                if kw == "SetTextColor":
                    self.text_color = rgba
                elif kw == "SetBorderColor":
                    self.border_color = rgba
                else:
                    self.background_color = rgba
        elif kw == "PlayEffect" and vals:
            if vals[0] == "None":
                self.beam = None
            else:
                self.beam = BeamSpec(
                    color=vals[0],
                    temp=(len(vals) >= 2 and vals[1] == "Temp"),
                )
        elif kw == "MinimapIcon" and vals and vals[0].lstrip("-").isdigit():
            sz = int(vals[0])
            if sz == -1:
                self.minimap_icon = None
            elif len(vals) >= 3:
                self.minimap_icon = MinimapIconSpec(size=sz, color=vals[1], shape=vals[2])
        elif kw in ("PlayAlertSound", "PlayAlertSoundPositional") and vals:
            if vals[0] == "None":
                self.builtin_sound = None
            else:
                vol = int(vals[1]) if (len(vals) >= 2 and vals[1].lstrip("-").isdigit()) else 300
                self.builtin_sound = SimulatedSoundSpec(
                    kind="builtin_positional" if kw == "PlayAlertSoundPositional" else "builtin",
                    sound=vals[0],
                    volume=vol,
                )
        elif kw in ("CustomAlertSound", "CustomAlertSoundOptional") and vals:
            if vals[0] == "None":
                self.custom_sound = None
            else:
                vol = int(vals[1]) if (len(vals) >= 2 and vals[1].lstrip("-").isdigit()) else 300
                self.custom_sound = SimulatedSoundSpec(
                    kind="custom_optional" if kw == "CustomAlertSoundOptional" else "custom",
                    sound=vals[0],
                    volume=vol,
                )
        elif kw == "DisableDropSound":
            self.disable_drop_sound = not vals or vals[0].lower() != "false"
        elif kw == "EnableDropSound":
            self.disable_drop_sound = False


def _extract_block_sections(blocks: Sequence[ParsedFilterBlock]) -> list[str | None]:
    """Track human-readable section headers across parsed blocks."""
    sections: list[str | None] = []
    current_major: str | None = None
    for blk in blocks:
        block_specific: str | None = None
        for raw_cmt in blk.leading_comments:
            m_sec = _SECTION_BRACKET_RE.match(raw_cmt.strip())
            if m_sec:
                current_major = m_sec.group(1).strip()
                continue
            m_wp = _WAYPOINT_RE.match(raw_cmt.strip())
            if m_wp:
                block_specific = m_wp.group(1).strip()
                continue
            cleaned = raw_cmt.lstrip("#").strip()
            if (
                cleaned
                and not cleaned.startswith(("=", "-", "Show", "Hide", "Minimal", "!"))
                and not cleaned.startswith("\t")
            ):
                block_specific = cleaned
        sections.append(block_specific or current_major or blk.meta_type)
    return sections


def _extract_full_meta_type(blk: ParsedFilterBlock) -> str | None:
    if blk.header_comment:
        m = _FULL_META_TYPE_RE.search(blk.header_comment)
        if m:
            return m.group(1)
    return blk.meta_type


class FilterSimulator:
    """Deterministic PoE2 `.filter` evaluator with full `Continue` cascade tracing."""

    def __init__(
        self,
        parsed: ParsedFilter,
        *,
        index: FilterGamedataIndex | None = None,
    ) -> None:
        self.parsed = parsed
        self.index = index or get_filter_gamedata_index()
        self._block_sections = _extract_block_sections(parsed.blocks)

    @classmethod
    def from_text(
        cls,
        filter_text: str,
        *,
        index: FilterGamedataIndex | None = None,
    ) -> FilterSimulator:
        return cls(parse_filter_text(filter_text), index=index)

    def evaluate(
        self,
        item: SimulatedDropItem,
        *,
        resolve: bool = True,
        explicit_item_level: bool = True,
    ) -> FilterSimulationResult:
        drop = (
            resolve_drop_item(item, index=self.index, explicit_item_level=explicit_item_level)
            if resolve
            else item
        )
        style = _StyleAccumulator()
        trace: list[FilterCascadeStep] = []

        for idx_b, blk in enumerate(self.parsed.blocks):
            cond_stmts = [st for st in blk.statements if st.keyword in POE2_VALID_CONDITIONS]
            act_stmts = [st for st in blk.statements if st.keyword in POE2_VALID_ACTIONS]

            if not all(_evaluate_condition(st, drop) for st in cond_stmts):
                continue

            has_continue = any(st.keyword == "Continue" for st in act_stmts)
            applied_actions: list[str] = []
            for st in act_stmts:
                if st.keyword == "Continue":
                    continue
                style.apply(st)
                applied_actions.append(st.raw_code)

            vis: Literal["Show", "Hide", "Minimal"] = (
                blk.visibility if blk.visibility in ("Show", "Hide", "Minimal") else "Show"
            )
            step = FilterCascadeStep(
                block_index=blk.block_index,
                rule_line=blk.line,
                visibility=vis,
                continued=has_continue,
                rule_comment=blk.header_comment,
                section=self._block_sections[idx_b],
                meta_type=_extract_full_meta_type(blk),
                meta_tier=blk.meta_tier,
                matched_conditions=[st.raw_code for st in cond_stmts],
                applied_actions=applied_actions,
            )
            trace.append(step)

            if not has_continue:
                return self._build_result(drop, step, style, trace, matched=True)

        if trace:
            return self._build_result(drop, trace[-1], style, trace, matched=True)

        return FilterSimulationResult(
            item=drop,
            matched=False,
            action="Show",
            cascade_trace=[],
        )

    def evaluate_many(
        self,
        items: Sequence[SimulatedDropItem],
        *,
        source: str | None = None,
        preset: str | None = None,
        resolve: bool = True,
    ) -> FilterSimulationBatchResult:
        return FilterSimulationBatchResult(
            patch=POE2_PATCH,
            source=source,
            preset=preset,
            total_blocks=len(self.parsed.blocks),
            results=[self.evaluate(it, resolve=resolve) for it in items],
        )

    @staticmethod
    def _build_result(
        item: SimulatedDropItem,
        final_step: FilterCascadeStep,
        style: _StyleAccumulator,
        trace: list[FilterCascadeStep],
        *,
        matched: bool,
    ) -> FilterSimulationResult:
        primary_sound = style.builtin_sound or style.custom_sound
        return FilterSimulationResult(
            item=item,
            matched=matched,
            action=final_step.visibility,
            rule_line=final_step.rule_line,
            block_index=final_step.block_index,
            rule_comment=final_step.rule_comment,
            section=final_step.section,
            meta_type=final_step.meta_type,
            meta_tier=final_step.meta_tier,
            matched_conditions=final_step.matched_conditions,
            font_size=style.font_size,
            text_color=style.text_color,
            border_color=style.border_color,
            background_color=style.background_color,
            beam=style.beam,
            minimap_icon=style.minimap_icon,
            sound=primary_sound,
            custom_sound=style.custom_sound,
            disable_drop_sound=style.disable_drop_sound,
            cascade_trace=trace,
        )


def simulate_drop(
    filter_text: str,
    item: SimulatedDropItem,
    *,
    index: FilterGamedataIndex | None = None,
    explicit_item_level: bool = True,
) -> FilterSimulationResult:
    """Convenience single-drop evaluation against `.filter` text."""
    return FilterSimulator.from_text(filter_text, index=index).evaluate(
        item, explicit_item_level=explicit_item_level
    )


def simulate_preset(
    filter_text: str,
    preset: str = "standard",
    *,
    area_level: int = 80,
    source: str | None = None,
    index: FilterGamedataIndex | None = None,
) -> FilterSimulationBatchResult:
    """Convenience preset batch evaluation against `.filter` text."""
    idx = index or get_filter_gamedata_index()
    items = get_preset_items(preset, area_level=area_level, index=idx)
    return FilterSimulator.from_text(filter_text, index=idx).evaluate_many(
        items, source=source, preset=preset, resolve=False
    )
