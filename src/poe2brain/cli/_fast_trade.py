# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pure-stdlib fast path for `poe2 trade parse --json` and cached SQLite EE2 parse index.

Top-level imports ONLY `os`, `sys`, and `typing` so importing this module from
`poe2brain.cli` adds <0.2ms on unrelated commands.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import re
    import sqlite3

_INDEX_SCHEMA_VERSION = "1"
_INDEX_FILENAME = "ee2_parse_index_v1.sqlite"

_ITEM_CLASS_TO_CATEGORY_NAME: dict[str, str] = {
    "Amulets": "Amulet",
    "Rings": "Ring",
    "Belts": "Belt",
    "Trinkets": "Trinket",
    "Body Armours": "Body Armour",
    "Helmets": "Helmet",
    "Gloves": "Gloves",
    "Boots": "Boots",
    "Shields": "Shield",
    "Tower Shields": "Tower Shield",
    "Crest Shields": "Crest Shield",
    "Targes": "Targe",
    "Round Shields": "Targe",
    "Bucklers": "Buckler",
    "Foci": "Focus",
    "Quivers": "Quiver",
    "Bows": "Bow",
    "Crossbows": "Crossbow",
    "Wands": "Wand",
    "Sceptres": "Sceptre",
    "Staves": "Staff",
    "Quarterstaves": "Warstaff",
    "Warstaves": "Warstaff",
    "One Hand Swords": "One-Handed Sword",
    "Two Hand Swords": "Two-Handed Sword",
    "One Hand Axes": "One-Handed Axe",
    "Two Hand Axes": "Two-Handed Axe",
    "One Hand Maces": "One-Handed Mace",
    "Two Hand Maces": "Two-Handed Mace",
    "Claws": "Claw",
    "Daggers": "Dagger",
    "Rune Daggers": "Rune Dagger",
    "Spears": "Spear",
    "Flails": "Flail",
    "Talismans": "Talisman",
    "Traps": "Trap",
    "TrapTool": "Trap",
    "Fishing Rods": "Fishing Rod",
    "Life Flasks": "Life Flask",
    "Mana Flasks": "Mana Flask",
    "Charms": "Charm",
    "Jewels": "Jewel",
    "Abyss Jewels": "Abyss Jewel",
    "Waystones": "Waystone",
    "Maps": "Map",
    "Tablet": "Tablet",
    "Tablets": "Tablet",
    "Precursor Tablets": "Tablet",
    "TowerAugmentation": "Tablet",
    "Map Fragments": "Map Fragment",
    "Breachstones": "Breachstone",
    "Breachstone": "Breachstone",
    "Expedition Logbooks": "Logbook",
    "Trial Coins": "Trial Coin",
    "Inscribed Ultimatum": "Ultimatum",
    "Inscribed Ultimatums": "Ultimatum",
    "Pinnacle Keys": "Pinnacle Key",
    "Vault Keys": "Reliquary Key",
    "Relics": "Relic",
    "Skill Gems": "Skill Gem",
    "Active Skill Gems": "Skill Gem",
    "Active Skill Gem": "Skill Gem",
    "Spirit Gems": "Spirit Gem",
    "Buff Gems": "Spirit Gem",
    "Support Gems": "Support Gem",
    "Support Skill Gems": "Support Gem",
    "Support Skill Gem": "Support Gem",
    "Meta Skill Gems": "Meta Gem",
    "Meta Skill Gem": "Meta Gem",
    "Uncut Skill Gems": "Uncut Skill Gem",
    "Uncut Spirit Gems": "Uncut Spirit Gem",
    "Uncut Support Gems": "Uncut Support Gem",
    "Socketable": "Socketable",
    "Soul Cores": "Soul Core",
    "SoulCore": "Soul Core",
    "Runes": "Rune",
    "Idols": "Idol",
    "Omen": "Omen",
    "Omens": "Omen",
    "Stackable Currency": "Currency",
    "StackableCurrency": "Currency",
    "Currency": "Currency",
    "Divination Cards": "Divination Card",
}

_VALID_RARITIES: frozenset[str] = frozenset(
    {"normal", "magic", "rare", "unique", "gem", "currency", "quest"}
)

_SUFFIX_DOMAIN_MARKERS: tuple[tuple[str, str], ...] = (
    (" (enchant)", "enchant"),
    (" (rune)", "rune"),
    (" (added rune)", "rune"),
    (" (implicit)", "implicit"),
    (" (fractured)", "fractured"),
    (" (desecrated)", "desecrated"),
    (" (crafted)", "crafted"),
)

_HELP_TEXT_PREFIXES: tuple[str, ...] = (
    "Right Click to ",
    "Right-click to ",
    "Can be used in a ",
    "Place into an allocated ",
    "Place one or more Skill Gems ",
    "Place into a Skill's Support ",
    "Used automatically when condition is met.",
    "Socket this into ",
    "Combine this with ",
    "Click to ",
)

_EQUIPMENT_CATEGORIES: frozenset[str] = frozenset(
    {
        "Amulet",
        "Ring",
        "Belt",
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
        "Quiver",
        "Bow",
        "Crossbow",
        "Wand",
        "Sceptre",
        "Staff",
        "Warstaff",
        "One-Handed Sword",
        "Two-Handed Sword",
        "One-Handed Axe",
        "Two-Handed Axe",
        "One-Handed Mace",
        "Two-Handed Mace",
        "Claw",
        "Dagger",
        "Rune Dagger",
        "Spear",
        "Flail",
        "Talisman",
        "Trap",
    }
)

_UNRECOGNIZED_CHECK_DOMAINS: frozenset[str] = frozenset(
    {"explicit", "implicit", "fractured", "desecrated", "crafted", "corrupted"}
)

_BUILTIN_IGNORED_SKILLS: frozenset[str] = frozenset(
    {
        "Grants Skill: Parry",
        "Grants Skill: Raise Shield",
        "Grants Skill: Spear Throw",
    }
)

_BASE_SKILL_LINES: frozenset[str] = frozenset(
    {
        "Grants Skill: Parry",
        "Grants Skill: Raise Shield",
        "Grants Skill: Spear Throw",
    }
)

_FALLBACK_DOMAINS_EE2: tuple[str, ...] = (
    "explicit",
    "implicit",
    "rune",
    "enchant",
    "skill",
    "pseudo",
    "fractured",
    "desecrated",
    "crafted",
    "sanctum",
)

_FALLBACK_DOMAINS_OFFICIAL: tuple[str, ...] = (
    "explicit",
    "rune",
    "implicit",
    "enchant",
    "skill",
    "desecrated",
    "fractured",
    "crafted",
    "sanctum",
    "pseudo",
)

_PLACEHOLDER_MAP: tuple[tuple[tuple[int, ...], ...], ...] = (
    ((),),
    ((0,), ()),
    ((0, 1), (0,), (1,), ()),
    ((0, 1, 2), (1, 2), (0, 2), (0, 1), (2,), (1,), (0,), ()),
    (
        (0, 1, 2, 3),
        (1, 2, 3),
        (0, 2, 3),
        (0, 1, 3),
        (0, 1, 2),
        (2, 3),
        (1, 3),
        (1, 2),
        (0, 3),
        (0, 2),
        (0, 1),
        (3,),
        (2,),
        (1,),
        (0,),
        (),
    ),
)

_COMPILED_RE: dict[str, Any] | None = None


def _get_regexes() -> dict[str, Any]:
    global _COMPILED_RE
    if _COMPILED_RE is not None:
        return _COMPILED_RE
    import re

    _COMPILED_RE = {
        "quality_header": re.compile(r"^Quality(?:\s*\((?P<qtype>[^)]+)\))?:\s*[+-]?(?P<val>\d+)%"),
        "requires": re.compile(
            r"^Requires:\s*(?:Level[^\d,]*(?P<level>\d+))?"
            r"(?:.*?\b(?P<str>\d+)\s*(?:\([^)]+\)\s*)?(?:Strength|Str)\b)?"
            r"(?:.*?\b(?P<dex>\d+)\s*(?:\([^)]+\)\s*)?(?:Dexterity|Dex)\b)?"
            r"(?:.*?\b(?P<int>\d+)\s*(?:\([^)]+\)\s*)?(?:Intelligence|Int)\b)?"
        ),
        "unidentified": re.compile(r"^Unidentified(?:\s*\(Tier\s*(?P<tier>\d+)\))?$"),
        "uncut_level": re.compile(r"\(Level\s+(?P<lvl>\d+)\)"),
        "uncut_strip": re.compile(r"\s*\(Level\s+\d+\)$"),
        "waystone_tier": re.compile(r"Waystone\s*\(Tier\s*(?P<tier>\d+)\)"),
        "tablet_implicit": re.compile(
            r"^(?:\d+(?:\(\d+-\d+\))?\s+uses remaining|Adds an? .+ to a Map)$",
            re.I,
        ),
        "mod_header": re.compile(
            r'^(?P<kind>[^"]+)(?:\s+"(?P<name>[^"]*)")?'
            r"(?:\s*\(Tier:\s*(?P<tier>\d+)\))?"
            r"(?:\s*\(Rank:\s*(?P<rank>\d+)\))?$"
        ),
        "mod_increased": re.compile(r"^(\d+)%\s+Increased$"),
        "inline_roll": re.compile(
            r"(?P<val>(?<!\d|\))[+-]?\d+(?:\.\d+)?)"
            r"\((?P<min>[+-]?\d+(?:\.\d+)?)(?:-(?P<max>[+-]?\d+(?:\.\d+)?))?\)"
        ),
        "plain_number": re.compile(r"(?<!\d)[+-]?\d+(?:\.\d+)?"),
        "damage_pair": re.compile(r"([\d,]+)\s*-\s*([\d,]+)"),
        "flask_skip": (
            re.compile(r"^Lasts\s+[\d.]+\s*(?:\([^)]+\)\s*)?Seconds?$"),
            re.compile(r"^Recovers\s+.+\s+over\s+.+\s+Seconds?$"),
            re.compile(r"^Consumes\s+\d+.*\s+of\s+\d+.*\s+Charges\s+on\s+use$"),
            re.compile(r"^Currently\s+has\s+\d+\s+Charges$"),
        ),
        "stale_01_prefix": re.compile(r"^(Expert|Advanced)\s+(.+)$", re.I),
        "cjk_char": re.compile(r"[\u3400-\u9fff]"),
        "cjk_any": re.compile(r"[\u3400-\u9fff\uf900-\ufaff]"),
        "ggg_set": re.compile(r"<<set:.+?>>"),
        "ggg_cond": re.compile(r"<(if:.+?|elif:.+?|else)>\{(.+?)\}"),
        "non_digit": re.compile(r"[^\d]"),
        "first_int": re.compile(r"\d+"),
        "first_signed_int": re.compile(r"[+-]?\d+"),
        "first_float": re.compile(r"\d+(?:\.\d+)?"),
        "spirit_res": re.compile(r"(\d+)\s+Spirit"),
        "probe_num": re.compile(r"[+-]?\d+(?:\.\d+)?"),
        "number_token": re.compile(r"(?<!\d|\))(?P<val>[+-]?\d+(?:\.\d+)?)"),
        "trailing_paren": re.compile(r"\s*\([^)]+\)\s*$"),
    }
    return _COMPILED_RE


def _ee2_source_fingerprint(data_dir: str) -> str:
    import json

    parts: list[list[Any]] = [
        ["schema", _INDEX_SCHEMA_VERSION],
        ["dir", os.path.realpath(data_dir)],
    ]
    for fname in (
        "ee2_manifest.json",
        "ee2_stats.ndjson",
        "ee2_items.ndjson",
        "trade2_official_stats.json",
    ):
        fpath = os.path.join(data_dir, fname)
        try:
            st = os.stat(fpath)
            parts.append([fname, st.st_size, st.st_mtime_ns])
        except OSError:
            parts.append([fname, None, None])
    return json.dumps(parts, separators=(",", ":"))


