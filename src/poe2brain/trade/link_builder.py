# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""General-purpose PoE2 Trade2 search & bulk exchange link builder."""

from __future__ import annotations

import gzip
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from typing import Any, Literal
from urllib.parse import quote, urlparse

import httpx
from pydantic import Field

from poe2brain.config import (
    BUNDLED_DATA_DIR,
    CN_LEAGUE,
    CN_MARKET_URL,
    CURRENT_LEAGUE,
    DEFAULT_LEAGUE,
    GGG_TRADE2_WEB_BASE_URL,
    GameRealm,
    get_game_realm,
    trade_league,
)
from poe2brain.http import TRADE_SEARCH_INTERVAL, TradeRateLimited
from poe2brain.models.common import Poe2Model
from poe2brain.models.trade import ListingRanking, PriceDistribution, TradeListing
from poe2brain.trade.clipboard import ITEM_CLASS_TO_CATEGORY
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import SLOT_ALIASES_TO_TRADE, resolve_slot_or_category
from poe2brain.trade.ranking import (
    budget_sort,
    can_score_publicly,
    eligible,
    has_affix_slots,
    rank_listings,
    search_budget,
)
from poe2brain.trade.stat_matcher import (
    STAT_ID_RE,
    MatchedStat,
    NaturalStatCandidate,
    match_mod_line,
    resolve_natural_stat,
    split_trade_stat_id,
    validate_trade_budget,
)
from poe2brain.trade.trade2_client import (
    VALID_STATUS_OPTIONS,
    Trade2Client,
    build_trade_url,
    summarize_price_check,
    with_trade_status,
)

GGG_TRADE2_EXCHANGE_WEB_BASE_URL: str = "https://www.pathofexile.com/trade2/exchange/poe2"

VALID_RARITY_OPTIONS: frozenset[str] = frozenset(
    {"normal", "magic", "rare", "unique", "uniquefoil", "nonunique"}
)
VALID_INDEXED_OPTIONS: frozenset[str] = frozenset(
    {"1hour", "3hours", "12hours", "1day", "3days", "1week", "2weeks", "1month", "2months"}
)
VALID_SALE_TYPE_OPTIONS: frozenset[str] = frozenset({"any", "priced_with_info", "unpriced"})
VALID_PRICE_CURRENCIES: frozenset[str] = frozenset(
    {
        "exalted_divine",
        "aug",
        "transmute",
        "exalted",
        "regal",
        "chaos",
        "vaal",
        "alch",
        "divine",
        "annul",
        "mirror",
    }
)
VALID_ULTIMATUM_HINTS: frozenset[str] = frozenset({"Victorious", "Cowardly", "Deadly"})

SORT_PRESETS: dict[str, dict[str, str]] = {
    "price_asc": {"price": "asc"},
    "price_desc": {"price": "desc"},
    "weight_desc": {"statgroup.0": "desc"},
    "dps_desc": {"dps": "desc"},
    "pdps_desc": {"pdps": "desc"},
    "edps_desc": {"edps": "desc"},
    "es_desc": {"es": "desc"},
    "ar_desc": {"ar": "desc"},
    "ev_desc": {"ev": "desc"},
    "ilvl_desc": {"ilvl": "desc"},
    "indexed_desc": {"indexed": "desc"},
}

_COMMON_EXCHANGE_SLUGS: dict[str, str] = {
    "e": "exalted",
    "ex": "exalted",
    "exalt": "exalted",
    "exalted": "exalted",
    "exalted orb": "exalted",
    "增幅石": "aug",
    "蜕变石": "transmute",
    "点金石": "alch",
    "富豪石": "regal",
    "崇高石或神圣石": "exalted_divine",
    "崇高": "exalted",
    "崇高石": "exalted",
    "d": "divine",
    "div": "divine",
    "divine": "divine",
    "divine orb": "divine",
    "神圣": "divine",
    "神圣石": "divine",
    "c": "chaos",
    "chaos": "chaos",
    "chaos orb": "chaos",
    "混沌": "chaos",
    "混沌石": "chaos",
    "alch": "alch",
    "orb of alchemy": "alch",
    "alchemy": "alch",
    "regal": "regal",
    "regal orb": "regal",
    "vaal": "vaal",
    "vaal orb": "vaal",
    "瓦尔宝珠": "vaal",
    "annul": "annul",
    "orb of annulment": "annul",
    "剥离石": "annul",
    "mirror": "mirror",
    "mirror of kalandra": "mirror",
    "卡兰德的魔镜": "mirror",
    "chance": "chance",
    "orb of chance": "chance",
    "aug": "aug",
    "orb of augmentation": "aug",
    "transmute": "transmute",
    "orb of transmutation": "transmute",
    "wisdom": "wisdom",
    "scroll of wisdom": "wisdom",
    "artificer": "artificers",
    "artificer's orb": "artificers",
    "gcp": "gcp",
    "gemcutter's prism": "gcp",
    "bauble": "bauble",
    "glassblower's bauble": "bauble",
    "scrap": "scrap",
    "whetstone": "whetstone",
    "etcher": "etcher",
    "fracturing orb": "fracturing-orb",
    "breachstone": "breachstone",
    "simulacrum": "simulacrum",
}

_RARITY_ALIASES: dict[str, str] = {
    "normal": "normal",
    "white": "normal",
    "普通": "normal",
    "白装": "normal",
    "一般": "normal",
    "传奇（烫金）": "uniquefoil",
    "任何非传奇": "nonunique",
    "magic": "magic",
    "blue": "magic",
    "魔法": "magic",
    "蓝装": "magic",
    "rare": "rare",
    "yellow": "rare",
    "稀有": "rare",
    "黄装": "rare",
    "unique": "unique",
    "传奇": "unique",
    "暗金": "unique",
    "foil": "uniquefoil",
    "uniquefoil": "uniquefoil",
    "nonunique": "nonunique",
    "non-unique": "nonunique",
}

_PRICE_STRING_RE = re.compile(
    r"^\s*(?P<amt>\d+(?:\.\d+)?)\s*(?P<unit>mirror|annul|divine|div|d|chaos|c|exalted|ex|e|vaal|alch|regal|aug|transmute|[\u4e00-\u9fff]+)?\s*$",
    re.I,
)
_TIER_PREFIX_RE = re.compile(
    r"^(?:t(?:ier)?\s*(?P<t1>\d+)(?:\s*[-–]\s*t?(?P<t2>\d+))?|"
    r"t(?:ier)?\s*<=\s*(?P<tle>\d+)|"
    r"<=\s*t(?P<let>\d+))\s+(?P<rest>.+)$",
    re.I,
)
_CMP_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s*(?P<op>>=|<=|==|=|>|<)\s*(?P<val>[+-]?\d+(?:\.\d+)?)%?\s*$"
)
_RANGE_SUFFIX_RE = re.compile(
    r"^(?P<left>.+?)\s+(?P<lo>\d+(?:\.\d+)?)\s*[-–]\s*(?P<hi>\d+(?:\.\d+)?)%?\s*$"
)
_PLUS_PREFIX_RE = re.compile(r"^\+(?P<val>\d+(?:\.\d+)?)\+?\s+(?P<rest>.+)$")
_PCT_PREFIX_RE = re.compile(r"^(?P<val>\d+(?:\.\d+)?)%\+?\s+(?P<rest>.+)$")
_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_WEIGHT_SUFFIX_RE = re.compile(rf"^(?P<left>.+?)\s*[*:]\s*(?P<weight>{_NUMBER})\s*$")
_BOUNDS_SUFFIX_RE = re.compile(rf"^(.+?)\s*:\s*({_NUMBER})(?:\s*:\s*({_NUMBER}))?$")
_DOMAIN_PREFIX_RE = re.compile(
    r"^(?P<dom>explicit|implicit|fractured|desecrated|rune|enchant|crafted|sanctum|skill|pseudo)\s*:\s*(?P<rest>.+)$",
    re.I,
)
_RANGE_ROLL_NUMS_RE = re.compile(r"\((?P<lo>\d+(?:\.\d+)?)\s*-\s*(?P<hi>\d+(?:\.\d+)?)\)")
_SINGLE_ROLL_NUM_RE = re.compile(r"(?<!\d)(?P<val>\d+(?:\.\d+)?)")

# Map official Trade2 category options to SQLite ModCatalog base_group_slug prefixes
_TRADE_CAT_TO_MOD_SLUGS: dict[str, tuple[str, ...]] = {
    "accessory.ring": ("Rings",),
    "accessory.amulet": ("Amulets",),
    "accessory.belt": ("Belts",),
    "armour.boots": ("Boots_",),
    "armour.gloves": ("Gloves_",),
    "armour.helmet": ("Helmets_",),
    "armour.chest": ("Body_Armours_",),
    "armour.shield": ("Shields_",),
    "armour.towershield": ("Shields_str",),
    "armour.crestshield": ("Shields_str_int",),
    "armour.targe": ("Shields_str_dex",),
    "armour.roundshield": ("Shields_str_dex",),  # soft alias for official 1.0 Targes
    "armour.buckler": ("Bucklers",),
    "armour.focus": ("Foci",),
    "armour.quiver": ("Quivers",),
    "weapon.bow": ("Bows",),
    "weapon.crossbow": ("Crossbows",),
    "weapon.wand": ("Wands",),
    "weapon.sceptre": ("Sceptres",),
    "weapon.staff": ("Staves",),
    "weapon.warstaff": ("Quarterstaves",),
    "weapon.spear": ("Spears",),
    "weapon.flail": ("Flails",),
    "weapon.talisman": ("Talismans",),
    "weapon.trap": ("Traps",),
    "weapon.claw": ("Claws",),
    "weapon.dagger": ("Daggers",),
    "weapon.onesword": ("One_Hand_Swords",),
    "weapon.twosword": ("Two_Hand_Swords",),
    "weapon.oneaxe": ("One_Hand_Axes",),
    "weapon.twoaxe": ("Two_Hand_Axes",),
    "weapon.onemace": ("One_Hand_Maces",),
    "weapon.twomace": ("Two_Hand_Maces",),
    "flask.life": ("Life_Flasks",),
    "flask.mana": ("Mana_Flasks",),
    "flask.charm": ("Charms",),
    "jewel": ("Ruby", "Emerald", "Sapphire", "Diamond", "Time-Lost_"),
    "map.waystone": ("Waystones_",),
    "map.tablet": ("_Tablet",),
    "sanctum.relic": ("_Relic",),
}


def matches_mod_pool(slug: str, patterns: tuple[str, ...]) -> bool:
    """Only an open end of a pool pattern matches a family of slugs."""
    return any(
        slug == pattern
        or (pattern.endswith("_") and slug.startswith(pattern))
        or (pattern.startswith("_") and slug.endswith(pattern))
        for pattern in patterns
    )


class ResolvedStatFilter(Poe2Model):
    raw: str
    label: str
    domain: str
    trade_ids: list[str] = Field(default_factory=list)
    min: float | None = None
    max: float | None = None
    weight: float | None = None
    option: int | str | None = None
    resolved_tier: str | None = None
    equipment_filter_key: str | None = None
    group_type: Literal["and", "count", "weight", "not", "property"] = "and"


class TradeStatSearchHit(Poe2Model):
    ref: str
    domain: str
    trade_ids: list[str] = Field(default_factory=list)
    score: float
    option_value: int | str | None = None
    equipment_filter_key: str | None = None
    ambiguous_local_global: bool = False


class TradePresetSummary(Poe2Model):
    name: str
    aliases: list[str] = Field(default_factory=list)
    category: str | None = None
    description: str


class TradeLinkSampleListing(ListingRanking):
    listing_id: str
    label: str
    price_amount: float
    price_currency: str
    price_exalted: float
    sale_type: str
    gold_fee: int | None = None
    item_level: int | None = None
    corrupted: bool = False
    mods: list[str] = Field(default_factory=list)


def _sample_listing(lst: TradeListing) -> TradeLinkSampleListing:
    return TradeLinkSampleListing(
        listing_id=lst.listing_id,
        attribute_score=lst.attribute_score,
        score_per_exalted=lst.score_per_exalted,
        pareto_optimal=lst.pareto_optimal,
        best_value=lst.best_value,
        label=f"{lst.item_name or ''} {lst.base_type}".strip(),
        price_amount=lst.price_amount,
        price_currency=lst.price_currency,
        price_exalted=lst.price_exalted,
        sale_type=lst.sale_type.value,
        gold_fee=lst.fee,
        item_level=lst.item_level,
        corrupted=lst.corrupted,
        mods=list(lst.mod_lines),
    )


class TradeLinkResult(Poe2Model):
    convergence: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    filter_band: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    mode: Literal["search", "exchange"] = "search"
    league: str = DEFAULT_LEAGUE
    realm: str = "international"
    preset: str | None = None
    trade_url: str
    prefilled_url: str
    retry_after_seconds: int | None = Field(default=None, exclude_if=lambda v: v is None)
    verified: bool = False
    query_id: str | None = None
    total_matches: int | None = None
    inexact: bool = False
    category: str | None = None
    base_type: str | None = None
    unique_name: str | None = None
    status: str = "securable"
    resolved_filters: list[ResolvedStatFilter] = Field(default_factory=list)
    trade2_query: dict[str, Any] = Field(default_factory=dict)
    build_context: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    distribution: PriceDistribution | None = None
    sample_listings: list[TradeLinkSampleListing] = Field(default_factory=list)
    cn_market_url: str | None = None
    cn_filter_guide: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class TradeLinkPreset:
    name: str
    aliases: tuple[str, ...]
    description: str
    category: str | None = None
    rarity: str | None = "nonunique"
    stats: tuple[str, ...] = ()
    any_stats: tuple[str, ...] = ()
    min_any_match: int | None = None
    min_ilvl: int | None = None
    min_pdps: float | None = None
    min_edps: float | None = None
    min_spirit: int | None = None
    min_crit: float | None = None
    min_ar: int | None = None
    min_ev: int | None = None
    min_es: int | None = None
    min_block: float | None = None
    min_map_tier: int | None = None
    min_map_bonus: int | None = None
    min_pack_size: int | None = None
    corrupted: bool | None = None
    mirrored: bool | None = None
    sanctified: bool | None = None
    fractured: bool | None = None
    sort: str | None = None
    patch_1_0_warning: str | None = None


