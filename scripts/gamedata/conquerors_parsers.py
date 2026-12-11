# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0.0 Conquerors of Wraeclast preview dataset parser & SQLite row builders.

Parses structured 1.0.0 reveal snapshots from `poe2db.tw`:
- `Conquerors_of_Wraeclast_gems` (104 distinct active/spirit/meta/support/ascendancy gems)
- `Conquerors_of_Wraeclast_uniques` (20 unique items with full base types & mods)
- `Conquerors_of_Wraeclast_items` (6 Forgemark / Bloodmark crafting currencies)
- Bilingual `/cn/` labels (paired by entity order & slug, convertible to zh-CN via OpenCC)

At `sync_gamedata.py` build time, `data/conquerors_1_0_preview.json` supplements ONLY rows
missing from upstream 0.5.5 PoB2 / RePoE2 / EE2 data (and enriches empty tree-stub
`granted_skills` descriptions), so full 1.0.0 GGPK/PoB2/RePoE2 gamedata naturally takes
precedence once upstream releases land.
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .ee2_parsers import clean_ggg_markup

CONQUERORS_PREVIEW_FILENAME = "conquerors_1_0_preview.json"

CONQUERORS_SOURCE_URLS: dict[str, str] = {
    "gems_us": "https://poe2db.tw/us/Conquerors_of_Wraeclast_gems",
    "gems_cn": "https://poe2db.tw/cn/Conquerors_of_Wraeclast_gems",
    "uniques_us": "https://poe2db.tw/us/Conquerors_of_Wraeclast_uniques",
    "uniques_cn": "https://poe2db.tw/cn/Conquerors_of_Wraeclast_uniques",
    "items_us": "https://poe2db.tw/us/Conquerors_of_Wraeclast_items",
    "items_cn": "https://poe2db.tw/cn/Conquerors_of_Wraeclast_items",
}

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_INT_RE = re.compile(r"-?\d+")
_FLOAT_RE = re.compile(r"-?\d+(?:\.\d+)?")
_ATTR_REQ_RE = re.compile(
    r"(?:(?P<v1>\d+)\s+(?P<a1>Str|Dex|Int)\b|(?P<a2>Str|Dex|Int)\s+(?P<v2>\d+)\b|\+(?P<v3>\d+)\s+(?P<a3>Str|Dex|Int)\b)",
    re.IGNORECASE,
)
_GRANT_SKILL_RE = re.compile(
    r"^Grants\s+Skill:\s*(?:Level\s+(?P<lvl>\d+)\s+)?(?P<name>.+?)\s*$",
    re.IGNORECASE,
)

_UNIQUE_CLASS_TO_SLOT: dict[str, str] = {
    "helmet": "helmet",
    "helmets": "helmet",
    "one hand sword": "sword",
    "one hand swords": "sword",
    "two hand sword": "sword",
    "two hand swords": "sword",
    "quarterstaff": "staff",
    "quarterstaves": "staff",
    "staff": "staff",
    "staves": "staff",
    "wand": "wand",
    "wands": "wand",
    "dagger": "dagger",
    "daggers": "dagger",
    "sceptre": "sceptre",
    "sceptres": "sceptre",
    "boots": "boots",
    "belt": "belt",
    "belts": "belt",
    "spear": "spear",
    "spears": "spear",
    "body armour": "body",
    "body armours": "body",
    "bow": "bow",
    "bows": "bow",
    "gloves": "gloves",
    "ring": "ring",
    "rings": "ring",
    "amulet": "amulet",
    "amulets": "amulet",
    "shield": "shield",
    "shields": "shield",
    "quiver": "quiver",
    "quivers": "quiver",
    "focus": "focus",
    "foci": "focus",
    "crossbow": "crossbow",
    "crossbows": "crossbow",
    "mace": "mace",
    "maces": "mace",
}

_ARMOUR_AND_BELT_TARGETS: list[str] = [
    "Body Armour",
    "Helmet",
    "Gloves",
    "Boots",
    "Shield",
    "Tower Shield",
    "Crest Shield",
    "Targe",
    "Buckler",
    "Focus",
    "Belt",
]

# Official 1.0.0 GGG patch-note roll ranges for Molten Tenet (renamed from Infernoclasp) so the
# preview snapshot never downgrades official ranges to a single revealed roll screenshot.
_MOLTEN_TENET_EXPLICITS_1_0: list[str] = [
    "Gain 10% of Physical Damage as Extra Fire Damage",
    "+(10-20) to Strength",
    "+(25-50)% to Fire Resistance",
    "(25-50)% of Armour also applies to Fire Damage",
    "Enemies in your Presence Gain 10% of their Physical Damage as Extra Fire Damage",
    "10% of Fire Damage prevented Recouped as Life",
]