def _connect_sqlite_ro(path: str) -> sqlite3.Connection:
    import sqlite3

    if "?" not in path and "#" not in path and "%" not in path:
        uri_path = path.replace("\\", "/") if os.name == "nt" else path
        return sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _build_parse_index_db(data_dir: str, target_path: str | None) -> sqlite3.Connection:
    import json
    import sqlite3
    import tempfile

    rx = _get_regexes()
    trailing_paren: re.Pattern[str] = rx["trailing_paren"]
    manifest_path = os.path.join(data_dir, "ee2_manifest.json")
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"EE2 bundle not found at {data_dir}")

    fingerprint = _ee2_source_fingerprint(data_dir)

    stat_by_match_str: dict[str, list[tuple[dict[str, list[str]], Any] | None]] = {}
    stat_by_ref_pair: dict[str, tuple[dict[str, list[str]], Any] | None] = {}

    with open(os.path.join(data_dir, "ee2_stats.ndjson"), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            st = json.loads(line)
            ref = st["ref"]
            trade_meta = st.get("trade") or {}
            ids_by_dom = trade_meta.get("ids") or {}
            is_opt = bool(trade_meta.get("option")) or ("Allocates" in ref)
            matchers = st.get("matchers") or []

            if ids_by_dom:
                m0 = matchers[0] if matchers else {}
                opt0 = m0.get("value") if is_opt else None
                stat_by_ref_pair[ref] = (ids_by_dom, opt0)
            else:
                stat_by_ref_pair[ref] = None

            for m in matchers:
                entry = (ids_by_dom, m.get("value") if is_opt else None) if ids_by_dom else None
                s_key = m.get("string")
                if s_key:
                    stat_by_match_str.setdefault(s_key, []).append(entry)
                adv_key = m.get("advanced")
                if adv_key and adv_key != s_key:
                    stat_by_match_str.setdefault(adv_key, []).append(entry)

    ee2_exact_rows: list[tuple[str, str]] = []
    ee2_cf_map: dict[str, list[list[Any]]] = {}
    for m_str, pairs in stat_by_match_str.items():
        live_pairs = [[p[0], p[1]] for p in pairs if p is not None]
        ee2_exact_rows.append(
            (m_str, json.dumps(live_pairs, ensure_ascii=False, separators=(",", ":")))
        )
        if live_pairs:
            low = m_str.strip().lower()
            ee2_cf_map.setdefault(low, []).extend(live_pairs)
            stripped = trailing_paren.sub("", m_str).strip().lower()
            if stripped and stripped != low:
                ee2_cf_map.setdefault(stripped, []).extend(live_pairs)

    for ref_str, pair in stat_by_ref_pair.items():
        if pair is not None:
            ref_low = ref_str.strip().lower()
            ee2_cf_map.setdefault(ref_low, []).append([pair[0], pair[1]])

    ee2_cf_rows = [
        (k, json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        for k, v in ee2_cf_map.items()
    ]

    off_exact_map: dict[str, dict[str, list[str]]] = {}
    off_cf_map: dict[str, dict[str, list[str]]] = {}
    off_path = os.path.join(data_dir, "trade2_official_stats.json")
    if os.path.isfile(off_path):
        with open(off_path, encoding="utf-8") as fh:
            raw_off = json.load(fh)
        for dom, entries in raw_off.items():
            dom_exact: dict[str, list[str]] = {}
            for ent in entries:
                dom_exact.setdefault(ent["text"], []).append(ent["id"])
            for txt, ids in dom_exact.items():
                off_exact_map.setdefault(txt, {})[dom] = ids
                low_t = txt.strip().lower()
                dom_cf = off_cf_map.setdefault(low_t, {}).setdefault(dom, [])
                for eid in ids:
                    if eid not in dom_cf:
                        dom_cf.append(eid)
                stripped_t = trailing_paren.sub("", txt).strip().lower()
                if stripped_t and stripped_t != low_t:
                    dom_cf2 = off_cf_map.setdefault(stripped_t, {}).setdefault(dom, [])
                    for eid in ids:
                        if eid not in dom_cf2:
                            dom_cf2.append(eid)

    off_exact_rows = [
        (k, json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        for k, v in off_exact_map.items()
    ]
    off_cf_rows = [
        (k, json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        for k, v in off_cf_map.items()
    ]

    items_idx: dict[str, int] = {}
    magic_bases: set[str] = set()
    with open(os.path.join(data_dir, "ee2_items.ndjson"), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            it = json.loads(line)
            ns = it.get("namespace", "ITEM")
            is_item = 1 if ns == "ITEM" else 0
            craft_cat = (it.get("craftable") or {}).get("category")
            is_magic_base = bool(is_item and craft_cat != "Currency")
            for key_name in (it.get("name", ""), it.get("refName", "")):
                if not key_name:
                    continue
                if is_item:
                    items_idx[key_name] = 1
                elif key_name not in items_idx:
                    items_idx[key_name] = 0
                if is_magic_base:
                    magic_bases.add(key_name)

    def _populate(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID;
            CREATE TABLE ee2_exact (
                key TEXT PRIMARY KEY, entries_json TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE ee2_cf (
                key TEXT PRIMARY KEY, entries_json TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE official_exact (
                txt TEXT PRIMARY KEY, dom_map_json TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE official_cf (
                txt_low TEXT PRIMARY KEY, dom_map_json TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE ee2_items (
                name TEXT PRIMARY KEY, is_item_ns INTEGER NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE ee2_magic_bases (
                name TEXT PRIMARY KEY, name_len INTEGER NOT NULL
            ) WITHOUT ROWID;
            """
        )
        conn.execute("INSERT INTO meta (k, v) VALUES ('fingerprint', ?)", (fingerprint,))
        conn.executemany("INSERT INTO ee2_exact (key, entries_json) VALUES (?, ?)", ee2_exact_rows)
        conn.executemany("INSERT INTO ee2_cf (key, entries_json) VALUES (?, ?)", ee2_cf_rows)
        conn.executemany(
            "INSERT INTO official_exact (txt, dom_map_json) VALUES (?, ?)", off_exact_rows
        )
        conn.executemany(
            "INSERT INTO official_cf (txt_low, dom_map_json) VALUES (?, ?)", off_cf_rows
        )
        conn.executemany(
            "INSERT INTO ee2_items (name, is_item_ns) VALUES (?, ?)", items_idx.items()
        )
        conn.executemany(
            "INSERT INTO ee2_magic_bases (name, name_len) VALUES (?, ?)",
            [(b, len(b)) for b in magic_bases],
        )
        conn.commit()

    if target_path is not None:
        parent = os.path.dirname(target_path)
        tmp_path: str | None = None
        try:
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".ee2_parse_idx_", suffix=".tmp", dir=parent)
            os.close(fd)
            build_conn = sqlite3.connect(tmp_path)
            try:
                _populate(build_conn)
            finally:
                build_conn.close()
            os.replace(tmp_path, target_path)
            tmp_path = None
            return _connect_sqlite_ro(target_path)
        except (OSError, sqlite3.Error):
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    mem_conn = sqlite3.connect(":memory:")
    _populate(mem_conn)
    return mem_conn


_LIVE_MAGIC_BASES: dict[str, list[str]] = {}


def _extract_magic_base_type(magic_name: str, ee2_bases: list[str]) -> str | None:
    """Match the longest whole base name across EE2 and the live gamedata catalog."""
    from contextlib import closing

    from poe2brain.cli._fast_common import _fast_gamedata_db_path

    path = _fast_gamedata_db_path()
    if path not in _LIVE_MAGIC_BASES:
        with closing(_connect_sqlite_ro(path)) as db:
            rows = db.execute(
                "SELECT DISTINCT name FROM base_items WHERE is_live_poe2 = 1 "
                "AND item_class NOT LIKE '%Currency' AND item_class NOT LIKE '%Gem' "
                "ORDER BY length(name) DESC, name"
            )
            _LIVE_MAGIC_BASES[path] = [row[0] for row in rows]

    cleaned = magic_name.removeprefix("Superior ").removeprefix("Exceptional ")
    candidates = [cleaned]
    if "Precursor Tablet" in cleaned:
        candidates.append(cleaned.replace("Precursor Tablet", "Tablet"))
    for probe in candidates:
        padded = f" {probe} "
        best = ""
        for bases in (ee2_bases, _LIVE_MAGIC_BASES[path]):
            for base in bases:
                if len(base) <= len(best):
                    break
                if f" {base} " in padded:
                    best = base
                    break
        if best:
            return best
    return None


class EE2ParseIndex:
    """Lightweight SQLite-backed EE2 lookup index for fast clipboard item parsing."""

    __slots__ = ("_cache_path", "_conn", "_data_dir", "_magic_bases_desc")

    def __init__(self, data_dir: str, cache_dir: str | None = None) -> None:
        self._data_dir = os.path.realpath(data_dir)
        self._cache_path = (
            os.path.join(cache_dir, _INDEX_FILENAME) if cache_dir is not None else None
        )
        self._conn: sqlite3.Connection = self._open_or_build()
        self._magic_bases_desc: list[str] | None = None

    def _open_or_build(self) -> sqlite3.Connection:
        import sqlite3

        if self._cache_path and os.path.isfile(self._cache_path):
            expected_fp = _ee2_source_fingerprint(self._data_dir)
            conn = None
            try:
                conn = _connect_sqlite_ro(self._cache_path)
                row = conn.execute("SELECT v FROM meta WHERE k = 'fingerprint'").fetchone()
                if row is not None and row[0] == expected_fp:
                    return conn
                conn.close()
            except sqlite3.Error:
                if conn is not None:
                    conn.close()
        return _build_parse_index_db(self._data_dir, self._cache_path)

    def close(self) -> None:
        import sqlite3

        try:
            self._conn.close()
        except (sqlite3.Error, OSError):
            pass

    def has_exact_stat(self, key: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM ee2_exact WHERE key = ?", (key,)).fetchone()
        return row is not None

    def has_item(self, name: str, namespace: str | None = None) -> bool:
        row = self._conn.execute(
            "SELECT is_item_ns FROM ee2_items WHERE name = ?", (name,)
        ).fetchone()
        if row is None:
            return False
        if namespace == "ITEM":
            return bool(row[0])
        return True

    def extract_magic_base_type(self, magic_name: str) -> str | None:
        if self._magic_bases_desc is None:
            rows = self._conn.execute(
                "SELECT name FROM ee2_magic_bases ORDER BY name_len DESC, name ASC"
            ).fetchall()
            self._magic_bases_desc = [str(r[0]) for r in rows]

        return _extract_magic_base_type(magic_name, self._magic_bases_desc)

    def match_mod_trade_ids(self, text: str, domain: str) -> list[str]:
        import json

        rx = _get_regexes()
        dom_str = "enchant" if domain == "corrupted" else domain
        clean = text.strip()
        for unscal in (" \u2014 Unscalable Value", " - Unscalable Value"):
            if clean.endswith(unscal):
                clean = clean[: -len(unscal)].rstrip()
        clean = rx["inline_roll"].sub(r"\g<val>", clean)
        if clean in _BUILTIN_IGNORED_SKILLS:
            return []

        candidates = _generate_candidate_templates(clean)
        if not candidates:
            return []

        unique_exact = list(dict.fromkeys(candidates))
        unique_low = list(dict.fromkeys(c.lower() for c in candidates))

        placeholders_ex = ",".join("?" * len(unique_exact))
        ee2_exact_hits: dict[str, str] = dict(
            self._conn.execute(
                f"SELECT key, entries_json FROM ee2_exact WHERE key IN ({placeholders_ex})",
                unique_exact,
            ).fetchall()
        )
        placeholders_lo = ",".join("?" * len(unique_low))
        ee2_cf_hits: dict[str, str] = dict(
            self._conn.execute(
                f"SELECT key, entries_json FROM ee2_cf WHERE key IN ({placeholders_lo})",
                unique_low,
            ).fetchall()
        )

        off_exact_hits: dict[str, str] | None = None
        off_cf_hits: dict[str, str] | None = None

        search_doms = [dom_str] + [d for d in _FALLBACK_DOMAINS_OFFICIAL if d != dom_str]

        for cand_str in candidates:
            raw_json: str | None
            if cand_str in ee2_exact_hits:
                raw_json = ee2_exact_hits[cand_str]
            else:
                raw_json = ee2_cf_hits.get(cand_str.lower())

            if raw_json is not None:
                entries = json.loads(raw_json)
                for ids_by_dom, opt_val in entries:
                    if not ids_by_dom:
                        continue
                    chosen_ids = _resolve_domain_ids_fast(ids_by_dom, dom_str)
                    if not chosen_ids:
                        continue
                    if opt_val is not None:
                        return [
                            f"{tid}|{opt_val}" if "|" not in tid else tid for tid in chosen_ids
                        ]
                    return chosen_ids

            if off_exact_hits is None:
                off_exact_sql = (
                    "SELECT txt, dom_map_json FROM official_exact "
                    f"WHERE txt IN ({placeholders_ex})"
                )
                off_exact_hits = dict(self._conn.execute(off_exact_sql, unique_exact).fetchall())
                off_cf_sql = (
                    "SELECT txt_low, dom_map_json FROM official_cf "
                    f"WHERE txt_low IN ({placeholders_lo})"
                )
                off_cf_hits = dict(self._conn.execute(off_cf_sql, unique_low).fetchall())

            dom_exact_json = off_exact_hits.get(cand_str)
            dom_exact = json.loads(dom_exact_json) if dom_exact_json else None
            dom_cf_json = off_cf_hits.get(cand_str.lower()) if off_cf_hits else None
            dom_cf = json.loads(dom_cf_json) if dom_cf_json else None

            if dom_exact or dom_cf:
                for sdom in search_doms:
                    off_ids = (dom_exact.get(sdom) if dom_exact else None) or (
                        dom_cf.get(sdom) if dom_cf else None
                    )
                    if off_ids:
                        return list(off_ids)

        return []


_CACHED_INDEX: tuple[str, str | None, EE2ParseIndex] | None = None


def get_ee2_parse_index(
    data_dir: str | None = None,
    cache_dir: str | None = None,
) -> EE2ParseIndex:
    global _CACHED_INDEX
    if data_dir is None or cache_dir is None:
        from poe2brain.cli._fast_common import _fast_bundled_data_dir, _fast_cache_dir

        if data_dir is None:
            data_dir = os.path.join(_fast_bundled_data_dir(), "ee2")
        if cache_dir is None:
            cache_dir = _fast_cache_dir()

    real_data = os.path.realpath(data_dir)
    real_cache = os.path.realpath(cache_dir) if cache_dir is not None else None
    if (
        _CACHED_INDEX is not None
        and _CACHED_INDEX[0] == real_data
        and _CACHED_INDEX[1] == real_cache
    ):
        return _CACHED_INDEX[2]

    if _CACHED_INDEX is not None:
        _CACHED_INDEX[2].close()

    idx = EE2ParseIndex(real_data, real_cache)
    _CACHED_INDEX = (real_data, real_cache, idx)
    return idx


def _generate_candidate_templates(stat_line: str) -> list[str]:
    rx = _get_regexes()
    num_re: re.Pattern[str] = rx["number_token"]
    matches: list[str] = []
    parts: list[str] = []
    cursor = 0
    for m in num_re.finditer(stat_line):
        parts.append(stat_line[cursor : m.start()])
        matches.append(m.group("val"))
        cursor = m.end()
    parts.append(stat_line[cursor:])

    out: list[str] = []
    n_matches = len(matches)
    if n_matches < len(_PLACEHOLDER_MAP):
        for keep_literal_idxs in _PLACEHOLDER_MAP[n_matches]:
            keep_set = set(keep_literal_idxs)
            buf = [parts[0]]
            has_plus_non_kept = False
            for idx in range(n_matches):
                if idx in keep_set:
                    buf.append(matches[idx])
                else:
                    buf.append("#")
                    if matches[idx].startswith("+"):
                        has_plus_non_kept = True
                buf.append(parts[idx + 1])
            cand_str = "".join(buf)
            out.append(cand_str)
            if cand_str.startswith("+#"):
                out.append(cand_str[1:])
            if has_plus_non_kept:
                buf2 = [parts[0]]
                for idx in range(n_matches):
                    if idx in keep_set:
                        buf2.append(matches[idx])
                    elif matches[idx].startswith("+"):
                        buf2.append("+#")
                    else:
                        buf2.append("#")
                    buf2.append(parts[idx + 1])
                plus_str = "".join(buf2)
                if plus_str != cand_str:
                    out.append(plus_str)

    out.append(stat_line)
    if stat_line.startswith("+#"):
        out.append(stat_line[1:])
    return out


def _resolve_domain_ids_fast(ids_by_dom: dict[str, list[str]], dom_str: str) -> list[str]:
    direct = ids_by_dom.get(dom_str)
    if direct:
        return list(direct)
    if dom_str == "explicit" and "sanctum" in ids_by_dom:
        return list(ids_by_dom["sanctum"])
    for fallback_dom in _FALLBACK_DOMAINS_EE2:
        fb = ids_by_dom.get(fallback_dom)
        if fb:
            return list(fb)
    return []


_ITEM_CLASS_DEFAULT_SLUG: dict[str, tuple[str, int, int]] = {
    "Bows": ("Bows", 3, 3),
    "Crossbows": ("Crossbows", 3, 3),
    "Wands": ("Wands", 3, 3),
    "Sceptres": ("Sceptres", 3, 3),
    "Staves": ("Staves", 3, 3),
    "Quarterstaves": ("Quarterstaves", 3, 3),
    "Warstaves": ("Quarterstaves", 3, 3),
    "Spears": ("Spears", 3, 3),
    "Flails": ("Flails", 3, 3),
    "Talismans": ("Talismans", 3, 3),
    "Traps": ("Traps", 3, 3),
    "TrapTool": ("Traps", 3, 3),
    "Claws": ("Claws", 3, 3),
    "Daggers": ("Daggers", 3, 3),
    "One Hand Swords": ("One_Hand_Swords", 3, 3),
    "Two Hand Swords": ("Two_Hand_Swords", 3, 3),
    "One Hand Axes": ("One_Hand_Axes", 3, 3),
    "Two Hand Axes": ("Two_Hand_Axes", 3, 3),
    "One Hand Maces": ("One_Hand_Maces", 3, 3),
    "Two Hand Maces": ("Two_Hand_Maces", 3, 3),
    "Rings": ("Rings", 3, 3),
    "Amulets": ("Amulets", 3, 3),
    "Belts": ("Belts", 3, 3),
    "Quivers": ("Quivers", 3, 3),
    "Bucklers": ("Bucklers", 3, 3),
    "Tower Shields": ("Shields_str", 3, 3),
    "Crest Shields": ("Shields_str_int", 3, 3),
    "Targes": ("Shields_str_dex", 3, 3),
    "Round Shields": ("Shields_str_dex", 3, 3),
    "Foci": ("Foci", 3, 3),
    "Life Flasks": ("Life_Flasks", 1, 1),
    "Mana Flasks": ("Mana_Flasks", 1, 1),
    "Charms": ("Charms", 1, 1),
    "Jewels": ("Ruby", 2, 2),
    "Relics": ("Urn_Relic", 1, 1),
    "Tablets": ("Breach_Tablet", 2, 2),
    "Precursor Tablets": ("Breach_Tablet", 2, 2),
    "Tablet": ("Breach_Tablet", 2, 2),
    "Waystones": ("Waystones_top_tier", 3, 3),
}

_DEFENCE_ARMOUR_PREFIX: dict[str, str] = {
    "Body Armours": "Body_Armours",
    "Helmets": "Helmets",
    "Gloves": "Gloves",
    "Boots": "Boots",
    "Shields": "Shields",
}

_EXPLICIT_AFFIX_DOMAINS: frozenset[str] = frozenset(
    {"explicit", "fractured", "desecrated", "crafted"}
)

_MOD_TIER_CACHE: dict[
    tuple[str, str],
    tuple[
        dict[str, list[dict[str, Any]]],  # single-line template -> rows
        list[dict[str, Any]],  # multi-line hybrid rows
    ],
] = {}
_BASE_ITEM_INFO_CACHE: dict[tuple[str, str], tuple[str, int, int] | None] = {}
_GLOBAL_FALLBACK_CACHE: dict[tuple[str, str], list[dict[str, Any]]] = {}
_TIER_REGEXES: dict[str, Any] | None = None


def _get_tier_regexes() -> dict[str, Any]:
    global _TIER_REGEXES
    if _TIER_REGEXES is not None:
        return _TIER_REGEXES
    import re

    _TIER_REGEXES = {
        "range_paren": re.compile(
            r"\((?P<lo>-?\d+(?:\.\d+)?)\s*-\s*(?P<hi>-?\d+(?:\.\d+)?)\)"
        ),
        "plain_num": re.compile(r"(?<!\d)[+-]?\d+(?:\.\d+)?"),
        "ws": re.compile(r"\s+"),
    }
    return _TIER_REGEXES


def _normalize_mod_template_and_bounds(
    stat_line: str,
) -> tuple[str, list[tuple[float, float]]]:
    rx = _get_tier_regexes()
    bounds: list[tuple[float, float]] = []

    # Preserve exact left-to-right order of ranges and literal numbers
    tokens: list[tuple[int, int, float, float]] = []
    for m in rx["range_paren"].finditer(stat_line):
        lo = float(m.group("lo"))
        hi = float(m.group("hi"))
        if lo > hi:
            lo, hi = hi, lo
        tokens.append((m.start(), m.end(), lo, hi))

    masked = rx["range_paren"].sub(lambda m: " " * (m.end() - m.start()), stat_line)
    for m in rx["plain_num"].finditer(masked):
        val = float(m.group(0))
        tokens.append((m.start(), m.end(), val, val))

    tokens.sort(key=lambda t: t[0])
    out_parts: list[str] = []
    cursor = 0
    for start, end, lo, hi in tokens:
        out_parts.append(stat_line[cursor:start])
        out_parts.append("#")
        bounds.append((lo, hi))
        cursor = end
    out_parts.append(stat_line[cursor:])

    tmpl = rx["ws"].sub(" ", "".join(out_parts).strip().lower()).lstrip("+")
    return tmpl, bounds


def _compute_roll_stats_from_ranges(
    values: list[float],
    roll_ranges: list[dict[str, float]],
) -> tuple[float | None, float | None, float | None]:
    if not roll_ranges or not values:
        return None, None, None
    if len(roll_ranges) == 2 and len(values) >= 2:
        r_min = round((float(roll_ranges[0]["min"]) + float(roll_ranges[1]["min"])) / 2.0, 2)
        r_max = round((float(roll_ranges[0]["max"]) + float(roll_ranges[1]["max"])) / 2.0, 2)
        val = (float(values[0]) + float(values[1])) / 2.0
    else:
        r_min = round(float(roll_ranges[0]["min"]), 2)
        r_max = round(float(roll_ranges[0]["max"]), 2)
        val = float(values[0])
    if r_max < r_min:
        r_min, r_max = r_max, r_min
    if r_max == r_min:
        pct = 100.0
    else:
        pct = round(max(0.0, min(100.0, ((val - r_min) / (r_max - r_min)) * 100.0)), 1)
    return r_min, r_max, pct


_LIVE_1_0_ITEM_CLASSES_FAST: frozenset[str] = frozenset(
    {
        "One Hand Sword",
        "Two Hand Sword",
        "Dagger",
        "Trap",
        "TrapTool",
        "Targe",
        "Tower Shield",
        "Crest Shield",
    }
)

# Pure-stdlib mirror of PoE2 1.0 Day-0 Trade2 preset metadata (names, categories, aliases)
DAY0_1_0_TRADE_PRESETS_META: dict[str, tuple[str, tuple[str, ...]]] = {
    "duelist_sword_starter": (
        "weapon.onesword",
        ("duelist_sword", "sword_starter", "决斗者开荒剑", "开荒单手剑"),
    ),
    "targe_parry_starter": (
        "armour.shield",
        ("targe_starter", "parry_targe", "duelist_targe", "开荒轻圆盾", "招架圆盾"),
    ),
    "shadow_dagger_trap": (
        "weapon.dagger",
        ("shadow_dagger", "shadow_starter", "dagger_trap_starter", "暗影开荒匕首", "陷阱匕首"),
    ),
    "caster_prefix_staff_1_0": (
        "weapon.staff",
        ("caster_staff_1_0", "staff_prefix_1_0", "1.0法杖", "前缀法杖"),
    ),
    "gloves_crit_chance_1_0": (
        "armour.gloves",
        ("crit_gloves_1_0", "gloves_crit_1_0", "1.0暴击手套", "暴击率手套"),
    ),
    "charm_belt_6slot": (
        "accessory.belt",
        ("charm_belt", "belt_charm_slots", "6_charm_belt", "多护符腰带", "六护符腰带"),
    ),
}


def _lookup_base_item_meta_fast(
    db_path: str,
    base_type: str,
    item_class: str | None,
    armour: int | None,
    evasion: int | None,
    energy_shield: int | None,
    waystone_tier: int | None,
) -> tuple[str | None, int, int]:
    import sqlite3

    clean_base = (base_type or "").strip().lower()
    if clean_base and os.path.isfile(db_path):
        ck = (db_path, clean_base)
        if ck not in _BASE_ITEM_INFO_CACHE:
            conn: sqlite3.Connection | None = None
            hit: tuple[str, int, int] | None = None
            try:
                conn = _connect_sqlite_ro(db_path)
                row = conn.execute(
                    "SELECT poe2db_slug, max_prefixes, max_suffixes "
                    "FROM base_items WHERE lower(name) = ? ORDER BY is_live_poe2 DESC LIMIT 1",
                    (clean_base,),
                ).fetchone()
                if row is None and clean_base in _RENAMED_1_0_BASES_REVERSE_FAST:
                    row = conn.execute(
                        "SELECT poe2db_slug, max_prefixes, max_suffixes "
                        "FROM base_items WHERE lower(name) = ? ORDER BY is_live_poe2 DESC LIMIT 1",
                        (_RENAMED_1_0_BASES_REVERSE_FAST[clean_base],),
                    ).fetchone()
                if row and row[0]:
                    hit = (str(row[0]), int(row[1] or 3), int(row[2] or 3))
            except (sqlite3.Error, OSError):
                hit = None
            finally:
                if conn is not None:
                    conn.close()
            _BASE_ITEM_INFO_CACHE[ck] = hit
        cached = _BASE_ITEM_INFO_CACHE[ck]
        if cached is not None:
            return cached

    if item_class in _DEFENCE_ARMOUR_PREFIX:
        pfx = _DEFENCE_ARMOUR_PREFIX[item_class]
        parts_def: list[str] = []
        if armour:
            parts_def.append("str")
        if evasion:
            parts_def.append("dex")
        if energy_shield:
            parts_def.append("int")
        suffix_def = (
            "_".join(parts_def)
            if parts_def
            else ("str" if pfx == "Shields" else "dex_int")
        )
        if pfx == "Shields" and suffix_def not in ("str", "str_dex", "str_int"):
            suffix_def = "str"
        return f"{pfx}_{suffix_def}", 3, 3

    if item_class == "Waystones":
        if waystone_tier is not None and waystone_tier <= 5:
            return "Waystones_low_tier", 3, 3
        if waystone_tier is not None and waystone_tier <= 10:
            return "Waystones_mid_tier", 3, 3
        return "Waystones_top_tier", 3, 3

    if item_class in _ITEM_CLASS_DEFAULT_SLUG:
        return _ITEM_CLASS_DEFAULT_SLUG[item_class]

    return None, 3, 3


def _load_mod_tier_index_for_slug(
    db_path: str,
    base_group_slug: str,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    import json
    import re
    import sqlite3

    ck = (db_path, base_group_slug)
    cached = _MOD_TIER_CACHE.get(ck)
    if cached is not None:
        return cached

    single_map: dict[str, list[dict[str, Any]]] = {}
    hybrid_rows: list[dict[str, Any]] = []
    if not os.path.isfile(db_path):
        _MOD_TIER_CACHE[ck] = (single_map, hybrid_rows)
        return single_map, hybrid_rows

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_sqlite_ro(db_path)
        rows = conn.execute(
            "SELECT source_pool, affix_side, affix_name, display_tier, required_level, "
            "mod_tags_json, stat_text "
            "FROM mod_tiers "
            "WHERE base_group_slug = ? AND affix_side IN ('prefix', 'suffix') "
            "AND source_pool IN ('normal', 'desecrated', 'veiled', 'essence', 'perfect_essence')",
            (base_group_slug,),
        ).fetchall()
    except (sqlite3.Error, OSError):
        rows = []
    finally:
        if conn is not None:
            conn.close()

    for source_pool, affix_side, affix_name, display_tier, req_lvl, tags_raw, stat_text in rows:
        if not stat_text:
            continue
        try:
            tags_list = [str(t) for t in json.loads(tags_raw or "[]") if t]
        except (ValueError, TypeError):
            tags_list = []
        lines = [ln.strip() for ln in re.split(r"[\r\n]+|\s*;\s*", str(stat_text)) if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            tmpl, bounds = _normalize_mod_template_and_bounds(lines[0])
            single_map.setdefault(tmpl, []).append(
                {
                    "source_pool": str(source_pool),
                    "affix_side": str(affix_side),
                    "affix_name": str(affix_name) if affix_name else None,
                    "display_tier": int(display_tier) if display_tier is not None else None,
                    "required_level": int(req_lvl) if req_lvl is not None else None,
                    "tags": tags_list,
                    "bounds": bounds,
                }
            )
        elif len(lines) == 2:
            t1, b1 = _normalize_mod_template_and_bounds(lines[0])
            t2, b2 = _normalize_mod_template_and_bounds(lines[1])
            hybrid_rows.append(
                {
                    "source_pool": str(source_pool),
                    "affix_side": str(affix_side),
                    "affix_name": str(affix_name) if affix_name else None,
                    "display_tier": int(display_tier) if display_tier is not None else None,
                    "required_level": int(req_lvl) if req_lvl is not None else None,
                    "tags": tags_list,
                    "t1": t1,
                    "b1": b1,
                    "t2": t2,
                    "b2": b2,
                }
            )

    _MOD_TIER_CACHE[ck] = (single_map, hybrid_rows)
    return single_map, hybrid_rows


def _lookup_global_mod_tier_fallback(db_path: str, template: str) -> list[dict[str, Any]]:
    import json
    import sqlite3

    ck = (db_path, template)
    if ck in _GLOBAL_FALLBACK_CACHE:
        return _GLOBAL_FALLBACK_CACHE[ck]

    out: list[dict[str, Any]] = []
    if not os.path.isfile(db_path) or not template:
        _GLOBAL_FALLBACK_CACHE[ck] = out
        return out

    # Extract longest literal word chunk (>3 chars) for fast indexed SQLite prefilter
    words = [w for w in template.replace("#", " ").replace("%", " ").split() if len(w) >= 4]
    if not words:
        _GLOBAL_FALLBACK_CACHE[ck] = out
        return out
    anchor_word = max(words, key=len)

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_sqlite_ro(db_path)
        rows = conn.execute(
            "SELECT DISTINCT source_pool, affix_side, affix_name, display_tier, required_level, "
            "mod_tags_json, stat_text "
            "FROM mod_tiers "
            "WHERE source_pool = 'normal' AND affix_side IN ('prefix', 'suffix') "
            "AND stat_text NOT LIKE '%' || char(10) || '%' "
            "AND lower(stat_text) LIKE ? LIMIT 80",
            (f"%{anchor_word}%",),
        ).fetchall()
    except (sqlite3.Error, OSError):
        rows = []
    finally:
        if conn is not None:
            conn.close()

    for source_pool, affix_side, affix_name, display_tier, req_lvl, tags_raw, stat_text in rows:
        tmpl, bounds = _normalize_mod_template_and_bounds(str(stat_text))
        if tmpl != template:
            continue
        try:
            tags_list = [str(t) for t in json.loads(tags_raw or "[]") if t]
        except (ValueError, TypeError):
            tags_list = []
        out.append(
            {
                "source_pool": str(source_pool),
                "affix_side": str(affix_side),
                "affix_name": str(affix_name) if affix_name else None,
                "display_tier": int(display_tier) if display_tier is not None else None,
                "required_level": int(req_lvl) if req_lvl is not None else None,
                "tags": tags_list,
                "bounds": bounds,
            }
        )

    _GLOBAL_FALLBACK_CACHE[ck] = out
    return out


def _bounds_fit_score(values: list[float], bounds: list[tuple[float, float]]) -> tuple[bool, float]:
    """Return `(strictly_in_range, normalized_distance)` for matching rolled values to bounds."""
    if not bounds:
        return True, 0.0
    if len(values) < len(bounds):
        return False, 999.0
    in_all = True
    dist_sum = 0.0
    for val, (lo, hi) in zip(values, bounds, strict=False):
        if lo - 1e-6 <= val <= hi + 1e-6:
            mid = (lo + hi) / 2.0
            span = max(1.0, abs(hi - lo))
            dist_sum += abs(val - mid) / (span * 100.0)
        else:
            in_all = False
            gap = (lo - val) if val < lo else (val - hi)
            scale = max(1.0, abs(hi), abs(lo))
            dist_sum += 1.0 + (gap / scale)
    return in_all, dist_sum


def _pool_priority(source_pool: str, mod_domain: str) -> int:
    if mod_domain == "desecrated":
        if source_pool in ("desecrated", "veiled"):
            return 0
        if source_pool == "normal":
            return 1
        return 2
    if source_pool == "normal":
        return 0
    if source_pool in ("essence", "perfect_essence"):
        return 1
    return 2


def _pick_best_tier_candidate(
    candidates: list[dict[str, Any]],
    *,
    values: list[float],
    item_level: int | None,
    mod_domain: str,
    existing_side: str | None,
    existing_tier: int | None,
    preferred_side: str | None = None,
) -> dict[str, Any] | None:
    if not candidates:
        return None

    best_row: dict[str, Any] | None = None
    best_key: tuple[Any, ...] | None = None
    for row in candidates:
        in_range, dist = _bounds_fit_score(values, row["bounds"])
        req_lvl = row["required_level"]
        ilvl_ok = (item_level is None) or (req_lvl is None) or (req_lvl <= item_level)
        side_match = (existing_side is None) or (row["affix_side"] == existing_side)
        tier_match = (existing_tier is None) or (row["display_tier"] == existing_tier)
        pref_side_pen = 0 if (preferred_side is None or row["affix_side"] == preferred_side) else 1
        pool_prio = _pool_priority(row["source_pool"], mod_domain)
        tier_num = row["display_tier"] if row["display_tier"] is not None else 99

        # Lower tuple is better
        key = (
            0 if side_match else 1,
            0 if tier_match else 1,
            0 if in_range else 1,
            0 if ilvl_ok else 1,
            pool_prio,
            round(dist, 6),
            pref_side_pen,
            tier_num,
        )
        if best_key is None or key < best_key:
            best_key = key
            best_row = row
    return best_row


def _apply_tier_row_to_mod(
    mod: dict[str, Any],
    row: dict[str, Any],
    bounds: list[tuple[float, float]],
) -> None:
    if mod.get("affix_side") is None and row.get("affix_side"):
        mod["affix_side"] = row["affix_side"]
    if mod.get("affix_name") is None and row.get("affix_name"):
        mod["affix_name"] = row["affix_name"]
    if mod.get("display_tier") is None and row.get("display_tier") is not None:
        mod["display_tier"] = row["display_tier"]
    if mod.get("required_level") is None and row.get("required_level") is not None:
        mod["required_level"] = row["required_level"]
    if not mod.get("tags") and row.get("tags"):
        mod["tags"] = list(row["tags"])
    if not mod.get("roll_ranges") and bounds:
        mod["roll_ranges"] = [{"min": lo, "max": hi} for lo, hi in bounds]
    if mod.get("tier_code") is None and mod.get("display_tier") is not None:
        side = mod.get("affix_side")
        if side == "prefix":
            mod["tier_code"] = f"P{mod['display_tier']}"
        elif side == "suffix":
            mod["tier_code"] = f"S{mod['display_tier']}"
    r_min, r_max, r_pct = _compute_roll_stats_from_ranges(
        mod.get("values") or [],
        mod.get("roll_ranges") or [],
    )
    mod["roll_min"] = r_min
    mod["roll_max"] = r_max
    mod["roll_percentile"] = r_pct


def enrich_parsed_item_dict_with_mod_tiers(item_dict: dict[str, Any]) -> None:
    """Enrich parsed item mods with SQLite `mod_tiers`, roll percentiles, open affixes & verdict.

    Pure-stdlib implementation shared by both `_fast_trade.py` and `item_parser.py` for
    guaranteed 100% parity and `<5 ms` latency. Never overwrites explicit `Ctrl+Alt+C` metadata.
    """
    from poe2brain.cli._fast_common import _fast_gamedata_db_path

    mods: list[dict[str, Any]] = item_dict.get("mods") or []
    # Compute roll_min/roll_max/roll_percentile for mods that already have inline roll_ranges
    for m in mods:
        if m.get("roll_ranges") and m.get("values"):
            r_min, r_max, r_pct = _compute_roll_stats_from_ranges(m["values"], m["roll_ranges"])
            m["roll_min"] = r_min
            m["roll_max"] = r_max
            m["roll_percentile"] = r_pct
        if m.get("tier_code") is None and m.get("display_tier") is not None:
            side = m.get("affix_side")
            if side == "prefix":
                m["tier_code"] = f"P{m['display_tier']}"
            elif side == "suffix":
                m["tier_code"] = f"S{m['display_tier']}"

    rarity = str(item_dict.get("rarity") or "").lower()
    identified = bool(item_dict.get("identified", True))
    item_class = item_dict.get("item_class")
    base_type = str(item_dict.get("base_type") or "")
    item_level = item_dict.get("item_level")

    if not identified or rarity not in ("normal", "magic", "rare"):
        return
    if item_class and (
        item_class.endswith("Gems")
        or item_class in ("Currency", "Stackable Currency", "StackableCurrency", "Divination Cards")
    ):
        return

    db_path = _fast_gamedata_db_path()
    base_slug, max_prefixes, max_suffixes = _lookup_base_item_meta_fast(
        db_path,
        base_type,
        item_class,
        item_dict.get("armour"),
        item_dict.get("evasion"),
        item_dict.get("energy_shield"),
        item_dict.get("waystone_tier"),
    )
    if rarity == "magic":
        max_prefixes = min(max_prefixes, 1)
        max_suffixes = min(max_suffixes, 1)
    elif rarity == "normal":
        max_prefixes = 0
        max_suffixes = 0

    explicit_indices = [
        idx
        for idx, m in enumerate(mods)
        if str(m.get("domain") or "") in _EXPLICIT_AFFIX_DOMAINS
    ]

    hybrid_group_of: dict[int, int] = {}
    matched_indices: set[int] = set()

    if base_slug and explicit_indices:
        single_map, hybrid_rows = _load_mod_tier_index_for_slug(db_path, base_slug)
        mod_templates: dict[int, str] = {}
        for idx in explicit_indices:
            tmpl, _ = _normalize_mod_template_and_bounds(str(mods[idx].get("raw_text") or ""))
            mod_templates[idx] = tmpl

        # Pass A: detect 2-line hybrid affixes (e.g. Hybrid Phys+Acc or Hybrid Evasion+ES)
        if hybrid_rows and len(explicit_indices) >= 2:
            hybrid_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for hrow in hybrid_rows:
                hybrid_by_pair.setdefault((hrow["t1"], hrow["t2"]), []).append(hrow)

            next_hgroup = 1
            for pos_a, idx_a in enumerate(explicit_indices):
                if idx_a in matched_indices:
                    continue
                t_a = mod_templates[idx_a]
                for idx_b in explicit_indices[pos_a + 1 :]:
                    if idx_b in matched_indices:
                        continue
                    t_b = mod_templates[idx_b]
                    h_cands = hybrid_by_pair.get((t_a, t_b))
                    swapped = False
                    if not h_cands:
                        h_cands = hybrid_by_pair.get((t_b, t_a))
                        swapped = bool(h_cands)
                    if not h_cands:
                        continue

                    m1, m2 = (mods[idx_b], mods[idx_a]) if swapped else (mods[idx_a], mods[idx_b])
                    v1 = m1.get("values") or []
                    v2 = m2.get("values") or []

                    # Check single-line in-range matches and their best display_tier
                    s1_cands = single_map.get(mod_templates[idx_a], [])
                    s2_cands = single_map.get(mod_templates[idx_b], [])
                    vals_a = mods[idx_a].get("values") or []
                    vals_b = mods[idx_b].get("values") or []
                    s1_hits = [
                        r for r in s1_cands if _bounds_fit_score(vals_a, r["bounds"])[0]
                    ]
                    s2_hits = [
                        r for r in s2_cands if _bounds_fit_score(vals_b, r["bounds"])[0]
                    ]
                    s1_exact = bool(s1_hits)
                    s2_exact = bool(s2_hits)
                    best_single_tier = max(
                        min((r["display_tier"] or 99 for r in s1_hits), default=99),
                        min((r["display_tier"] or 99 for r in s2_hits), default=99),
                    )

                    best_h: dict[str, Any] | None = None
                    best_h_key: tuple[Any, ...] | None = None
                    for hr in h_cands:
                        in1, d1 = _bounds_fit_score(v1, hr["b1"])
                        in2, d2 = _bounds_fit_score(v2, hr["b2"])
                        if not (in1 and in2) and (s1_exact and s2_exact):
                            continue
                        ilvl_ok = (
                            item_level is None
                            or hr["required_level"] is None
                            or hr["required_level"] <= item_level
                        )
                        hk = (
                            0 if (in1 and in2) else 1,
                            0 if ilvl_ok else 1,
                            _pool_priority(hr["source_pool"], str(m1.get("domain") or "explicit")),
                            round(d1 + d2, 6),
                            hr["display_tier"] if hr["display_tier"] is not None else 99,
                        )
                        if best_h_key is None or hk < best_h_key:
                            best_h_key = hk
                            best_h = hr

                    if best_h is not None:
                        in1, _ = _bounds_fit_score(v1, best_h["b1"])
                        in2, _ = _bounds_fit_score(v2, best_h["b2"])
                        h_tier = (
                            best_h["display_tier"] if best_h["display_tier"] is not None else 99
                        )
                        better_than_single = (in1 and in2) and (h_tier + 2 <= best_single_tier)
                        need_hybrid = (
                            (not s1_exact or not s2_exact)
                            or better_than_single
                            or (len(explicit_indices) > max_prefixes + max_suffixes and in1 and in2)
                        )
                        if need_hybrid:
                            _apply_tier_row_to_mod(m1, best_h, best_h["b1"])
                            _apply_tier_row_to_mod(m2, best_h, best_h["b2"])
                            hybrid_group_of[idx_a] = next_hgroup
                            hybrid_group_of[idx_b] = next_hgroup
                            next_hgroup += 1
                            matched_indices.add(idx_a)
                            matched_indices.add(idx_b)
                            break

        # Pass B: single-line mod_tiers matching for all remaining explicit-like mods
        # Count already-assigned sides to guide ambiguous prefix/suffix ties (e.g. Rarity on Rings)
        cur_p = 0
        cur_s = 0
        seen_hg: set[int] = set()
        for idx in matched_indices:
            hg = hybrid_group_of.get(idx)
            if hg is not None:
                if hg in seen_hg:
                    continue
                seen_hg.add(hg)
            if mods[idx].get("affix_side") == "prefix":
                cur_p += 1
            elif mods[idx].get("affix_side") == "suffix":
                cur_s += 1

        # Match unambiguous mods first, then ambiguous (both prefix & suffix) mods
        remaining = [idx for idx in explicit_indices if idx not in matched_indices]
        ambiguous: list[int] = []
        for idx in remaining:
            m = mods[idx]
            tmpl = mod_templates[idx]
            cands = single_map.get(tmpl, [])
            sides = {r["affix_side"] for r in cands}
            if len(sides) > 1 and m.get("affix_side") is None:
                ambiguous.append(idx)
                continue
            if not cands:
                cands = _lookup_global_mod_tier_fallback(db_path, tmpl)
            best = _pick_best_tier_candidate(
                cands,
                values=m.get("values") or [],
                item_level=item_level,
                mod_domain=str(m.get("domain") or "explicit"),
                existing_side=m.get("affix_side"),
                existing_tier=m.get("display_tier"),
            )
            if best is not None:
                _apply_tier_row_to_mod(m, best, best["bounds"])
                if m.get("affix_side") == "prefix":
                    cur_p += 1
                elif m.get("affix_side") == "suffix":
                    cur_s += 1

        for idx in ambiguous:
            m = mods[idx]
            tmpl = mod_templates[idx]
            cands = single_map.get(tmpl, [])
            pref_side = (
                "prefix"
                if cur_p < max_prefixes
                else ("suffix" if cur_s < max_suffixes else None)
            )
            best = _pick_best_tier_candidate(
                cands,
                values=m.get("values") or [],
                item_level=item_level,
                mod_domain=str(m.get("domain") or "explicit"),
                existing_side=m.get("affix_side"),
                existing_tier=m.get("display_tier"),
                preferred_side=pref_side,
            )
            if best is not None:
                _apply_tier_row_to_mod(m, best, best["bounds"])
                if m.get("affix_side") == "prefix":
                    cur_p += 1
                elif m.get("affix_side") == "suffix":
                    cur_s += 1

    # Count prefixes & suffixes (counting each 2-line hybrid group once + unrevealed desecrated)
    raw_text = str(item_dict.get("raw_text") or "")
    desec_p = 0
    desec_s = 0
    for ln in raw_text.splitlines():
        s_ln = ln.strip()
        if s_ln == "Desecrated Prefix":
            desec_p += 1
        elif s_ln == "Desecrated Suffix":
            desec_s += 1

    prefix_count = desec_p
    suffix_count = desec_s
    seen_hg_final: set[int] = set()
    counted_affixes = desec_p + desec_s
    for idx in explicit_indices:
        hg = hybrid_group_of.get(idx)
        if hg is not None:
            if hg in seen_hg_final:
                continue
            seen_hg_final.add(hg)
        counted_affixes += 1
        side = mods[idx].get("affix_side")
        if side == "prefix":
            prefix_count += 1
        elif side == "suffix":
            suffix_count += 1

    total_cap = max_prefixes + max_suffixes
    if counted_affixes >= total_cap:
        open_prefixes = 0
        open_suffixes = 0
    else:
        open_prefixes = max(0, max_prefixes - prefix_count)
        open_suffixes = max(0, max_suffixes - suffix_count)

    item_dict["prefix_count"] = prefix_count
    item_dict["suffix_count"] = suffix_count
    item_dict["open_prefixes"] = open_prefixes
    item_dict["open_suffixes"] = open_suffixes

    # Evaluate Divine Orb reroll upside & single-item crafting verdict
    corrupted = bool(item_dict.get("corrupted", False))
    mirrored = bool(item_dict.get("mirrored", False))
    sanctified = bool(item_dict.get("sanctified", False))
    fractured = bool(item_dict.get("fractured", False))
    can_craft = not corrupted and not mirrored and not sanctified

    # Deduplicate hybrid pairs when counting high-tier affixes
    affix_tiers: list[tuple[int, float | None, bool]] = []
    seen_hg_verdict: set[int] = set()
    for idx in explicit_indices:
        hg = hybrid_group_of.get(idx)
        if hg is not None:
            if hg in seen_hg_verdict:
                continue
            seen_hg_verdict.add(hg)
        m = mods[idx]
        dt = m.get("display_tier")
        if dt is not None:
            r_min = m.get("roll_min")
            r_max = m.get("roll_max")
            scalable = (r_min is not None and r_max is not None and r_max > r_min)
            affix_tiers.append((int(dt), m.get("roll_percentile"), scalable))

    t1_t2 = [a for a in affix_tiers if a[0] <= 2]
    t1_t3 = [a for a in affix_tiers if a[0] <= 3]
    scalable_t1_t2 = [a for a in t1_t2 if a[2] and a[1] is not None]
    low_roll_t1_t2 = [a for a in scalable_t1_t2 if a[1] is not None and a[1] < 40.0]
    very_low_t1 = [a for a in scalable_t1_t2 if a[0] == 1 and a[1] is not None and a[1] <= 20.0]
    avg_t1_t2_pct = (
        sum(float(a[1]) for a in scalable_t1_t2 if a[1] is not None) / len(scalable_t1_t2)
        if scalable_t1_t2
        else None
    )

    divine_upside = False
    if can_craft and rarity in ("magic", "rare") and len(t1_t2) >= 2:
        if (len(low_roll_t1_t2) >= 2) or (
            avg_t1_t2_pct is not None and len(scalable_t1_t2) >= 2 and avg_t1_t2_pct < 35.0
        ) or (len(very_low_t1) >= 1 and len(t1_t2) >= 3):
            divine_upside = True

    item_dict["divine_reroll_upside"] = divine_upside

    open_slots = open_prefixes + open_suffixes
    if rarity == "normal":
        verdict = "slam_or_craft" if (can_craft and (item_level or 0) >= 81) else "vendor"
    elif divine_upside and len(t1_t2) >= 3:
        verdict = "divine_candidate"
    elif can_craft and open_slots > 0 and (
        len(t1_t2) >= 2
        or (len(t1_t2) >= 1 and fractured)
        or (rarity == "magic" and len(t1_t2) >= 1)
    ):
        verdict = "slam_or_craft"
    elif (
        len(t1_t2) >= 3
        or (len(t1_t2) >= 2 and len(t1_t3) >= 4)
        or (fractured and len(t1_t2) >= 1)
    ):
        verdict = "keep_or_sell"
    elif can_craft and open_slots >= 2 and len(t1_t2) >= 1:
        verdict = "slam_or_craft"
    else:
        verdict = "vendor"

    item_dict["craft_verdict"] = verdict


def _lookup_base_item_status_fast(base_lower: str) -> tuple[bool, bool]:
    import sqlite3

    from poe2brain.cli._fast_common import _fast_gamedata_db_path

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return False, False
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_sqlite_ro(db_path)
        rows = conn.execute(
            "SELECT is_live_poe2, item_class FROM base_items WHERE lower(name) = ?",
            (base_lower,),
        ).fetchall()
    except (sqlite3.Error, OSError):
        return False, False
    finally:
        if conn is not None:
            conn.close()
    exists_live = any(bool(r[0]) or str(r[1]) in _LIVE_1_0_ITEM_CLASSES_FAST for r in rows)
    exists_retired = any(
        not bool(r[0]) and str(r[1]) not in _LIVE_1_0_ITEM_CLASSES_FAST for r in rows
    )
    return exists_live, exists_retired


_RENAMED_1_0_BASES_FAST: dict[str, str] = {
    "sword spear": "Bladed Spear",
}
_RENAMED_1_0_BASES_REVERSE_FAST: dict[str, str] = {
    v.lower(): k for k, v in _RENAMED_1_0_BASES_FAST.items()
}


def _detect_stale_base_warnings_fast(
    base_type: str,
    *,
    rarity: str,
    category: str | None,
    index: EE2ParseIndex,
) -> list[str]:
    from poe2brain.cli._fast_common import _fast_patch

    rx = _get_regexes()
    clean = base_type.strip()
    if (
        not clean
        or rarity in ("currency", "gem", "quest")
        or rx["cjk_char"].search(clean)
    ):
        return []

    low = clean.lower()
    if low in _RENAMED_1_0_BASES_FAST:
        new_name = _RENAMED_1_0_BASES_FAST[low]
        return [
            f"Renamed in PoE2 1.0.0: {clean!r} was renamed to {new_name!r} "
            "(https://pathofexile2.com/community/post/683)."
        ]

    patch = _fast_patch()
    if m := rx["stale_01_prefix"].match(clean):
        prefix = m.group(1)
        stripped = m.group(2).strip()
        cand = "Gemini Bow" if stripped.lower() == "dualstring bow" else stripped
        cand_live = bool(
            index.has_item(cand, namespace="ITEM") or _lookup_base_item_status_fast(cand.lower())[0]
        )
        suffix = f" Live PoE2 {patch} base: {cand!r}." if cand_live else ""
        return [
            f"Stale Patch 0.1 base prefix '{prefix}' on {clean!r}: PoE2 removed "
            f"'Expert '/'Advanced ' base prefixes after Patch 0.1.{suffix}"
        ]

    exists_live, exists_retired = _lookup_base_item_status_fast(low)
    if exists_live:
        return []
    if low in _RENAMED_1_0_BASES_REVERSE_FAST:
        prior_low = _RENAMED_1_0_BASES_REVERSE_FAST[low]
        if _lookup_base_item_status_fast(prior_low)[0]:
            return []
    if exists_retired:
        return [
            f"Retired/non-live base type {clean!r}: not an active PoE2 {patch} drop base."
        ]
    if index.has_item(clean, namespace="ITEM") or index.has_item(clean):
        return []
    if rarity in ("normal", "magic", "rare") and category in _EQUIPMENT_CATEGORIES:
        return [
            f"Unrecognized or retired base type {clean!r}: not found in live "
            f"PoE2 {patch} base catalog."
        ]
    return []


def _split_sections_fast(clipboard: str) -> list[list[str]]:
    sections: list[list[str]] = [[]]
    for raw_line in clipboard.strip().splitlines():
        line = raw_line.strip()
        if line == "--------":
            if sections[-1]:
                sections.append([])
        elif line:
            sections[-1].append(line)
    return [s for s in sections if s]


def _strip_ggg_condition_markup_fast(text: str) -> str:
    rx = _get_regexes()
    text = rx["ggg_set"].sub("", text)
    return rx["ggg_cond"].sub(
        lambda m: m.group(2) if m.group(1).startswith("if:") else "",
        text,
    )


def _parse_damage_avg_fast(val_str: str) -> float:
    rx = _get_regexes()
    total = 0.0
    for m in rx["damage_pair"].finditer(val_str):
        lo = int(m.group(1).replace(",", ""))
        hi = int(m.group(2).replace(",", ""))
        total += (lo + hi) / 2.0
    return total


def _extract_inline_rolls_fast(line: str) -> tuple[str, list[float], list[dict[str, float]]]:
    rx = _get_regexes()
    ranges: list[dict[str, float]] = []

    def _repl(m: re.Match[str]) -> str:
        lo = float(m.group("min"))
        hi = float(m.group("max")) if m.group("max") is not None else lo
        if lo > hi:
            lo, hi = hi, lo
        ranges.append({"min": lo, "max": hi})
        return m.group("val")

    cleaned = rx["inline_roll"].sub(_repl, line).replace("()", "")
    values = [float(m.group(0)) for m in rx["plain_number"].finditer(cleaned)]
    return cleaned, values, ranges


def _parse_mod_header_fast(
    header_line: str,
) -> tuple[str, str | None, str | None, int | None, list[str]]:
    rx = _get_regexes()
    inner = header_line[1:-1].strip()
    parts = [p.strip() for p in inner.split("\u2014")]
    mod_part = parts[0]
    tags: list[str] = []
    for extra in parts[1:]:
        if not rx["mod_increased"].match(extra):
            tags.extend(t.strip() for t in extra.split(",") if t.strip())

    m = rx["mod_header"].match(mod_part)
    if not m:
        return "explicit", None, None, None, tags

    kind = m.group("kind").strip()
    affix_name = m.group("name") or None
    tier = int(m.group("tier")) if m.group("tier") else None

    domain = "explicit"
    side: str | None = None

    if kind.startswith("Fractured"):
        domain = "fractured"
        kind = kind[len("Fractured") :].strip()
    elif kind.startswith("Desecrated"):
        domain = "desecrated"
        kind = kind[len("Desecrated") :].strip()
    elif kind.startswith("Crafted"):
        domain = "crafted"
        kind = kind[len("Crafted") :].strip()

    if "Prefix" in kind:
        side = "prefix"
    elif "Suffix" in kind:
        side = "suffix"
    elif "Implicit" in kind:
        side = "implicit"
        if domain == "explicit":
            domain = "implicit"
    elif "Corruption Enhancement" in kind:
        domain = "corrupted"
        side = "corrupted"
    elif "Enhancement" in kind:
        domain = "enchant"
        side = "enchant"
    elif "Unique" in kind:
        side = "none"

    return domain, side, affix_name, tier, tags


def _strip_stat_line_suffix_fast(
    line: str,
    fallback_domain: str,
) -> tuple[str, str, bool]:
    domain = fallback_domain
    for suffix, dom in _SUFFIX_DOMAIN_MARKERS:
        if line.endswith(suffix):
            line = line[: -len(suffix)].rstrip()
            if fallback_domain != "fractured" or dom == "fractured":
                domain = dom
            break

    unscalable = False
    for unscal_marker in (" \u2014 Unscalable Value", " - Unscalable Value"):
        if line.endswith(unscal_marker):
            line = line[: -len(unscal_marker)].rstrip()
            unscalable = True
            break

    return line, domain, unscalable


def _parse_rarity_fast(r_str: str) -> str:
    low = r_str.strip().lower()
    if low == "divination card":
        return "currency"
    if low == "uniquefoil":
        return "unique"
    if low in _VALID_RARITIES:
        return low
    return "normal"


def fast_parse_clipboard_item_dict(
    raw_text: str,
    *,
    index: EE2ParseIndex | None = None,
) -> dict[str, Any]:
    """Parse PoE2 Ctrl+C / Ctrl+Alt+C clipboard text into exact `ParsedItem` JSON dict."""
    rx = _get_regexes()
    if raw_text and rx["cjk_any"].search(raw_text):
        from poe2brain.i18n.modifiers import normalize_zh_item_clipboard

        raw_text = normalize_zh_item_clipboard(raw_text)

    sections = _split_sections_fast(raw_text)
    if not sections:
        raise ValueError("Empty clipboard item text")

    if index is None:
        index = get_ee2_parse_index()

    if len(sections[0]) >= 3 and sections[0][2].startswith("You cannot use this item"):
        head = sections[0][:2]
        if len(sections) > 1:
            sections[1] = head + sections[1]
            sections.pop(0)

    sec0 = list(sections[0])
    item_class: str | None = None
    if sec0 and sec0[0].startswith("Item Class:"):
        item_class = sec0.pop(0).split(":", 1)[1].strip()

    rarity = "normal"
    if sec0 and sec0[0].startswith("Rarity:"):
        rarity = _parse_rarity_fast(sec0.pop(0).split(":", 1)[1])

    if not sec0:
        raise ValueError("Missing item name/base type in nameplate section")

    line_a = _strip_ggg_condition_markup_fast(sec0[0])
    line_b = _strip_ggg_condition_markup_fast(sec0[1]) if len(sec0) > 1 else None

    identified = True
    unidentified_tier: int | None = None
    unid_re: re.Pattern[str] = rx["unidentified"]
    for s in sections[1:]:
        if len(s) == 1 and (um := unid_re.match(s[0])):
            identified = False
            if um.group("tier"):
                unidentified_tier = int(um.group("tier"))

    name: str | None = None
    base_type: str
    if line_b is not None:
        name = line_a
        base_type = line_b
    else:
        cleaned_single = line_a
        if rarity in ("normal", "magic", "rare", "unique"):
            for qual_prefix in ("Superior ", "Exceptional "):
                if cleaned_single.startswith(qual_prefix) and (
                    rarity == "normal" or not identified
                ):
                    cleaned_single = cleaned_single[len(qual_prefix) :]
                    break

        if rarity == "magic" and identified:
            name = line_a
            base_type = index.extract_magic_base_type(cleaned_single) or cleaned_single
        elif rarity in ("gem", "currency"):
            if item_class and item_class.startswith("Uncut "):
                base_type = rx["uncut_strip"].sub("", cleaned_single)
                name = cleaned_single
            else:
                name = cleaned_single
                base_type = cleaned_single
        else:
            base_type = cleaned_single
            name = cleaned_single if (rarity == "unique" and identified) else None

    category: str | None = None
    if item_class and item_class in _ITEM_CLASS_TO_CATEGORY_NAME:
        category = _ITEM_CLASS_TO_CATEGORY_NAME[item_class]
    elif rarity == "gem" and item_class is None:
        category = "Meta Gem"

    waystone_tier: int | None = None
    if wm := rx["waystone_tier"].search(base_type):
        waystone_tier = int(wm.group("tier"))

    gem_level: int | None = None
    if name and item_class and item_class.startswith("Uncut "):
        if um_lvl := rx["uncut_level"].search(name):
            gem_level = int(um_lvl.group("lvl"))

    item_level: int | None = None
    area_level: int | None = None
    quality = 0
    catalyst_type: str | None = None
    spirit: int | None = None
    armour: int | None = None
    evasion: int | None = None
    energy_shield: int | None = None
    ward: int | None = None
    block_chance: float | None = None
    phys_avg_hit: float | None = None
    ele_avg_hit: float | None = None
    chaos_avg_hit: float | None = None
    attacks_per_second: float | None = None
    crit_chance: float | None = None
    reload_time: float | None = None
    rune_sockets = 0
    socketed_runes: list[str] = []
    gem_sockets: int | None = None
    spirit_reservation: int | None = None
    waystone_revives: int | None = None
    waystone_drop_chance_pct: int | None = None
    requirements: dict[str, int] = {
        "level": 0,
        "strength": 0,
        "dexterity": 0,
        "intelligence": 0,
    }
    corrupted = False
    twice_corrupted = False
    sanctified = False
    fractured = False
    mirrored = False
    veiled_desecrated = False
    granted_skills: list[str] = []
    mods: list[dict[str, Any]] = []
    unrecognized_mods: list[str] = []
    note: str | None = None

    is_gem_like = rarity == "gem" or (item_class or "").endswith("Gems")
    is_charm_or_flask = category in ("Charm", "Life Flask", "Mana Flask", "Flask")
    seen_item_level = False
    gem_tags: list[str] = []

    cjk_char_re: re.Pattern[str] = rx["cjk_char"]
    tablet_imp_re: re.Pattern[str] = rx["tablet_implicit"]
    quality_re: re.Pattern[str] = rx["quality_header"]
    requires_re: re.Pattern[str] = rx["requires"]
    non_digit_re: re.Pattern[str] = rx["non_digit"]
    first_int_re: re.Pattern[str] = rx["first_int"]
    first_signed_int_re: re.Pattern[str] = rx["first_signed_int"]
    first_float_re: re.Pattern[str] = rx["first_float"]
    spirit_res_re: re.Pattern[str] = rx["spirit_res"]
    probe_num_re: re.Pattern[str] = rx["probe_num"]
    flask_skip_patterns: tuple[re.Pattern[str], ...] = rx["flask_skip"]

    def _append_mod(
        raw_line: str,
        eff_domain: str,
        side: str | None = None,
        affix_name: str | None = None,
        tier: int | None = None,
        tags: list[str] | None = None,
        unscalable: bool = False,
    ) -> None:
        nonlocal fractured
        clean_text, vals, ranges = _extract_inline_rolls_fast(raw_line)
        if eff_domain == "fractured":
            fractured = True
        if clean_text.startswith("Grants Skill:"):
            skill_label = clean_text.split(":", 1)[1].strip()
            if skill_label and skill_label not in granted_skills:
                granted_skills.append(skill_label)
            if eff_domain == "explicit":
                eff_domain = "skill"
                side = "skill"

        is_bonded = clean_text.startswith("Bonded:")
        if eff_domain == "rune" and not is_bonded:
            socketed_runes.append(clean_text)

        match_dom = "sanctum" if category == "Relic" and eff_domain == "explicit" else eff_domain
        tids = index.match_mod_trade_ids(clean_text, match_dom)
        if (
            not tids
            and eff_domain in _UNRECOGNIZED_CHECK_DOMAINS
            and not cjk_char_re.search(clean_text)
            and not (category == "Tablet" and tablet_imp_re.match(clean_text))
            and clean_text not in unrecognized_mods
        ):
            unrecognized_mods.append(clean_text)

        mods.append(
            {
                "raw_text": clean_text,
                "domain": eff_domain,
                "affix_side": side,
                "affix_name": affix_name,
                "display_tier": tier,
                "tier_code": None,
                "required_level": None,
                "values": vals,
                "roll_ranges": ranges,
                "roll_min": None,
                "roll_max": None,
                "roll_percentile": None,
                "tags": tags or [],
                "unscalable": unscalable,
                "bonded": is_bonded,
                "trade_stat_ids": tids,
            }
        )

    for sec_idx, sec in enumerate(sections[1:], start=1):
        first = sec[0]

        if len(sec) == 1:
            if first == "Corrupted":
                corrupted = True
                continue
            if first == "Twice Corrupted":
                corrupted = True
                twice_corrupted = True
                continue
            if first == "Sanctified":
                sanctified = True
                continue
            if first == "Mirrored":
                mirrored = True
                continue
            if first == "Fractured Item":
                fractured = True
                continue
            if first == "Foil Unique" or unid_re.match(first):
                continue
            if first.startswith("Note:"):
                note = first.split(":", 1)[1].strip()
                continue
            if first.startswith("Item Level:"):
                item_level = int(non_digit_re.sub("", first.split(":", 1)[1]))
                seen_item_level = True
                continue
            if first.startswith("Stack Size:"):
                continue
            if first.startswith("Sockets:"):
                sock_spec = first.split(":", 1)[1].strip()
                if is_gem_like:
                    gem_sockets = len([tok for tok in sock_spec.split() if tok])
                else:
                    rune_sockets = sock_spec.count("S")
                continue

        if first.startswith("Requires:"):
            if rm := requires_re.match(first):
                requirements = {
                    "level": int(rm.group("level") or 0),
                    "strength": int(rm.group("str") or 0),
                    "dexterity": int(rm.group("dex") or 0),
                    "intelligence": int(rm.group("int") or 0),
                }
            continue

        if is_gem_like:
            for idx_l, line in enumerate(sec):
                if idx_l == 0 and "," in line and ":" not in line and not gem_tags:
                    gem_tags = [t.strip() for t in line.split(",") if t.strip()]
                elif line.startswith("Level:"):
                    if m_num := first_int_re.search(line):
                        gem_level = int(m_num.group(0))
                elif line.startswith("Reservation:"):
                    if m_sp := spirit_res_re.search(line):
                        spirit_reservation = int(m_sp.group(1))
                elif line.startswith("Sockets:"):
                    gem_sockets = len([tok for tok in line.split(":", 1)[1].split() if tok])
                elif line == "Corrupted":
                    corrupted = True
                elif line == "Twice Corrupted":
                    corrupted = True
                    twice_corrupted = True
                elif qm := quality_re.match(line):
                    quality = int(qm.group("val"))
                    catalyst_type = qm.group("qtype")
            continue

        if any(first.startswith(p) for p in _HELP_TEXT_PREFIXES):
            continue

        is_prop_section = False
        for line in sec:
            if qm := quality_re.match(line):
                quality = int(qm.group("val"))
                catalyst_type = qm.group("qtype")
                is_prop_section = True
            elif line.startswith("Item Level:"):
                item_level = int(non_digit_re.sub("", line.split(":", 1)[1]))
                seen_item_level = True
                is_prop_section = True
            elif line.startswith("Area Level:"):
                area_level = int(non_digit_re.sub("", line.split(":", 1)[1]))
                is_prop_section = True
            elif line.startswith("Number of Trials:"):
                is_prop_section = True
            elif line in ("Victorious", "Cowardly", "Deadly") and area_level is not None:
                is_prop_section = True
            elif line.startswith("Spirit:"):
                if m_d := first_int_re.search(line):
                    spirit = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Charm Slots:"):
                is_prop_section = True
            elif line.startswith("Armour:"):
                if m_d := first_int_re.search(line):
                    armour = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Evasion Rating:"):
                if m_d := first_int_re.search(line):
                    evasion = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Energy Shield:"):
                if m_d := first_int_re.search(line):
                    energy_shield = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Runic Ward:"):
                if m_d := first_int_re.search(line):
                    ward = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Block chance:"):
                if m_fl := first_float_re.search(line):
                    block_chance = float(m_fl.group(0))
                is_prop_section = True
            elif line.startswith("Physical Damage:"):
                phys_avg_hit = _parse_damage_avg_fast(line.split(":", 1)[1])
                is_prop_section = True
            elif line.startswith(
                ("Elemental Damage:", "Fire Damage:", "Cold Damage:", "Lightning Damage:")
            ):
                ele_avg_hit = (ele_avg_hit or 0.0) + _parse_damage_avg_fast(line.split(":", 1)[1])
                is_prop_section = True
            elif line.startswith("Chaos Damage:"):
                chaos_avg_hit = _parse_damage_avg_fast(line.split(":", 1)[1])
                is_prop_section = True
            elif line.startswith("Critical Hit Chance:"):
                if m_fl := first_float_re.search(line):
                    crit_chance = float(m_fl.group(0))
                is_prop_section = True
            elif line.startswith("Attacks per Second:"):
                if m_fl := first_float_re.search(line):
                    attacks_per_second = float(m_fl.group(0))
                is_prop_section = True
            elif line.startswith("Reload Time:"):
                if m_fl := first_float_re.search(line):
                    reload_time = float(m_fl.group(0))
                is_prop_section = True
            elif line.startswith(("Waystone Tier:", "Map Tier:")):
                if m_d := first_int_re.search(line):
                    waystone_tier = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Revives Available:"):
                if m_d := first_int_re.search(line):
                    waystone_revives = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith("Waystone Drop Chance:"):
                if m_d := first_signed_int_re.search(line):
                    waystone_drop_chance_pct = int(m_d.group(0))
                is_prop_section = True
            elif line.startswith(
                (
                    "Pack Size:",
                    "Magic Monsters:",
                    "Rare Monsters:",
                    "Item Rarity:",
                    "Monster Rarity:",
                    "Monster Effectiveness:",
                )
            ):
                is_prop_section = True
            elif line.startswith(("Radius:", "Limited to:")) and category in (
                "Jewel",
                "Abyss Jewel",
            ):
                is_prop_section = True
            elif is_charm_or_flask and any(pat.match(line) for pat in flask_skip_patterns):
                is_prop_section = True

        if is_prop_section:
            continue

        if rarity == "currency":
            continue

        if (
            not seen_item_level
            and area_level is None
            and category not in ("Jewel", "Abyss Jewel", "Relic")
            and not any(
                ln.startswith(("{", "Grants Skill:"))
                or any(ln.endswith(sfx) for sfx, _ in _SUFFIX_DOMAIN_MARKERS)
                for ln in sec
            )
        ):
            continue

        if (
            rarity == "unique"
            and sec_idx == len(sections) - 1
            and not any(
                ln.startswith("{") or any(ln.endswith(sfx) for sfx, _ in _SUFFIX_DOMAIN_MARKERS)
                for ln in sec
            )
        ):
            probe_clean, _, _ = _extract_inline_rolls_fast(sec[0])
            probe_hash = probe_num_re.sub("#", probe_clean)
            if (
                not index.has_exact_stat(probe_hash)
                and not index.has_exact_stat(sec[0])
                and not sec[0].startswith("Grants Skill:")
            ):
                continue

        if sec[0].startswith("{") and sec[0].endswith("}"):
            cur_domain = "explicit"
            cur_side: str | None = None
            cur_name: str | None = None
            cur_tier: int | None = None
            cur_tags: list[str] = []
            in_reminder = False

            for line in sec:
                if line.startswith("{") and line.endswith("}"):
                    cur_domain, cur_side, cur_name, cur_tier, cur_tags = _parse_mod_header_fast(
                        line
                    )
                    continue
                if line.startswith("("):
                    if not line.endswith(")"):
                        in_reminder = True
                    continue
                if in_reminder:
                    if line.endswith(")"):
                        in_reminder = False
                    continue
                if line in ("Desecrated Prefix", "Desecrated Suffix"):
                    veiled_desecrated = True
                    continue

                stripped, eff_domain, unscalable = _strip_stat_line_suffix_fast(line, cur_domain)
                _append_mod(
                    stripped,
                    eff_domain,
                    side=cur_side,
                    affix_name=cur_name,
                    tier=cur_tier,
                    tags=list(cur_tags),
                    unscalable=unscalable,
                )
        else:
            in_reminder = False
            for line in sec:
                if line.startswith("("):
                    if not line.endswith(")"):
                        in_reminder = True
                    continue
                if in_reminder:
                    if line.endswith(")"):
                        in_reminder = False
                    continue
                if line in ("Desecrated Prefix", "Desecrated Suffix"):
                    veiled_desecrated = True
                    continue

                default_dom = (
                    "skill"
                    if line.startswith("Grants Skill:")
                    else (
                        "implicit"
                        if category == "Tablet" and tablet_imp_re.match(line)
                        else "explicit"
                    )
                )
                stripped, eff_domain, unscalable = _strip_stat_line_suffix_fast(line, default_dom)
                default_side = "implicit" if eff_domain == "implicit" else None
                _append_mod(stripped, eff_domain, side=default_side, unscalable=unscalable)

    physical_dps = (
        round(phys_avg_hit * attacks_per_second, 2)
        if (phys_avg_hit is not None and attacks_per_second)
        else None
    )
    elemental_dps = (
        round(ele_avg_hit * attacks_per_second, 2)
        if (ele_avg_hit is not None and attacks_per_second)
        else None
    )
    total_hit = (phys_avg_hit or 0.0) + (ele_avg_hit or 0.0) + (chaos_avg_hit or 0.0)
    total_dps = (
        round(total_hit * attacks_per_second, 2) if (total_hit > 0 and attacks_per_second) else None
    )

    stale_base_warnings = _detect_stale_base_warnings_fast(
        base_type,
        rarity=rarity,
        category=category,
        index=index,
    )

    if twice_corrupted:
        corrupted = True
    if any(m["domain"] == "fractured" for m in mods):
        fractured = True
    if unidentified_tier is not None:
        identified = False

    item_dict: dict[str, Any] = {
        "raw_text": raw_text,
        "item_class": item_class,
        "rarity": rarity,
        "name": name,
        "base_type": base_type,
        "item_level": item_level,
        "area_level": area_level,
        "identified": identified,
        "unidentified_tier": unidentified_tier,
        "quality": quality,
        "catalyst_type": catalyst_type,
        "spirit": spirit,
        "armour": armour,
        "evasion": evasion,
        "energy_shield": energy_shield,
        "ward": ward,
        "block_chance": block_chance,
        "physical_dps": physical_dps,
        "elemental_dps": elemental_dps,
        "total_dps": total_dps,
        "attacks_per_second": attacks_per_second,
        "critical_hit_chance": crit_chance,
        "reload_time": reload_time,
        "rune_sockets": rune_sockets,
        "socketed_runes": socketed_runes,
        "gem_level": gem_level,
        "gem_sockets": gem_sockets,
        "spirit_reservation": spirit_reservation,
        "waystone_tier": waystone_tier,
        "waystone_revives": waystone_revives,
        "waystone_drop_chance_pct": waystone_drop_chance_pct,
        "requirements": requirements,
        "corrupted": corrupted,
        "twice_corrupted": twice_corrupted,
        "sanctified": sanctified,
        "fractured": fractured,
        "mirrored": mirrored,
        "veiled_desecrated": veiled_desecrated,
        "granted_skills": granted_skills,
        "mods": mods,
        "prefix_count": None,
        "suffix_count": None,
        "open_prefixes": None,
        "open_suffixes": None,
        "divine_reroll_upside": False,
        "craft_verdict": None,
        "stale_base_warnings": stale_base_warnings,
        "unrecognized_mods": unrecognized_mods,
        "note": note,
    }
    enrich_parsed_item_dict_with_mod_tiers(item_dict)
    return item_dict


def fast_parsed_item_dict_to_pob2_text(item: dict[str, Any]) -> str:
    """Convert a parsed item dict into clean PoB2 `Item.lua` raw text."""
    rarity_pob = str(item["rarity"]).upper()
    lines: list[str] = [f"Rarity: {rarity_pob}"]
    name = item.get("name")
    base_type = str(item["base_type"])
    if rarity_pob in ("RARE", "UNIQUE"):
        lines.append(name or base_type)
        lines.append(base_type)
    else:
        lines.append(name or base_type)

    if item.get("quality") and not item.get("catalyst_type"):
        lines.append(f"Quality: {item['quality']}")
    rune_sockets = int(item.get("rune_sockets") or 0)
    if rune_sockets > 0:
        lines.append("Sockets: " + " ".join(["S"] * rune_sockets))
    req_level = int((item.get("requirements") or {}).get("level") or 0)
    if req_level > 0:
        lines.append(f"LevelReq: {req_level}")
    if item.get("item_level") is not None:
        lines.append(f"Item Level: {item['item_level']}")

    header_mods: list[str] = []
    explicit_mods: list[str] = []
    for m in item.get("mods", []):
        dom = m["domain"]
        raw = m["raw_text"]
        if dom in ("enchant", "corrupted"):
            header_mods.append(f"{{enchant}}{raw}")
        elif dom == "rune":
            header_mods.append(f"{{rune}}{raw}")
        elif dom in ("implicit", "skill"):
            if raw not in _BASE_SKILL_LINES:
                header_mods.append(f"{{implicit}}{raw}")
        elif dom == "fractured":
            explicit_mods.append(f"{{fractured}}{raw}")
        elif dom == "desecrated":
            explicit_mods.append(f"{{desecrated}}{raw}")
        elif dom == "crafted":
            explicit_mods.append(f"{{crafted}}{raw}")
        else:
            explicit_mods.append(raw)

    lines.append(f"Implicits: {len(header_mods)}")
    lines.extend(header_mods)
    lines.extend(explicit_mods)
    if item.get("twice_corrupted"):
        lines.append("Twice Corrupted")
    elif item.get("corrupted"):
        lines.append("Corrupted")
    if item.get("sanctified"):
        lines.append("Sanctified")
    if item.get("mirrored"):
        lines.append("Mirrored")
    return "\n".join(lines) + "\n"


def _read_item_input_fast(
    *,
    file_path: str | None,
    text: str | None,
    positional: str | None,
) -> str:
    if file_path is not None:
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"Item file not found: {file_path}")
        with open(file_path, encoding="utf-8") as fh:
            return fh.read()
    if text is not None and text.strip():
        return text
    if positional is not None and positional.strip():
        pos = positional.strip()
        if pos == "-":
            return sys.stdin.read()
        cand = os.path.expanduser(pos)
        if "\n" not in pos and len(pos) < 512 and os.path.isfile(cand):
            with open(cand, encoding="utf-8") as fh:
                return fh.read()
        return positional
    raise ValueError('Provide item text via --text "<ctrl_c>" or --file <path>.')


def try_fast_trade(argv: list[str]) -> int | None:
    """Fast stdlib dispatch for `poe2 trade parse ... --json`.

    Returns an integer exit code (`0` or `1`) when handled, or `None` to fall back
    to the full Typer CLI.
    """
    if not argv:
        return None

    from poe2brain.cli._fast_common import (
        _emit_fast_error_raw,
        _emit_fast_json_raw,
        _extract_fast_controls_raw,
        _fast_preferred_lang,
    )

    parsed_ctrl = _extract_fast_controls_raw(argv)
    if parsed_ctrl is None:
        return None
    compact, full, fields_raw, json_out, max_bytes, cleaned = parsed_ctrl

    if len(cleaned) < 2 or cleaned[0] != "trade" or cleaned[1] != "parse":
        return None

    if _fast_preferred_lang() != "en":
        return None

    rest = cleaned[2:]
    file_path: str | None = None
    text_arg: str | None = None
    positional: str | None = None
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
            continue
        if tok in ("--file", "-f"):
            if i + 1 >= n:
                return None
            file_path = rest[i + 1]
            i += 2
            continue
        if tok.startswith("--file="):
            file_path = tok.split("=", 1)[1]
            i += 1
            continue
        if tok in ("--text", "-t"):
            if i + 1 >= n:
                return None
            text_arg = rest[i + 1]
            i += 2
            continue
        if tok.startswith("--text="):
            text_arg = tok.split("=", 1)[1]
            i += 1
            continue
        if tok.startswith("-") and tok != "-":
            return None
        if positional is not None:
            return None
        positional = tok
        i += 1

    if not json_output:
        return None

    err_kw: dict[str, Any] = {
        "json_output": True,
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }
    default_hint = "Verify input parameters against 'poe2 wiki' or SKILL.md."

    try:
        raw_txt = _read_item_input_fast(
            file_path=file_path,
            text=text_arg,
            positional=positional,
        )
    except FileNotFoundError as exc:
        return _emit_fast_error_raw(
            error_code="POE2_FILE_NOT_FOUND",
            error_type="FileNotFoundError",
            message=str(exc),
            hint=default_hint,
            **err_kw,
        )
    except ValueError as exc:
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_INPUT",
            error_type="ValueError",
            message=str(exc),
            hint=default_hint,
            **err_kw,
        )
    except OSError:
        return None

    try:
        out = fast_parse_clipboard_item_dict(raw_txt)
        out["pob_item_text"] = fast_parsed_item_dict_to_pob2_text(out)
    except ValueError as exc:
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_INPUT",
            error_type="ValueError",
            message=str(exc),
            hint=default_hint,
            **err_kw,
        )
    except (FileNotFoundError, OSError):
        return None

    if not _emit_fast_json_raw(
        out,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0
