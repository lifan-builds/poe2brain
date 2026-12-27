# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Original Chinese endgame preset. NeverSink conventions apply to sound IDs and filenames."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import batched
from typing import Any

from poe2brain.filters.coop import (
    ARMOUR_FILTER_CLASSES,
    OFFHAND_FILTER_CLASSES,
    WEAPON_FILTER_CLASSES,
)
from poe2brain.filters.crafting_bases import crafting_groups
from poe2brain.filters.grammar import FilterGamedataIndex
from poe2brain.filters.live_pricing import TIERS, PriceTiers
from poe2brain.filters.sections import (
    NO_GEAR_OVERRIDES,
    ULTIMATE_FLASKS_055,
    GearOverrides,
    _quote_list,
    _render_show_block,
)
from poe2brain.filters.themes import CUSTOM_SOUNDS, _mk_tier
from poe2brain.models.filters import (
    FilterCompileResult,
    SoundPackManifest,
    TierVisualStyle,
    VisualThemeSpec,
)
from poe2brain.models.filters import (
    SemanticDropTier as Tier,
)

PRESET = "cn-very-strict"
DEFAULT_NAME = "poe2brain_CN_VeryStrict_Live"

CURRENCY = {
    "T0": _mk_tier(
        Tier.S_PLUS,
        45,
        "#b0001d",
        "#ff163d",
        "#ffffff",
        beam=("White", False),
        icon=(0, "Red", "Star"),
        sound_id=6,
    ),
    "T1": _mk_tier(
        Tier.S,
        45,
        "#ffeb8b",
        "#ffb32c",
        "#620421",
        beam=("Orange", False),
        icon=(0, "Yellow", "Star"),
        sound_id=1,
    ),
    "T2": _mk_tier(
        Tier.A,
        45,
        "#ffdc82",
        "#36ebcc",
        "#072c34",
        beam=("Cyan", True),
        icon=(1, "Cyan", "Circle"),
        sound_id=2,
    ),
    "T3": _mk_tier(
        Tier.B,
        43,
        "#fff4ce",
        "#b69760",
        "#231f20",
        icon=(1, "Brown", "Circle"),
        sound_id=2,
        vol=220,
    ),
}
CRAFT = {
    "Normal": _mk_tier(
        Tier.BUILD_UPGRADE,
        45,
        "#ffffff",
        "#92f6ff",
        "#112936",
        beam=("Cyan", True),
        icon=(1, "Cyan", "Square"),
        sound_id=4,
        vol=250,
    ),
    "Magic": _mk_tier(
        Tier.BUILD_UPGRADE,
        45,
        "#85cdff",
        "#337bff",
        "#06143a",
        beam=("Blue", True),
        icon=(1, "Blue", "Diamond"),
        sound_id=4,
        vol=250,
    ),
    "Rare": _mk_tier(
        Tier.BUILD_UPGRADE,
        45,
        "#ffe477",
        "#ffa91f",
        "#371c08",
        beam=("Yellow", True),
        icon=(1, "Yellow", "Hexagon"),
        sound_id=4,
        vol=250,
    ),
}
WAYSTONE = _mk_tier(
    Tier.WAYSTONE_HIGH,
    45,
    "#f0ffe4",
    "#89ff67",
    "#103728",
    beam=("Green", True),
    icon=(1, "Green", "Triangle"),
    sound_id=5,
)
SPECIAL = _mk_tier(
    Tier.A,
    45,
    "#fff1fb",
    "#eb8aff",
    "#31144e",
    beam=("Purple", True),
    icon=(1, "Purple", "Kite"),
    sound_id=10,
    vol=250,
)
QUIET = _mk_tier(Tier.C, 43, "#ebe9db", "#88979c", "#1c272a")


class LiveFilterResult(FilterCompileResult):
    preset: str = PRESET
    sound_mode: str
    price_league: str
    prices_as_of: str | None
    price_summary: dict[str, Any]


def _unique_style(tier: str, shared: bool) -> TierVisualStyle:
    big = tier in {"T0", "T1"}
    color = "Pink" if shared else "Orange"
    return _mk_tier(
        Tier.S_PLUS if big else Tier.A,
        45 if shared or tier in {"T0", "T1", "T2"} else 43,
        "#ffcff1" if shared else "#ffcf92",
        "#ff59d6" if shared else "#f18742",
        "#361433" if shared else "#39190e",
        beam=None if tier == "T3" else (color, not big),
        icon=(0 if big else 1, color, "Star" if tier == "T0" else "Diamond"),
        sound_id=3,
    )