_NON_TAG_PROPERTY_HINTS: tuple[str, ...] = (
    "will copy",
    "copies parent",
    "copying the level",
    "maximum item level",
    "minimum modifier level",
)


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _norm_text(raw: str) -> str:
    text = clean_ggg_markup(raw)
    text = text.replace("\u2014", "-").replace("\u2013", "-").replace("\u2019", "'")
    text = re.sub(r"\s+([,.:;!?%])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    text = re.sub(r"\s+([)\]])", r"\1", text)
    text = re.sub(r"[ \t\r\n]+", " ", text)
    return text.strip()


def _parse_int(text: str) -> int | None:
    m = _INT_RE.search(text)
    return int(m.group(0)) if m else None


def _parse_float(text: str) -> float | None:
    m = _FLOAT_RE.search(text)
    return float(m.group(0)) if m else None


def _parse_attr_reqs(text: str) -> tuple[int, int, int]:
    req_str = 0
    req_dex = 0
    req_int = 0
    for m in _ATTR_REQ_RE.finditer(text):
        attr = (m.group("a1") or m.group("a2") or m.group("a3") or "").lower()
        val_raw = m.group("v1") or m.group("v2") or m.group("v3")
        if not val_raw:
            continue
        val = int(val_raw)
        if attr == "str":
            req_str = max(req_str, val)
        elif attr == "dex":
            req_dex = max(req_dex, val)
        elif attr == "int":
            req_int = max(req_int, val)
    return req_str, req_dex, req_int


def _infer_color_and_weights(
    req_str: int, req_dex: int, req_int: int
) -> tuple[str | None, dict[str, int]]:
    total = req_str + req_dex + req_int
    if total <= 0:
        return None, {}
    weights = {
        "str": round(100 * req_str / total) if req_str else 0,
        "dex": round(100 * req_dex / total) if req_dex else 0,
        "int": round(100 * req_int / total) if req_int else 0,
    }
    nonzero = [(k, v) for k, v in (("r", req_str), ("g", req_dex), ("b", req_int)) if v > 0]
    if len(nonzero) == 1:
        return nonzero[0][0], weights
    # Pick dominant color; tie-break Str -> Dex -> Int deterministically.
    nonzero.sort(key=lambda kv: -kv[1])
    return nonzero[0][0], weights


class _Node:
    __slots__ = ("tag", "attrs", "classes", "children", "text_parts")

    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.classes = frozenset((attrs.get("class") or "").split())
        self.children: list[_Node | str] = []
        self.text_parts: list[str] = []

    def text(self) -> str:
        out: list[str] = []

        def _walk(node: _Node | str) -> None:
            if isinstance(node, str):
                out.append(node)
                return
            if node.tag == "br":
                out.append(" ")
                return
            for ch in node.children:
                _walk(ch)

        _walk(self)
        return _norm_text(" ".join(out))

    def iter_nodes(self) -> list[_Node]:
        result: list[_Node] = [self]
        for ch in self.children:
            if isinstance(ch, _Node):
                result.extend(ch.iter_nodes())
        return result

    def find_all_class(self, cls: str) -> list[_Node]:
        return [n for n in self.iter_nodes() if cls in n.classes]

    def find_first_class(self, cls: str) -> _Node | None:
        for n in self.iter_nodes():
            if cls in n.classes:
                return n
        return None

    def direct_divs(self) -> list[_Node]:
        return [ch for ch in self.children if isinstance(ch, _Node) and ch.tag == "div"]


_VOID_TAGS: frozenset[str] = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track"}
)


