# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Chinese PoE2 item modifier, inline markup, and Ctrl+C clipboard normalization."""

from __future__ import annotations

import re
from itertools import combinations, product
from typing import Any

from poe2brain.i18n.catalog import get_locale_catalog, lookup_entity_name
from poe2brain.i18n.slang import ZH_ITEM_CLASS_MAP, ZH_RARITY_MAP, ZH_TO_EN_ALIASES

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_TAGS_RE = re.compile(r"(?:\{[^}\n]+\})*")
_INLINE_MARKUP_RE = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")
_GENDER_PREFIX_RE = re.compile(r"<<[^>]+>>")


def contains_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def strip_inline_markup(text: str) -> str:
    """Strip PoE2 `[Key|Display]` inline keyword links and `<<...>>` prefixes."""
    if not text:
        return ""
    cleaned = _GENDER_PREFIX_RE.sub("", _INLINE_MARKUP_RE.sub(r"\1", text))
    return " ".join(cleaned.split())


_ZH_DMG_TYPES: dict[str, str] = {
    "物理": "Physical",
    "火焰": "Fire",
    "冰霜": "Cold",
    "冰冷": "Cold",
    "闪电": "Lightning",
    "混沌": "Chaos",
}

_LEVEL_DEFENCES = {
    "闪避值": "Evasion Rating",
    "閃避值": "Evasion Rating",
    "能量护盾上限": "maximum Energy Shield",
    "最大能量護盾": "maximum Energy Shield",
    "符文结界上限": "maximum Runic Ward",
    "最大符文保護": "maximum Runic Ward",
}

