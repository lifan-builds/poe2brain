# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build patch-stamped PoB labels and modifier translations from bilingual game data.

Run with `uv run --with opencc-python-reimplemented scripts/sync_build_names_zh.py`.
Run offline coverage audit with `uv run python scripts/sync_build_names_zh.py --check-gaps`.
EE2 attribution is in data/ee2/LICENSE.Exiled-Exchange-2. OpenCC supplies
Simplified spellings. PoE2DB catalog links pair English and mainland entity names.
Tencent and international trade2 stat/item catalogs identify the same entities in both languages.
"""

from __future__ import annotations

import argparse
import gzip
import html
import io
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from poe2brain.config import BUNDLED_DATA_DIR, POE2_PATCH, get_gamedata_db_path, get_pob2_paths
from poe2brain.http import Poe2HttpClient

_CJK_RE = re.compile(r"[\u3400-\u9fff]")


class GameLabels(HTMLParser):
    """Pair the game's displayed names across locales using the same entity links."""

    def __init__(self, classes: set[str]) -> None:
        self.classes = classes
        super().__init__()
        self.labels: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.entity: tuple[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attr = dict(attrs)
        hover = unquote(attr.get("data-hover", "")).replace("\\", "/")
        category = next(
            (
                kind
                for marker, kind in (
                    ("Characters", "class"),
                    ("Ascendancy", "ascendancy"),
                    ("GemEffects", "skill"),
                    ("PassiveSkills", "passive"),
                    ("UniqueItems", "unique"),
                )
                if (f"/{marker}/" in hover or f"_Data_{marker}_hover/" in hover)
            ),
            None,
        )
        # Newer PoE2DB hover URLs use opaque tokens. The CSS class identifies
        # the kind while the link slug stays the same across locales.
        slug = unquote(attr.get("href", "").split("/")[-1])
        for css in attr.get("class", "").split():
            if css in {"gem_blue", "gem_green", "gem_red", "gemitem", "gem_white"}:
                category = "skill"
            elif css == "PassiveSkills":
                category = "passive"
            elif css == "UniqueItem":
                category = "unique"
            elif css in {"whiteitem", "item_currency"}:
                category = "base_item"
            elif css in self.classes:
                category = "class" if slug == css else "ascendancy"
        self.entity = (category, slug) if category and hover and slug else None

    def handle_data(self, data):
        if self.entity and data.strip():
            self.labels[self.entity].add(data.strip())
            if self.entity[0] == "unique":
                self.entity = None  # Base type follows the unique name inside the same link.

    def handle_endtag(self, tag):
        if tag == "a":
            self.entity = None


def game_labels(http: Poe2HttpClient, target_lang: str = "cn") -> dict[str, dict[str, str]]:
    from poe2brain.knowledge.tree import load_passive_tree

    classes = set(load_passive_tree().classes)
    kinds = ("class", "ascendancy", "skill", "passive", "unique", "base_item")
    labels = {kind: defaultdict(set) for kind in kinds}
    pages = (
        "Skill_Gems",
        "Support_Gems",
        "Runes",
        "Augment",
        "Trial_Coins",
        "Inscribed_Ultimatum",
        "Stackable_Currency",
        "Flails",
        "Two_Hand_Swords",
        "One_Hand_Axes",
        "Two_Hand_Axes",
        "Traps",
        "Daggers",
        "Wands",
        "One_Hand_Swords",
        "One_Hand_Maces",
        "Two_Hand_Maces",
        "Sceptres",
        "Spears",
        "Bows",
        "Staves",
        "Quarterstaves",
        "Crossbows",
        "Talismans",
        "Quivers",
        "Bucklers",
        "Foci",
        "Tower_Shields",
        "Crest_Shields",
        "Targes",
        "Gloves",
        "Boots",
        "Body_Armours",
        "Helmets",
        "Amulets",
        "Rings",
        "Belts",
        "Life_Flasks",
        "Mana_Flasks",
        "Charms",
        "Jewels",
        "Relics",
        "Tablet",
        "Ascendancy_class",
        "Keystone",
        "Notable",
        "Unique_item",
    )
    for page in pages:
        catalogs = []
        for lang in ("us", target_lang):
            catalog = GameLabels(classes)
            catalog.feed(http.get_text(f"https://poe2db.tw/{lang}/{page}"))
            if not catalog.labels:
                raise ValueError(f"No game labels in {lang}/{page}")
            catalogs.append(catalog.labels)
        english, chinese = catalogs
        for entity in english.keys() & chinese.keys():
            if len(english[entity]) == len(chinese[entity]) == 1:
                (name,) = english[entity]
                (translated,) = chinese[entity]
                if _CJK_RE.search(translated):
                    labels[entity[0]][name].add(translated)
    # Missing or conflicting index entries use the detail page heading.
    # Only the unique's name is shared across its different bases.
    bases = ("Prosperos_Coin", "Djinn_Barya", "Inscribed_Ultimatum")
    for slug in (
        "The_Road_Warrior",
        "From_Nothing",
        "Bluetongue",
        "Forgotten_By_Time",
        "Hinekoras_Will",
        "Pale_Sovereigns_Demand",
        *bases,
    ):
        pair = []
        for lang in ("us", target_lang):
            page_html = http.get_text(f"https://poe2db.tw/{lang}/{slug}")
            heading = re.search(r"<h3[^>]*>([^<]+)</h3>", page_html)
            if slug in bases:
                heading = re.search(r"<title>([^<]+?) - ", page_html)
            if heading:
                pair.append(html.unescape(heading[1].strip()))
        if len(pair) == 2 and _CJK_RE.search(pair[1]):
            kind = "base_item" if slug in bases else "unique"
            labels[kind][pair[0]] = {pair[1]}
    return {
        kind: {en: next(iter(zh)) for en, zh in values.items() if len(zh) == 1}
        for kind, values in labels.items()
    }


def trade_static_labels(http: Poe2HttpClient, host: str) -> dict[str, str]:
    en_cat = http.get_json("https://www.pathofexile.com/api/trade2/data/static")["result"]
    zh_cat = http.get_json(f"https://{host}/api/trade2/data/static")["result"]
    en_by_id = {
        e["id"]: e["text"].strip()
        for g in en_cat
        for e in g.get("entries", [])
        if e.get("id") and e.get("text")
    }
    zh_by_id = {
        e["id"]: e["text"].strip()
        for g in zh_cat
        for e in g.get("entries", [])
        if e.get("id") and e.get("text")
    }
    return {
        en_by_id[k]: zh_by_id[k]
        for k in sorted(en_by_id.keys() & zh_by_id.keys())
        if _CJK_RE.search(zh_by_id[k])
    }


def trade_item_labels(http: Poe2HttpClient) -> dict[str, dict[str, str]]:
    """Match Trade2 items by stable keys and unambiguous remainders."""
    en_groups = {
        str(g["id"]): list(g.get("entries") or [])
        for g in http.get_json("https://www.pathofexile.com/api/trade2/data/items")["result"]
        if g.get("id")
    }
    zh_groups = {
        str(g["id"]): list(g.get("entries") or [])
        for g in http.get_json("https://poe.game.qq.com/api/trade2/data/items")["result"]
        if g.get("id")
    }

    unique_cands: dict[str, set[str]] = defaultdict(set)
    base_cands: dict[str, set[str]] = defaultdict(set)

    def _record(en_entry: dict[str, Any], zh_entry: dict[str, Any], *, is_unique: bool) -> None:
        if is_unique:
            en_name = str(en_entry.get("name") or "").strip()
            zh_name = str(zh_entry.get("name") or "").strip()
            if (
                en_name
                and "INCOMPLETE" not in en_name
                and zh_name
                and _CJK_RE.search(zh_name)
                and "未完成" not in zh_name
            ):
                unique_cands[en_name].add(zh_name)
        en_type = str(en_entry.get("type") or en_entry.get("text") or "").strip()
        zh_type = str(zh_entry.get("type") or zh_entry.get("text") or "").strip()
        if (
            en_type
            and "INCOMPLETE" not in en_type
            and zh_type
            and _CJK_RE.search(zh_type)
            and "未完成" not in zh_type
        ):
            base_cands[en_type].add(zh_type)

    def _entry_key(entry: dict[str, Any]) -> str | None:
        return str(entry.get("id") or "").strip() or None

    for group_id in sorted(en_groups.keys() & zh_groups.keys()):
        en_entries = en_groups[group_id]
        zh_entries = zh_groups[group_id]
        for is_unique in (True, False):
            en_slice = [
                e for e in en_entries if bool((e.get("flags") or {}).get("unique")) == is_unique
            ]
            zh_slice = [
                e for e in zh_entries if bool((e.get("flags") or {}).get("unique")) == is_unique
            ]
            if not en_slice or not zh_slice:
                continue

            # 1. Pair entries sharing a unique explicit ID inside this slice.
            en_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
            zh_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for e in en_slice:
                k = _entry_key(e)
                if k:
                    en_by_key[k].append(e)
            for e in zh_slice:
                k = _entry_key(e)
                if k:
                    zh_by_key[k].append(e)
            matched_keys: set[str] = set()
            for k in en_by_key.keys() & zh_by_key.keys():
                if len(en_by_key[k]) == len(zh_by_key[k]) == 1:
                    _record(en_by_key[k][0], zh_by_key[k][0], is_unique=is_unique)
                    matched_keys.add(k)

            # Realm ordering differs. Only a single unmatched pair can be inferred.
            en_rem = [e for e in en_slice if _entry_key(e) not in matched_keys]
            zh_rem = [e for e in zh_slice if _entry_key(e) not in matched_keys]
            if len(en_rem) != len(zh_rem):
                continue
            if not is_unique:
                known = {en: next(iter(v)) for en, v in base_cands.items() if len(v) == 1}
                paired = {e.get("type") for e in en_rem if e.get("type") in known}
                translated = {known[name] for name in paired}
                if not translated.issubset({e.get("type") for e in zh_rem}):
                    continue
                en_rem = [e for e in en_rem if e.get("type") not in paired]
                zh_rem = [e for e in zh_rem if e.get("type") not in translated]
            if len(en_rem) == len(zh_rem) == 1 and _entry_key(en_rem[0]) == _entry_key(zh_rem[0]):
                _record(en_rem[0], zh_rem[0], is_unique=is_unique)

    return {
        "unique": {en: next(iter(zhs)) for en, zhs in unique_cands.items() if len(zhs) == 1},
        "base_item": {en: next(iter(zhs)) for en, zhs in base_cands.items() if len(zhs) == 1},
    }


_SINGULAR_TO_PLURAL_NOUNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bRare Chest$", re.I), "Rare Chests"),
    (re.compile(r"\bMagic Chest$", re.I), "Magic Chests"),
    (re.compile(r"\bEssence$", re.I), "Essences"),
    (re.compile(r"\bShrine$", re.I), "Shrines"),
    (re.compile(r"\bStrongbox$", re.I), "Strongboxes"),
    (re.compile(r"\bRogue Exile$", re.I), "Rogue Exiles"),
    (re.compile(r"\bAzmeri Spirit$", re.I), "Azmeri Spirits"),
    (re.compile(r"\bSummoning Circle$", re.I), "Summoning Circles"),
    (re.compile(r"\bAbyss$", re.I), "Abysses"),
    (re.compile(r"\bBreach$", re.I), "Breaches"),
    (re.compile(r"\bRare Monster$", re.I), "Rare Monsters"),
)