_FLAT_ATTACK_POOL: tuple[str, ...] = (
    "flat phys",
    "flat fire",
    "flat cold",
    "flat lightning",
)

TRADE_LINK_PRESETS: dict[str, TradeLinkPreset] = {
    "triple_flat_ring": TradeLinkPreset(
        name="triple_flat_ring",
        aliases=("3_flat_ring", "3flat_ring", "tri_flat_ring", "三点伤戒指"),
        description="Ring with at least 3 flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="accessory.ring",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
    ),
    "double_flat_ring": TradeLinkPreset(
        name="double_flat_ring",
        aliases=("2_flat_ring", "2flat_ring", "双点伤戒指"),
        description="Ring with at least 2 flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="accessory.ring",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=2,
    ),
    "triple_flat_gloves": TradeLinkPreset(
        name="triple_flat_gloves",
        aliases=("3_flat_gloves", "tri_flat_gloves", "三点伤手套"),
        description="Gloves with 3+ flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="armour.gloves",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
    ),
    "triple_flat_quiver": TradeLinkPreset(
        name="triple_flat_quiver",
        aliases=("3_flat_quiver", "tri_flat_quiver", "三点伤箭袋"),
        description="Quiver with 3+ flat attack damage prefixes (Phys/Fire/Cold/Lightning).",
        category="armour.quiver",
        rarity="nonunique",
        any_stats=_FLAT_ATTACK_POOL,
        min_any_match=3,
        patch_1_0_warning=(
            "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
            "Quivers no longer roll Added Fire, Cold, or Lightning Damage to Attacks prefixes "
            "(Cremating/Entombing/Electrocuting removed; only Physical flat damage remains), "
            "making a 3-flat elemental Quiver impossible in 1.0.0."
        ),
    ),
    "tri_res_life": TradeLinkPreset(
        name="tri_res_life",
        aliases=("triple_res_life", "三抗生命"),
        description="Non-unique gear with 3+ resistances and >=80 total Life.",
        category=None,
        rarity="nonunique",
        stats=("total resistances >= 3", "total life >= 80"),
    ),
    "ms_boots": TradeLinkPreset(
        name="ms_boots",
        aliases=("movement_boots", "移速鞋"),
        description="Uncorrupted boots with >=30% Movement Speed.",
        category="armour.boots",
        rarity="nonunique",
        stats=("movement speed >= 30",),
        corrupted=False,
    ),
    "es_res": TradeLinkPreset(
        "es_res",
        (),
        "200+ Energy Shield and 50+ total resistance.",
        category="armour.helmet",
        min_es=200,
        stats=("total res:50",),
    ),
    "ev_life_res": TradeLinkPreset(
        "ev_life_res",
        (),
        "500+ Evasion, 80+ Life and 50+ total resistance.",
        category="armour.chest",
        min_ev=500,
        stats=("total life:80", "total res:50"),
    ),
    "spirit_body": TradeLinkPreset(
        "spirit_body",
        (),
        "Body armour with 30+ Spirit and 40+ total resistance.",
        category="armour.chest",
        min_spirit=30,
        stats=("total res:40",),
    ),
    "phys_bow": TradeLinkPreset(
        "phys_bow",
        (),
        "Bow with 300+ physical DPS and projectile levels.",
        category="weapon.bow",
        min_pdps=300,
        stats=("projectile skills:1",),
    ),
    "ele_bow": TradeLinkPreset(
        "ele_bow",
        (),
        "Bow with 250+ elemental DPS.",
        category="weapon.bow",
        min_edps=250,
        sort="edps_desc",
    ),
    "caster_wand": TradeLinkPreset(
        "caster_wand",
        (),
        "Wand with spell levels and cast speed.",
        category="weapon.wand",
        stats=("spell skills:1", "cast speed:10"),
    ),
    "sceptre_spirit": TradeLinkPreset(
        "sceptre_spirit",
        (),
        "Sceptre with 120+ Spirit and minion levels.",
        category="weapon.sceptre",
        min_spirit=120,
        stats=("# to Level of all Minion Skills:1",),
    ),
    "poison_attack": TradeLinkPreset(
        "poison_attack",
        (),
        "Poison chance or magnitude for attack builds.",
        category="jewel",
        any_stats=(
            "#% chance to Poison on Hit:1",
            "#% increased Magnitude of Poison you inflict:1",
        ),
        min_any_match=1,
    ),
    "attack_gloves": TradeLinkPreset(
        "attack_gloves",
        (),
        "Attack speed and at least one added attack damage roll.",
        category="armour.gloves",
        stats=("attack speed:8",),
        any_stats=_FLAT_ATTACK_POOL,
    ),
    "crit_amulet": TradeLinkPreset(
        "crit_amulet",
        (),
        "Amulet with critical hit chance and critical damage.",
        category="accessory.amulet",
        stats=("crit chance:10", "crit multi:10"),
    ),
    "proj_quiver": TradeLinkPreset(
        "proj_quiver",
        (),
        "Quiver with projectile levels and attack speed.",
        category="armour.quiver",
        stats=("projectile skills:1", "attack speed:5"),
    ),
    "res_fill": TradeLinkPreset(
        "res_fill",
        (),
        "60+ total resistance across at least two types.",
        stats=("total res:60", "total resistances:2"),
    ),
    "caster_amulet": TradeLinkPreset(
        name="caster_amulet",
        aliases=("spell_amulet", "法术项链"),
        description="Amulet with +3 to Level of all Spell Skills (or elemental spell skills).",
        category="accessory.amulet",
        rarity="nonunique",
        any_stats=(
            "spell skills >= 3",
            "lightning spell skills >= 3",
            "fire spell skills >= 3",
            "cold spell skills >= 3",
            "chaos spell skills >= 3",
        ),
        min_any_match=1,
    ),
    "spirit_amulet": TradeLinkPreset(
        name="spirit_amulet",
        aliases=("精魂项链",),
        description="Amulet with >=40 Spirit.",
        category="accessory.amulet",
        rarity="nonunique",
        stats=("spirit >= 40",),
    ),
    "pdps_bow": TradeLinkPreset(
        name="pdps_bow",
        aliases=("物理弓",),
        description="Non-unique Bow with >=400 Physical DPS, sorted by pDPS desc.",
        category="weapon.bow",
        rarity="nonunique",
        min_pdps=400.0,
        sort="pdps_desc",
    ),
    "es_chest": TradeLinkPreset(
        name="es_chest",
        aliases=("护盾衣",),
        description="Non-unique Body Armour with >=600 Energy Shield, sorted by ES desc.",
        category="armour.chest",
        rarity="nonunique",
        min_es=600,
        sort="es_desc",
    ),
    "craft_base": TradeLinkPreset(
        name="craft_base",
        aliases=("crafting_base", "底材"),
        description="Clean ilvl 81+ uncorrupted, unmirrored, unsanctified crafting base.",
        category=None,
        rarity="nonunique",
        min_ilvl=81,
        corrupted=False,
        mirrored=False,
        sanctified=False,
    ),
    "fractured_base": TradeLinkPreset(
        name="fractured_base",
        aliases=("破裂底材",),
        description="Uncorrupted ilvl 81+ fractured non-unique crafting base.",
        category=None,
        rarity="nonunique",
        min_ilvl=81,
        fractured=True,
        corrupted=False,
        mirrored=False,
    ),
    "waystone_juice": TradeLinkPreset(
        name="waystone_juice",
        aliases=("juiced_waystone", "高收益引路石"),
        description="Tier 15+ Waystones with >=100% Waystone Drop Chance and >=20% Pack Size.",
        category="map.waystone",
        rarity="nonunique",
        min_map_tier=15,
        min_map_bonus=100,
        min_pack_size=20,
    ),
    "tablet_juice": TradeLinkPreset(
        name="tablet_juice",
        aliases=("juiced_tablet", "高收益石板"),
        description="Precursor Tablets with >=8 uses remaining.",
        category="map.tablet",
        rarity="nonunique",
        stats=("uses remaining >= 8",),
    ),
    "duelist_sword_starter": TradeLinkPreset(
        name="duelist_sword_starter",
        aliases=("duelist_sword", "sword_starter", "决斗者开荒剑", "开荒单手剑"),
        description=(
            "PoE2 1.0 Day-0 Duelist One-Handed Sword starter: >=150 pDPS with Attack Speed, "
            "local % increased Critical Hit Chance, +Melee Skills, or flat Physical damage, "
            "sorted by pDPS desc."
        ),
        category="weapon.onesword",
        rarity="nonunique",
        min_pdps=150.0,
        any_stats=(
            "attack speed",
            "crit chance",
            "# to Level of all Melee Skills",
            "flat phys",
        ),
        min_any_match=1,
        sort="pdps_desc",
    ),
    "targe_parry_starter": TradeLinkPreset(
        name="targe_parry_starter",
        aliases=("targe_starter", "parry_targe", "duelist_targe", "开荒轻圆盾", "招架圆盾"),
        description=(
            "PoE2 1.0 Day-0 Armour/Evasion Targe starter (Duelist Parry shield): Shield with "
            "Armour + Evasion, >=20% Block Chance, and Life or Resistances."
        ),
        category="armour.shield",
        rarity="nonunique",
        min_ar=1,
        min_ev=1,
        min_block=20.0,
        any_stats=("life >= 50", "total ele res >= 30", "chaos res >= 10"),
        min_any_match=1,
    ),
    "shadow_dagger_trap": TradeLinkPreset(
        name="shadow_dagger_trap",
        aliases=(
            "shadow_dagger",
            "shadow_starter",
            "dagger_trap_starter",
            "暗影开荒匕首",
            "陷阱匕首",
        ),
        description=(
            "PoE2 1.0 Day-0 Shadow Dagger starter (Crit / Chaos-Poison / Trap scaling): Dagger "
            "with 2+ of Critical Hit Chance, Attack Speed, +Melee Skills, Chaos Damage, or "
            "Poison chance."
        ),
        category="weapon.dagger",
        rarity="nonunique",
        any_stats=(
            "crit chance",
            "attack speed",
            "# to Level of all Melee Skills",
            "#% increased Chaos Damage",
            "#% chance to Poison on Hit",
        ),
        min_any_match=2,
        sort="price_asc",
    ),
    "caster_prefix_staff_1_0": TradeLinkPreset(
        name="caster_prefix_staff_1_0",
        aliases=("caster_staff_1_0", "staff_prefix_1_0", "1.0法杖", "前缀法杖"),
        description=(
            "PoE2 1.0 Caster Staff: +3+ Level of Spell Skills (moved to Prefix in 1.0; up to "
            "+4 all / +5 specific, with % More Spell/Type Damage prefixes) + >=10% Cast Speed."
        ),
        category="weapon.staff",
        rarity="nonunique",
        stats=("cast speed >= 10",),
        any_stats=(
            "spell skills >= 3",
            "lightning spell skills >= 3",
            "fire spell skills >= 3",
            "cold spell skills >= 3",
            "chaos spell skills >= 3",
        ),
        min_any_match=1,
        corrupted=False,
    ),
    "gloves_crit_chance_1_0": TradeLinkPreset(
        name="gloves_crit_chance_1_0",
        aliases=("crit_gloves_1_0", "gloves_crit_1_0", "1.0暴击手套", "暴击率手套"),
        description=(
            "PoE2 1.0 Gloves with >=15% Critical Hit Chance (replaces removed Critical Damage "
            "Bonus on Gloves) plus Attack Speed, Life, or Energy Shield."
        ),
        category="armour.gloves",
        rarity="nonunique",
        stats=("crit chance >= 15",),
        any_stats=("attack speed >= 8", "life >= 50", "es >= 40"),
        min_any_match=1,
        corrupted=False,
    ),
    "charm_belt_6slot": TradeLinkPreset(
        name="charm_belt_6slot",
        aliases=("charm_belt", "belt_charm_slots", "6_charm_belt", "多护符腰带", "六护符腰带"),
        description=(
            "PoE2 1.0 Charm Belt (6-Charm max cap): Belt with 2+ implicit Charm Slots or bonus "
            "+Charm Slot modifier plus >=50 Life."
        ),
        category="accessory.belt",
        rarity="nonunique",
        stats=("life >= 50",),
        any_stats=(
            "implicit:Has # Charm Slot >= 2",
            "explicit:Has # Charm Slot >= 2",
            "# Charm Slot >= 1",
        ),
        min_any_match=1,
        corrupted=False,
    ),
}

_PRESET_ALIAS_MAP: dict[str, str] = {}
for _p_name, _p_spec in TRADE_LINK_PRESETS.items():
    _PRESET_ALIAS_MAP[_p_name.lower()] = _p_name
    for _al in _p_spec.aliases:
        _PRESET_ALIAS_MAP[_al.lower()] = _p_name


def list_trade_presets() -> list[TradePresetSummary]:
    """Return compact summaries of all built-in trade link presets."""
    return [
        TradePresetSummary(
            name=spec.name,
            aliases=list(spec.aliases),
            category=spec.category,
            description=spec.description,
        )
        for spec in TRADE_LINK_PRESETS.values()
    ]