def _large_icon(style: TierVisualStyle) -> TierVisualStyle:
    icon = style.minimap_icon
    assert icon is not None
    return style.model_copy(update={"minimap_icon": icon.model_copy(update={"size": 0})})


def render(
    index: FilterGamedataIndex,
    prices: PriceTiers,
    *,
    sound_mode: str,
    overrides: Sequence[str] = (),
    gear_overrides: GearOverrides = NO_GEAR_OVERRIDES,
    theme: VisualThemeSpec | None = None,
    sound_pack: SoundPackManifest | None = None,
) -> str:
    """Terminal rules in first-match order. Only explicitly priced bases can hit a price hide."""
    if sound_mode not in {"native", "neversink-custom"}:
        raise ValueError("sound_mode must be native or neversink-custom")
    cuts = prices.thresholds
    blocks = [
        "# poe2brain · 中文极严 · 异界刷图\n"
        "# 通货按单件崇高石计价。共享暗金按同底材最高价提示，拾取鉴定后再估价。"
    ]
    if theme is None:
        blocks.append("# 粉色提示共享暗金 · 白底冰青方块 · 蓝底宝蓝菱形 · 黄底琥珀六边形")
    blocks.extend(overrides)

    def show(kind: str, tier: str, label: str, style: TierVisualStyle, *conditions: str) -> None:
        cue = tier if kind == "currency" or tier == "tablet" else kind
        sound = CUSTOM_SOUNDS.get(cue) if sound_mode == "neversink-custom" else None
        blocks.append(
            _render_show_block(
                kind,
                tier,
                conditions,
                theme.tiers[style.tier.value] if theme else style,
                sound_pack=sound_pack,
                section_comment=label,
                custom_sound=sound,
            )
        )

    def hide(kind: str, label: str, *conditions: str) -> None:
        blocks.append(f"# {label}\nHide # $type->{kind} $tier->hide\n\t" + "\n\t".join(conditions))

    def by_base(
        kind: str,
        tier: str,
        label: str,
        bases: Sequence[str],
        style: TierVisualStyle | None,
        *conditions: str,
    ) -> None:
        for group in batched(bases, 24):
            base_match = f"BaseType == {_quote_list(group)}"
            if style is None:
                hide(kind, label, *conditions, base_match)
            else:
                show(kind, tier, label, style, *conditions, base_match)

    show("quest", "quest", "任务物品", QUIET, 'Class == "Quest Items"')
    for tier in (*TIERS, "unpriced"):
        by_base(
            "unique",
            "multi_unique_ambiguous",
            f"多暗金共享底材 / 需拾取鉴定 · {tier}",
            prices.shared.get(tier, []),
            _unique_style(tier, True),
            "Rarity Unique",
        )
        if tier != "unpriced":
            by_base(
                "unique",
                tier,
                f"暗金底材 · {tier}",
                prices.unique.get(tier, []),
                _unique_style(tier, False),
                "Rarity Unique",
            )
    by_base(
        "unique",
        "hide",
        f"仅隐藏单一暗金底材 · 低于 {cuts['min_unique']:g} Ex",
        prices.unique.get("hide", []),
        None,
        "Rarity Unique",
    )
    show("unique", "unknown", "其余暗金保留鉴定", _unique_style("unpriced", False), "Rarity Unique")

    key_classes = ("Trial Coins", "Inscribed Ultimatum", "Vault Keys", "Pinnacle Keys")
    for tier, label in zip(
        TIERS, ("神圣与镜子级", "高价值通货", "中价值通货", "基础拾取"), strict=True
    ):
        floor = cuts.get(tier, cuts["min_currency"])
        bases = prices.currency.get(tier, [])
        if tier == "T3":
            # Price still controls visibility and sound. Even entry-tier keys get full size.
            keys = [
                base
                for base in bases
                if not index.basetype_to_classes[base].isdisjoint(key_classes)
            ]
            by_base(
                "currency",
                tier,
                "T3 试炼与首领钥匙",
                keys,
                CURRENCY[tier].model_copy(update={"font_size": 45}),
            )
            bases = [base for base in bases if base not in keys]
        by_base(
            "currency",
            tier,
            f"{tier} {label} · {floor:g} Ex 起",
            bases,
            CURRENCY[tier],
        )
    by_base(
        "currency",
        "chase_unpriced",
        "无报价的大货仍然高亮",
        prices.currency.get("chase_unpriced", []),
        CURRENCY["T0"],
    )
    by_base(
        "currency",
        "hide",
        f"隐藏单价低于 {cuts['min_currency']:g} Ex 的通货",
        prices.currency.get("hide", []),
        None,
    )

    waystones = 'Class == "Waystones"'
    show("maps", "T16", "十六阶引路石", _large_icon(WAYSTONE), waystones, "WaystoneTier >= 16")
    show(
        "maps",
        "corrupted",
        "腐化高阶引路石",
        WAYSTONE,
        waystones,
        "WaystoneTier >= 15",
        "Corrupted True",
    )
    show("maps", "T15", "十五阶引路石", WAYSTONE, waystones, "WaystoneTier >= 15")
    show("maps", "tablet", "先驱碑牌", WAYSTONE, 'Class == "Tablet"')
    uncut = 'Class == "Uncut Skill Gems" "Uncut Spirit Gems"'
    for level in (20, 19):
        for field in ("GemLevel", "ItemLevel"):
            show(
                "gems",
                f"level_{level}",
                f"{level} 级未切割技能与精魂宝石",
                _large_icon(SPECIAL) if level == 20 else SPECIAL,
                uncut,
                f"{field} == {level}",
            )
    show("gems", "support", "辅助与技能宝石", SPECIAL, 'Class == "Support Gems" "Skill Gems"')
    hide(
        "progression",
        "略过低阶引路石和低级未切割宝石",
        'Class == "Waystones" "Uncut Skill Gems" "Uncut Spirit Gems" "Uncut Support Gems"',
    )

    show(
        "trials",
        "keys",
        "未报价的试炼、首领与宝库钥匙",
        SPECIAL,
        f"Class == {_quote_list(key_classes)}",
    )
    show(
        "supplies", "ultimate", "终极药剂", QUIET, f"BaseType == {_quote_list(ULTIMATE_FLASKS_055)}"
    )
    show(
        "supplies",
        "charm",
        "高物等黄金护符",
        QUIET,
        'BaseType == "Golden Charm"',
        "ItemLevel >= 81",
    )
    hide("supplies", "略过普通药剂与护符", 'Class == "Life Flasks" "Mana Flasks" "Charms"')
    hide("gold", "略过小堆金币", 'BaseType == "Gold"', "StackSize < 1000")

    gear_classes = {
        *WEAPON_FILTER_CLASSES,
        *OFFHAND_FILTER_CLASSES,
        *ARMOUR_FILTER_CLASSES,
        "Belts",
        "Rings",
        "Amulets",
    } - gear_overrides.hidden_classes
    gear = "Class == " + _quote_list(gear_classes) if gear_classes else None
    if gear:
        show(
            "craft",
            "rare_top",
            "四至五阶未鉴定黄装",
            CRAFT["Rare"],
            gear,
            "Rarity Rare",
            "UnidentifiedItemTier >= 4",
        )
    groups = crafting_groups(index, include=("Guardian Greathelm", "Grim Gloves", "Ornate Greaves"))
    for rarity, label in (("Normal", "白底"), ("Magic", "蓝底"), ("Rare", "黄底")):
        style = CRAFT[rarity]
        condition = f"Rarity {rarity}"
        tier = rarity.lower()
        if "Jewels" not in gear_overrides.hidden_classes:
            show("jewel", tier, f"{label} · 珠宝与时迭珠宝", style, condition, 'Class == "Jewels"')
        if not gear:
            continue
        for special in ("Quality >= 21", "Sockets >= 3", "FracturedItem True"):
            show(
                "craft", tier, f"{label} · 超品质、多孔或破裂底材", style, condition, gear, special
            )
        for group in groups:
            by_base(
                "craft",
                tier,
                f"{label} · {group.label} · 物等 {group.item_level} 起",
                gear_overrides.crafting_candidates(
                    index, group.bases, group.item_level, normal_only=rarity == "Normal"
                ),
                style,
                condition,
                f"ItemLevel >= {group.item_level}",
            )
    if gear:
        hide("gear", "隐藏其余普通、魔法与稀有装备", gear, "Rarity Normal Magic Rare")
    show("safety", "unpriced", "未报价通货与其他未分类掉落", QUIET)
    return "\n\n".join(blocks) + "\n"