def generalize_singular_plural_modifiers(templates: dict[str, str]) -> dict[str, str]:
    """Derive `# 个额外的` / `# 個額外的` plural templates from singular CN/TW templates."""
    out = dict(templates)
    for zh, en in list(templates.items()):
        if "#" in zh or "#" in en:
            continue
        for zh_sing, zh_pl in (
            ("一个额外的", "# 个额外的"),
            ("一個額外的", "# 個額外的"),
            ("1个额外的", "# 个额外的"),
            ("1個額外的", "# 個額外的"),
            ("1 个额外的", "# 个额外的"),
            ("1 個額外的", "# 個額外的"),
        ):
            if zh_sing not in zh:
                continue
            en_pl = re.sub(r"\ban?\s+additional\b", "# additional", en, count=1, flags=re.I)
            if en_pl == en:
                en_pl = re.sub(r"\b1\s+additional\b", "# additional", en, count=1, flags=re.I)
            if en_pl == en or en_pl.count("#") != 1:
                continue
            for pat, repl in _SINGULAR_TO_PLURAL_NOUNS:
                en_pl = pat.sub(repl, en_pl)
            zh_gen = zh.replace(zh_sing, zh_pl, 1)
            zh_spaced = re.sub(r"(?<=[\u3400-\u9fff])#", " #", zh_gen)
            zh_compact = zh_gen.replace("# 个", "#个").replace("# 個", "#個")
            out.setdefault(zh_spaced, en_pl)
            out.setdefault(zh_gen, en_pl)
            out.setdefault(zh_compact, en_pl)
    return out