# Only CN client phrasings absent from official `zh_item_modifiers` templates.
_CN_CLIENT_MOD_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (
        re.compile(
            r"^(在场的友军)?获得(?:等同于|相当于)\s*(?:伤害\s*)?(\d+)%\s*(?:伤害)?的额外"
            r"(火焰|闪电|冰霜|混沌)伤害$"
        ),
        lambda m: (
            ("Allies in your Presence " if m[1] else "")
            + f"Gain {m[2]}% of Damage as Extra {_ZH_DMG_TYPES[m[3]]} Damage"
        ),
    ),
    (re.compile(r"^具有 (\d+) 个咒符位$"), lambda m: f"Has {m[1]} Charm Slot"),
    (
        re.compile(r"^(回复速度|充能次数)(提高|降低) (\d+)%$"),
        lambda m: (
            f"{m[3]}% {'increased' if m[2] == '提高' else 'reduced'} "
            f"{'Recovery rate' if m[1] == '回复速度' else 'Charges'}"
        ),
    ),
    (
        re.compile(r"^(?:护符|咒符)每秒获得 (\d+(?:\.\d+)?) 次充能$"),
        lambda m: f"Charms gain {m[1]} Charges per second",
    ),
    (re.compile(r"^(\d+) 个毁面首领$"), lambda m: f"{m[1]} Broken Boss Faces"),
    (re.compile(r"^生命药剂回复总降 (\d+)%$"), lambda m: f"{m[1]}% less Life Flask Recovery"),
    (
        re.compile(r"^符文结界全满时，所有元素抗性上限 \+(\d+)%$"),
        lambda m: f"+{m[1]}% to all Maximum Elemental Resistances while on Full Runic Ward",
    ),
    (
        re.compile(r"^若你近期内造成过暴击，则符文结界回复速度提高 (\d+)%$"),
        lambda m: (
            f"{m[1]}% increased Runic Ward Recovery rate if you've dealt a Critical Hit Recently"
        ),
    ),
    (
        re.compile(
            r"^你近期因击中失去的每 (\d+)% 符文结界上限，"
            r"使符文结界再生率总增 (\d+)%，最多总增 (\d+)%$"
        ),
        lambda m: (
            f"{m[2]}% more Runic Ward Regeneration rate per {m[1]}% of "
            f"maximum Runic Ward lost to Hits Recently, up to {m[3]}%"
        ),
    ),
    (
        re.compile(r"^每消耗总计 (\d+) 点怒火，获得 (\d+) 点德鲁伊之力$"),
        lambda m: f"Gain {m[2]} Druidic Prowess per {m[1]} Rage Spent",
    ),
    (
        re.compile(
            r"^赞颂以阿曼娜姆之名亵渎的 (\d+) 个灵魂 "
            r"范围内的天赋被深渊抑制 渎灵会使物品不稳定。?$"
        ),
        lambda m: (
            f"Glorifying the defilement of {m[1]} souls in tribute to Amanamu\n"
            "Passives in radius are Conquered by the Abyssals\n"
            "Desecration makes this item unstable"
        ),
    ),
    (
        re.compile(r"^纪念 (\d+) 件(欧罗什|沃拉娜)世系值得传唱的事迹 范围内的天赋被卡古兰抑制$"),
        lambda m: (
            f"Remembrancing {m[1]} songworthy deeds by the line of "
            f"{'Olroth' if m[2] == '欧罗什' else 'Vorana'}\n"
            "Passives in radius are Conquered by the Kalguur"
        ),
    ),
    (
        re.compile(r"^收集元素灌注时有 (\d+)% 的几率 ?额外获得一个同类型的元素灌注$"),
        lambda m: (
            f"{m[1]}% chance to gain an additional Infusion of the same type "
            "when you Collect an Elemental Infusion"
        ),
    ),
    (
        re.compile(r"^召唤生物技能的保留效能降低 (\d+)%$"),
        lambda m: f"{m[1]}% reduced Reservation Efficiency of Minion Skills",
    ),
    (
        re.compile(r"^召唤生物获得相当于物理伤害 (\d+)% 的额外(火焰|冰霜|闪电|混沌)伤害$"),
        lambda m: f"Minions Gain {m[1]}% of Physical Damage as Extra {_ZH_DMG_TYPES[m[2]]} Damage",
    ),
    # Martial Artist — Way of the Stonefist (`石拳`) transformed glove modifiers
    (
        re.compile(
            r"^(?:每有\s*2\s*级玩家等级，|每\s*2\s*玩家等級)\s*\+(\d+)\s*("
            + "|".join(_LEVEL_DEFENCES)
            + r")$"
        ),
        lambda m: f"Has +{m[1]} to {_LEVEL_DEFENCES[m[2]]} per 2 player levels",
    ),
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) 闪避值$"),
        lambda m: f"Has +{m[1]} to Evasion Rating per player level",
    ),
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) (?:能量护盾上限|最大能量护盾)$"),
        lambda m: f"Has +{m[1]} to maximum Energy Shield per player level",
    ),
    (
        re.compile(r"^每有一级玩家等级，\+(\d+) 护甲值?$"),
        lambda m: f"Has +{m[1]} to Armour per player level",
    ),
    (
        re.compile(r"^全局闪避值[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Evasion Rating and Energy Shield",
    ),
    (
        re.compile(r"^全局护甲[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour and Energy Shield",
    ),
    (
        re.compile(r"^全局护甲[与和]闪避值?总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour and Evasion Rating",
    ),
    (
        re.compile(r"^全局护甲[、，,]闪避值?[与和]能量护盾总增 (\d+)%$"),
        lambda m: f"{m[1]}% more Global Armour, Evasion and Energy Shield",
    ),
)

_ZH_INVERSE_POLARITY_SWAPS: tuple[tuple[str, str, str, str], ...] = (
    ("降低", "提高", "increased", "reduced"),
    ("总降", "总增", "more", "less"),
)


def _substitute_placeholders(template: str, values: tuple[str, ...]) -> str:
    idx = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal idx
        token = match.group(0)
        val = values[idx]
        idx += 1
        if token == "+#" and not val.startswith(("+", "-")):
            return "+" + val
        return val

    return re.sub(r"\+#|#", _repl, template)


def _translate_special_cn_line(text: str) -> str | None:
    catalog = get_locale_catalog()
    passive_map = catalog.passive_zh_to_en

    # Mageblood Legacy lines carry canonical camelCase key inside `[LegacyOfX|中文] 继承`
    m_legacy = re.fullmatch(r"\[LegacyOf([A-Za-z]+)\|[^\]]+\]\s*继承", text)
    if m_legacy:
        spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", m_legacy[1])
        return f"Legacy of {spaced}"

    start = re.fullmatch(r"可以从(.+?)的起点配置天赋(?:技能)?", strip_inline_markup(text))
    if start:
        name = catalog.zh_to_en_by_category["class"].get(start[1])
        if name:
            return f"Can Allocate Passive Skills from the {name}'s starting point"

    # A stable passive ID also resolves client text that differs from the trade label.
    m_fn = re.fullmatch(
        r"(?:\[([^|\]]+)\|([^\]]+)\]|([^\[\]\s]+))\s*范围内的天赋可以在\s*"
        r"未连[结接]至天赋树的情况下配置",
        text,
    )
    if m_fn:
        zh_ks = (m_fn[2] or m_fn[3]).strip()
        en_ks = (
            catalog.keystone_by_string_id.get(m_fn[1])
            or passive_map.get(zh_ks)
            or ZH_TO_EN_ALIASES.get(zh_ks)
        )
        if en_ks:
            return (
                f"Passives in Radius of {en_ks} can be Allocated "
                "without being connected to your tree"
            )

    # Amulet / Blight Anoints: `配置 [DeliriumAnoint_Paragon|典范]` or `配置 典范`
    m_anoint = re.fullmatch(r"配置\s*(?:\[([^|\]]+)\|([^\]]+)\]|([^\[\]]+))", text)
    if m_anoint:
        raw_key, zh_disp, plain_zh = m_anoint[1], m_anoint[2], m_anoint[3]
        zh_target = (zh_disp or plain_zh or "").strip()
        en_notable = passive_map.get(zh_target) or ZH_TO_EN_ALIASES.get(zh_target)
        if not en_notable and raw_key and raw_key.startswith("DeliriumAnoint_"):
            en_notable = re.sub(r"(?<!^)(?=[A-Z])", " ", raw_key.removeprefix("DeliriumAnoint_"))
        if en_notable:
            return f"Allocates {en_notable}"

    # Unique jewel direct keystone grant (`[Bulwark|壁垒]`)
    m_ks_grant = re.fullmatch(r"\[([A-Za-z][A-Za-z0-9_']*)\|([^\]]+)\]", text)
    if m_ks_grant:
        zh_target = m_ks_grant[2].strip()
        en_ks = passive_map.get(zh_target) or re.sub(r"(?<!^)(?=[A-Z])", " ", m_ks_grant[1])
        if en_ks in catalog.build_names.get("passive", {}):
            return f"Allocates {en_ks}"

    return None


def canonical_item_modifier(line: str) -> str:
    """Translate whole, unambiguous trade stat templates across 0..N numeric placeholders."""
    if not contains_cjk(line):
        return line
    tags = _TAGS_RE.match(line)[0]  # type: ignore[index]
    raw_body = " ".join(line[len(tags) :].split())

    if raw_body.endswith("Affinity"):
        from poe2brain.knowledge.affinities import granted_affinity

        if affinity := granted_affinity(raw_body):
            return tags + "Grants " + affinity["name_en"]

    special = _translate_special_cn_line(raw_body)
    if special:
        return tags + special

    stripped_body = strip_inline_markup(raw_body)
    if not contains_cjk(stripped_body):
        return tags + stripped_body

    text = re.sub(r"(?<=\d)-(?=\d)", " - ", stripped_body)
    templates = get_locale_catalog().item_modifier_templates
    if text in templates:
        return tags + templates[text]

    if "".join(text.split()) in templates:
        return tags + templates["".join(text.split())]

    span_variants: list[list[tuple[int, int]]] = []
    for roll in _NUMBER_RE.finditer(text):
        start, end = roll.start(), roll.end()
        if start > 0 and text[start] in "+-" and text[start - 1].isdigit():
            start += 1
        opts = [(start, end)]
        if text[start] == "+":
            opts.append((start + 1, end))
        span_variants.append(opts)

    if 1 <= len(span_variants) <= 6:
        matches: set[str] = set()
        for arity in range(1, len(span_variants) + 1):
            for indices in combinations(range(len(span_variants)), arity):
                for chosen in product(*(span_variants[i] for i in indices)):
                    parts: list[str] = []
                    values: list[str] = []
                    cursor = 0
                    for start, end in chosen:
                        parts.append(text[cursor:start])
                        parts.append("#")
                        values.append(text[start:end])
                        cursor = end
                    parts.append(text[cursor:])
                    key = "".join(parts)
                    template = templates.get(key) or templates.get("".join(key.split()))
                    if template and template.count("#") == arity:
                        matches.add(_substitute_placeholders(template, tuple(values)))
        if len(matches) == 1:
            return tags + matches.pop()

    # Singular-to-plural numeric fallback for CN/TW templates that only ship singular `一个额外的`
    # (e.g. `地图包含 2 个额外的稀有宝箱` -> matches `地图包含一个额外的稀有宝箱`).
    m_extra = re.search(r"(\d+)\s*([个個][额外額外]{2}的)", text)
    if m_extra:
        num_str, unit = m_extra.group(1), m_extra.group(2)
        singular_key = (
            text[: m_extra.start()]
            + ("一个额外的" if unit.startswith("个") else "一個額外的")
            + text[m_extra.end() :]
        )
        singular_en = templates.get(singular_key) or templates.get("".join(singular_key.split()))
        if singular_en:
            plural_en = re.sub(
                r"\ban?\s+additional\b",
                f"{num_str} additional",
                singular_en,
                count=1,
                flags=re.IGNORECASE,
            )
            if plural_en == singular_en:
                plural_en = re.sub(r"\b1\b", num_str, singular_en, count=1)
            return tags + plural_en

    # Recursive prefixes: Bonded (`羁绊：`) and Time-Lost radius grants
    for zh_prefix, en_prefix in (
        ("羁绊：", "Bonded: "),
        ("羁绊:", "Bonded: "),
        ("范围内的核心天赋同时提供 ", "Notable Passive Skills in Radius also grant "),
        ("范围内的小型天赋同时提供 ", "Small Passive Skills in Radius also grant "),
    ):
        if stripped_body.startswith(zh_prefix):
            inner = canonical_item_modifier(stripped_body[len(zh_prefix) :].strip())
            if not contains_cjk(inner):
                return tags + en_prefix + inner

    for pattern, builder in _CN_CLIENT_MOD_PATTERNS:
        m_pat = pattern.match(text)
        if m_pat:
            return tags + str(builder(m_pat))

    # Generalized inverse-polarity fallback: when official `zh_item_modifiers` only
    # indexes the positive template (`提高`/`总增`), translate negative rolls (`降低`/`总降`).
    for zh_neg, zh_pos, en_pos, en_neg in _ZH_INVERSE_POLARITY_SWAPS:
        if zh_neg in stripped_body:
            flipped_zh = stripped_body.replace(zh_neg, zh_pos, 1)
            pos_en = canonical_item_modifier(flipped_zh)
            if not contains_cjk(pos_en) and re.search(rf"\b{en_pos}\b", pos_en, re.I):
                neg_en = re.sub(
                    rf"\b{en_pos}\b",
                    lambda m, _rep=en_neg: _rep.capitalize() if m.group(0)[0].isupper() else _rep,
                    pos_en,
                    count=1,
                    flags=re.I,
                )
                return tags + neg_en

    return line


def normalize_multiline_modifiers(text: str) -> str:
    if not text or not contains_cjk(text):
        return text
    return "\n".join(canonical_item_modifier(mod) for mod in text.split("\n"))


def canonical_item_names(first: str, base: str | None, rarity: str) -> tuple[str, str | None]:
    """Resolve the item nameplate without translating rare names or modifier text."""
    from poe2brain.knowledge.db import GamedataDB

    catalog = get_locale_catalog()
    with GamedataDB() as db:
        if base:
            base = lookup_entity_name(db, base, "base_item") or catalog.zh_to_base.get(base, base)
        if rarity == "unique":
            first = (
                catalog.zh_to_unique.get(first) or lookup_entity_name(db, first, rarity) or first
            )
        elif rarity == "gem":
            first = lookup_entity_name(db, first, rarity) or catalog.zh_to_en_by_category.get(
                "skill", {}
            ).get(first, first)
        elif not base:
            first = lookup_entity_name(db, first, "base_item") or catalog.zh_to_base.get(
                first, first
            )
    return first, base


_CN_PROPERTIES = {
    "物理伤害": "Physical Damage",
    "元素伤害": "Elemental Damage",
    "冰霜伤害": "Cold Damage",
    "火焰伤害": "Fire Damage",
    "闪电伤害": "Lightning Damage",
    "混沌伤害": "Chaos Damage",
    "攻击速度": "Attacks per Second",
    "每秒攻击次数": "Attacks per Second",
    "暴击率": "Critical Hit Chance",
    "暴击几率": "Critical Hit Chance",
    "装填时间": "Reload Time",
    "符文结界": "Runic Ward",
    "符文結界": "Runic Ward",
    "符文保護": "Runic Ward",
    "格挡几率": "Block chance",
    "区域等级": "Area Level",
    "區域等級": "Area Level",
    "引路石階級": "Waystone Tier",
    "引路石等階": "Waystone Tier",
    "可復活次數": "Revives Available",
    "引路石掉落機率": "Waystone Drop Chance",
    "物品稀有度": "Item Rarity",
    "物品数量": "Item Quantity",
    "物品數量": "Item Quantity",
    "怪物群大小": "Pack Size",
    "赋予技能": "Grants Skill",
    "賦予技能": "Grants Skill",
    "授予技能": "Grants Skill",
    "引路石阶级": "Waystone Tier",
    "引路石等阶": "Waystone Tier",
    "可复活次数": "Revives Available",
    "引路石掉落几率": "Waystone Drop Chance",
}
_CN_DOMAINS = {
    "破裂": "fractured",
    "破溃": "fractured",
    "亵渎": "desecrated",
    "褻瀆": "desecrated",
    "符文": "rune",
    "基底": "implicit",
    "固定词缀": "implicit",
    "固定詞綴": "implicit",
    "固有": "implicit",
    "附魔": "enchant",
    "工艺": "crafted",
    "工藝": "crafted",
    "破裂的": "fractured",
}
_CN_REQ_KEYS = {
    "等级": "Level",
    "等級": "Level",
    "力量": "Str",
    "敏捷": "Dex",
    "智慧": "Int",
    "智力": "Int",
}


def _zh_requirements(text: str) -> str:
    attrs = {}
    for key, attr in _CN_REQ_KEYS.items():
        if m := re.search(rf"{key}\s*[:：]?\s*(\d+)|(\d+)\s*{key}", text):
            attrs[attr] = m[1] or m[2]
    parts = [f"Level {attrs['Level']}"] if "Level" in attrs else []
    parts.extend(f"{attrs[k]} {k}" for k in ("Str", "Dex", "Int") if k in attrs)
    return "Requires: " + ", ".join(parts)


def normalize_zh_item_clipboard(raw_text: str) -> str:
    """Normalize Traditional/Simplified Chinese PoE2 Ctrl+C item headers to English."""
    if not raw_text or not contains_cjk(raw_text):
        return raw_text

    out_lines: list[str] = []
    in_header = True
    lines = iter(raw_text.splitlines())
    for line in lines:
        s = line.strip()
        if not in_header and re.match(r"^需求(?:[\s:：]|等级|等級|$)", s):
            req = s[2:].strip(" :：")
            if not req:
                parts = []
                for part in lines:
                    if part.strip() == "--------":
                        break
                    parts.append(part)
                out_lines.extend([_zh_requirements(", ".join(parts)), "--------"])
            else:
                out_lines.append(_zh_requirements(req))
            continue
        if in_header and (tier := re.fullmatch(
            r"引路石[（(]\s*(?:[阶階][级級]\s*)?(\d+)\s*[阶階]?[）)]", s)):
            out_lines.append(f"Waystone (Tier {tier[1]})")
            continue
        if s.startswith("{"):
            s = s.translate(str.maketrans("（）：「」“”", '():""""'))
            s = re.sub(r"(?:阶级|階級|等阶|等階|階層|層級)\s*:", "Tier:", s)
            s = re.sub(r"前[缀綴](?:[词詞][缀綴])?", "Prefix Modifier", s)
            s = re.sub(r"[后後][缀綴](?:[词詞][缀綴])?", "Suffix Modifier", s)
            for key, domain in _CN_DOMAINS.items():
                s = s.replace("{ " + key, "{ " + domain.title() + " ")
            out_lines.append(s)
            continue
        suffix = ""
        s_body = s
        if not in_header:
            if marker := re.search(r"\s*[（(]([^（）()]+)[）)]$", s_body):
                raw_dom = marker[1].strip()
                domain = _CN_DOMAINS.get(raw_dom) or (
                    raw_dom.lower()
                    if raw_dom.lower()
                    in ("implicit", "fractured", "desecrated", "rune", "enchant", "crafted")
                    else None
                )
                if domain:
                    suffix = f" ({domain})"
                    s_body = s_body[: marker.start()].strip()
        if uses := re.fullmatch(
            r"(?:剩余|剩餘)\s*(\d+)\s*次使用(?:次数|次數)|(?:剩余|剩餘)使用(?:次数|次數)\s*[:：]\s*(\d+)",
            s_body,
        ):
            use_num = uses[1] or uses[2]
            out_lines.append(f"{use_num} uses remaining{suffix}")
            continue
        if s == "--------":
            in_header = False
            out_lines.append(line)
            continue

        # Normalize key: value headers where Chinese clients insert spaces (e.g. "稀 有 度: 稀有")
        if ":" in s or "：" in s:
            raw_k, raw_v = s.replace("：", ":", 1).split(":", 1)
            compact_k = re.sub(r"\s+", "", raw_k)
            val = raw_v.strip()

            if compact_k == "符文":
                name = get_locale_catalog().zh_to_augment.get(val, val)
                out_lines.append(f"Rune: {name}")
                continue
            if compact_k in ("物品類別", "物品类别", "物品種類", "物品种类"):
                out_lines.append(f"Item Class: {ZH_ITEM_CLASS_MAP.get(val, val)}")
                continue
            if compact_k == "稀有度":
                out_lines.append(f"Rarity: {ZH_RARITY_MAP.get(val, val)}")
                continue
            if compact_k in ("物品等級", "物品等级"):
                out_lines.append(f"Item Level: {val}")
                continue
            if compact_k in ("堆疊數量", "堆叠数量"):
                out_lines.append(f"Stack Size: {val}")
                continue
            if compact_k in ("品質", "品质"):
                val = val.replace("(已強化)", "(augmented)").replace("(已强化)", "(augmented)")
                out_lines.append(f"Quality: {val}")
                continue
            if compact_k == "插槽":
                out_lines.append(f"Sockets: {val}")
                continue
            if compact_k in ("能量護盾", "能量护盾"):
                out_lines.append(f"Energy Shield: {val}")
                continue
            if compact_k in ("護甲", "护甲"):
                out_lines.append(f"Armour: {val}")
                continue
            if compact_k in ("閃避值", "闪避值", "閃避", "闪避"):
                out_lines.append(f"Evasion Rating: {val}")
                continue
            if compact_k in ("精魂", "精魄"):
                out_lines.append(f"Spirit: {val}")
                continue
            if compact_k in _CN_PROPERTIES:
                if compact_k.endswith("伤害"):
                    val = re.sub(r"(?<=\d)\s*(?:至|到|–|—)\s*(?=\d)", "-", val)
                out_lines.append(f"{_CN_PROPERTIES[compact_k]}: {val}")
                continue
            if compact_k in ("等級", "等级"):
                out_lines.append(f"Level: {val}")
                continue
            if compact_k == "力量":
                out_lines.append(f"Str: {val}")
                continue
            if compact_k == "敏捷":
                out_lines.append(f"Dex: {val}")
                continue
            if compact_k in ("智慧", "智力"):
                out_lines.append(f"Int: {val}")
                continue

        if s in ("已汙染", "已污染", "已腐化"):
            out_lines.append("Corrupted")
            continue
        if s in ("未鑑定", "未鉴定"):
            out_lines.append("Unidentified")
            continue

        # Translate exact known Chinese currency/unique names in the nameplate section
        if in_header and s in ZH_TO_EN_ALIASES:
            out_lines.append(ZH_TO_EN_ALIASES[s])
            continue

        if in_header:
            out_lines.append(line)
            continue
        fixed = re.search(
            r"\s*[—-]\s*(?:不可调整的数值|不可調整的數值|不可变数值|不可變數值|"
            r"数值无法改变|數值無法改變)$", s_body)
        if fixed:
            s_body = s_body[:fixed.start()]
            suffix = " — Unscalable Value" + suffix
        out_lines.append(canonical_item_modifier(s_body) + suffix)

    return "\n".join(out_lines)
