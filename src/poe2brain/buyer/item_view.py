# SPDX-License-Identifier: GPL-3.0-only
"""Turn a Ctrl+C item into tickable rows, and ticked rows back into a trade2 query.

Reuses poe2brain's clipboard parser (EN + zh-TW/zh-CN clients) and the
Exiled-Exchange-2 derived stat matcher, so ids match the official trade site.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from poe2brain.buyer.zh_stats import is_cjk, item_name_to_english, to_english
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem
from poe2brain.trade.item_parser import parse_clipboard_item, resolve_trade_category
from poe2brain.trade.stat_matcher import (
    DISCRETE_EXACT_MIN_RE,
    MatchedStat,
    build_item_trade_query,
    match_mod_line,
)

DOMAIN_LABEL_ZH = {
    "explicit": "詞綴",
    "implicit": "固定",
    "fractured": "破裂",
    "desecrated": "褻瀆",
    "rune": "符文",
    "enchant": "附魔",
    "crafted": "工藝",
    "corrupted": "腐化",
    "skill": "技能",
}


class NotAnItem(ValueError):
    pass


def looks_like_item(text: str) -> bool:
    if not text or "--------" not in text:
        return False
    head = text.lstrip()[:80]
    return any(
        k in head
        for k in ("Item Class", "Rarity", "物品種類", "物品類別", "物品种类", "稀有度", "稀 有 度")
    )


def parse_item(text: str) -> ParsedItem:
    if not looks_like_item(text):
        raise NotAnItem("剪貼簿內容不是 POE2 物品（請在遊戲內滑鼠指著物品再按熱鍵）")
    item = parse_clipboard_item(text)
    return _fix_item_class(item)


def _fix_item_class(item: ParsedItem) -> ParsedItem:
    """A Chinese item class the parser doesn't know (台服 says 十字弓, 單手錘...): take the
    class from the base type instead, so the item still finds its slot and trade category."""
    from poe2brain.trade.item_parser import ITEM_CLASS_TO_CATEGORY, get_default_bundle

    cls = item.item_class or ""
    if not cls or cls in ITEM_CLASS_TO_CATEGORY or not is_cjk(cls):
        return item
    try:
        bundle = get_default_bundle()
        for name in (item.base_type, item.name):
            en = item_name_to_english(name) if name else None
            if not en or is_cjk(en):
                continue
            for hit in bundle.find_item(en, namespace="ITEM") or bundle.find_item(en) or []:
                cat = (hit.get("craftable") or {}).get("category")
                if not cat and hit.get("unique"):
                    base = bundle.find_item(hit["unique"]["base"], namespace="ITEM") or []
                    cat = (base[0].get("craftable") or {}).get("category") if base else None
                key = next((k for k, v in ITEM_CLASS_TO_CATEGORY.items() if v[0] == cat), None)
                if key:
                    return item.model_copy(update={"item_class": key})
    except Exception:  # noqa: BLE001 - keep the item as parsed
        return item
    return item


def _default_checked(item: ParsedItem, domain: ModDomain, matched: MatchedStat) -> bool:
    if item.rarity == ItemRarity.UNIQUE:
        return domain in (ModDomain.EXPLICIT, ModDomain.CORRUPTED, ModDomain.ENCHANT)
    if domain in (ModDomain.RUNE, ModDomain.IMPLICIT, ModDomain.SKILL):
        return False
    return True


def _default_min(matched: MatchedStat, tolerance: float) -> tuple[float | None, float | None]:
    if matched.option_value is not None or matched.value is None:
        return None, None
    v = matched.value
    if matched.discrete_exact:
        return v, None
    if matched.better == -1:
        hi = v + abs(v) * (1 - tolerance)
        return None, (round(hi, 2) if matched.is_decimal else math.ceil(hi))
    lo = v - abs(v) * (1 - tolerance)
    return (round(lo, 2) if matched.is_decimal else math.floor(lo)), None


def item_rows(item: ParsedItem, *, tolerance: float = 0.9) -> list[dict[str, Any]]:
    trade_category = resolve_trade_category(item)
    explicit_like = sum(
        1
        for m in item.mods
        if m.domain
        in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED, ModDomain.CRAFTED)
    )
    rows: list[dict[str, Any]] = []
    for idx, mod in enumerate(item.mods):
        match_dom = (
            "sanctum"
            if (trade_category == "sanctum.relic" and mod.domain == ModDomain.EXPLICIT)
            else mod.domain.value
        )
        preserve_fractured = mod.domain == ModDomain.FRACTURED and (
            explicit_like <= 2 or bool(DISCRETE_EXACT_MIN_RE.search(mod.raw_text))
        )
        match_text = mod.raw_text
        if is_cjk(match_text):
            match_text = to_english(match_text) or match_text
        matched = match_mod_line(
            match_text,
            domain=match_dom,
            collapse_to_explicit=item.rarity != ItemRarity.UNIQUE and not preserve_fractured,
        )
        row: dict[str, Any] = {
            "idx": idx,
            "text": mod.raw_text,
            "domain": mod.domain.value,
            "domain_zh": DOMAIN_LABEL_ZH.get(mod.domain.value, mod.domain.value),
            "side": mod.affix_side.value if mod.affix_side else None,
            "tier": mod.display_tier,
            "values": mod.values,
            "searchable": matched is not None,
            "checked": False,
            "min": None,
            "max": None,
        }
        if matched is not None:
            lo, hi = _default_min(matched, tolerance)
            row.update(
                checked=_default_checked(item, mod.domain, matched),
                min=lo,
                max=hi,
                stat=_matched_to_dict(matched),
            )
        rows.append(row)
    return rows


def _matched_to_dict(m: MatchedStat) -> dict[str, Any]:
    return {
        "ref": m.ref,
        "domain": m.domain,
        "trade_ids": list(m.trade_ids),
        "value": m.value,
        "option_value": m.option_value,
        "is_decimal": m.is_decimal,
        "trade_inverted": m.trade_inverted,
        "better": m.better,
        "discrete_exact": m.discrete_exact,
    }


def _matched_from_dict(d: dict[str, Any]) -> MatchedStat:
    return MatchedStat(
        ref=d.get("ref", ""),
        domain=d.get("domain", "explicit"),
        trade_ids=list(d.get("trade_ids") or []),
        value=d.get("value"),
        option_value=d.get("option_value"),
        is_decimal=bool(d.get("is_decimal")),
        trade_inverted=bool(d.get("trade_inverted")),
        better=int(d.get("better", 1)),
        discrete_exact=bool(d.get("discrete_exact")),
    )


def base_filters(item: ParsedItem) -> dict[str, Any]:
    """Item-level filters (category/base/rarity/corrupted/sockets…) without any stat filters."""
    q = build_item_trade_query(item)
    for key in ("type", "name"):
        if key in q["query"]:
            q["query"][key] = item_name_to_english(q["query"][key])
    q["query"]["stats"] = [{"type": "and", "filters": []}]
    filters = q["query"].get("filters") or {}
    misc = (filters.get("misc_filters") or {}).get("filters") or {}
    # Buying: don't force "corrupted" to match the copied item; the UI exposes it.
    misc.pop("corrupted", None)
    misc.pop("twice_corrupted", None)
    eq = (filters.get("equipment_filters") or {}).get("filters") or {}
    if "total_augment_sockets" in eq:
        eq["total_augment_sockets"].pop("max", None)
    return q


SLOTS_BY_CATEGORY: dict[str, list[str]] = {
    "accessory.ring": ["ring1", "ring2"],
    "accessory.amulet": ["amulet"],
    "accessory.belt": ["belt"],
    "armour.chest": ["body"],
    "armour.helmet": ["helmet"],
    "armour.gloves": ["gloves"],
    "armour.boots": ["boots"],
    "armour.shield": ["offhand"],
    "armour.buckler": ["offhand"],
    "armour.focus": ["offhand"],
    "armour.quiver": ["offhand"],
    "jewel": ["jewel"],
}
SLOT_LABELS = {
    "weapon": "武器",
    "offhand": "副手",
    "helmet": "頭盔",
    "body": "胸甲",
    "gloves": "手套",
    "boots": "鞋子",
    "belt": "腰帶",
    "amulet": "項鍊",
    "ring1": "戒指 1",
    "ring2": "戒指 2",
    "jewel": "珠寶",
}


def slots_for(category: str | None) -> list[str]:
    if not category:
        return []
    if category.startswith("weapon."):
        return ["weapon", "offhand"]
    return SLOTS_BY_CATEGORY.get(category, [])


def summarize_item(item: ParsedItem, *, tolerance: float = 0.9) -> dict[str, Any]:
    from poe2brain.buyer.keystats import item_keystats

    base = base_filters(item)
    rows = item_rows(item, tolerance=tolerance)
    category = resolve_trade_category(item)
    return {
        "name": item.name,
        "base_type": item.base_type,
        "item_class": item.item_class,
        "rarity": item.rarity.value,
        "item_level": item.item_level,
        "quality": item.quality,
        "corrupted": item.corrupted,
        "rune_sockets": item.rune_sockets,
        "trade_category": category,
        "slots": slots_for(category),
        "keystats": item_keystats(rows, item),
        "rows": rows,
        "base_query": base,
        "options": {
            "use_base_type": "type" in base["query"],
            "base_type_value": base["query"].get("type") or item_name_to_english(item.base_type),
            "item_level_min": None,
            "max_price": None,
            "max_price_currency": "exalted",
            "instant_buyout_only": True,
            "corrupted": "any",
        },
    }


def build_query(
    base_query: dict[str, Any],
    rows: list[dict[str, Any]],
    options: dict[str, Any] | None = None,
    groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Merge the ticked rows (with user-edited min/max) and extra stat groups
    (and / not / count / weight, as on the trade site) into the item's base query."""
    options = options or {}
    q = copy.deepcopy(base_query)
    inner = q.setdefault("query", {})
    ands: list[dict[str, Any]] = []
    row_groups: list[dict[str, Any]] = []
    for row in rows:
        if not row.get("checked") or not row.get("stat"):
            continue
        m = _matched_from_dict(row["stat"])
        lo = row.get("min")
        hi = row.get("max")
        lo = None if lo in ("", None) else float(lo)
        hi = None if hi in ("", None) else float(hi)
        if m.option_value is None:
            # Explicit user bounds; None means "no bound" (not "use item value").
            built = _bounded(m, lo, hi)
        else:
            built = m.to_trade_stat_group()
        if built["kind"] == "single":
            ands.append(built["filter"])
        else:
            row_groups.append(built["group"])
    inner["stats"] = [{"type": "and", "filters": ands}, *row_groups, *clean_groups(groups)]

    filters = inner.setdefault("filters", {})
    if options.get("use_base_type") and options.get("base_type_value"):
        inner["type"] = options["base_type_value"]
    elif "type" in inner and not options.get("use_base_type", True):
        inner.pop("type", None)
    if options.get("item_level_min"):
        filters.setdefault("type_filters", {"filters": {}})["filters"]["ilvl"] = {
            "min": int(options["item_level_min"])
        }
    if options.get("max_price"):
        filters.setdefault("trade_filters", {"filters": {}})["filters"]["price"] = {
            "max": float(options["max_price"]),
            "option": options.get("max_price_currency") or "exalted",
        }
    corrupted = options.get("corrupted", "any")
    if corrupted in ("true", "false"):
        filters.setdefault("misc_filters", {"filters": {}})["filters"]["corrupted"] = {
            "option": corrupted
        }
    inner["status"] = {
        "option": "securable" if options.get("instant_buyout_only", True) else "available"
    }
    q.setdefault("sort", {"price": "asc"})
    if not filters:
        inner.pop("filters", None)
    return q


