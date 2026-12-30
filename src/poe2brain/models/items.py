# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import AliasChoices, Field, field_validator, model_validator

from poe2brain.knowledge.affinities import Affinity
from poe2brain.models.common import AffixSide, Poe2Model, StatRollRange
from poe2brain.models.enums import ItemRarity as ItemRarity


class ModDomain(StrEnum):
    EXPLICIT = "explicit"
    IMPLICIT = "implicit"
    FRACTURED = "fractured"
    DESECRATED = "desecrated"
    RUNE = "rune"
    ENCHANT = "enchant"
    CRAFTED = "crafted"
    CORRUPTED = "corrupted"
    SKILL = "skill"


EXPLICIT_DOMAINS = frozenset(
    {
        ModDomain.EXPLICIT,
        ModDomain.FRACTURED,
        ModDomain.DESECRATED,
        ModDomain.CRAFTED,
    }
)


class ItemRequirements(Poe2Model):
    level: int = Field(default=0, validation_alias=AliasChoices("level", "lvl", "Level"))
    strength: int = Field(
        default=0, validation_alias=AliasChoices("strength", "str", "Str", "Strength")
    )
    dexterity: int = Field(
        default=0, validation_alias=AliasChoices("dexterity", "dex", "Dex", "Dexterity")
    )
    intelligence: int = Field(
        default=0, validation_alias=AliasChoices("intelligence", "int", "Int", "Intelligence")
    )