def trade_modifier_templates(
    http: Poe2HttpClient,
) -> tuple[dict[str, str], list[list[str]]]:
    """Keep ID-aligned display labels, only reversing unambiguous stat text."""

    def stats(host: str) -> dict[str, str]:
        catalog = http.get_json(f"https://{host}/api/trade2/data/stats")
        return {row["id"]: row["text"] for group in catalog["result"] for row in group["entries"]}

    english = stats("www.pathofexile.com")
    candidates: dict[str, set[str]] = defaultdict(set)
    labels = []
    for locale, host in (("zh-CN", "poe.game.qq.com"), ("zh-TW", "pathofexile.tw")):
        localized = stats(host)
        for stat in sorted(english.keys() & localized.keys()):
            en, zh = english[stat], localized[stat]
            if not _CJK_RE.search(zh) or "DNT" in zh or "DNT" in en:
                continue
            labels.append(["trade_stat", stat, locale, zh])
            # Pseudo filters sum multiple modifiers (e.g. total Strength).
            # Their labels are useful for Trade2 but cannot describe a single roll.
            if stat.startswith("pseudo."):
                continue
            if en.count("#") != zh.count("#") or (en.count("#") > 1 and "\n" in zh):
                continue
            candidates[zh].add(en)
            if stat.startswith("skill.") and zh.startswith("获得技能: 等级 # "):
                name = zh.removeprefix("获得技能: 等级 # ")
                candidates["Grants Skill: Level # " + name].add(en)
    return {zh: next(iter(en)) for zh, en in candidates.items() if len(en) == 1}, labels