def _bounded(m: MatchedStat, lo: float | None, hi: float | None) -> dict[str, Any]:
    if m.trade_inverted:
        lo, hi = (-hi if hi is not None else None), (-lo if lo is not None else None)

    def one(tid: str) -> dict[str, Any]:
        f: dict[str, Any] = {"id": tid}
        val: dict[str, Any] = {}
        if lo is not None:
            val["min"] = lo
        if hi is not None:
            val["max"] = hi
        if val:
            f["value"] = val
        return f

    if len(m.trade_ids) == 1:
        return {"kind": "single", "filter": one(m.trade_ids[0])}
    return {
        "kind": "group",
        "group": {"type": "count", "value": {"min": 1}, "filters": [one(t) for t in m.trade_ids]},
    }


GROUP_TYPES = ("and", "not", "count", "weight", "if")


def _num(v: Any) -> float | None:
    if v in ("", None):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def clean_groups(groups: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Validate user-built stat groups into the trade2 `query.stats` shape."""
    out: list[dict[str, Any]] = []
    for g in groups or []:
        if not isinstance(g, dict) or g.get("disabled"):
            continue
        gtype = g.get("type") if g.get("type") in GROUP_TYPES else "and"
        filters = []
        for f in g.get("filters") or []:
            if not isinstance(f, dict) or not f.get("id") or f.get("disabled"):
                continue
            ent: dict[str, Any] = {"id": str(f["id"])}
            val: dict[str, Any] = {}
            for k in ("min", "max", "weight"):
                n = _num(f.get(k))
                if n is not None:
                    val[k] = n
            if f.get("option") not in (None, ""):
                val["option"] = f["option"]
            if val:
                ent["value"] = val
            filters.append(ent)
        if not filters:
            continue
        grp: dict[str, Any] = {"type": gtype, "filters": filters}
        gval = {k: _num(g.get(k)) for k in ("min", "max")}
        gval = {k: v for k, v in gval.items() if v is not None}
        if gtype == "count" and "min" not in gval:
            gval["min"] = 1
        if gval and gtype in ("count", "weight"):
            grp["value"] = gval
        out.append(grp)
    return out