_SHORTHAND_QUERY_ALIASES: dict[str, tuple[str, str]] = {
    # (default_query_when_no_explicit_domain, explicit_domain_ref)
    "proj skills": ("projectile skills", "# to Level of all Projectile Skills"),
    "critical damage bonus": (
        "#% increased Critical Damage Bonus",
        "#% increased Critical Damage Bonus",
    ),
    "fire res": ("#% to Fire Resistance", "#% to Fire Resistance"),
    "fire resist": ("#% to Fire Resistance", "#% to Fire Resistance"),
    "cold res": ("#% to Cold Resistance", "#% to Cold Resistance"),
    "cold resist": ("#% to Cold Resistance", "#% to Cold Resistance"),
    "light res": ("#% to Lightning Resistance", "#% to Lightning Resistance"),
    "light resist": ("#% to Lightning Resistance", "#% to Lightning Resistance"),
    "lightning res": ("#% to Lightning Resistance", "#% to Lightning Resistance"),
    "lightning resist": ("#% to Lightning Resistance", "#% to Lightning Resistance"),
    "chaos res": ("pseudo:+#% total to Chaos Resistance", "#% to Chaos Resistance"),
    "chaos resist": ("pseudo:+#% total to Chaos Resistance", "#% to Chaos Resistance"),
    "ele res": ("pseudo:+#% total Elemental Resistance", "#% to all Elemental Resistances"),
    "ele resist": ("pseudo:+#% total Elemental Resistance", "#% to all Elemental Resistances"),
    "all ele res": ("#% to all Elemental Resistances", "#% to all Elemental Resistances"),
    "total ele res": ("pseudo:+#% total Elemental Resistance", "#% to all Elemental Resistances"),
    "total res": ("pseudo:+#% total Resistance", "#% to all Elemental Resistances"),
    "all resistances": ("pseudo:+#% total Elemental Resistance", "#% to all Elemental Resistances"),
    "all res": ("pseudo:+#% total Elemental Resistance", "#% to all Elemental Resistances"),
    "life": ("# to maximum Life", "# to maximum Life"),
    "hp": ("# to maximum Life", "# to maximum Life"),
    "max life": ("# to maximum Life", "# to maximum Life"),
    "es": ("# to maximum Energy Shield", "# to maximum Energy Shield"),
    "energy shield": ("# to maximum Energy Shield", "# to maximum Energy Shield"),
    "ms": ("#% increased Movement Speed", "#% increased Movement Speed"),
    "move speed": ("#% increased Movement Speed", "#% increased Movement Speed"),
    "movement speed": ("#% increased Movement Speed", "#% increased Movement Speed"),
    "spirit": ("spirit", "# to Spirit"),
    "as": ("#% increased Attack Speed", "#% increased Attack Speed"),
    "ias": ("#% increased Attack Speed", "#% increased Attack Speed"),
    "atk speed": ("#% increased Attack Speed", "#% increased Attack Speed"),
    "att speed": ("#% increased Attack Speed", "#% increased Attack Speed"),
    "attack speed": ("#% increased Attack Speed", "#% increased Attack Speed"),
    "cs": ("#% increased Cast Speed", "#% increased Cast Speed"),
    "cast speed": ("#% increased Cast Speed", "#% increased Cast Speed"),
    "crit": ("#% increased Critical Hit Chance", "#% increased Critical Hit Chance"),
    "crit chance": ("#% increased Critical Hit Chance", "#% increased Critical Hit Chance"),
    "crit multi": ("#% increased Critical Damage Bonus", "#% increased Critical Damage Bonus"),
    "crit dmg": ("#% increased Critical Damage Bonus", "#% increased Critical Damage Bonus"),
    "crit damage": ("#% increased Critical Damage Bonus", "#% increased Critical Damage Bonus"),
    "pdps": ("pdps", "pdps"),
    "edps": ("edps", "edps"),
    "dps": ("dps", "dps"),
}


def _normalize_shorthand_query(query: str) -> str:
    """Expand common PoE2 trade stat shorthands while preserving explicit domain prefixes."""
    raw = query.strip()
    if not raw:
        return raw
    explicit_dom: str | None = None
    work = raw
    dm = _DOMAIN_PREFIX_RE.match(raw)
    if dm:
        explicit_dom = dm.group("dom").lower()
        work = dm.group("rest").strip()
    key = re.sub(r"\s+", " ", work.lower()).lstrip("+")
    mapped = _SHORTHAND_QUERY_ALIASES.get(key)
    if mapped is None:
        return raw
    default_q, explicit_ref = mapped
    if explicit_dom is not None:
        return f"{explicit_dom}:{explicit_ref}"
    return default_q


def search_trade_stats(
    query: str,
    *,
    category: str | None = None,
    domain: str = "explicit",
    limit: int = 10,
    bundle: EE2Bundle | None = None,
) -> list[TradeStatSearchHit]:
    """Search official PoE2 Trade2 stat IDs (including option values and equipment filters)."""
    cands = resolve_natural_stat(
        _normalize_shorthand_query(query),
        domain=domain,
        category=category,
        limit=max(1, min(limit, 30)),
        bundle=bundle,
    )
    if get_game_realm() == GameRealm.CN:
        from poe2brain.i18n.catalog import get_locale_catalog

        labels = get_locale_catalog().trade_stat_labels["zh-CN"]
        cands = [
            c for c in cands if c.equipment_filter_key or all(tid in labels for tid in c.trade_ids)
        ]
    return [
        TradeStatSearchHit(
            ref=c.ref,
            domain=c.domain,
            trade_ids=list(c.trade_ids),
            score=c.score,
            option_value=c.option_value,
            equipment_filter_key=c.equipment_filter_key,
            ambiguous_local_global=c.ambiguous_local_global,
        )
        for c in cands
    ]


_CN_CATEGORIES = (
    set(SLOT_ALIASES_TO_TRADE.values())
    | {category for _, category in ITEM_CLASS_TO_CATEGORY.values() if category}
) - {"accessory.trinket", "jewel.abyss", "weapon.runedagger"}
CN_LOGIN_GUIDE = "请在浏览器登录腾讯国服市集，若筛选条件未保留，请登录后重新打开此链接。"


def _cn_search_query(query: Mapping[str, Any]) -> dict[str, Any]:
    """Use Tencent's search filters and item names, keeping canonical results in English."""
    from poe2brain.i18n.catalog import get_locale_catalog
    from poe2brain.i18n.resolver import resolve_entity
    from poe2brain.i18n.slang import CN_TRADE_UNIQUE_NAMES

    result = dict(query, status={"option": "securable"})
    if value := result.get("name"):
        result["name"] = (
            CN_TRADE_UNIQUE_NAMES.get(value)
            or resolve_entity(value, category="unique", target_locale="zh-CN")
            or value
        )
    if value := result.get("type"):
        result["type"] = (
            cn_exchange_name(value)
            or resolve_entity(value, category="base_item", target_locale="zh-CN")
            or value
        )
    groups = result.get("filters", {})
    category = groups.get("type_filters", {}).get("filters", {}).get("category", {}).get("option")
    if category and category not in _CN_CATEGORIES:
        raise ValueError(f"国服市集不支持物品分类 {category!r}")
    if {"map_gold", "map_experience"} & groups.get("map_filters", {}).get("filters", {}).keys():
        raise ValueError("国服市集不支持地图金币或经验筛选。")
    labels = get_locale_catalog().trade_stat_labels["zh-CN"]
    for group in result.get("stats", []):
        for entry in group["filters"]:
            key = entry["id"]
            option = entry.get("value", {}).get("option")
            if option is not None:
                key = f"{key}|{option}"
            if key not in labels:
                raise ValueError(f"国服词缀表未收录 {key}，请用 --search-stats 核对。")
    return result


def calibrate_filter_band(
    listing_count: int | None,
    *,
    inexact: bool = False,
    target_min: int = 10,
    target_max: int = 35,
    prices_ex: Sequence[float] = (),
) -> dict[str, Any]:
    """Guide the next search without presenting a projected count as a measured one."""
    if not 0 < target_min <= target_max:
        raise ValueError("Expected a positive listing count window.")
    if listing_count is None or (inexact and listing_count <= target_max):
        action = "verify_count"
    elif listing_count > target_max:
        action = "tighten"
    elif listing_count < target_min:
        action = "relax_optional_filters"
    else:
        action = "keep"
    result = {
        "listing_count": listing_count,
        "inexact": inexact,
        "target_min": target_min,
        "target_max": target_max,
        "action": action,
    }
    if action == "tighten":
        prices = sorted(prices_ex)
        # Anchor a cap to observed eligible asks. A wall of ties cannot be split by price.
        for rank in range(min(len(prices), target_max), target_min - 1, -1):
            if rank < len(prices) and prices[rank - 1] < prices[rank]:
                result["max_price_ex"] = prices[rank - 1]
                break
        result["tighten_by"] = "price" if "max_price_ex" in result else "base_and_rolls"
    return result


def build_prefilled_trade_url(
    league: str,
    trade2_query: Mapping[str, Any],
    *,
    web_base_url: str | None = None,
) -> str:
    """Build a stateless Trade2 web search URL using the official `?q=<json>` parameter."""
    cn = get_game_realm() == GameRealm.CN
    if cn:
        trade2_query = dict(trade2_query, query=_cn_search_query(trade2_query["query"]))
    return _search_url(trade_league(league), trade2_query, cn, web_base_url)


def _search_url(
    league: str, payload: Mapping[str, Any], cn: bool, web_base_url: str | None = None
) -> str:
    base = web_base_url or (f"{CN_MARKET_URL}/search/poe2" if cn else GGG_TRADE2_WEB_BASE_URL)
    payload = dict(payload, query=with_trade_status(payload["query"]))
    compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=not cn)
    return f"{base.rstrip('/')}/{quote(league, safe='')}?q={quote(compact, safe='')}"


def build_exchange_trade_url(
    league: str,
    *,
    query_id: str | None = None,
    exchange_payload: Mapping[str, Any] | None = None,
    web_base_url: str | None = None,
) -> str:
    """Build a PoE2 Trade2 bulk exchange URL (short `query_id` or stateless `?q=`)."""
    cn = get_game_realm() == GameRealm.CN
    web_base_url = web_base_url or (
        f"{CN_MARKET_URL}/exchange/poe2" if cn else GGG_TRADE2_EXCHANGE_WEB_BASE_URL
    )
    enc_league = quote(trade_league(league), safe="")
    base = f"{web_base_url.rstrip('/')}/{enc_league}"
    if query_id:
        return f"{base}/{query_id}"
    if exchange_payload is not None:
        exchange_payload = dict(
            exchange_payload, exchange=with_trade_status(exchange_payload["exchange"])
        )
        compact = json.dumps(exchange_payload, separators=(",", ":"), ensure_ascii=True)
        return f"{base}?q={quote(compact, safe='')}"
    return base


def _parse_price_bound(
    raw: float | int | str | None,
) -> tuple[float | None, str | None]:
    """Parse `'5d'`, `'200ex'`, `'50c'`, or float into `(amount, explicit_currency)`."""
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not (0 < val < math.inf):
            raise ValueError("Price bound must be positive and finite.")
        return val, None
    s = str(raw).strip()
    if not s:
        return None, None
    m = _PRICE_STRING_RE.match(s)
    if not m:
        raise ValueError(f"Unrecognized price value {raw!r}; use e.g. '200', '5d', '50c', '100ex'.")
    amt = float(m.group("amt"))
    if not (0 < amt < math.inf):
        raise ValueError("Price bound must be positive and finite.")
    unit_raw = (m.group("unit") or "").lower()
    if unit_raw in ("d", "div", "divine"):
        return amt, "divine"
    if unit_raw in ("c", "chaos"):
        return amt, "chaos"
    if unit_raw in ("e", "ex", "exalted"):
        return amt, "exalted"
    if not unit_raw.isascii():
        unit_raw = _COMMON_EXCHANGE_SLUGS.get(unit_raw, unit_raw)
        if unit_raw not in VALID_PRICE_CURRENCIES:
            raise ValueError(f"不支持的标价通货 {unit_raw}")
    if unit_raw in VALID_PRICE_CURRENCIES:
        return amt, unit_raw
    return amt, None


def _resolve_exchange_slug(name: str, bundle: EE2Bundle) -> str:
    raw = name.strip()
    if not raw:
        raise ValueError("Exchange item name cannot be empty.")
    low = raw.lower()
    if low in _COMMON_EXCHANGE_SLUGS:
        return _COMMON_EXCHANGE_SLUGS[low]
    if not raw.isascii():
        from poe2brain.i18n.resolver import resolve_entity

        if tier := re.fullmatch(r"引路石[（(]\s*(\d+)\s*阶[）)]", raw):
            return f"waystone-{tier[1]}"
        raw = resolve_entity(raw, category="currency") or raw
        low = raw.lower()
    if low in bundle.trade_tag_by_name:
        return bundle.trade_tag_by_name[low]
    if tier := re.fullmatch(r"waystone \(tier (\d+)\)", low):
        return f"waystone-{tier[1]}"
    # Trade2 keys use the reward slug, e.g. sandstorm-visage.
    if "reliquary key: " in low:
        low = low.split("reliquary key: ", 1)[1]
    # Slugify fallback (matches official GGG static IDs like 'omen-of-whittling')
    slug = re.sub(r"['’]", "", low)
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    if not slug:
        raise ValueError(f"Could not resolve Trade2 exchange slug for {name!r}.")
    return slug


@cache
def _cn_exchange_names() -> dict[str, str]:
    """The synced Trade2 currency seed excludes the extra non-exchange EE2 aliases in SQLite."""
    with gzip.open(BUNDLED_DATA_DIR / "zh_localization.json.gz", "rt", encoding="utf-8") as f:
        names = json.load(f)["build_names"]["currency"]
    bundle = get_default_bundle()
    return {
        _resolve_exchange_slug(en, bundle): zh
        for en, zh in names.items()
        if en != "Uncut Skill Gems"  # separator heading, not a currency
    }


def cn_exchange_name(value: str) -> str | None:
    """Return the synced display name for a supported Tencent exchange item."""
    names = _cn_exchange_names()
    if value in names.values():
        return value
    if value.isascii() or value in _COMMON_EXCHANGE_SLUGS:
        return names.get(_resolve_exchange_slug(value, get_default_bundle()))
    return None