def check_localization_gaps(db_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Audit offline `zh-CN` / `zh-TW` coverage across live items, gems and reference entries."""
    target = db_path or get_gamedata_db_path()
    specs: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        ("uniques", "SELECT DISTINCT name FROM uniques WHERE is_live_poe2 = 1", ("unique",)),
        (
            "bases",
            "SELECT DISTINCT name FROM base_items "
            "WHERE is_live_poe2 = 1 AND item_class NOT LIKE '%Gem'",
            ("base_item", "currency"),
        ),
        (
            "augments",
            "SELECT DISTINCT name FROM augments WHERE is_live_poe2 = 1",
            ("base_item", "currency"),
        ),
        ("gems", "SELECT DISTINCT name FROM gems WHERE is_live_poe2 = 1", ("skill",)),
        ("keystones", "SELECT DISTINCT name FROM passive_nodes WHERE is_keystone", ("passive",)),
        (
            "ascendancies",
            "SELECT DISTINCT name FROM passive_nodes WHERE is_ascendancy",
            ("passive",),
        ),
    )

    report: dict[str, dict[str, Any]] = {}
    with closing(sqlite3.connect(f"file:{target}?mode=ro", uri=True)) as con:
        for label, sql, cats in specs:
            items = {str(r[0]) for r in con.execute(sql)}
            placeholders = ",".join("?" for _ in cats)
            cn = {
                str(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT en_name FROM entity_names "
                    f"WHERE locale = 'zh-CN' AND category IN ({placeholders})",
                    cats,
                )
            }
            tw = {
                str(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT en_name FROM entity_names "
                    f"WHERE locale = 'zh-TW' AND category IN ({placeholders})",
                    cats,
                )
            }
            total = len(items)
            cn_hit = len(items & cn)
            tw_hit = len(items & tw)
            report[label] = {
                "total": total,
                "zh_cn_count": cn_hit,
                "zh_cn_pct": round((cn_hit / total) * 100.0, 2) if total else 100.0,
                "zh_tw_count": tw_hit,
                "zh_tw_pct": round((tw_hit / total) * 100.0, 2) if total else 100.0,
                "missing_zh_cn": sorted(items - cn),
                "missing_zh_tw": sorted(items - tw),
            }
    return report


def format_gap_report(report: dict[str, dict[str, Any]]) -> str:
    """Render `check_localization_gaps` results as a readable terminal summary."""
    lines = [
        f"PoE2 {POE2_PATCH} Localization Coverage Audit (zh-CN / zh-TW)",
        f"{'Category':<10} {'Total':>6}  {'zh-CN':>16}  {'zh-TW':>16}  {'Missing (CN/TW)':>15}",
        "-" * 71,
    ]
    for label, row in report.items():
        cn_str = f"{row['zh_cn_count']}/{row['total']} ({row['zh_cn_pct']:.1f}%)"
        tw_str = f"{row['zh_tw_count']}/{row['total']} ({row['zh_tw_pct']:.1f}%)"
        miss_str = f"{len(row['missing_zh_cn'])}/{len(row['missing_zh_tw'])}"
        lines.append(f"{label:<10} {row['total']:>6}  {cn_str:>16}  {tw_str:>16}  {miss_str:>15}")
        if row["missing_zh_cn"]:
            sample = ", ".join(row["missing_zh_cn"][:5])
            lines.append(f"  missing zh-CN sample: {sample}")
        if row["missing_zh_tw"] and row["missing_zh_tw"] != row["missing_zh_cn"]:
            sample = ", ".join(row["missing_zh_tw"][:5])
            lines.append(f"  missing zh-TW sample: {sample}")
    return "\n".join(lines)


def ee2_stat_matchers(text: str) -> dict[str, list[dict[str, Any]]]:
    """Collect localized matchers from both flat EE2 stats and split resolver branches."""
    matchers: dict[str, list[dict[str, Any]]] = {}
    for record in map(json.loads, text.splitlines()):
        for stat in record.get("stats", [record]):
            ref = stat["ref"]
            if ref not in matchers:
                matchers[ref] = stat["matchers"]
            else:
                for matcher in stat["matchers"]:
                    if matcher not in matchers[ref]:
                        matchers[ref].append(matcher)
    return matchers


def sync_all() -> None:
    from opencc import OpenCC
    from sync_gamedata import parse_pob_gems

    ee2 = BUNDLED_DATA_DIR / "ee2"
    rev = json.loads((ee2 / "ee2_manifest.json").read_text())["commit"]
    base = f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/cmn-Hant"
    base_en = (
        f"https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/{rev}/renderer/public/data/en"
    )
    with closing(Poe2HttpClient()) as http:
        catalog = game_labels(http, "cn")
        tw_catalog = game_labels(http, "tw")
        static_currencies = trade_static_labels(http, "poe.game.qq.com")
        tw_catalog["currency"] = trade_static_labels(http, "pathofexile.tw")
        trade_items = trade_item_labels(http)
        templates, stat_labels = trade_modifier_templates(http)
        ee2_items_raw = http.get_text(f"{base}/items.ndjson")
        chinese = http.get_text(f"{base}/stats.ndjson")
        try:
            english = http.get_text(f"{base_en}/stats.ndjson")
        except Exception:
            english = (ee2 / "ee2_stats.ndjson").read_text()
    en_stats, zh_stats = ee2_stat_matchers(english), ee2_stat_matchers(chinese)
    converter = OpenCC("t2s")
    ee2_rows = [json.loads(line) for line in ee2_items_raw.splitlines() if line.strip()]

    def _norm_roman(txt: str) -> str:
        return re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", txt)

    skills = {
        row["refName"]: _norm_roman(converter.convert(row["name"]))
        for row in ee2_rows
        if row.get("namespace") == "GEM" and row.get("refName") and row.get("name")
    }
    uniques: dict[str, str] = {
        row["refName"]: converter.convert(row["name"])
        for row in ee2_rows
        if row.get("namespace") == "UNIQUE" and row.get("refName") and row.get("name")
    }
    uniques.update(catalog["unique"])
    uniques.update(trade_items["unique"])
    base_items_zh: dict[str, str] = {
        row["refName"]: converter.convert(row["name"])
        for row in ee2_rows
        if row.get("namespace") == "ITEM" and row.get("refName") and row.get("name")
    }
    base_items_zh.update(catalog["base_item"])
    base_items_zh.update(trade_items["base_item"])
    passives = {}
    for ref, en_pattern, zh_pattern, target in (
        ("Allocates #", r"Allocates (.+)", r"配置(.+)", passives),
        (
            "# to Level of all # Skills",
            r"# to Level of all (.+) Skills",
            r"全部(.+)技能#等級",
            skills,
        ),
    ):
        zh_by_id = {row["value"]: row["string"] for row in zh_stats.get(ref, ())}
        for row in en_stats.get(ref, ()):
            zh_str = zh_by_id.get(row["value"])
            if not zh_str:
                continue
            en = re.fullmatch(en_pattern, row["string"])
            zh = re.fullmatch(zh_pattern, zh_str)
            if en and zh:
                target[en[1]] = converter.convert(zh[1])
    for ref, matchers in zh_stats.items():
        if ref.startswith("Grants Skill: Level # "):
            zh = re.fullmatch(r"賦予技能: 等級 # (.+)", matchers[0]["string"])
            if zh:
                skills[ref.removeprefix("Grants Skill: Level # ")] = converter.convert(zh[1])

    # These verified names also occur in other game contexts with different translations.
    skills["Ricochet I"] = "弹射 I"
    passives["Point Blank"] = "零点射击"
    skills.update(catalog["skill"])
    official_grants: dict[str, set[str]] = defaultdict(set)
    for zh, en in templates.items():
        if zh.startswith("获得技能: 等级 # ") and en.startswith("Grants Skill: Level # "):
            official_grants[en.removeprefix("Grants Skill: Level # ")].add(
                zh.removeprefix("获得技能: 等级 # ")
            )
    skills.update({en: next(iter(zh)) for en, zh in official_grants.items() if len(zh) == 1})
    passives.update(catalog["passive"])
    src = get_pob2_paths().src_dir
    base_names: dict[str, set[str]] = defaultdict(set)
    for gem in parse_pob_gems(src / "Data" / "Gems.lua").values():
        if gem["base_type_name"] and gem["name"] in skills:
            base_names[gem["base_type_name"]].add(skills[gem["name"]])
    for name, translations in base_names.items():
        if len(translations) == 1:
            skills.setdefault(name, next(iter(translations)))
    data = {
        "class": catalog["class"],
        "ascendancy": catalog["ascendancy"],
        "passive": passives,
        "skill": skills,
        "unique": uniques,
        "base_item": base_items_zh,
        "currency": static_currencies,
    }
    entity_aliases: list[list[str]] = stat_labels
    seen_aliases: set[tuple[str, str, str, str]] = set()

    def _add_alias(cat: str, en_nm: str, loc: str, zh_nm: str) -> None:
        zh_clean = zh_nm.strip()
        if not en_nm or not zh_clean or not _CJK_RE.search(zh_clean):
            return
        key = (cat, en_nm, loc, zh_clean)
        if key not in seen_aliases:
            seen_aliases.add(key)
            entity_aliases.append([cat, en_nm, loc, zh_clean])

    for cat, mapping in data.items():
        for en_nm, zh_nm in sorted(mapping.items()):
            _add_alias(cat, en_nm, "zh-CN", zh_nm)

    for cat, mapping in trade_items.items():
        for en_nm, zh_nm in sorted(mapping.items()):
            _add_alias(cat, en_nm, "zh-CN", zh_nm)

    for cat, mapping in tw_catalog.items():
        for en_nm, tw_nm in sorted(mapping.items()):
            tw_fmt = _norm_roman(tw_nm) if cat == "skill" else tw_nm
            _add_alias(cat, en_nm, "zh-TW", tw_fmt)
            _add_alias(cat, en_nm, "zh-TW-s", _norm_roman(converter.convert(tw_nm)))

    ns_to_cat = {"GEM": "skill", "UNIQUE": "unique", "ITEM": "base_item"}
    for row in ee2_rows:
        cat = ns_to_cat.get(str(row.get("namespace") or ""))
        en_nm = str(row.get("refName") or "").strip()
        tw_nm = str(row.get("name") or "").strip()
        if cat and en_nm and tw_nm:
            _add_alias(cat, en_nm, "zh-TW", _norm_roman(tw_nm))
            _add_alias(cat, en_nm, "zh-TW-s", _norm_roman(converter.convert(tw_nm)))

    conquerors_preview_path = BUNDLED_DATA_DIR / "conquerors_1_0_preview.json"
    if conquerors_preview_path.is_file():
        conq_doc = json.loads(conquerors_preview_path.read_text(encoding="utf-8"))
        for cat, mapping in (conq_doc.get("zh_labels") or {}).items():
            if cat not in data or not isinstance(mapping, dict):
                continue
            for en_nm, forms in sorted(mapping.items()):
                if not isinstance(forms, dict):
                    continue
                zh_tw = str(forms.get("zh_tw") or "").strip()
                zh_cn = str(forms.get("zh_cn") or "").strip() or (
                    converter.convert(zh_tw) if zh_tw else ""
                )
                if zh_cn and _CJK_RE.search(zh_cn):
                    data[cat].setdefault(en_nm, zh_cn)
                    _add_alias(cat, en_nm, "zh-CN", zh_cn)
                    _add_alias(cat, en_nm, "zh-TW-s", zh_cn)
                if zh_tw and _CJK_RE.search(zh_tw):
                    _add_alias(cat, en_nm, "zh-TW", zh_tw)

    seed_path = BUNDLED_DATA_DIR / "zh_localization.json.gz"
    if seed_path.is_file():
        with gzip.open(seed_path, "rt", encoding="utf-8") as prev_gz:
            prev_doc = json.load(prev_gz)
        for cat, prev_map in (prev_doc.get("build_names") or {}).items():
            if cat in data and isinstance(prev_map, dict):
                for en_nm, zh_nm in prev_map.items():
                    if en_nm and zh_nm and _CJK_RE.search(str(zh_nm)):
                        data[cat].setdefault(str(en_nm), str(zh_nm))
        for row in prev_doc.get("entity_aliases") or []:
            if (
                isinstance(row, list)
                and len(row) == 4
                and row[0] != "trade_stat"
                and _CJK_RE.search(str(row[3]))
            ):
                _add_alias(str(row[0]), str(row[1]), str(row[2]), str(row[3]))
        for prev_zh, prev_en in (prev_doc.get("item_modifiers") or {}).items():
            if (
                prev_zh
                and prev_en
                and _CJK_RE.search(str(prev_zh))
                and "DNT" not in str(prev_zh)
                and "DNT" not in str(prev_en)
            ):
                templates.setdefault(str(prev_zh), str(prev_en))

    templates = generalize_singular_plural_modifiers(templates)
    entity_aliases.sort()
    with (
        gzip.GzipFile(seed_path, "wb", mtime=0) as raw,
        io.TextIOWrapper(raw, encoding="utf-8") as gz,
    ):
        json.dump(
            {
                "patch": POE2_PATCH,
                "build_names": data,
                "entity_aliases": entity_aliases,
                "item_modifiers": templates,
            },
            gz,
            sort_keys=True,
            ensure_ascii=False,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync PoE2 bilingual localization data or audit offline SQLite coverage gaps."
    )
    parser.add_argument(
        "--check-gaps",
        action="store_true",
        help="Inspect bundled SQLite offline and report zh-CN / zh-TW coverage across entities.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional SQLite path for --check-gaps (defaults to bundled data/poe2.sqlite).",
    )
    args = parser.parse_args(argv)
    if args.check_gaps:
        report = check_localization_gaps(args.db)
        print(format_gap_report(report))
        return 0
    sync_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