class ParsedMod(Poe2Model):
    raw_text: str
    domain: ModDomain = ModDomain.EXPLICIT
    affix_side: AffixSide | None = None
    affix_name: str | None = None
    display_tier: int | None = None
    tier_code: str | None = None
    required_level: int | None = None
    values: list[float] = Field(default_factory=list)
    roll_ranges: list[StatRollRange] = Field(default_factory=list)
    roll_min: float | None = None
    roll_max: float | None = None
    roll_percentile: float | None = None
    max_roll: str | None = None
    tags: list[str] = Field(default_factory=list)
    unscalable: bool = False
    bonded: bool = False
    trade_stat_ids: list[str] = Field(default_factory=list)

    @field_validator("domain", mode="before")
    @classmethod
    def _normalize_domain(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().lower()
            if norm == "augment":
                return "rune"
            return norm
        return value


class ParsedItem(Poe2Model):
    raw_text: str = ""
    item_class: str | None = None
    rarity: ItemRarity = ItemRarity.RARE
    name: str | None = None
    base_type: str
    item_level: int | None = None
    area_level: int | None = None
    identified: bool = True
    unidentified_tier: int | None = None

    quality: int = 0
    catalyst_type: str | None = None
    spirit: int | None = None
    armour: int | None = None
    evasion: int | None = None
    energy_shield: int | None = None
    ward: int | None = None
    block_chance: float | None = None

    physical_dps: float | None = None
    elemental_dps: float | None = None
    total_dps: float | None = None
    attacks_per_second: float | None = None
    critical_hit_chance: float | None = None
    reload_time: float | None = None

    rune_sockets: int = 0
    socketed_runes: list[str] = Field(default_factory=list)
    extra_suffixes: int = 0
    crafted_modifier_limit: int = 1

    gem_level: int | None = None
    gem_sockets: int | None = None
    spirit_reservation: int | None = None

    waystone_tier: int | None = None
    waystone_revives: int | None = None
    waystone_drop_chance_pct: int | None = None

    requirements: ItemRequirements = Field(default_factory=ItemRequirements)

    corrupted: bool = False
    twice_corrupted: bool = False
    sanctified: bool = False
    fractured: bool = False
    mirrored: bool = False
    veiled_desecrated: bool = False
    veiled_sides: list[AffixSide] = Field(default_factory=list)

    granted_skills: list[str] = Field(default_factory=list)
    affinities: list[Affinity] = Field(default_factory=list)
    mods: list[ParsedMod] = Field(default_factory=list)
    prefix_count: int | None = None
    suffix_count: int | None = None
    open_prefixes: int | None = None
    open_suffixes: int | None = None
    divine_reroll_upside: bool = False
    craft_verdict: str | None = None
    stale_base_warnings: list[str] = Field(default_factory=list)
    unrecognized_mods: list[str] = Field(default_factory=list)
    note: str | None = None

    def crafting_mods(self) -> list[ParsedMod]:
        """Include occupied, unrevealed sides even though they have no displayed roll."""
        mods = [mod for mod in self.mods if mod.domain in EXPLICIT_DOMAINS]
        if self.veiled_desecrated:
            for side in self.veiled_sides or [AffixSide.NONE]:
                mods.append(
                    ParsedMod(
                        raw_text=f"Desecrated {side.value.title()}"
                        if side != AffixSide.NONE
                        else "Desecrated",
                        domain=ModDomain.DESECRATED,
                        affix_side=side,
                    )
                )
        return mods

    @field_validator("rarity", mode="before")
    @classmethod
    def _normalize_rarity(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().lower()
            if norm == "uniquefoil":
                return "unique"
            return norm
        return value

    @model_validator(mode="after")
    def _sync_flags(self) -> ParsedItem:
        if self.twice_corrupted:
            self.corrupted = True
        if any(m.domain == ModDomain.FRACTURED for m in self.mods):
            self.fractured = True
        if self.unidentified_tier is not None:
            self.identified = False
        return self


_STACK_SIZE_RE = re.compile(r"(?:Stack Size|堆叠数量)\s*[:：]\s*([\d,]+)\s*/\s*([\d,]+)", re.I)
_ITEM_CLASS_RE = re.compile(r"^(?:Item Class|物品类别)\s*[:：]\s*(.+)$", re.I)
_RARITY_RE = re.compile(r"^(?:Rarity|稀有度)\s*[:：]\s*(.+)$", re.I)
_ILVL_RE = re.compile(r"^(?:Item Level|物品等级)\s*[:：]\s*(\d+)", re.I)
_AREA_LVL_RE = re.compile(r"^(?:Area Level|区域等级)\s*[:：]\s*(\d+)", re.I)
_QUALITY_RE = re.compile(r"^(?:Quality|品质)\s*[:：]\s*\+?(\d+)%", re.I)
_WAYSTONE_TIER_RE = re.compile(r"^(?:Waystone Tier|换界石阶级)\s*[:：]\s*(\d+)", re.I)
_GEM_LEVEL_RE = re.compile(r"^(?:Level|等级)\s*[:：]\s*(\d+)", re.I)
_SOCKETS_RE = re.compile(r"^(?:Sockets|插槽)\s*[:：]\s*(.+)$", re.I)
_INT_PROP_RE = re.compile(
    r"^(Armour|Evasion Rating|Energy Shield|Ward|Spirit)\s*[:：]\s*(\d+)", re.I
)
_AFFIX_HEADER_RE = re.compile(
    r'^\{\s*(Prefix|Suffix)\s+Modifier\s+"([^"]+)"',
    re.I,
)
_FLAVOR_PREFIXES = (
    "can be used in ",
    "right click to ",
    "place into ",
    "travel to ",
)
_RARITY_MAP = {
    "normal": ItemRarity.NORMAL,
    "普通": ItemRarity.NORMAL,
    "magic": ItemRarity.MAGIC,
    "魔法": ItemRarity.MAGIC,
    "rare": ItemRarity.RARE,
    "稀有": ItemRarity.RARE,
    "unique": ItemRarity.UNIQUE,
    "传奇": ItemRarity.UNIQUE,
    "currency": ItemRarity.CURRENCY,
    "通货": ItemRarity.CURRENCY,
    "gem": ItemRarity.GEM,
    "宝石": ItemRarity.GEM,
}


def extract_stack_size(raw_text: str) -> tuple[int, int]:
    """Extract `(current_stack, max_stack)` from PoE2 clipboard text, defaulting to `(1, 1)`."""
    m = _STACK_SIZE_RE.search(raw_text or "")
    if not m:
        return (1, 1)
    return (
        max(1, int(m.group(1).replace(",", ""))),
        max(1, int(m.group(2).replace(",", ""))),
    )


def parse_clipboard_item_basic(raw_text: str) -> ParsedItem:
    """Lightweight pure-Python PoE2 `Ctrl+C` clipboard parser for filter/relic/tablet use."""
    blocks = [
        [ln.strip() for ln in blk.splitlines() if ln.strip()]
        for blk in re.split(r"(?m)^\s*-{4,}\s*$", (raw_text or "").replace("\r\n", "\n"))
    ]
    blocks = [b for b in blocks if b]
    if not blocks:
        raise ValueError("Empty clipboard item text.")

    item_class: str | None = None
    rarity = ItemRarity.RARE
    header_names: list[str] = []
    for ln in blocks[0]:
        if m := _ITEM_CLASS_RE.match(ln):
            item_class = m.group(1).strip()
        elif m := _RARITY_RE.match(ln):
            rarity = _RARITY_MAP.get(m.group(1).strip().lower(), ItemRarity.RARE)
        else:
            header_names.append(ln)

    name: str | None = None
    if len(header_names) >= 2:
        name, base_type = header_names[0], header_names[1]
    elif header_names:
        base_type = header_names[0]
    else:
        base_type = item_class or "Unknown"

    ilvl: int | None = None
    area_lvl: int | None = None
    quality = 0
    waystone_tier: int | None = None
    gem_level: int | None = None
    rune_sockets = 0
    armour = evasion = energy_shield = ward = spirit = None
    corrupted = False
    identified = True
    mods: list[ParsedMod] = []

    for _idx, blk in enumerate(blocks[1:], start=1):
        if len(blk) == 1 and blk[0].lower() in ("corrupted", "已腐化"):
            corrupted = True
            continue
        if len(blk) == 1 and blk[0].lower() in ("unidentified", "未鉴定"):
            identified = False
            continue
        is_prop_block = False
        for ln in blk:
            if m := _ILVL_RE.match(ln):
                ilvl = int(m.group(1))
                is_prop_block = True
            elif m := _AREA_LVL_RE.match(ln):
                area_lvl = int(m.group(1))
                is_prop_block = True
            elif m := _QUALITY_RE.match(ln):
                quality = int(m.group(1))
                is_prop_block = True
            elif m := _WAYSTONE_TIER_RE.match(ln):
                waystone_tier = int(m.group(1))
                is_prop_block = True
            elif m := _GEM_LEVEL_RE.match(ln):
                gem_level = int(m.group(1))
                is_prop_block = True
            elif m := _SOCKETS_RE.match(ln):
                rune_sockets = m.group(1).upper().count("S")
                is_prop_block = True
            elif m := _INT_PROP_RE.match(ln):
                key = m.group(1).lower()
                val = int(m.group(2))
                if key == "armour":
                    armour = val
                elif key == "evasion rating":
                    evasion = val
                elif key == "energy shield":
                    energy_shield = val
                elif key == "ward":
                    ward = val
                elif key == "spirit":
                    spirit = val
                is_prop_block = True
        if is_prop_block or any(ln.startswith(("Requirements", "Note:", "Note：")) for ln in blk):
            continue
        if len(blk) == 1 and blk[0].lower().startswith(_FLAVOR_PREFIXES):
            continue
        pending_affix_name: str | None = None
        pending_affix_side = AffixSide.NONE
        for ln in blk:
            if m_hdr := _AFFIX_HEADER_RE.match(ln):
                pending_affix_side = (
                    AffixSide.PREFIX if m_hdr.group(1).lower() == "prefix" else AffixSide.SUFFIX
                )
                pending_affix_name = m_hdr.group(2).strip()
                continue
            domain = ModDomain.EXPLICIT
            clean = ln
            if "(implicit)" in ln.lower():
                domain = ModDomain.IMPLICIT
                clean = re.sub(r"\s*\(implicit\)\s*$", "", ln, flags=re.I)
            elif "(enchant)" in ln.lower():
                domain = ModDomain.ENCHANT
                clean = re.sub(r"\s*\(enchant\)\s*$", "", ln, flags=re.I)
            elif "(fractured)" in ln.lower():
                domain = ModDomain.FRACTURED
                clean = re.sub(r"\s*\(fractured\)\s*$", "", ln, flags=re.I)
            elif "(desecrated)" in ln.lower():
                domain = ModDomain.DESECRATED
                clean = re.sub(r"\s*\(desecrated\)\s*$", "", ln, flags=re.I)
            elif "(crafted)" in ln.lower():
                domain = ModDomain.CRAFTED
                clean = re.sub(r"\s*\(crafted\)\s*$", "", ln, flags=re.I)
            nums = [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", clean)]
            mods.append(
                ParsedMod(
                    raw_text=clean.strip(),
                    domain=domain,
                    affix_side=pending_affix_side,
                    affix_name=pending_affix_name,
                    values=nums,
                )
            )
            pending_affix_name = None
            pending_affix_side = AffixSide.NONE

    return ParsedItem(
        raw_text=raw_text,
        item_class=item_class,
        rarity=rarity,
        name=name,
        base_type=base_type,
        item_level=ilvl,
        area_level=area_lvl,
        identified=identified,
        quality=quality,
        armour=armour,
        evasion=evasion,
        energy_shield=energy_shield,
        ward=ward,
        spirit=spirit,
        rune_sockets=rune_sockets,
        gem_level=gem_level,
        waystone_tier=waystone_tier,
        corrupted=corrupted,
        mods=mods,
    )