def _resolve_mod_tier_floor(
    stat_ref: str,
    trade_cat: str | None,
    tier_min: int,
    tier_max: int,
) -> tuple[float | None, str | None]:
    """Compute exact Trade2 numeric minimum roll for a tier range (e.g. T1-T2) from SQLite."""
    from poe2brain.knowledge.regex.catalog import get_mod_catalog

    cat = get_mod_catalog()
    prefixes = _TRADE_CAT_TO_MOD_SLUGS.get(trade_cat or "", ())
    if prefixes:
        slugs = [s for s in cat.all_slugs if matches_mod_pool(s, prefixes)]
    else:
        slugs = list(cat.all_slugs)

    ref_norm = re.sub(r"\s+", " ", stat_ref.strip().lower()).lstrip("+")

    def _template_of(stat_text: str) -> str:
        t = _RANGE_ROLL_NUMS_RE.sub("#", stat_text)
        t = _SINGLE_ROLL_NUM_RE.sub("#", t)
        return re.sub(r"\s+", " ", t.strip().lower()).lstrip("+")

    matched_mins: list[float] = []
    matched_tiers: set[int] = set()

    for slug in slugs:
        for row in cat.by_slug.get(slug, ()):
            if not (tier_min <= row.display_tier <= tier_max):
                continue
            if _template_of(row.stat_text) != ref_norm:
                continue
            range_hits = _RANGE_ROLL_NUMS_RE.findall(row.stat_text)
            if len(range_hits) == 2:
                # Adds (lo1-hi1) to (lo2-hi2) ... Damage -> Trade2 filters by average (lo1 + lo2)/2
                lo_avg = (float(range_hits[0][0]) + float(range_hits[1][0])) / 2.0
                matched_mins.append(lo_avg)
                matched_tiers.add(row.display_tier)
            elif len(range_hits) == 1:
                matched_mins.append(float(range_hits[0][0]))
                matched_tiers.add(row.display_tier)
            elif row.primary_lo is not None:
                matched_mins.append(float(row.primary_lo))
                matched_tiers.add(row.display_tier)

    if not matched_mins:
        return None, None

    floor_val = min(matched_mins)
    if floor_val.is_integer():
        floor_val = float(int(floor_val))
    else:
        floor_val = round(floor_val, 2)
    tier_lbl = (
        f"T{min(matched_tiers)}"
        if len(matched_tiers) == 1
        else f"T{min(matched_tiers)}-T{max(matched_tiers)}"
    )
    return floor_val, f"{tier_lbl} (>={floor_val:g})"


@dataclass
class _ParsedStatSpec:
    raw: str
    query: str
    domain: str | None = None
    min_val: float | None = None
    max_val: float | None = None
    weight: float | None = None
    tier_min: int | None = None
    tier_max: int | None = None


def _parse_stat_spec(item: Any, *, expect_weight: bool = False) -> _ParsedStatSpec:
    if isinstance(item, Mapping):
        q = str(item.get("stat") or item.get("id") or item.get("query") or "").strip()
        if not q:
            raise ValueError(f"Stat constraint mapping missing 'stat' or 'id': {item!r}")
        dom = str(item["domain"]).strip().lower() if item.get("domain") else None
        return _ParsedStatSpec(
            raw=q,
            query=f"{dom}:{q}" if (dom and ":" not in q and "." not in q) else q,
            domain=dom,
            min_val=float(item["min"]) if item.get("min") is not None else None,
            max_val=float(item["max"]) if item.get("max") is not None else None,
            weight=float(item["weight"]) if item.get("weight") is not None else None,
            tier_min=int(item["tier_min"]) if item.get("tier_min") is not None else None,
            tier_max=int(item["tier_max"]) if item.get("tier_max") is not None else None,
        )
    if isinstance(item, tuple):
        if expect_weight and len(item) == 2:
            return _ParsedStatSpec(
                raw=f"{item[0]}*{item[1]}", query=str(item[0]), weight=float(item[1])
            )
        if len(item) == 3:
            return _ParsedStatSpec(
                raw=str(item[0]),
                query=str(item[0]),
                min_val=float(item[1]) if item[1] is not None else None,
                max_val=float(item[2]) if item[2] is not None else None,
            )
        if len(item) == 2:
            return _ParsedStatSpec(
                raw=str(item[0]),
                query=str(item[0]),
                min_val=float(item[1]) if item[1] is not None else None,
            )
        raise ValueError(f"Unsupported stat constraint tuple: {item!r}")

    raw_s = str(item).strip()
    if not raw_s:
        raise ValueError("Stat constraint cannot be empty.")

    work = raw_s.replace("：", ":")
    weight: float | None = None
    if expect_weight:
        wm = _WEIGHT_SUFFIX_RE.match(work)
        if wm:
            work = wm.group("left").strip()
            weight = float(wm.group("weight"))
        else:
            weight = 1.0

    domain: str | None = None
    dm = _DOMAIN_PREFIX_RE.match(work)
    if dm:
        domain = dm.group("dom").lower()
        work = dm.group("rest").strip()

    min_v: float | None = None
    max_v: float | None = None

    cm = _CMP_SUFFIX_RE.match(work)
    bounds = _BOUNDS_SUFFIX_RE.fullmatch(work)
    if bounds:
        work = bounds[1].strip()
        min_v = float(bounds[2])
        max_v = float(bounds[3]) if bounds[3] else None
    elif cm:
        work = cm.group("left").strip()
        op = cm.group("op")
        val = float(cm.group("val"))
        if op in (">", "<"):
            fractional = work.lower() in {
                "aps",
                "attacks per second",
                "reload time",
                "dps",
                "total dps",
                "pdps",
                "physical dps",
                "edps",
                "elemental dps",
            }
            scale = 100 if fractional or not val.is_integer() else 1
            ticks = Decimal(cm.group("val")) * scale
            val = (math.floor(ticks) + 1 if op == ">" else math.ceil(ticks) - 1) / scale
        if op in (">=", ">"):
            min_v = val
        elif op in ("<=", "<"):
            max_v = val
        elif op in ("=", "=="):
            min_v = val
            max_v = val
    else:
        rm = _RANGE_SUFFIX_RE.match(work)
        if rm and not re.search(r"\badds\b", rm.group("left"), re.I):
            work = rm.group("left").strip()
            min_v = float(rm.group("lo"))
            max_v = float(rm.group("hi"))

    if ":" in work and not work.lower().startswith("bonded:"):
        raise ValueError(f"Invalid stat {raw_s!r}. Use query:min[:max] or query:weight.")

    tier_min: int | None = None
    tier_max: int | None = None
    tm = _TIER_PREFIX_RE.match(work)
    if tm:
        if tm.group("t1"):
            t1 = int(tm.group("t1"))
            t2 = int(tm.group("t2")) if tm.group("t2") else t1
            tier_min, tier_max = min(t1, t2), max(t1, t2)
        else:
            t_hi = int(tm.group("tle") or tm.group("let"))
            tier_min, tier_max = 1, t_hi
        work = tm.group("rest").strip()

    if min_v is None and max_v is None and tier_min is None:
        pm = _PLUS_PREFIX_RE.match(work)
        if pm and not re.match(r"^\+\d+\s+to\s+", work, re.I):
            min_v = float(pm.group("val"))
            work = pm.group("rest").strip()
        else:
            pcm = _PCT_PREFIX_RE.match(work)
            if pcm:
                min_v = float(pcm.group("val"))
                # Keep the roll for exact template matching, including inverted Trade2 stats.
                rest = pcm.group("rest").strip()
                if not rest.lower().startswith(("increased ", "reduced ")):
                    work = rest

    query_str = f"{domain}:{work}" if domain else work
    return _ParsedStatSpec(
        raw=raw_s,
        query=query_str,
        domain=domain,
        min_val=min_v,
        max_val=max_v,
        weight=weight,
        tier_min=tier_min,
        tier_max=tier_max,
    )


def _format_trade2_stat_entry(
    tid: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    weight: float | None = None,
    option_val: int | str | None = None,
) -> dict[str, Any]:
    """Emit canonical Trade2 stat filter object (`value.option` for option-based stats)."""
    base_id, encoded_option = split_trade_stat_id(tid)
    resolved_opt = option_val if option_val is not None else encoded_option

    val_obj: dict[str, Any] = {}
    if resolved_opt is not None:
        val_obj["option"] = resolved_opt
    if min_val is not None:
        val_obj["min"] = int(min_val) if float(min_val).is_integer() else round(float(min_val), 2)
    if max_val is not None:
        val_obj["max"] = int(max_val) if float(max_val).is_integer() else round(float(max_val), 2)
    if weight is not None:
        val_obj["weight"] = round(float(weight), 4)

    entry: dict[str, Any] = {"id": base_id}
    if val_obj:
        entry["value"] = val_obj
    return entry


def _resolve_spec_to_candidate(
    spec: _ParsedStatSpec,
    *,
    trade_cat: str | None,
    bundle: EE2Bundle,
    warnings: list[str],
) -> tuple[NaturalStatCandidate, float | None, float | None, str | None]:
    dom = spec.domain or "explicit"
    normalized_query = _normalize_shorthand_query(spec.query)
    cands = resolve_natural_stat(
        normalized_query,
        domain=dom,
        category=trade_cat,
        limit=3,
        bundle=bundle,
    )
    if not cands:
        raise ValueError(
            f"Unrecognized PoE2 trade stat {spec.raw!r}. "
            "Use `search_stats` (or `poe2 trade link --search-stats ...`) to find the exact stat."
        )
    best = cands[0]
    if (
        best.score < 108
        and len(cands) > 1
        and (cands[1].score == best.score or len(normalized_query.split()) == 1)
    ):
        suggestions = ", ".join(f"{c.ref} ({c.trade_ids[0]})" for c in cands)
        raise ValueError(f"Ambiguous stat {spec.raw!r}. Use a specific stat ID from {suggestions}")
    if best.score < 75:
        raise ValueError(f"Unrecognized PoE2 trade stat {spec.raw!r}. Try --search-stats.")
    if STAT_ID_RE.fullmatch(best.ref):
        tid = best.trade_ids[0]
        label = next((text for _, key, text in bundle.official_stats_flat if key == tid), None)
        if label is None:
            raise ValueError(f"Unknown Trade2 stat ID {tid!r}. Try --search-stats.")
        best.ref = label
    if len(best.trade_ids) > 1 and trade_cat:
        # The synced matcher groups local and global rolls with the same text.
        by_text = bundle.official_stats_by_domain.get(best.domain, {})
        local = by_text.get(best.ref + " (Local)")
        global_ids = by_text.get(best.ref)
        if local and global_ids:
            if "Attack Speed" in best.ref or "Accuracy Rating" in best.ref:
                local_roll = trade_cat.startswith("weapon.")
            else:
                local_roll = trade_cat.startswith("armour.") and trade_cat != "armour.quiver"
            best.trade_ids = local if local_roll else global_ids
    min_v = spec.min_val
    max_v = spec.max_val
    resolved_tier: str | None = None

    # Extract embedded roll from full mod lines like "+80 to maximum Life" or "Adds 20 to 35..."
    if (
        min_v is None
        and max_v is None
        and best.option_value is None
        and not best.equipment_filter_key
    ):
        bare_q = spec.query.split(":", 1)[1] if ":" in spec.query else spec.query
        if not bare_q.isascii():
            from poe2brain.i18n.modifiers import canonical_item_modifier

            bare_q = canonical_item_modifier(bare_q)
        matched: MatchedStat | None = match_mod_line(bare_q, domain=best.domain, bundle=bundle)
        if matched and matched.value is not None and matched.option_value is None:
            min_v = matched.value

    if spec.tier_min is not None and spec.tier_max is not None and not best.equipment_filter_key:
        tier_floor, tier_lbl = _resolve_mod_tier_floor(
            best.ref, trade_cat, spec.tier_min, spec.tier_max
        )
        if tier_floor is not None:
            if min_v is None:
                min_v = tier_floor
            resolved_tier = tier_lbl
        else:
            warnings.append(
                f"Could not resolve SQLite tier bounds for {spec.raw!r} "
                f"(category={trade_cat or 'any'}); kept stat without numeric tier floor."
            )

    _validate_range(min_v, max_v, spec.raw)
    return best, min_v, max_v, resolved_tier


def _validate_range(lo: float | None, hi: float | None, label: str) -> None:
    if any(v is not None and not math.isfinite(v) for v in (lo, hi)):
        raise ValueError(f"{label} requires finite bounds")
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"{label} minimum {lo} exceeds maximum {hi}")


def _set_range(
    filters_block: dict[str, Any],
    group: str,
    key: str,
    min_v: float | int | None = None,
    max_v: float | int | None = None,
) -> None:
    if min_v is None and max_v is None:
        return
    filters = filters_block.setdefault(group, {"filters": {}})["filters"]
    _intersect_bounds(filters.setdefault(key, {}), min_v, max_v)
    _validate_range(filters[key].get("min"), filters[key].get("max"), key)


def _intersect_bounds(bounds: dict[str, Any], min_v: float | None, max_v: float | None) -> None:
    if min_v is not None:
        bounds["min"] = max(bounds.get("min", min_v), min_v)
    if max_v is not None:
        bounds["max"] = min(bounds.get("max", max_v), max_v)


def _set_option(filters_block: dict[str, Any], group: str, key: str, opt: str) -> None:
    filters_block.setdefault(group, {"filters": {}})["filters"][key] = {"option": opt}


def _set_tri_bool(filters_block: dict[str, Any], group: str, key: str, val: bool | None) -> None:
    if val is not None:
        _set_option(filters_block, group, key, "true" if val else "false")


def _infer_category_from_item(
    *,
    base_type: str | None,
    unique_name: str | None,
    bundle: EE2Bundle,
) -> str | None:
    """Infer Trade2 category from `base_type` or `unique_name` for stat/tier disambiguation."""
    if base_type:
        hits = bundle.find_item(base_type.strip(), namespace="ITEM") or bundle.find_item(
            base_type.strip()
        )
        if hits:
            cat_raw = (hits[0].get("craftable") or {}).get("category")
            if cat_raw:
                return resolve_slot_or_category(cat_raw)
    if unique_name:
        hits = bundle.find_item(unique_name.strip(), namespace="UNIQUE") or bundle.find_item(
            unique_name.strip()
        )
        if hits:
            hit0 = hits[0]
            base = (hit0.get("unique") or {}).get("base")
            if base:
                base_hits = bundle.find_item(base, namespace="ITEM")
                if base_hits:
                    cat_raw = (base_hits[0].get("craftable") or {}).get("category")
                    if cat_raw:
                        return resolve_slot_or_category(cat_raw)
            tags = {str(t).lower() for t in (hit0.get("tags") or ())}
            if "jewel" in tags:
                return "jewel"
    return None