class _SimpleDOMParser(HTMLParser):
    """Lightweight stdlib HTML tree builder (zero third-party dependencies)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self._stack: list[_Node] = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _Node(t, attr_map)
        self._stack[-1].children.append(node)
        if t not in _VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth or t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not data:
            return
        self._stack[-1].children.append(data)


def _extract_main_cols(html: str) -> list[_Node]:
    parser = _SimpleDOMParser()
    parser.feed(html)
    for card in parser.root.find_all_class("card"):
        hdr = card.find_first_class("card-header")
        if hdr is not None and "/" in hdr.text():
            cols = card.find_all_class("col")
            if cols:
                return cols
    return []


def _first_named_anchor(node: _Node) -> tuple[str, str]:
    for n in node.iter_nodes():
        if n.tag == "a" and n.attrs.get("href"):
            txt = n.text()
            if txt:
                return txt, n.attrs["href"]
    return "", ""


def _parse_gem_card(col: _Node) -> dict[str, Any] | None:
    body = col.find_first_class("flex-grow-1")
    if body is None:
        return None
    name, href = _first_named_anchor(body)
    if not name:
        return None

    props = [p.text() for p in body.find_all_class("property") if p.text()]
    reqs = [r.text() for r in body.find_all_class("requirements") if r.text()]
    sec_descs = [s.text() for s in body.find_all_class("secDescrText") if s.text()]
    explicits = [e.text() for e in body.find_all_class("explicitMod") if e.text()]
    has_full_tooltip = bool(props or reqs or sec_descs or explicits)

    direct_divs = body.direct_divs()
    skill_type_label = direct_divs[1].text() if len(direct_divs) > 1 else ""
    if not has_full_tooltip:
        # Legacy duplicate stub card (appears in rows 0-5 before full 1.0 reveal cards).
        return {
            "name": name,
            "slug": href.rstrip("/").split("/")[-1],
            "has_full_tooltip": False,
        }

    tags: list[str] = []
    if skill_type_label:
        for t in skill_type_label.split(","):
            t_low = t.strip().lower().replace(" ", "_")
            if t_low and t_low not in tags:
                tags.append(t_low)

    category: str | None = None
    tier: int | None = None
    snapshot_level: int | None = None
    mana_cost: int | None = None
    spirit_cost: int | None = None
    cost_text: str | None = None
    cost_multiplier_pct: int | None = None
    cooldown: float | None = None
    cast_time: float | None = None
    attack_speed_pct: int | None = None
    attack_damage_pct: int | None = None
    crit_chance: float | None = None
    extra_notes: list[str] = []

    for prop in props:
        if ":" not in prop:
            low = prop.lower()
            if any(h in low for h in _NON_TAG_PROPERTY_HINTS) or any(
                len(part.strip().split()) > 3 for part in prop.split(",")
            ):
                extra_notes.append(prop)
                continue
            for part in prop.split(","):
                t_low = part.strip().lower().replace(" ", "_")
                if t_low and t_low not in tags:
                    tags.append(t_low)
            continue

        k_raw, _, v_raw = prop.partition(":")
        k = k_raw.strip().lower()
        v = v_raw.strip()
        if k == "tier":
            tier = _parse_int(v)
        elif k == "level":
            snapshot_level = _parse_int(v)
            if snapshot_level is None and v:
                extra_notes.append(prop)
        elif k == "category":
            category = v
        elif k == "cost":
            cost_text = v
            if "mana" in v.lower():
                val = _parse_float(v)
                if val is not None:
                    mana_cost = round(val)
            elif "spirit" in v.lower():
                val = _parse_float(v)
                if val is not None:
                    spirit_cost = round(val)
        elif k == "reservation":
            cost_text = v if not cost_text else f"{cost_text}; Reservation: {v}"
            if "spirit" in v.lower():
                val = _parse_float(v)
                if val is not None:
                    spirit_cost = round(val)
        elif k in ("cost multiplier", "cost & reservation multiplier"):
            cost_multiplier_pct = _parse_int(v)
            extra_notes.append(prop)
        elif k == "cooldown time":
            cooldown = _parse_float(v)
        elif k in ("cast time", "use time", "attack time"):
            cast_time = _parse_float(v)
        elif k == "added attack time":
            extra_notes.append(prop)
        elif k == "attack speed":
            attack_speed_pct = _parse_int(v)
        elif k == "attack damage":
            attack_damage_pct = _parse_int(v)
        elif k == "critical hit chance":
            crit_chance = _parse_float(v)
        else:
            extra_notes.append(prop)

    required_level: int | None = None
    req_str = 0
    req_dex = 0
    req_int = 0
    weapon_requirements: list[str] = []
    for req in reqs:
        low = req.lower()
        lvl_m = re.search(r"\bLevel\s+(\d+)\b", req, re.IGNORECASE)
        if lvl_m:
            required_level = int(lvl_m.group(1))
        s, d, i = _parse_attr_reqs(req)
        req_str = max(req_str, s)
        req_dex = max(req_dex, d)
        req_int = max(req_int, i)
        if (
            low.startswith("requires:")
            and lvl_m is None
            and s == 0
            and d == 0
            and i == 0
        ):
            w_text = req.partition(":")[2].strip()
            if w_text:
                weapon_requirements.append(w_text)

    for wreq in weapon_requirements:
        wlow = wreq.lower()
        for tok, tag in (
            ("sword", "sword"),
            ("dagger", "dagger"),
            ("trap", "trap"),
            ("spear", "spear"),
            ("crossbow", "crossbow"),
            ("mace", "mace"),
            ("bow", "bow"),
            ("quarterstaff", "quarterstaff"),
            ("shield", "shield"),
            ("unarmed", "unarmed"),
        ):
            if tok in wlow and tag not in tags:
                tags.append(tag)

    is_support = skill_type_label.lower() == "support" or "support" in tags
    if is_support:
        gem_kind = "support"
    elif "meta" in tags:
        gem_kind = "meta"
    elif spirit_cost is not None or ("persistent" in tags and "buff" in tags and mana_cost is None):
        gem_kind = "spirit"
    else:
        gem_kind = "active"

    if not is_support and "grants_active_skill" not in tags:
        tags.append("grants_active_skill")

    color, req_weights = _infer_color_and_weights(req_str, req_dex, req_int)
    description = " ".join(sec_descs).strip()
    stat_lines: list[str] = []
    if category:
        stat_lines.append(f"Support Category: {category}")
    if weapon_requirements:
        stat_lines.append(f"Requires: {'; '.join(weapon_requirements)}")
    for note in extra_notes:
        if note not in stat_lines:
            stat_lines.append(note)
    for exp in explicits:
        if exp not in stat_lines:
            stat_lines.append(exp)
    if not description and stat_lines:
        description = stat_lines[0]

    return {
        "name": name,
        "slug": href.rstrip("/").split("/")[-1],
        "has_full_tooltip": True,
        "gem_kind": gem_kind,
        "skill_type_label": skill_type_label,
        "tags": tags,
        "category": category,
        "support_tier": tier if is_support else None,
        "uncut_gem_tier": tier,
        "snapshot_level": snapshot_level,
        "required_level": required_level,
        "req_str": req_str,
        "req_dex": req_dex,
        "req_int": req_int,
        "color": color,
        "req_weights": req_weights,
        "cost_text": cost_text,
        "mana_cost": mana_cost,
        "spirit_cost": spirit_cost,
        "cost_multiplier_pct": cost_multiplier_pct,
        "cooldown": cooldown,
        "cast_time": cast_time,
        "attack_speed_pct": attack_speed_pct,
        "attack_damage_pct": attack_damage_pct,
        "crit_chance": crit_chance,
        "weapon_requirements": weapon_requirements,
        "description": description,
        "stat_lines": stat_lines,
        "zh_tw": None,
        "zh_cn": None,
    }


def _parse_unique_card(col: _Node) -> dict[str, Any] | None:
    body = col.find_first_class("flex-grow-1")
    if body is None:
        return None
    direct_divs = body.direct_divs()
    uname_node = body.find_first_class("uniqueName")
    btype_node = body.find_first_class("uniqueTypeLine")
    if uname_node is not None:
        name = uname_node.text()
        base_type = btype_node.text() if btype_node is not None else ""
        _, href = _first_named_anchor(body)
    else:
        first_div = direct_divs[0] if direct_divs else body
        name, href = _first_named_anchor(first_div)
        full_first = first_div.text()
        base_type = full_first[len(name) :].strip() if full_first.startswith(name) else ""
    if not name:
        return None

    props = [p.text() for p in body.find_all_class("property") if p.text()]
    reqs = [r.text() for r in body.find_all_class("requirements") if r.text()]
    implicits = [i.text() for i in body.find_all_class("implicitMod") if i.text()]
    explicits = [e.text() for e in body.find_all_class("explicitMod") if e.text()]

    item_class = props[0] if props else ""
    if not item_class and len(direct_divs) > 1:
        item_class = direct_divs[1].text()
    slot_category = _UNIQUE_CLASS_TO_SLOT.get(item_class.lower(), "unknown")

    req_level: int | None = None
    for req in reqs:
        m = re.search(r"\bLevel\s+(\d+)\b", req, re.IGNORECASE)
        if m:
            req_level = int(m.group(1))
            break

    # Preserve exact 1.0.0 patch-note roll ranges on Molten Tenet instead of a single reveal roll.
    if name.lower() == "molten tenet":
        explicits = list(_MOLTEN_TENET_EXPLICITS_1_0)

    granted_skills: list[dict[str, Any]] = []
    for line in (*implicits, *explicits):
        m = _GRANT_SKILL_RE.match(line)
        if m:
            granted_skills.append(
                {
                    "name": m.group("name").strip(),
                    "level": int(m.group("lvl")) if m.group("lvl") else None,
                }
            )

    return {
        "name": name,
        "slug": href.rstrip("/").split("/")[-1],
        "base_type": base_type,
        "item_class": item_class,
        "slot_category": slot_category,
        "req_level": req_level,
        "requirements": reqs,
        "properties": props[1:] if len(props) > 1 else [],
        "implicits": implicits,
        "explicits": explicits,
        "granted_skills": granted_skills,
        "zh_tw": None,
        "zh_cn": None,
    }


def _parse_crafting_item_card(col: _Node) -> dict[str, Any] | None:
    body = col.find_first_class("flex-grow-1")
    if body is None:
        return None
    name, href = _first_named_anchor(body)
    if not name:
        return None
    props = [p.text() for p in body.find_all_class("property") if p.text()]
    explicits = [e.text() for e in body.find_all_class("explicitMod") if e.text()]
    description = " ".join(explicits).strip()

    stack_size: int | None = None
    max_item_level: int | None = None
    min_mod_level_floor: int | None = None
    for prop in props:
        low = prop.lower()
        if low.startswith("stack size"):
            parts = prop.partition(":")[2].split("/")
            stack_size = _parse_int(parts[-1])
        elif "maximum item level" in low:
            max_item_level = _parse_int(prop.partition(":")[2])
        elif "minimum modifier level" in low:
            min_mod_level_floor = _parse_int(prop.partition(":")[2])

    desc_low = description.lower()
    is_bloodmark = "bloodmark" in desc_low or name.lower().startswith("bloodvial")
    category = "bloodmark" if is_bloodmark else "forgemark"
    omen_side_constraint = "suffix" if "suffix modifier" in desc_low else None
    applies_to_rarities = (
        "rare->replace_chosen_suffix_with_bloodmark"
        if is_bloodmark
        else "rare->replace_chosen_mod_with_forgemark"
    )
    if "weapon" in desc_low and "quiver" in desc_low:
        target_classes = ["Weapon", "Quiver"]
    elif "amulet" in desc_low and "ring" in desc_low:
        target_classes = ["Amulet", "Ring"]
    elif "armour" in desc_low and "belt" in desc_low:
        target_classes = list(_ARMOUR_AND_BELT_TARGETS)
    else:
        target_classes = []

    return {
        "lever_id": _slugify(name),
        "name": name,
        "slug": href.rstrip("/").split("/")[-1],
        "category": category,
        "stack_size": stack_size or 20,
        "applies_to_rarities": applies_to_rarities,
        "target_classes": target_classes,
        "max_item_level": max_item_level,
        "min_mod_level_floor": min_mod_level_floor,
        "omen_side_constraint": omen_side_constraint,
        "description": description,
        "zh_tw": None,
        "zh_cn": None,
    }


def _extract_cn_name(col: _Node, *, is_unique: bool = False) -> str | None:
    body = col.find_first_class("flex-grow-1")
    if body is None:
        return None
    if is_unique:
        un = body.find_first_class("uniqueName")
        if un is not None:
            txt = un.text()
            return txt if _CJK_RE.search(txt) else None
    name, _ = _first_named_anchor(body)
    return name if _CJK_RE.search(name) else None


def _to_simplified(text: str, converter: Any | None) -> str:
    if converter is None:
        return text
    return str(converter.convert(text)).strip()


def parse_conquerors_html_bundle(
    *,
    gems_us_html: str,
    gems_cn_html: str,
    uniques_us_html: str,
    uniques_cn_html: str,
    items_us_html: str,
    items_cn_html: str,
    t2s_converter: Any | None = None,
) -> dict[str, Any]:
    """Parse raw `poe2db.tw` Conquerors of Wraeclast US + CN HTML pages into canonical JSON."""
    gems_us_cols = _extract_main_cols(gems_us_html)
    gems_cn_cols = _extract_main_cols(gems_cn_html)
    gems_by_low: dict[str, dict[str, Any]] = {}
    gem_cn_by_low: dict[str, str] = {}
    for idx, col in enumerate(gems_us_cols):
        parsed = _parse_gem_card(col)
        if parsed is None:
            continue
        low = parsed["name"].lower()
        if idx < len(gems_cn_cols):
            cn_name = _extract_cn_name(gems_cn_cols[idx])
            if cn_name and low not in gem_cn_by_low:
                gem_cn_by_low[low] = cn_name
        existing = gems_by_low.get(low)
        if existing is None or (
            parsed.get("has_full_tooltip") and not existing.get("has_full_tooltip")
        ):
            gems_by_low[low] = parsed

    gems_out: list[dict[str, Any]] = []
    for low in sorted(gems_by_low):
        g = dict(gems_by_low[low])
        g.pop("has_full_tooltip", None)
        raw_zh = gem_cn_by_low.get(low)
        if raw_zh:
            g["zh_tw"] = raw_zh
            g["zh_cn"] = _to_simplified(raw_zh, t2s_converter)
        gems_out.append(g)

    uniques_us_cols = _extract_main_cols(uniques_us_html)
    uniques_cn_cols = _extract_main_cols(uniques_cn_html)
    uniques_out: list[dict[str, Any]] = []
    seen_u: set[str] = set()
    for idx, col in enumerate(uniques_us_cols):
        parsed = _parse_unique_card(col)
        if parsed is None:
            continue
        low = parsed["name"].lower()
        if low in seen_u:
            continue
        seen_u.add(low)
        if idx < len(uniques_cn_cols):
            raw_zh = _extract_cn_name(uniques_cn_cols[idx], is_unique=True)
            if raw_zh:
                parsed["zh_tw"] = raw_zh
                parsed["zh_cn"] = _to_simplified(raw_zh, t2s_converter)
        uniques_out.append(parsed)
    uniques_out.sort(key=lambda u: u["name"].lower())

    items_us_cols = _extract_main_cols(items_us_html)
    items_cn_cols = _extract_main_cols(items_cn_html)
    items_out: list[dict[str, Any]] = []
    seen_i: set[str] = set()
    for idx, col in enumerate(items_us_cols):
        parsed = _parse_crafting_item_card(col)
        if parsed is None:
            continue
        low = parsed["name"].lower()
        if low in seen_i:
            continue
        seen_i.add(low)
        if idx < len(items_cn_cols):
            raw_zh = _extract_cn_name(items_cn_cols[idx])
            if raw_zh:
                parsed["zh_tw"] = raw_zh
                parsed["zh_cn"] = _to_simplified(raw_zh, t2s_converter)
        items_out.append(parsed)
    items_out.sort(key=lambda it: it["name"].lower())

    zh_labels: dict[str, dict[str, dict[str, str]]] = {
        "skill": {
            g["name"]: {"zh_tw": g["zh_tw"], "zh_cn": g["zh_cn"]}
            for g in gems_out
            if g.get("zh_tw")
        },
        "unique": {
            u["name"]: {"zh_tw": u["zh_tw"], "zh_cn": u["zh_cn"]}
            for u in uniques_out
            if u.get("zh_tw")
        },
        "currency": {
            it["name"]: {"zh_tw": it["zh_tw"], "zh_cn": it["zh_cn"]}
            for it in items_out
            if it.get("zh_tw")
        },
    }

    return {
        "patch": "1.0.0",
        "league": "Conquerors of Wraeclast",
        "preliminary": True,
        "generated_at": datetime.now(UTC).isoformat(),
        "source_urls": dict(CONQUERORS_SOURCE_URLS),
        "notes": (
            "Structured PoE2 1.0.0 Conquerors of Wraeclast reveal snapshots from poe2db.tw. "
            "Supplemented into SQLite only when missing from upstream PoB2/RePoE2/EE2 gamedata."
        ),
        "gems": gems_out,
        "uniques": uniques_out,
        "crafting_items": items_out,
        "zh_labels": zh_labels,
    }


def fetch_conquerors_html_bundle(timeout: float = 25.0) -> dict[str, str]:
    """Fetch the 6 Conquerors of Wraeclast US + CN pages directly from `poe2db.tw`."""
    out: dict[str, str] = {}
    for key, url in CONQUERORS_SOURCE_URLS.items():
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (compatible; poe2brain-sync/1.0)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out[key] = resp.read().decode("utf-8", "replace")
    return out


def load_conquerors_preview(bundled_dir: Path) -> dict[str, Any] | None:
    """Load `data/conquerors_1_0_preview.json` when present (graceful None in minimal tests)."""
    path = bundled_dir / CONQUERORS_PREVIEW_FILENAME
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def build_conquerors_gem_rows(
    preview: dict[str, Any] | None,
    existing_live_gem_names: set[str],
    existing_skill_mech_names: set[str],
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[str, str, str, str, str]]]:
    """Build supplemental `(gem_rows, skill_mechanics_rows, fts_rows)` for 1.0.0 reveal gems."""
    if not preview:
        return [], [], []

    gem_rows: list[tuple[Any, ...]] = []
    mech_rows: list[tuple[Any, ...]] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen_gems = {n.strip().lower() for n in existing_live_gem_names}
    seen_mechs = {n.strip().lower() for n in existing_skill_mech_names}

    for entry in preview.get("gems") or []:
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        if low in seen_gems:
            continue
        seen_gems.add(low)

        gem_id = f"conquerors_1_0:gem:{_slugify(name)}"
        gem_kind = str(entry.get("gem_kind") or "active")
        color = entry.get("color")
        support_tier = entry.get("support_tier")
        uncut_gem_tier = entry.get("uncut_gem_tier")
        required_level = entry.get("required_level")
        req_str = int(entry.get("req_str") or 0)
        req_dex = int(entry.get("req_dex") or 0)
        req_int = int(entry.get("req_int") or 0)
        tags = list(entry.get("tags") or [])
        req_weights = dict(entry.get("req_weights") or {})
        description = str(entry.get("description") or "").strip()
        stat_lines = [str(s).strip() for s in (entry.get("stat_lines") or []) if str(s).strip()]

        full_desc = description
        if stat_lines:
            extra_stat_lines = [s for s in stat_lines if s != description]
            if extra_stat_lines:
                joined_stats = "; ".join(extra_stat_lines)
                full_desc = f"{description} | {joined_stats}" if description else joined_stats

        gem_rows.append(
            (
                gem_id,
                name,
                gem_kind,
                color,
                support_tier,
                uncut_gem_tier,
                required_level,
                req_str,
                req_dex,
                req_int,
                None,
                json.dumps(tags),
                json.dumps(req_weights),
                "[]",
                full_desc,
                "[]",
                "[]",
                1,
                None,
                None,
                "[]",
            )
        )

        fts_body = (
            f"{name} ({gem_kind}, 1.0.0 Conquerors of Wraeclast, "
            f"tags: {', '.join(tags)}): {full_desc}"
        )
        fts_rows.append(("gem", gem_id, name, gem_kind, fts_body))

        # Populate a single-level snapshot row in `skill_mechanics` when numeric data exists.
        if low not in seen_mechs:
            mana = entry.get("mana_cost")
            spirit = entry.get("spirit_cost")
            cooldown = entry.get("cooldown")
            cast_time = entry.get("cast_time")
            crit_chance = entry.get("crit_chance")
            atk_dmg = entry.get("attack_damage_pct")
            atk_spd = entry.get("attack_speed_pct")
            snap_lvl = entry.get("snapshot_level")
            has_mech = any(
                v is not None
                for v in (mana, spirit, cooldown, cast_time, crit_chance, atk_dmg, atk_spd)
            ) or bool(stat_lines)
            if has_mech:
                seen_mechs.add(low)
                scaling: list[dict[str, Any]] = []
                if snap_lvl is not None:
                    snap_stats: dict[str, Any] = {}
                    if entry.get("cost_multiplier_pct") is not None:
                        snap_stats["cost_multiplier_pct"] = entry["cost_multiplier_pct"]
                    scaling.append(
                        {
                            "gem_level": int(snap_lvl),
                            "required_level": required_level,
                            "mana_cost": mana,
                            "spirit_cost": spirit,
                            "crit_chance": crit_chance,
                            "cooldown": cooldown,
                            "attack_damage_pct": atk_dmg,
                            "attack_speed_multiplier_pct": atk_spd,
                            "damage_min": None,
                            "damage_max": None,
                            "damage_type": None,
                            "stats": snap_stats,
                        }
                    )
                stat_sets = [
                    {
                        "label": f"{name} (1.0.0 reveal snapshot)",
                        "stat_lines": stat_lines,
                        "cost_text": entry.get("cost_text"),
                        "weapon_requirements": list(entry.get("weapon_requirements") or []),
                    }
                ]
                mech_rows.append(
                    (
                        f"conquerors_1_0:skill:{_slugify(name)}",
                        name,
                        cast_time,
                        crit_chance,
                        spirit,
                        spirit,
                        mana,
                        mana,
                        cooldown,
                        json.dumps(tags),
                        json.dumps(stat_sets),
                        json.dumps(scaling),
                    )
                )

    return gem_rows, mech_rows, fts_rows


def enrich_and_supplement_granted_skills(
    granted_skill_rows: list[tuple[Any, ...]],
    preview: dict[str, Any] | None,
) -> tuple[list[tuple[Any, ...]], int, int]:
    """Enrich empty tree-stub `granted_skills` rows and add unique-granted 1.0.0 skills.

    Returns `(updated_rows, enriched_count, supplemented_count)`.
    """
    if not preview:
        return granted_skill_rows, 0, 0

    gems_by_low = {
        str(g.get("name") or "").strip().lower(): g
        for g in (preview.get("gems") or [])
        if str(g.get("name") or "").strip()
    }

    updated: list[tuple[Any, ...]] = []
    existing_low: set[str] = set()
    enriched = 0

    for row in granted_skill_rows:
        skill_id, name, source, description, base_eff, base_mult, cooldown, const_stats_json = row
        low = str(name).strip().lower()
        existing_low.add(low)
        g = gems_by_low.get(low)
        if g is not None and not str(description or "").strip():
            new_desc = str(g.get("description") or "").strip()
            new_cd = cooldown if cooldown is not None else g.get("cooldown")
            try:
                const_stats_raw = json.loads(const_stats_json) if const_stats_json else []
            except json.JSONDecodeError:
                const_stats_raw = []
            const_stats: list[str] = (
                [str(x) for x in const_stats_raw] if isinstance(const_stats_raw, list) else []
            )
            if g.get("tags"):
                visible_tags = [t for t in g["tags"] if t != "grants_active_skill"]
                if visible_tags:
                    tag_line = "Tags: " + ", ".join(visible_tags)
                    if tag_line not in const_stats:
                        const_stats.append(tag_line)
            if g.get("cost_text"):
                cost_line = f"Cost: {g['cost_text']}"
                if cost_line not in const_stats:
                    const_stats.append(cost_line)
            if g.get("attack_damage_pct") is not None:
                dmg_line = f"Attack Damage: {g['attack_damage_pct']}%"
                if dmg_line not in const_stats:
                    const_stats.append(dmg_line)
            for sline in g.get("stat_lines") or []:
                if sline not in const_stats:
                    const_stats.append(str(sline))
            updated.append(
                (
                    skill_id,
                    name,
                    source,
                    new_desc,
                    base_eff,
                    base_mult,
                    new_cd,
                    json.dumps(const_stats),
                )
            )
            enriched += 1
        else:
            updated.append(row)

    supplemented = 0
    for u in preview.get("uniques") or []:
        uname = str(u.get("name") or "").strip()
        for gs in u.get("granted_skills") or []:
            gname = str(gs.get("name") or "").strip()
            if not gname:
                continue
            low = gname.lower()
            if low in existing_low:
                continue
            existing_low.add(low)
            glvl = gs.get("level")
            lvl_prefix = f"Level {glvl} " if glvl else ""
            g_detail = gems_by_low.get(low)
            desc = str(g_detail.get("description") or "").strip() if g_detail else ""
            cd = g_detail.get("cooldown") if g_detail else None
            const_stats_list: list[str] = [f"Unique Source: {uname}"]
            if glvl is not None:
                const_stats_list.append(f"Granted Level: {glvl}")
            if g_detail and g_detail.get("stat_lines"):
                for sline in g_detail["stat_lines"]:
                    const_stats_list.append(str(sline))
            updated.append(
                (
                    f"conquerors_1_0:granted:{_slugify(gname)}",
                    gname,
                    f"Granted by 1.0.0 Unique '{uname}' ({lvl_prefix}{gname})",
                    desc,
                    None,
                    None,
                    cd,
                    json.dumps(const_stats_list),
                )
            )
            supplemented += 1

    return updated, enriched, supplemented


def build_conquerors_unique_rows(
    preview: dict[str, Any] | None,
    existing_unique_names: set[str],
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]]]:
    """Build supplemental `(unique_rows, fts_rows)` for 1.0.0 reveal uniques."""
    if not preview:
        return [], []

    unique_rows: list[tuple[Any, ...]] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen = {n.strip().lower() for n in existing_unique_names}

    for u in preview.get("uniques") or []:
        name = str(u.get("name") or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())

        base_type = str(u.get("base_type") or "Unknown Base").strip()
        slot_cat = str(u.get("slot_category") or "unknown").strip()
        req_level = u.get("req_level")
        implicits = [str(x).strip() for x in (u.get("implicits") or []) if str(x).strip()]
        explicits = [str(x).strip() for x in (u.get("explicits") or []) if str(x).strip()]
        uid = f"conquerors_1_0:unique:{_slugify(name)}"
        drop_source = "Conquerors of Wraeclast (1.0.0 reveal)"

        unique_rows.append(
            (
                uid,
                name,
                base_type,
                slot_cat,
                req_level,
                json.dumps(implicits),
                json.dumps(explicits),
                1,
                None,
                None,
                drop_source,
                0,
            )
        )
        imp_text = "; ".join(implicits)
        exp_text = "; ".join(explicits)
        fts_rows.append(
            (
                "unique",
                uid,
                name,
                slot_cat,
                (
                    f"{name} ({base_type}, {slot_cat}): "
                    f"{imp_text} | {exp_text} | Source: {drop_source}"
                ),
            )
        )

    return unique_rows, fts_rows


def build_conquerors_crafting_lever_rows(
    preview: dict[str, Any] | None,
    existing_lever_names: set[str],
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]]]:
    """Build supplemental `(lever_rows, fts_rows)` for Forgemark / Bloodmark crafting items."""
    if not preview:
        return [], []

    lever_rows: list[tuple[Any, ...]] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen = {n.strip().lower() for n in existing_lever_names}

    for item in preview.get("crafting_items") or []:
        name = str(item.get("name") or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())

        lever_id = str(item.get("lever_id") or _slugify(name))
        category = str(item.get("category") or "currency")
        applies_to = str(item.get("applies_to_rarities") or "rare")
        target_classes = list(item.get("target_classes") or [])
        max_ilvl = item.get("max_item_level")
        min_floor = item.get("min_mod_level_floor")
        side_constraint = item.get("omen_side_constraint")
        desc = str(item.get("description") or "").strip()

        lever_rows.append(
            (
                lever_id,
                name,
                f"conquerors_1_0:currency:{lever_id}",
                category,
                1,
                applies_to,
                json.dumps(target_classes),
                max_ilvl,
                min_floor,
                side_constraint,
                None,
                "{}",
                desc,
            )
        )
        bounds: list[str] = []
        if max_ilvl is not None:
            bounds.append(f"max ilvl {max_ilvl}")
        if min_floor is not None:
            bounds.append(f"min mod level {min_floor}")
        if side_constraint:
            bounds.append(f"{side_constraint} only")
        bounds_txt = f" [{', '.join(bounds)}]" if bounds else ""
        fts_rows.append(
            (
                "crafting_lever",
                lever_id,
                name,
                category,
                f"{name} ({category}, Conquerors of Wraeclast 1.0.0){bounds_txt}: {desc}",
            )
        )

    return lever_rows, fts_rows