def _build_cn_filter_guide(
    *,
    category: str | None,
    base_type: str | None,
    unique_name: str | None,
    resolved_filters: Sequence[ResolvedStatFilter],
    max_price: float | int | str | None,
    min_ilvl: int | None,
    corrupted: bool | None,
) -> list[str]:
    from poe2brain.i18n.catalog import get_locale_catalog

    labels = get_locale_catalog().trade_stat_labels.get("zh-CN", {})
    guide: list[str] = [CN_LOGIN_GUIDE, "交易状态为立即购买（securable）。"]
    if unique_name:
        guide.append(f"传奇名称: {unique_name}")
    if base_type:
        guide.append(f"基底类型: {base_type}")
    if category:
        guide.append(f"物品分类: {category}")
    if min_ilvl is not None:
        guide.append(f"物品等级 >= {min_ilvl}")
    if corrupted is not None:
        guide.append(f"已腐化: {'是' if corrupted else '否'}")
    if max_price is not None:
        guide.append(f"价格上限: {max_price}")
    for rf in resolved_filters:
        bounds = []
        if rf.min is not None:
            bounds.append(f">={rf.min:g}")
        if rf.max is not None:
            bounds.append(f"<={rf.max:g}")
        if rf.weight is not None:
            bounds.append(f"weight={rf.weight:g}")
        if rf.option is not None:
            bounds.append(f"option={rf.option}")
        b_txt = f" ({', '.join(bounds)})" if bounds else ""
        stat_id = rf.trade_ids[0] if rf.trade_ids else ""
        if rf.option is not None and "|" not in stat_id:
            stat_id = f"{stat_id}|{rf.option}"
        label = labels.get(stat_id, rf.label)
        guide.append(f"[{rf.group_type}/{rf.domain}] {label}{b_txt}")
    return guide


def is_valid_trade2_url(url: str) -> bool:
    """Return True iff `url` targets an official HTTPS PoE2 Trade2 search/exchange route."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urlparse(url.strip())
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port is not None
        ):
            return False
        host = (parsed.hostname or "").lower()
        path = parsed.path or ""
    except ValueError:
        return False
    if ".." in path.split("/"):
        return False
    if host == "www.pathofexile.com":
        return path.startswith(("/trade2/search/poe2", "/trade2/exchange/poe2"))
    if host == "poe.game.qq.com":
        return path == "/trade2" or path.startswith("/trade2/")
    return False


def resolve_trade_status(
    status: str = "securable",
    *,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
) -> str:
    """Resolve and validate the Trade2 listing status using canonical precedence."""
    if online and (securable or buyout_only):
        raise ValueError("Choose online or instant buyout, not both.")
    if online:
        resolved = "online"
    elif securable or buyout_only:
        resolved = "securable"
    elif securable is False or buyout_only is False:
        resolved = "available"
    else:
        resolved = status
    status_norm = resolved.strip().lower()
    if status_norm not in VALID_STATUS_OPTIONS:
        raise ValueError(
            f"Invalid status {resolved!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
        )
    return status_norm


def open_trade_links(urls: Sequence[str]) -> None:
    """Open each validated Trade2 URL once, spacing browser requests on the shared IP."""
    import time
    import webbrowser

    valid_urls = [u.strip() for u in dict.fromkeys(urls) if is_valid_trade2_url(u)]
    for index, url in enumerate(valid_urls):
        if index:
            time.sleep(TRADE_SEARCH_INTERVAL)
        webbrowser.open(url)


def affix_filter(side: str, count: str | None = None) -> dict[str, Any]:
    if count is None:
        return {"id": f"pseudo.pseudo_number_of_empty_{side}_mods", "value": {"min": 1}}
    match = re.fullmatch(r"([0-3]?)\.\.([0-3]?)", count.strip())
    if not match or not any(match.groups()):
        raise ValueError(f"Use min..max for {side}_count, e.g. 1..1")
    bounds = {k: int(v) for k, v in zip(("min", "max"), match.groups(), strict=True) if v}
    _validate_range(bounds.get("min"), bounds.get("max"), side)
    return {"id": f"pseudo.pseudo_number_of_{side}_mods", "value": bounds}


def semi_finished_filters(filters: dict[str, Any]) -> None:
    for key in ("corrupted", "desecrated", "sanctified"):
        _set_tri_bool(filters, "misc_filters", key, False)
    filters.get("trade_filters", {}).get("filters", {}).pop("account", None)


def exalted_price_bounds(price: dict[str, Any], rates: Mapping[str, float]) -> None:
    currency = price.pop("option", None)
    if currency in (None, "exalted", "exalted_divine"):
        return
    if currency not in rates:
        raise ValueError(f"Missing {currency} exchange rate. Supply an Exalted price.")
    for key in ("min", "max"):
        if key in price:
            price[key] = round(price[key] * rates[currency], 4)


def build_trade_link(
    *,
    # Preset & League / Mode
    preset: str | None = None,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
    from_build: str | None = None,
    league: str = DEFAULT_LEAGUE,
    status: str = "securable",
    sort: str | Mapping[str, str] | None = None,
    live: bool = True,
    fetch_sample: int = 0,
    # Item identity & type filters
    category: str | None = None,
    slot: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    # Composable stat groups
    stats: Sequence[Any] | Mapping[str, Any] | None = None,
    any_stats: Sequence[Any] | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: Sequence[Mapping[str, Any]] | None = None,
    weight_groups: Sequence[Mapping[str, Any]] | None = None,
    weighted_stats: Mapping[str, float] | Sequence[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: Sequence[Any] | None = None,
    # Equipment filters
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    max_pdps: float | None = None,
    min_edps: float | None = None,
    max_edps: float | None = None,
    min_aps: float | None = None,
    max_aps: float | None = None,
    min_crit: float | None = None,
    max_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    max_ar: int | None = None,
    min_ev: int | None = None,
    max_ev: int | None = None,
    min_es: int | None = None,
    max_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    max_block: int | None = None,
    min_spirit: int | None = None,
    max_spirit: int | None = None,
    min_sockets: int | None = None,
    max_rune_sockets: int | None = None,
    min_rune_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    # Requirements
    max_level: int | None = None,
    min_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    # Endgame / Waystone / Tablet filters
    min_map_tier: int | None = None,
    max_map_tier: int | None = None,
    min_revives: int | None = None,
    min_pack_size: int | None = None,
    min_map_bonus: int | None = None,
    min_map_iir: int | None = None,
    min_map_gold: int | None = None,
    min_map_exp: int | None = None,
    ultimatum_hint: str | None = None,
    # Misc / Craft-state filters
    empty_prefix: bool = False,
    empty_suffix: bool = False,
    prefix_count: str | None = None,
    suffix_count: str | None = None,
    undesecrated: bool = False,
    unsanctified: bool = False,
    semi_finished_preset: str | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    min_gem_sockets: int | None = None,
    max_gem_sockets: int | None = None,
    gem_level: int | None = None,
    gem_sockets: int | None = None,
    min_area_level: int | None = None,
    min_stack_size: int | None = None,
    min_unidentified_tier: int | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    twice_corrupted: bool | None = None,
    identified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    veiled: bool | None = None,
    sanctified: bool | None = None,
    mirrored: bool | None = None,
    crafted: bool | None = None,
    mutated: bool | None = None,
    foreseeing: bool | None = None,
    # Trade filters
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    indexed: str | None = None,
    collapse_by_account: bool = False,
    sale_type: str | None = None,
    seller_account: str | None = None,
    # Bulk Currency Exchange mode
    exchange_want: str | Sequence[str] | None = None,
    exchange_have: str | Sequence[str] | None = None,
    min_stock: int | None = None,
    # Dependency injection
    bundle: EE2Bundle | None = None,
    trade2_client: Trade2Client | None = None,
    defer_price_conversion: bool = False,
    adaptive: bool = False,
) -> TradeLinkResult:
    """Build a verified PoE2 Trade2 search or bulk exchange URL for any trade scenario."""
    if bundle is None:
        bundle = get_default_bundle()

    if (base_type and not base_type.isascii()) or (unique_name and not unique_name.isascii()):
        from poe2brain.i18n.resolver import resolve_entity

        if base_type:
            base_type = resolve_entity(base_type, category="base_item") or base_type
        if unique_name:
            unique_name = resolve_entity(unique_name, category="unique") or unique_name

    realm = get_game_realm()
    is_cn = realm == GameRealm.CN
    resolved_league = trade_league(league)
    if weight_groups and resolved_league.lower() not in (
        CURRENT_LEAGUE.lower(),
        "standard",
        CN_LEAGUE,
        "永久",
    ):
        raise ValueError("Multiple weighted groups require Softcore Trade.")
    realm_str = realm.value if realm is not None else "international"

    status_norm = resolve_trade_status(
        status, buyout_only=buyout_only, securable=securable, online=online
    )

    if adaptive:
        if is_cn or exchange_want or exchange_have:
            raise ValueError("Adaptive search requires an international weighted item search")
        status_norm = "securable"

    # Bulk Currency Exchange Mode
    if exchange_want is not None or exchange_have is not None:
        if not exchange_want or not exchange_have:
            raise ValueError(
                "Bulk exchange mode requires both `exchange_want` and `exchange_have`."
            )
        want_raw = [exchange_want] if isinstance(exchange_want, str) else list(exchange_want)
        have_raw = [exchange_have] if isinstance(exchange_have, str) else list(exchange_have)
        want_slugs = [_resolve_exchange_slug(x, bundle) for x in want_raw]
        have_slugs = [_resolve_exchange_slug(x, bundle) for x in have_raw]
        if is_cn:
            tags = _cn_exchange_names()
            for slug in want_slugs + have_slugs:
                if slug not in tags:
                    raise ValueError(f"国服兑换表未收录 {slug!r}，请核对通货名称。")
        ex_inner: dict[str, Any] = {
            "status": {"option": status_norm},
            "have": have_slugs,
            "want": want_slugs,
        }
        if min_stock is not None and min_stock > 0:
            ex_inner["minimum"] = int(min_stock)
        ex_web_payload = {"exchange": ex_inner}
        prefilled = build_exchange_trade_url(resolved_league, exchange_payload=ex_web_payload)
        warnings: list[str] = []
        retry_after = None
        verified = False
        qid: str | None = None
        total_matches: int | None = None
        trade_url = prefilled
        cn_guide = (
            [
                CN_LOGIN_GUIDE,
                f"兑换状态为 {status_norm}，登录前无法验证报价和状态。",
                f"想买 (want): {', '.join(want_raw)} ({', '.join(want_slugs)})",
                f"支付 (have): {', '.join(have_raw)} ({', '.join(have_slugs)})",
            ]
            if is_cn
            else []
        )

        if live and not is_cn:
            owns_client = trade2_client is None
            client = trade2_client or Trade2Client()
            try:
                ex_resp = client.exchange(
                    have=have_slugs,
                    want=want_slugs,
                    league=resolved_league,
                    status_option=status_norm,
                    minimum=min_stock,
                )
                verified = True
                qid = ex_resp.id or None
                total_matches = ex_resp.total
                trade_url = build_exchange_trade_url(
                    resolved_league,
                    query_id=qid,
                    exchange_payload=ex_web_payload,
                )
                if total_matches == 0:
                    warnings.append(
                        "Live Trade2 exchange returned 0 offers for this pair; "
                        "try lowering min_stock or using Alva's Currency Exchange in-game."
                    )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 400:
                    raise ValueError(
                        f"GGG Trade2 exchange rejected query (400): {exc.response.text[:300]}"
                    ) from exc
                warnings.append(
                    f"Live exchange check failed (HTTP {exc.response.status_code}); "
                    "returned stateless prefilled URL."
                )
            except TradeRateLimited as exc:
                retry_after = exc.retry_after
                warnings.append(str(exc))
            except (httpx.HTTPError, OSError) as exc:
                warnings.append(
                    f"Live exchange check unavailable ({type(exc).__name__}); "
                    "returned stateless prefilled URL."
                )
            finally:
                if owns_client:
                    client.close()

        return TradeLinkResult(
            mode="exchange",
            retry_after_seconds=retry_after,
            league=resolved_league,
            realm=realm_str,
            trade_url=trade_url,
            prefilled_url=prefilled,
            verified=verified,
            query_id=qid,
            total_matches=total_matches,
            status=status_norm,
            trade2_query=ex_web_payload,
            summary=(
                f"Bulk Exchange: want {', '.join(want_slugs)} for {', '.join(have_slugs)} "
                f"({resolved_league})"
            ),
            warnings=warnings,
            cn_market_url=CN_MARKET_URL if is_cn else None,
            cn_filter_guide=cn_guide,
        )

    if semi_finished_preset:
        if semi_finished_preset == "magic_essence":
            rarity = "magic"
            prefix_count = suffix_count = "1..1"
        elif semi_finished_preset == "exact1_alloy":
            rarity = "rare"
            if not suffix_count:
                prefix_count = "1..1"
        elif semi_finished_preset == "open_desecrate":
            rarity = "rare"
            if empty_prefix:
                suffix_count = "3..3"
            else:
                prefix_count, empty_suffix = "3..3", True
        elif semi_finished_preset == "3pref_battle":
            rarity = "rare"
            category = category or "weapon.crossbow"
            prefix_count, suffix_count = "3..3", suffix_count or "1..3"
        else:
            raise ValueError(f"Unknown semi-finished preset {semi_finished_preset!r}")
    if undesecrated:
        desecrated = False
    if unsanctified:
        sanctified = False

    # Apply Preset (Composable with Caller Overrides)
    resolved_preset_name: str | None = None
    p_spec: TradeLinkPreset | None = None
    preset_stats: list[Any] = []
    preset_any_stats: list[Any] = []
    preset_min_any: int | None = None

    if preset:
        p_key = _PRESET_ALIAS_MAP.get(preset.strip().lower())
        if not p_key:
            avail = ", ".join(sorted(TRADE_LINK_PRESETS))
            raise ValueError(f"Unknown trade preset {preset!r}. Available presets: {avail}")
        p_spec = TRADE_LINK_PRESETS[p_key]
        resolved_preset_name = p_spec.name
        if category is None:
            category = p_spec.category
        if rarity is None and not unique_name:
            rarity = p_spec.rarity
        if min_ilvl is None:
            min_ilvl = p_spec.min_ilvl
        if min_pdps is None:
            min_pdps = p_spec.min_pdps
        if min_edps is None:
            min_edps = p_spec.min_edps
        if min_spirit is None:
            min_spirit = p_spec.min_spirit
        if min_crit is None:
            min_crit = p_spec.min_crit
        if min_ar is None:
            min_ar = p_spec.min_ar
        if min_ev is None:
            min_ev = p_spec.min_ev
        if min_es is None:
            min_es = p_spec.min_es
        if min_block is None:
            min_block = p_spec.min_block
        if min_map_tier is None:
            min_map_tier = p_spec.min_map_tier
        if min_map_bonus is None:
            min_map_bonus = p_spec.min_map_bonus
        if min_pack_size is None:
            min_pack_size = p_spec.min_pack_size
        if corrupted is None:
            corrupted = p_spec.corrupted
        if mirrored is None:
            mirrored = p_spec.mirrored
        if sanctified is None:
            sanctified = p_spec.sanctified
        if fractured is None:
            fractured = p_spec.fractured
        if (
            sort is None
            and not (weighted_stats or weight_groups or from_build)
            and (p_spec.sort != "price_asc" or max_price is None)
        ):
            sort = p_spec.sort
        preset_stats = list(p_spec.stats)
        preset_any_stats = list(p_spec.any_stats)
        preset_min_any = p_spec.min_any_match

    trade_cat = resolve_slot_or_category(category) or resolve_slot_or_category(slot)
    stat_cat = trade_cat or _infer_category_from_item(
        base_type=base_type, unique_name=unique_name, bundle=bundle
    )
    build_context = None
    if from_build is not None:
        from poe2brain.trade.build_search import build_preferences

        build_context = build_preferences(from_build, stat_cat, bundle, slot=slot or category)
        custom = (
            list(weighted_stats.items())
            if isinstance(weighted_stats, Mapping)
            else list(weighted_stats or [])
        )
        weighted_stats = [*custom, *build_context["weights"].items()]
        if max_level is None:
            max_level = build_context["max_level"]
        if max_str is None:
            max_str = build_context["max_str"]
        if max_dex is None:
            max_dex = build_context["max_dex"]
        if max_int is None:
            max_int = build_context["max_int"]
        if min_spirit is None:
            min_spirit = build_context["min_spirit"]
        if min_pdps is None:
            min_pdps = build_context.get("min_pdps")
        if min_edps is None:
            min_edps = build_context.get("min_edps")
        if min_dps is None:
            min_dps = build_context.get("min_dps")

    soft_resists = (
        resolved_preset_name == "tri_res_life"
        and max_price is not None
        and not weighted_stats
        and not weight_groups
        and sort is None
        and min_weight is None
        and max_weight is None
    )
    warnings: list[str] = []
    if is_cn:
        if status_norm != "securable":
            warnings.append(f"国服市集只列出立即购买，已将 {status_norm} 改为 securable。")
        status_norm = "securable"
        if live:
            warnings.append("国服市集需登录，已生成预填链接，未查询实时价格或匹配数量。")
    if soft_resists:
        preset_stats = []
        weighted_stats = {"total life": 1, "total res": 2}
        min_weight = 120
        warnings.append(
            "Budgeted tri_res_life scores Life plus twice total Resistance. "
            "Pass explicit stat floors to require specific rolls."
        )
    if p_spec is not None and p_spec.patch_1_0_warning:
        warnings.append(p_spec.patch_1_0_warning)
    resolved_filters: list[ResolvedStatFilter] = []
    filters_block: dict[str, Any] = {}

    if trade_cat:
        _set_option(filters_block, "type_filters", "category", trade_cat)

    # Rarity handling
    if rarity is not None:
        rar_norm = _RARITY_ALIASES.get(rarity.strip().lower(), rarity.strip().lower())
        if rar_norm not in VALID_RARITY_OPTIONS:
            raise ValueError(
                f"Invalid rarity {rarity!r}; expected one of {sorted(VALID_RARITY_OPTIONS)}"
            )
        _set_option(filters_block, "type_filters", "rarity", rar_norm)
    elif unique_name:
        _set_option(filters_block, "type_filters", "rarity", "unique")

    _set_range(filters_block, "type_filters", "ilvl", min_ilvl, max_ilvl)
    _set_range(filters_block, "type_filters", "quality", min_quality, max_quality)

    _set_range(filters_block, "equipment_filters", "dps", min_dps, max_dps)
    _set_range(filters_block, "equipment_filters", "pdps", min_pdps, max_pdps)
    _set_range(filters_block, "equipment_filters", "edps", min_edps, max_edps)
    _set_range(filters_block, "equipment_filters", "aps", min_aps, max_aps)
    _set_range(filters_block, "equipment_filters", "crit", min_crit, max_crit)
    _set_range(filters_block, "equipment_filters", "reload_time", None, max_reload_time)
    _set_range(filters_block, "equipment_filters", "ar", min_ar, max_ar)
    _set_range(filters_block, "equipment_filters", "ev", min_ev, max_ev)
    _set_range(filters_block, "equipment_filters", "es", min_es, max_es)
    _set_range(filters_block, "equipment_filters", "ward", min_ward, None)
    _set_range(filters_block, "equipment_filters", "block", min_block, max_block)
    _set_range(
        filters_block, "equipment_filters", "total_augment_sockets", min_sockets, max_sockets
    )
    _set_range(filters_block, "equipment_filters", "rune_sockets", min_empty_sockets, None)

    _set_range(
        filters_block, "equipment_filters", "rune_sockets", min_rune_sockets, max_rune_sockets
    )

    # Requirements
    _set_range(filters_block, "req_filters", "lvl", min_level, max_level)
    _set_range(filters_block, "req_filters", "str", None, max_str)
    _set_range(filters_block, "req_filters", "dex", None, max_dex)
    _set_range(filters_block, "req_filters", "int", None, max_int)

    # Map / Endgame filters
    _set_range(filters_block, "map_filters", "map_tier", min_map_tier, max_map_tier)
    _set_range(filters_block, "map_filters", "map_revives", min_revives, None)
    _set_range(filters_block, "map_filters", "map_packsize", min_pack_size, None)
    _set_range(filters_block, "map_filters", "map_bonus", min_map_bonus, None)
    _set_range(filters_block, "map_filters", "map_iir", min_map_iir, None)
    _set_range(filters_block, "map_filters", "map_gold", min_map_gold, None)
    _set_range(filters_block, "map_filters", "map_experience", min_map_exp, None)
    if ultimatum_hint is not None:
        hint_norm = ultimatum_hint.strip().title()
        if hint_norm not in VALID_ULTIMATUM_HINTS:
            raise ValueError(
                f"Invalid ultimatum_hint {ultimatum_hint!r}; "
                f"expected one of {sorted(VALID_ULTIMATUM_HINTS)}"
            )
        _set_option(filters_block, "map_filters", "ultimatum_hint", hint_norm)

    # Misc / Craft-state filters
    _set_range(filters_block, "misc_filters", "gem_level", gem_level, gem_level)
    _set_range(filters_block, "misc_filters", "gem_sockets", gem_sockets, gem_sockets)
    _set_range(filters_block, "misc_filters", "gem_level", min_gem_level, max_gem_level)
    _set_range(filters_block, "misc_filters", "gem_sockets", min_gem_sockets, max_gem_sockets)
    _set_range(filters_block, "misc_filters", "area_level", min_area_level, None)
    _set_range(filters_block, "misc_filters", "stack_size", min_stack_size, None)
    _set_range(filters_block, "misc_filters", "unidentified_tier", min_unidentified_tier, None)
    if (
        max_price is not None
        and corrupted is None
        and twice_corrupted is not True
        and (unique_name or (stat_cat or "").startswith(("weapon", "armour", "accessory")))
    ):
        corrupted = False
    if isinstance(corrupted, str):
        if corrupted not in ("yes", "no", "any"):
            raise ValueError("corrupted must be yes, no or any")
        corrupted = {"yes": True, "no": False, "any": None}[corrupted]
    _set_tri_bool(filters_block, "misc_filters", "corrupted", corrupted)
    _set_tri_bool(filters_block, "misc_filters", "twice_corrupted", twice_corrupted)
    _set_tri_bool(filters_block, "misc_filters", "identified", identified)
    _set_tri_bool(filters_block, "misc_filters", "fractured_item", fractured)
    _set_tri_bool(filters_block, "misc_filters", "desecrated", desecrated)
    _set_tri_bool(filters_block, "misc_filters", "veiled", veiled)
    _set_tri_bool(filters_block, "misc_filters", "sanctified", sanctified)
    _set_tri_bool(filters_block, "misc_filters", "mirrored", mirrored)
    _set_tri_bool(filters_block, "misc_filters", "crafted", crafted)
    _set_tri_bool(filters_block, "misc_filters", "mutated", mutated)
    _set_tri_bool(filters_block, "misc_filters", "foreseeing", foreseeing)

    # Trade filters (price, gold fee, indexed, collapse, sale_type, seller)
    min_p_amt, min_p_cur = _parse_price_bound(min_price)
    max_p_amt, max_p_cur = _parse_price_bound(max_price)
    if adaptive:
        from poe2brain.trade.value_picks import _resolve_currency_rates_with_provenance

        rate_client = (trade2_client or Trade2Client()) if live else None
        try:
            rates, _, rate_source, fallback = _resolve_currency_rates_with_provenance(
                resolved_league, trade2_client=rate_client, allow_live=live, probe_exchange=False
            )
        finally:
            if rate_client is not None and trade2_client is None:
                rate_client.close()
        for cur in {min_p_cur, max_p_cur} & fallback:
            warnings.append(f"Using fallback rate of {rates[cur]:g} Ex per {cur}.")
        if not price_currency:
            for unit in (min_p_cur, max_p_cur):
                if unit and unit not in rates:
                    raise ValueError(f"Missing {unit} exchange rate")
            if min_p_cur:
                min_p_amt = round(min_p_amt * rates[min_p_cur], 4)
            if max_p_cur:
                max_p_amt = round(max_p_amt * rates[max_p_cur], 4)
            min_p_cur = max_p_cur = None
    if max_p_cur and min_p_cur and max_p_cur != min_p_cur:
        raise ValueError(
            f"Conflicting min_price currency ({min_p_cur}) and max_price currency ({max_p_cur})."
        )
    eff_cur = max_p_cur or min_p_cur
    if price_currency is not None:
        c_low = price_currency.strip().lower()
        c_alias = {"d": "divine", "div": "divine", "c": "chaos", "e": "exalted", "ex": "exalted"}
        explicit = c_alias.get(c_low, _COMMON_EXCHANGE_SLUGS.get(c_low, c_low))
        if eff_cur and eff_cur != explicit:
            raise ValueError(
                f"Conflicting price currency ({eff_cur}) and price_currency ({explicit})."
            )
        eff_cur = explicit
        if eff_cur not in VALID_PRICE_CURRENCIES:
            raise ValueError(
                f"Invalid price_currency {price_currency!r}; "
                f"expected one of {sorted(VALID_PRICE_CURRENCIES)}"
            )
    elif eff_cur == "exalted":
        # Exalted-equivalent searches include Divine listings unless explicitly restricted.
        eff_cur = None
    _validate_range(min_p_amt, max_p_amt, "price")
    if min_p_amt is not None or max_p_amt is not None or eff_cur is not None:
        price_obj: dict[str, Any] = {}
        if eff_cur is not None:
            price_obj["option"] = eff_cur
        if min_p_amt is not None:
            price_obj["min"] = int(min_p_amt) if min_p_amt.is_integer() else min_p_amt
        if max_p_amt is not None:
            price_obj["max"] = int(max_p_amt) if max_p_amt.is_integer() else max_p_amt
        filters_block.setdefault("trade_filters", {"filters": {}})["filters"]["price"] = price_obj

    _set_range(filters_block, "trade_filters", "fee", None, max_gold_fee)
    if indexed is not None:
        idx_norm = indexed.strip().lower()
        if idx_norm not in VALID_INDEXED_OPTIONS:
            raise ValueError(
                f"Invalid indexed {indexed!r}; expected one of {sorted(VALID_INDEXED_OPTIONS)}"
            )
        _set_option(filters_block, "trade_filters", "indexed", idx_norm)
    if collapse_by_account:
        _set_option(filters_block, "trade_filters", "collapse", "true")
    if sale_type is not None:
        st_norm = sale_type.strip().lower()
        if st_norm not in VALID_SALE_TYPE_OPTIONS:
            raise ValueError(
                f"Invalid sale_type {sale_type!r}; "
                f"expected one of {sorted(VALID_SALE_TYPE_OPTIONS)}"
            )
        _set_option(filters_block, "trade_filters", "sale_type", st_norm)
    if seller_account:
        filters_block.setdefault("trade_filters", {"filters": {}})["filters"]["account"] = {
            "input": seller_account.strip()
        }

    # Stat Groups Construction
    and_by_stat: dict[tuple[str, int | str | None], dict[str, Any]] = {}
    auto_count_groups: list[dict[str, Any]] = []
    explicit_groups: list[dict[str, Any]] = []

    # Smart Spirit routing (sceptres use equipment_filters.spirit; other slots use Spirit stat mod)
    if min_spirit is not None or max_spirit is not None:
        if stat_cat in (None, "weapon.sceptre"):
            _set_range(filters_block, "equipment_filters", "spirit", min_spirit, max_spirit)
        else:
            preset_stats.append(("spirit", min_spirit, max_spirit))

    # Each sum has its own bounds and ID namespace. The first sum is the default sort.
    groups = list(weight_groups or [])
    if weighted_stats:
        groups.insert(0, {"stats": weighted_stats, "min": min_weight, "max": max_weight})
    elif min_weight is not None or max_weight is not None:
        raise ValueError("Weight bounds require weighted stats.")
    for index, group in enumerate(groups):
        if not isinstance(group, Mapping) or group.keys() - {"stats", "min", "max"}:
            raise ValueError("Use stats, min and max in a weight group.")
        terms = group.get("stats")
        if not terms or not isinstance(terms, (Mapping, list, tuple)):
            raise ValueError("Each weight group requires nonempty stats.")
        if isinstance(terms, Mapping) and any(type(v) not in (int, float) for v in terms.values()):
            raise ValueError("Weights must be numbers.")
        bounds = {k: v for k in ("min", "max") if (v := group.get(k)) is not None}
        if any(type(v) not in (int, float) for v in bounds.values()):
            raise ValueError("Weight bounds must be numbers.")
        _validate_range(bounds.get("min"), bounds.get("max"), f"weight group {index}")
        weight_filters: list[dict[str, Any]] = []
        w_items = [
            _parse_stat_spec(term, expect_weight=True)
            for term in (terms.items() if isinstance(terms, Mapping) else terms)
        ]
        seen_w_ids: set[str] = set()
        for spec in w_items:
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            _validate_range(min_v, max_v, spec.raw)
            if best.equipment_filter_key or best.option_value is not None:
                raise ValueError(f"Use a numeric stat for weighting {spec.raw!r}.")
            w_val = spec.weight if spec.weight is not None else 1.0
            if not math.isfinite(w_val) or not round(w_val, 4):
                raise ValueError(f"Invalid weight for {spec.raw!r}. Use a finite non-zero weight.")
            ids = [tid for tid in best.trade_ids if tid not in seen_w_ids]
            if not ids:
                continue
            if len(weight_filters) + len(ids) > 35:
                raise ValueError("At most 35 weighted terms are supported.")
            seen_w_ids.update(ids)
            weight_filters.extend(
                _format_trade2_stat_entry(tid, min_val=min_v, max_val=max_v, weight=w_val)
                for tid in ids
            )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=ids,
                    min=min_v,
                    max=max_v,
                    weight=w_val,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="weight",
                )
            )

        w_grp: dict[str, Any] = {"type": "weight", "filters": weight_filters}
        if bounds:
            w_grp["value"] = bounds
        explicit_groups.append(w_grp)

    # 2. AND stats (preset + user stats)
    raw_and_list: list[Any] = list(preset_stats)
    if isinstance(stats, Mapping):
        for k, v in stats.items():
            if isinstance(v, Mapping):
                raw_and_list.append({"stat": str(k), **v})
            elif isinstance(v, tuple) and len(v) == 2:
                raw_and_list.append((str(k), v[0], v[1]))
            elif isinstance(v, (int, float)):
                raw_and_list.append((str(k), float(v), None))
            else:
                raw_and_list.append(str(k))
    elif stats:
        raw_and_list.extend(stats)

    for raw_item in raw_and_list:
        spec = _parse_stat_spec(raw_item)
        best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
            spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
        )
        if best.equipment_filter_key:
            _set_range(filters_block, "equipment_filters", best.equipment_filter_key, min_v, max_v)
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain="property",
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    equipment_filter_key=best.equipment_filter_key,
                    group_type="property",
                )
            )
            continue

        entries = [
            _format_trade2_stat_entry(
                tid,
                min_val=min_v,
                max_val=max_v,
                option_val=best.option_value,
            )
            for tid in best.trade_ids
        ]
        if len(entries) == 1:
            entry = entries[0]
            value = entry.get("value", {})
            key = (entry["id"], value.get("option"))
            if key in and_by_stat and value:
                _intersect_bounds(
                    and_by_stat[key].setdefault("value", {}), value.get("min"), value.get("max")
                )
            else:
                and_by_stat.setdefault(key, entry)
        else:
            auto_count_groups.append({"type": "count", "value": {"min": 1}, "filters": entries})
        resolved_filters.append(
            ResolvedStatFilter(
                raw=spec.raw,
                label=best.ref,
                domain=best.domain,
                trade_ids=list(best.trade_ids),
                min=min_v,
                max=max_v,
                option=best.option_value,
                resolved_tier=resolved_tier,
                group_type="and",
            )
        )

    # 3. Count groups (preset any_stats + top-level any_stats + explicit count_groups)
    all_count_specs: list[dict[str, Any]] = []
    if not (any_stats or preset_any_stats) and (
        min_any_match is not None or max_any_match is not None
    ):
        raise ValueError("Count bounds require --count-stat or any_stats.")
    if any_stats:
        all_count_specs.append(
            {
                "min": min_any_match if min_any_match is not None else (preset_min_any or 1),
                "max": max_any_match,
                "stats": list(any_stats),
            }
        )
    elif preset_any_stats:
        all_count_specs.append(
            {
                "min": min_any_match if min_any_match is not None else (preset_min_any or 1),
                "max": max_any_match,
                "stats": list(preset_any_stats),
            }
        )
    if count_groups:
        for cg in count_groups:
            all_count_specs.append(dict(cg))

    for cg in all_count_specs:
        cg_stats = cg.get("stats") or cg.get("filters") or []
        if not cg_stats:
            continue
        cg_filters: list[dict[str, Any]] = []
        seen_cg_ids: set[str] = set()
        for raw_item in cg_stats:
            spec = _parse_stat_spec(raw_item)
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            if best.equipment_filter_key:
                raise ValueError(f"Equipment property {spec.raw!r} cannot be counted as a stat.")
            for tid in best.trade_ids:
                if tid not in seen_cg_ids:
                    seen_cg_ids.add(tid)
                    cg_filters.append(
                        _format_trade2_stat_entry(
                            tid,
                            min_val=min_v,
                            max_val=max_v,
                            option_val=best.option_value,
                        )
                    )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="count",
                )
            )
        if cg_filters:
            val_obj: dict[str, Any] = {}
            cg_min = cg.get("min")
            cg_max = cg.get("max")
            if cg_min is not None:
                val_obj["min"] = int(cg_min)
            if cg_max is not None:
                val_obj["max"] = int(cg_max)
            if not val_obj:
                val_obj["min"] = 1
            _validate_range(val_obj.get("min"), val_obj.get("max"), "count")
            if any(v < 0 or v > len(cg_filters) for v in val_obj.values()):
                raise ValueError(f"Count must be between 0 and {len(cg_filters)} distinct stats")
            explicit_groups.append({"type": "count", "value": val_obj, "filters": cg_filters})

    # 4. Exclude (`not`) group
    if exclude_stats:
        not_filters: list[dict[str, Any]] = []
        seen_not_ids: set[str] = set()
        for raw_item in exclude_stats:
            spec = _parse_stat_spec(raw_item)
            best, min_v, max_v, resolved_tier = _resolve_spec_to_candidate(
                spec, trade_cat=stat_cat, bundle=bundle, warnings=warnings
            )
            if best.equipment_filter_key:
                raise ValueError(f"Equipment property {spec.raw!r} cannot be excluded as a stat.")
            for tid in best.trade_ids:
                if tid not in seen_not_ids:
                    seen_not_ids.add(tid)
                    not_filters.append(
                        _format_trade2_stat_entry(
                            tid,
                            min_val=min_v,
                            max_val=max_v,
                            option_val=best.option_value,
                        )
                    )
            resolved_filters.append(
                ResolvedStatFilter(
                    raw=spec.raw,
                    label=best.ref,
                    domain=best.domain,
                    trade_ids=list(best.trade_ids),
                    min=min_v,
                    max=max_v,
                    option=best.option_value,
                    resolved_tier=resolved_tier,
                    group_type="not",
                )
            )
        if not_filters:
            explicit_groups.append({"type": "not", "filters": not_filters})

    # Official PoE2 1.0.0 stat/slot warnings (unconditional)
    if resolved_filters:
        filter_texts = [f"{rf.raw} {rf.label}".lower() for rf in resolved_filters]
        if stat_cat == "armour.gloves" and any("critical damage bonus" in t for t in filter_texts):
            warnings.append(
                "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
                "Critical Damage Bonus was removed from Gloves and replaced with Critical Hit "
                "Chance."
            )
        if stat_cat in ("weapon.wand", "weapon.staff", "armour.focus") and any(
            "level of" in t and "spell" in t for t in filter_texts
        ):
            warnings.append(
                "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
                "+Level of Spell Skills on Staves, Wands, and Foci moved from Suffix to Prefix "
                "and was lowered (Staff up to +4 all / +5 specific, Wand +3/+4, Focus +1); "
                "% increased Spell/Type Damage prefixes became % More Damage."
            )
        if (
            stat_cat == "armour.quiver"
            and resolved_preset_name != "triple_flat_quiver"
            and any(
                any(el in t for el in ("fire damage", "cold damage", "lightning damage"))
                and "to attacks" in t
                for t in filter_texts
            )
        ):
            warnings.append(
                "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
                "Quivers no longer roll Added Fire, Cold, or Lightning Damage to Attacks "
                "(only Physical flat damage remains)."
            )
        if stat_cat == "jewel" and any("critical hit chance" in t for t in filter_texts):
            warnings.append(
                "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
                "Critical Hit Chance was removed from Jewels (generic Critical Damage Bonus "
                "remains)."
            )
        if stat_cat in (
            "weapon.onesword",
            "weapon.twosword",
            "weapon.oneaxe",
            "weapon.twoaxe",
            "weapon.onemace",
            "weapon.twomace",
            "weapon.dagger",
            "weapon.claw",
            "weapon.bow",
            "weapon.crossbow",
            "weapon.spear",
            "weapon.flail",
            "weapon.warstaff",
            "weapon.talisman",
            "weapon.trap",
        ) and any("to critical hit chance" in t for t in filter_texts):
            warnings.append(
                "PoE2 1.0.0 official change (https://pathofexile2.com/community/post/683): "
                "Martial weapon Critical Hit Chance modifiers changed from flat +#% to Critical "
                "Hit Chance to local #% increased Critical Hit Chance."
            )

    and_filters = list(and_by_stat.values())
    for side, empty, count in (
        ("prefix", empty_prefix, prefix_count),
        ("suffix", empty_suffix, suffix_count),
    ):
        if empty:
            and_filters.append(affix_filter(side))
        if count is not None:
            and_filters.append(affix_filter(side, count))
    has_slots = has_affix_slots([*explicit_groups, *auto_count_groups, {"filters": and_filters}])
    if has_slots:
        if weight_groups:
            raise ValueError("Anonymous affix-count searches cannot enforce weight groups.")
        semi_finished_filters(filters_block)
        if seller_account:
            warnings.append("Semi-finished searches omit the seller account.")
        if any(g["type"] == "weight" for g in explicit_groups):
            explicit_groups = [g for g in explicit_groups if g["type"] != "weight"]
            resolved_filters = [f for f in resolved_filters if f.group_type != "weight"]
            warnings.append("Anonymous affix-count searches omit weighted preferences.")
            if sort == "weight_desc" or (isinstance(sort, Mapping) and "statgroup.0" in sort):
                sort = "price_asc"
        price = filters_block.get("trade_filters", {}).get("filters", {}).get("price", {})
        if price.get("option") and not defer_price_conversion:
            from poe2brain.trade.value_picks import _resolve_currency_rates_with_provenance

            rates, _, _, fallback = _resolve_currency_rates_with_provenance(
                resolved_league, trade2_client=trade2_client, allow_live=live and not is_cn
            )
            currency = price["option"]
            if currency in fallback:
                warnings.append(f"Using fallback rate of {rates[currency]:g} Ex per {currency}.")
            exalted_price_bounds(price, rates)
    for entry in and_filters:
        bounds = entry.get("value", {})
        _validate_range(bounds.get("min"), bounds.get("max"), entry["id"])
    stats_list: list[dict[str, Any]] = []
    # Keep weight group at index 0 if present so sort={"statgroup.0": "desc"} works
    weight_grps = [g for g in explicit_groups if g.get("type") == "weight"]
    other_explicit_grps = [g for g in explicit_groups if g.get("type") != "weight"]
    stats_list.extend(weight_grps)
    if and_filters or (not weight_grps and not other_explicit_grps and not auto_count_groups):
        stats_list.append({"type": "and", "filters": and_filters})
    stats_list.extend(other_explicit_grps)
    stats_list.extend(auto_count_groups)

    non_empty_group_count = sum(1 for g in stats_list if g.get("filters"))
    if non_empty_group_count - len(weight_grps) > 3:
        live = False
        warnings.append(
            f"Query has {non_empty_group_count} non-empty stat groups; unauthenticated GGG Trade2 "
            "API caps searches at 3 stat groups. Open the prefilled URL while logged in."
        )

    inner_query: dict[str, Any] = {
        "status": {"option": status_norm},
        "stats": stats_list,
    }
    if unique_name:
        inner_query["name"] = unique_name.strip()
    if base_type:
        inner_query["type"] = base_type.strip()
    if filters_block:
        inner_query["filters"] = filters_block

    # Sort resolution
    if sort is None:
        resolved_sort = (
            {"statgroup.0": "desc"}
            if weight_grps
            else budget_sort(inner_query, category=stat_cat, bundle=bundle)
        )
    elif isinstance(sort, Mapping):
        resolved_sort = {str(k): str(v) for k, v in sort.items()}
    else:
        s_key = str(sort).strip().lower()
        if s_key in SORT_PRESETS:
            resolved_sort = dict(SORT_PRESETS[s_key])
        else:
            raise ValueError(
                f"Unknown sort {sort!r}; expected one of {sorted(SORT_PRESETS)} or a dict."
            )

    for key in resolved_sort:
        if key.startswith("statgroup.") and key not in {
            f"statgroup.{i}" for i, group in enumerate(stats_list) if group["type"] == "weight"
        }:
            raise ValueError("weight_desc requires weighted stats at the selected index.")
    payload: dict[str, Any] = {"query": inner_query, "sort": resolved_sort}
    if is_cn:
        payload["query"] = _cn_search_query(inner_query)
    prefilled_url = _search_url(resolved_league, payload, is_cn)

    retry_after = None
    verified = False
    qid = None
    total_matches = None
    inexact = False
    trade_url = prefilled_url
    distribution = None
    sample_listings: list[TradeLinkSampleListing] = []

    convergence = None
    if adaptive:
        from poe2brain.pob.profile import BuildSemanticProfile
        from poe2brain.trade.upgrade_queries import converge_weighted_trade_query

        profile = None
        if build_context and build_context.get("semantic_profile"):
            profile = BuildSemanticProfile.model_validate(build_context["semantic_profile"])
        client = (trade2_client or Trade2Client()) if live else None
        try:
            payload, convergence, matches = converge_weighted_trade_query(
                payload,
                league=resolved_league,
                client=client,
                rates=rates,
                category=stat_cat,
                profile=profile,
            )
        finally:
            if client is not None and trade2_client is None:
                client.close()
        convergence["rate_source"] = rate_source
        prefilled_url = trade_url = convergence["url"]
        retry_after = convergence["retry_after_seconds"]
        total_matches = convergence["final_count"]
        if total_matches is not None:
            inexact = convergence["steps"][convergence["selected_step"]]["inexact"]
            warnings.append("Counts cover public candidates. Fetched listings are scored locally.")
        if convergence["failure"]:
            warnings.append(f"Adaptive search stopped ({convergence['failure']}).")
        sample_listings = [_sample_listing(row) for row in matches[: fetch_sample or 35]]
    elif live and not is_cn:
        owns_client = trade2_client is None
        client = trade2_client or Trade2Client()
        try:
            if can_score_publicly(payload):
                search_resp, submitted = search_budget(client, payload, league=resolved_league)
                warnings.append(
                    "Public Trade2 samples candidates sorted by "
                    + next(iter(submitted["sort"]))
                    + ". Open prefilled_url for the exact weighted search. "
                    "trade_url and match counts cover public candidates only."
                )
            else:
                search_resp = client.search(
                    payload,
                    league=resolved_league,
                    status_option=status_norm,
                    sort=resolved_sort,
                )
            verified = True
            qid = search_resp.id or None
            total_matches = search_resp.total
            inexact = search_resp.inexact
            if qid:
                trade_url = build_trade_url(resolved_league, qid)
            if total_matches == 0:
                warnings.append(
                    "Live Trade2 search returned 0 matches. Relax a stat floor, lower count min, "
                    "remove base_type, or switch status from 'securable' to 'available'."
                )
            elif fetch_sample > 0 and search_resp.result:
                cap = min(int(fetch_sample), 10)
                sample_size = 10 if max_p_amt is not None or can_score_publicly(payload) else cap
                raw_rows = client.fetch(
                    search_resp.result[:sample_size],
                    query_id=qid,
                    max_items=sample_size,
                    browser_url=trade_url,
                )
                parsed_rows = client.parse_listings(raw_rows, league=resolved_league)
                parsed_rows = [r for r in parsed_rows if eligible(r, inner_query)]
                if max_p_amt is not None or can_score_publicly(payload):
                    parsed_rows = rank_listings(parsed_rows, raw_rows, payload)
                if not parsed_rows and can_score_publicly(payload):
                    warnings.append(
                        "No sampled offers passed local eligibility and score bounds. "
                        "Open prefilled_url to search the full market with your weights."
                    )
                sample = summarize_price_check(parsed_rows[:cap], league=resolved_league)
                distribution = sample.distribution
                warnings.extend(sample.fixer_warnings)
                for lst in parsed_rows[:cap]:
                    sample_listings.append(_sample_listing(lst))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 400:
                err_body = exc.response.text
                is_complexity_cap = (
                    '"code":2' in err_body
                    or "too complex" in err_body.lower()
                    or "logging in will increase" in err_body.lower()
                )
                if is_complexity_cap:
                    warnings.append(
                        "GGG unauthenticated Trade2 API rejected this query due to complexity "
                        "limits (e.g. weighted sum or >3 stat groups). Open the prefilled ?q= "
                        "URL while logged into pathofexile.com in your browser."
                    )
                else:
                    raise ValueError(f"GGG Trade2 rejected query (400): {err_body[:300]}") from exc
            else:
                warnings.append(
                    f"Live Trade2 search failed (HTTP {exc.response.status_code}); "
                    "returned stateless prefilled URL."
                )
        except TradeRateLimited as exc:
            retry_after = exc.retry_after
            warnings.append(str(exc))
        except (httpx.HTTPError, OSError) as exc:
            warnings.append(
                f"Live Trade2 search unavailable ({type(exc).__name__}); "
                "returned stateless prefilled URL."
            )
        finally:
            if owns_client:
                client.close()

    if not is_cn and any(
        key.startswith("statgroup.") and direction == "desc"
        for key, direction in resolved_sort.items()
    ):
        warnings.append(
            "If Trade2 opens sorted by price, click Sum on a result to rank "
            "the highest weighted scores first."
        )

    # Build human-readable summary
    parts: list[str] = []
    if unique_name:
        parts.append(unique_name)
    elif base_type:
        parts.append(base_type)
    elif trade_cat:
        parts.append(trade_cat)
    else:
        parts.append("any item")
    if resolved_preset_name:
        parts.append(f"preset={resolved_preset_name}")
    if resolved_filters:
        parts.append(f"{len(resolved_filters)} stat filter(s)")
    if max_price is not None:
        parts.append(f"<={max_price}")
    if total_matches is not None:
        cnt_s = f"{total_matches:,}+" if inexact else f"{total_matches:,}"
        parts.append(f"{cnt_s} matches")
    summary = " | ".join(parts) + f" ({resolved_league}, {status_norm})"

    cn_guide = (
        _build_cn_filter_guide(
            category=trade_cat,
            base_type=payload["query"].get("type"),
            unique_name=payload["query"].get("name"),
            resolved_filters=resolved_filters,
            max_price=max_price,
            min_ilvl=min_ilvl,
            corrupted=corrupted,
        )
        if is_cn
        else []
    )

    return TradeLinkResult(
        mode="search",
        convergence=convergence,
        filter_band=calibrate_filter_band(
            total_matches, inexact=inexact, prices_ex=[row.price_exalted for row in sample_listings]
        ),
        retry_after_seconds=retry_after,
        league=resolved_league,
        realm=realm_str,
        preset=resolved_preset_name,
        build_context=build_context,
        trade_url=trade_url,
        prefilled_url=prefilled_url,
        verified=verified,
        query_id=qid,
        total_matches=total_matches,
        inexact=inexact,
        category=trade_cat,
        base_type=base_type,
        unique_name=unique_name,
        status=status_norm,
        resolved_filters=resolved_filters,
        trade2_query=payload,
        summary=summary,
        warnings=warnings,
        distribution=distribution,
        sample_listings=sample_listings,
        cn_market_url=CN_MARKET_URL if is_cn else None,
        cn_filter_guide=cn_guide,
    )


def build_weighted_sum_trade_query(
    slot: str | None,
    stat_weights: Mapping[str, float] | Sequence[Any],
    *,
    min_sum: float | None = None,
    max_sum: float | None = None,
    max_price_exalted: float | None = None,
    league: str = DEFAULT_LEAGUE,
    status: str = "securable",
    sort: str | Mapping[str, str] | None = None,
    rarity: str | None = None,
    min_rune_sockets: int | None = None,
    min_ilvl: int | None = None,
    extra_filters: Mapping[str, Any] | None = None,
    max_stats: int = 35,
    bundle: EE2Bundle | None = None,
) -> dict[str, Any]:
    """Build a valid PoE2 Trade2 `"type": "weight"` weighted-sum query and clickable URL.

    Accepts `stat_weights` as:
    - `Mapping[str, float]` (`stat_id` or natural/shorthand stat name -> weight),
    - `Sequence[StatWeightEntry]` (`.stat_id`, `.weight`, optional `.roll_min`/`.roll_max`),
    - `Sequence[Mapping[str, Any]]` (`{"stat_id"|"id"|"stat": ..., "weight": ...}`), or
    - `Sequence[tuple[str, float]]` / `Sequence[str]` (`"fire res*1.5"`).

    Capped searches default to descending weight. Uncapped searches default to price.
    Returns a dict containing `"query"`, `"sort"`, `"trade_url"`, `"prefilled_url"`,
    `"league"`, `"category"`, `"min_sum"`, and `"filter_count"`.
    """
    if bundle is None:
        bundle = get_default_bundle()

    is_cn = get_game_realm() == GameRealm.CN
    resolved_league = trade_league(league)
    status_norm = status.strip().lower()
    if status_norm not in VALID_STATUS_OPTIONS:
        raise ValueError(
            f"Invalid status {status!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
        )

    trade_cat = resolve_slot_or_category(slot)
    filters_block: dict[str, Any] = {}
    if extra_filters:
        for grp_k, grp_v in extra_filters.items():
            if isinstance(grp_v, Mapping):
                inner = grp_v.get("filters") if "filters" in grp_v else grp_v
                if isinstance(inner, Mapping):
                    filters_block[str(grp_k)] = {"filters": dict(inner)}

    if trade_cat:
        _set_option(filters_block, "type_filters", "category", trade_cat)
    if rarity is not None:
        rar_norm = _RARITY_ALIASES.get(rarity.strip().lower(), rarity.strip().lower())
        if rar_norm not in VALID_RARITY_OPTIONS:
            raise ValueError(
                f"Invalid rarity {rarity!r}; expected one of {sorted(VALID_RARITY_OPTIONS)}"
            )
        _set_option(filters_block, "type_filters", "rarity", rar_norm)
    if min_ilvl is not None and min_ilvl > 0:
        _set_range(filters_block, "type_filters", "ilvl", int(min_ilvl), None)
    if min_rune_sockets is not None and min_rune_sockets > 0:
        _set_range(
            filters_block,
            "equipment_filters",
            "total_augment_sockets",
            int(min_rune_sockets),
            None,
        )
    validate_trade_budget(max_price_exalted)
    if max_price_exalted is not None:
        _set_tri_bool(filters_block, "misc_filters", "corrupted", False)
        filters_block.setdefault("trade_filters", {"filters": {}})["filters"]["price"] = {
            "max": max_price_exalted
        }

    # Normalize heterogeneous stat_weights inputs into (raw_key, weight, roll_min, roll_max)
    raw_entries: list[tuple[str, float, float | None, float | None]] = []
    if isinstance(stat_weights, Mapping):
        for k, v in stat_weights.items():
            w = float(v)
            if math.isfinite(w) and w > 0:
                raw_entries.append((str(k), w, None, None))
    else:
        for item in stat_weights:
            if hasattr(item, "stat_id") and hasattr(item, "weight"):
                w = float(item.weight)
                if math.isfinite(w) and w > 0:
                    raw_entries.append(
                        (
                            str(item.stat_id),
                            w,
                            getattr(item, "roll_min", None),
                            getattr(item, "roll_max", None),
                        )
                    )
            elif isinstance(item, Mapping):
                key = str(item.get("stat_id") or item.get("id") or item.get("stat") or "").strip()
                w = float(item.get("weight", 0.0))
                if key and math.isfinite(w) and w > 0:
                    r_min = float(item["roll_min"]) if item.get("roll_min") is not None else None
                    r_max = float(item["roll_max"]) if item.get("roll_max") is not None else None
                    raw_entries.append((key, w, r_min, r_max))
            elif isinstance(item, tuple) and len(item) >= 2:
                w = float(item[1])
                if math.isfinite(w) and w > 0:
                    raw_entries.append((str(item[0]), w, None, None))
            elif isinstance(item, str) and item.strip():
                spec = _parse_stat_spec(item, expect_weight=True)
                w = float(spec.weight if spec.weight is not None else 1.0)
                if math.isfinite(w) and w > 0:
                    raw_entries.append((spec.query, w, None, None))

    weight_filters: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    calibrated_contributions: list[float] = []
    cap = max(1, min(int(max_stats), 35))
    warnings: list[str] = []

    for raw_key, w_val, r_min, r_max in raw_entries:
        if len(weight_filters) >= cap:
            break
        spec = _ParsedStatSpec(raw=f"{raw_key}*{w_val}", query=raw_key, weight=w_val)
        try:
            best, _min_v, _max_v, _tier = _resolve_spec_to_candidate(
                spec, trade_cat=trade_cat, bundle=bundle, warnings=warnings
            )
        except ValueError:
            continue
        if best.equipment_filter_key:
            continue
        added_any = False
        for tid in best.trade_ids:
            if tid not in seen_ids and len(weight_filters) < cap:
                seen_ids.add(tid)
                weight_filters.append(
                    _format_trade2_stat_entry(
                        tid,
                        weight=w_val,
                        option_val=best.option_value,
                    )
                )
                added_any = True
        if added_any and r_min is not None and r_max is not None and r_max > 0:
            mid_roll = float(r_min) + 0.5 * max(0.0, float(r_max) - float(r_min))
            if mid_roll > 0:
                calibrated_contributions.append(w_val * mid_roll)

    resolved_min_sum: float | None = None
    if min_sum is not None:
        resolved_min_sum = round(float(min_sum), 2)
    elif calibrated_contributions:
        calibrated_contributions.sort(reverse=True)
        # Calibrate to ~2 mid-tier matching affixes so realistic upgrades pass the sum gate.
        top_k = calibrated_contributions[: min(2, len(calibrated_contributions))]
        resolved_min_sum = round(sum(top_k), 2)

    w_grp: dict[str, Any] = {"type": "weight", "filters": weight_filters}
    w_bounds: dict[str, Any] = {}
    if resolved_min_sum is not None and resolved_min_sum > 0:
        w_bounds["min"] = (
            int(resolved_min_sum) if float(resolved_min_sum).is_integer() else resolved_min_sum
        )
    if max_sum is not None:
        w_bounds["max"] = int(max_sum) if float(max_sum).is_integer() else round(float(max_sum), 2)
    if w_bounds:
        w_grp["value"] = w_bounds

    if sort is None:
        resolved_sort = (
            {"statgroup.0": "desc"}
            if max_price_exalted is not None and weight_filters
            else {"price": "asc"}
        )
    elif isinstance(sort, Mapping):
        resolved_sort = {str(k): str(v) for k, v in sort.items()}
    else:
        s_key = str(sort).strip().lower()
        if s_key in SORT_PRESETS:
            resolved_sort = dict(SORT_PRESETS[s_key])
        else:
            raise ValueError(
                f"Unknown sort {sort!r}; expected one of {sorted(SORT_PRESETS)} or a dict."
            )

    inner_query: dict[str, Any] = {
        "status": {"option": status_norm},
        "stats": [w_grp] if weight_filters else [],
    }
    if filters_block:
        inner_query["filters"] = filters_block

    if is_cn:
        inner_query = _cn_search_query(inner_query)
    trade_payload: dict[str, Any] = {"query": inner_query, "sort": resolved_sort}
    prefilled_url = _search_url(resolved_league, trade_payload, is_cn)

    return {
        "query": inner_query,
        "sort": resolved_sort,
        "trade_url": prefilled_url,
        "prefilled_url": prefilled_url,
        "league": resolved_league,
        "category": trade_cat,
        "min_sum": resolved_min_sum,
        "filter_count": len(weight_filters),
    }


__all__ = [
    "GGG_TRADE2_EXCHANGE_WEB_BASE_URL",
    "ResolvedStatFilter",
    "SORT_PRESETS",
    "TRADE_LINK_PRESETS",
    "TradeLinkPreset",
    "TradeLinkResult",
    "TradeLinkSampleListing",
    "TradePresetSummary",
    "TradeStatSearchHit",
    "build_exchange_trade_url",
    "build_prefilled_trade_url",
    "build_trade_link",
    "build_weighted_sum_trade_query",
    "calibrate_filter_band",
    "list_trade_presets",
    "search_trade_stats",
]
