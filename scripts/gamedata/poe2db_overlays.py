# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Versioned PoE2DB 1.0 overlays for live uniques with blank explicits and Act 5 spectres.

`--refresh-poe2db-overlays` fetches verbatim `poe2db.tw/us/` item and monster pages and rewrites
the tracked JSON overlays under `data/overlays/`. Every regular sync applies those JSON files
offline, so rebuilds and CI stay deterministic without network access.

- `unique_mods_1_0.json`: `UniquePopup` base type, requirement level, implicit and explicit lines
  (hidden `secondary` stat ids dropped, `<br>` split into separate lines like PoB2 uniques).
- `spectres_1_0.json`: `MonsterVarieties` flagged Spectre that spawn in an Act 5 campaign area,
  with Spectre / Tame Beast reservation and the page's PoB2 `Spectres.lua` block.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any

from .conquerors_parsers import _GRANT_SKILL_RE, _Node, _norm_text, _SimpleDOMParser

POE2DB_US_BASE_URL = "https://poe2db.tw/us/"
UNIQUE_MODS_OVERLAY = Path("overlays") / "unique_mods_1_0.json"
SPECTRES_OVERLAY = Path("overlays") / "spectres_1_0.json"
UNIQUE_MOD_SOURCE = "poe2db_overlay"
# Upstream fallbacks (`:1_0_dat` direct-client rows, EE2/RePoE and preview `Unknown Base`).
PLACEHOLDER_BASES = frozenset({"Unknown Base"})
UNIQUE_MOD_SOURCES_DDL = (
    "CREATE TABLE IF NOT EXISTS unique_mod_sources ("
    "unique_id TEXT PRIMARY KEY, mod_source TEXT NOT NULL, source_url TEXT NOT NULL)"
)

_RANGE_RE = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*\)")
_PLUS_RE = re.compile(r"\+\s+(?=[\d(])")
_LEVEL_RE = re.compile(r"\bLevel\s+(\d+)\b")
_TAB_RE = re.compile(r'<span data-tabname="([^"]*)" data-category="MonsterVarieties">')
_CATEGORY_RE = re.compile(r'alt="Category\w+"[^>]*/?>\s*([^<]+)<')
_SPECTRE_FLAG_RE = re.compile(r"<th>Spectre<td><span class='fa-solid fa-check'>")
_AREA_ROW_RE = re.compile(r"<tr><th>Area<td>(.*?)<tr>", re.S)
_TAGS_ROW_RE = re.compile(r"<tr><th>Tags<td>(.*?)<tr>", re.S)
_ANCHOR_TEXT_RE = re.compile(r"<a [^>]*>([^<]+)</a>")
_ITALIC_RE = re.compile(r"<i>([^<]+)</i>")
_RESERVATION_RE = re.compile(
    r'data-bs-title="(Spectre|Tame Beast)">Reservation</div><div>([\d.]+)%?</div>'
)
_LUA_MINION_RE = re.compile(r'minions\["([^"]+)"\] = \{(.*?)\n\}', re.S)
_MONSTER_TABLE_RE = re.compile(r'<a [^>]*class="MonsterVarieties"[^>]*href="(/us/[^"]+)"')


def poe2db_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9\- ]", "", name).strip().replace(" ", "_")


def fetch_poe2db_page(slug: str, *, timeout: float = 25.0, pause: float = 0.7) -> str:
    url = urllib.parse.urljoin(POE2DB_US_BASE_URL, slug.lstrip("/").removeprefix("us/"))
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; poe2brain-sync/1.0)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    time.sleep(pause)
    return body


def _parse_dom(html: str) -> _Node:
    parser = _SimpleDOMParser()
    parser.feed(html)
    return parser.root


def _norm_mod(text: str) -> str:
    return _PLUS_RE.sub("+", _RANGE_RE.sub(r"(\1-\2)", _norm_text(text)))


def _mod_lines(node: _Node) -> list[str]:
    lines: list[list[str]] = [[]]

    def _walk(n: _Node | str) -> None:
        if isinstance(n, str):
            lines[-1].append(n)
        elif n.tag == "br":
            lines.append([])
        elif "secondary" not in n.classes:
            for ch in n.children:
                _walk(ch)

    _walk(node)
    return [line for parts in lines if (line := _norm_mod(" ".join(parts)))]


def parse_unique_popup(html: str, name: str) -> dict[str, Any] | None:
    """Parse the first `UniquePopup` titled `name` from a PoE2DB item page."""
    for pop in _parse_dom(html).find_all_class("UniquePopup"):
        titles = [n.text() for n in pop.find_all_class("itemName")]
        if not titles or titles[0].lower() != name.lower():
            continue
        req_level = None
        for req in pop.find_all_class("requirements"):
            if m := _LEVEL_RE.search(req.text()):
                req_level = int(m.group(1))
                break
        implicits = [ln for n in pop.find_all_class("implicitMod") for ln in _mod_lines(n)]
        explicits = [ln for n in pop.find_all_class("explicitMod") for ln in _mod_lines(n)]
        granted = [
            {"name": m.group("name"), "level": int(m.group("lvl")) if m.group("lvl") else None}
            for line in (*implicits, *explicits)
            if (m := _GRANT_SKILL_RE.match(line))
        ]
        return {
            "base_type": titles[1] if len(titles) > 1 and titles[1] else None,
            "req_level": req_level,
            "implicits": implicits,
            "explicits": explicits,
            "granted_skills": granted,
        }
    return None


def build_unique_mods_overlay(
    names: Iterable[str],
    fetch: Callable[[str], str] = fetch_poe2db_page,
    *,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prev_entries = (previous or {}).get("uniques") or {}
    prev_notes = {k: v.get("note") for k, v in prev_entries.items()}
    uniques: dict[str, Any] = {}
    for name in sorted(set(names)):
        slug = poe2db_slug(name)
        parsed = parse_unique_popup(fetch(slug), name)
        if parsed is None:
            if name not in prev_entries:
                raise ValueError(f"No UniquePopup titled {name!r} on {POE2DB_US_BASE_URL}{slug}")
            uniques[name] = prev_entries[name]
            continue
        entry = {"source_url": POE2DB_US_BASE_URL + slug, **parsed}
        if not parsed["explicits"]:
            entry["note"] = prev_notes.get(name) or "PoE2DB publishes no explicit modifiers."
        uniques[name] = entry
    return {
        "schema_version": 1,
        "patch": "1.0.0",
        "source": "poe2db.tw/us UniquePopup",
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "uniques": uniques,
    }


def parse_spectre_varieties(html: str, act_by_area: dict[str, int]) -> list[dict[str, Any]]:
    """Parse Spectre-flagged `MonsterVarieties` sections from a PoE2DB monster page."""
    out: list[dict[str, Any]] = []
    tabs = list(_TAB_RE.finditer(html))
    for idx, tab in enumerate(tabs):
        head = html[tabs[idx - 1].end() if idx else 0 : tab.start()]
        body = html[tab.end() : tabs[idx + 1].start() if idx + 1 < len(tabs) else len(html)]
        lua = _LUA_MINION_RE.search(unescape(body))
        reservation = dict(_RESERVATION_RE.findall(body))
        if not (_SPECTRE_FLAG_RE.search(body) and lua and "Spectre" in reservation):
            continue
        lua_body = lua.group(2)

        def _num(key: str, src: str = lua_body) -> float | None:
            m = re.search(rf"\n\s*{key}\s*=\s*(-?[0-9.]+)", src)
            return float(m.group(1)) if m else None

        name_m = re.search(r'\n\s*name\s*=\s*"([^"]+)"', lua_body)
        skills_m = re.search(r"\n\s*skillList\s*=\s*\{(.*?)\n\s*\},", lua_body, re.S)
        area_m = _AREA_ROW_RE.search(body)
        tags_m = _TAGS_ROW_RE.search(body)
        areas = [unescape(a) for a in _ANCHOR_TEXT_RE.findall(area_m.group(1))] if area_m else []
        categories = _CATEGORY_RE.findall(head)
        out.append(
            {
                "id": lua.group(1),
                "name": name_m.group(1) if name_m else unescape(tab.group(1)).split(" <")[0],
                "monster_category": categories[-1].strip() if categories else "Monster",
                "spectre_spirit": int(float(reservation["Spectre"])),
                "companion_spirit_pct": (
                    float(reservation["Tame Beast"]) if "Tame Beast" in reservation else None
                ),
                "life_mult": _num("life") or 1.0,
                "damage_mult": _num("damage") or 1.0,
                "attack_time": _num("attackTime") or 1.0,
                "move_speed": int(_num("baseMovementSpeed") or 0),
                "resists": {
                    el: int(_num(f"{el}Resist") or 0)
                    for el in ("fire", "cold", "lightning", "chaos")
                },
                "spawn_locations": [
                    f"{a} (Act {act_by_area[a]})" if a in act_by_area else a for a in areas
                ],
                "monster_tags": [unescape(t) for t in _ITALIC_RE.findall(tags_m.group(1))]
                if tags_m
                else [],
                "skills": re.findall(r'"([^"]+)"', skills_m.group(1)) if skills_m else [],
            }
        )
    return out


def build_spectres_overlay(
    act5_areas: Iterable[str],
    act_by_area: dict[str, int],
    fetch: Callable[[str], str] = fetch_poe2db_page,
) -> dict[str, Any]:
    act5 = sorted(set(act5_areas))
    act5_locs = {f"{a} (Act 5)" for a in act5}
    monster_slugs: dict[str, None] = {}
    for area in act5:
        page = fetch(poe2db_slug(area))
        for href in _MONSTER_TABLE_RE.findall(page):
            monster_slugs.setdefault(href.removeprefix("/us/"), None)
    if not monster_slugs:
        raise ValueError("No monster links on PoE2DB Act 5 area pages; kept the spectre overlay.")
    spectres: dict[str, Any] = {}
    for slug in sorted(monster_slugs):
        page = fetch(slug)
        if not _TAB_RE.search(page):
            raise ValueError(f"No MonsterVarieties on {POE2DB_US_BASE_URL}{slug}; kept overlay.")
        for row in parse_spectre_varieties(page, act_by_area):
            if act5_locs.intersection(row["spawn_locations"]):
                spectres.setdefault(row["id"], {"source_url": POE2DB_US_BASE_URL + slug, **row})
    return {
        "schema_version": 1,
        "patch": "1.0.0",
        "source": "poe2db.tw/us MonsterVarieties (Act 5 campaign areas)",
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "spectres": dict(sorted(spectres.items())),
    }


def load_overlay(bundled_dir: Path, rel: Path) -> dict[str, Any] | None:
    path = bundled_dir / rel
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def write_overlay(bundled_dir: Path, rel: Path, payload: dict[str, Any]) -> None:
    path = bundled_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def blank_live_unique_names(cur: sqlite3.Cursor) -> list[str]:
    return [
        r[0]
        for r in cur.execute(
            "SELECT DISTINCT name FROM uniques WHERE is_live_poe2 = 1 AND "
            "(explicits_json IS NULL OR TRIM(explicits_json) IN ('', '[]')) ORDER BY name"
        )
    ]


def apply_unique_mods_overlay(
    cur: sqlite3.Cursor,
    overlay: dict[str, Any] | None,
    unique_body: Callable[..., str],
) -> int:
    """Fill blank live uniques (or rows this overlay owns) and record `unique_mod_sources`."""
    cur.execute(UNIQUE_MOD_SOURCES_DDL)
    if not overlay:
        return 0
    owned = {
        r[0] for r in cur.execute(
            "SELECT unique_id FROM unique_mod_sources WHERE mod_source=?", (UNIQUE_MOD_SOURCE,)
        )
    }
    applied = 0
    for name, entry in overlay["uniques"].items():
        rows = cur.execute(
            "SELECT id, base_type, slot_category, req_level, implicits_json, explicits_json, "
            "drop_source FROM uniques WHERE name = ? AND is_live_poe2 = 1",
            (name,),
        ).fetchall()
        for uid, base, category, req_level, implicits_raw, explicits_raw, source in rows:
            if uid not in owned and json.loads(explicits_raw or "[]"):
                continue
            implicits = entry["implicits"] or json.loads(implicits_raw or "[]")
            explicits = entry["explicits"]
            placeholder_base = (
                uid.endswith(":1_0_dat") or base in PLACEHOLDER_BASES
            ) and entry["base_type"]
            base_type = entry["base_type"] if placeholder_base else base
            cur.execute(
                "UPDATE uniques SET base_type = ?, req_level = ?, implicits_json = ?, "
                "explicits_json = ? WHERE id = ?",
                (
                    base_type,
                    req_level if req_level is not None else entry["req_level"],
                    json.dumps(implicits, ensure_ascii=False),
                    json.dumps(explicits, ensure_ascii=False),
                    uid,
                ),
            )
            cur.execute(
                "UPDATE knowledge_fts SET body = ? WHERE doc_type = 'unique' AND doc_id = ?",
                (unique_body(name, base_type, category, implicits, explicits, source), uid),
            )
            cur.execute(
                "INSERT OR REPLACE INTO unique_mod_sources VALUES (?, ?, ?)",
                (uid, UNIQUE_MOD_SOURCE, entry["source_url"]),
            )
            applied += bool(explicits)
    return applied


def _spectre_body(name: str, category: str, spirit: Any, pct: Any, locs: list[str]) -> str:
    return (
        f"{name} ({category}): Spectre Spirit={spirit}, Companion={pct}%, "
        f"spawns={', '.join(locs)}"
    )


def apply_spectres_overlay(
    cur: sqlite3.Cursor,
    overlay: dict[str, Any] | None,
    zh_by_en_lower: dict[str, set[str]],
) -> tuple[int, int]:
    """Insert missing Act 5 spectres and merge Act 5 spawns / blank spirit into existing rows."""
    if not overlay:
        return 0, 0
    inserted = updated = 0
    for sid, sp in overlay["spectres"].items():
        row = cur.execute(
            "SELECT name, monster_category, spectre_spirit, companion_spirit_pct, "
            "spawn_locations_json FROM spectres WHERE id = ?",
            (sid,),
        ).fetchone()
        if row is None:
            name, category, spirit, pct = (
                sp["name"],
                sp["monster_category"],
                sp["spectre_spirit"],
                sp["companion_spirit_pct"],
            )
            locs = sp["spawn_locations"]
            cur.execute(
                "INSERT INTO spectres VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    name,
                    category,
                    spirit,
                    pct,
                    sp["life_mult"],
                    sp["damage_mult"],
                    sp["attack_time"],
                    sp["move_speed"],
                    json.dumps(sp["resists"], ensure_ascii=False),
                    json.dumps(locs, ensure_ascii=False),
                    json.dumps(sp["monster_tags"], ensure_ascii=False),
                    json.dumps(sp["skills"], ensure_ascii=False),
                ),
            )
            cur.execute(
                "INSERT INTO knowledge_fts VALUES ('spectre', ?, ?, ?, ?)",
                (sid, name, category, _spectre_body(name, category, spirit, pct, locs)),
            )
            cur.execute(
                "INSERT INTO knowledge_cjk_fts VALUES ('spectre', ?, ?, ?, ?)",
                (sid, name, " ".join(sorted(zh_by_en_lower.get(name.lower(), ()))), category),
            )
            inserted += 1
            continue
        name, category, spirit, pct, locs_raw = row
        prev_locs = json.loads(locs_raw or "[]")
        locs = prev_locs + [
            loc for loc in sp["spawn_locations"] if loc.endswith("(Act 5)") and loc not in prev_locs
        ]
        new_spirit = spirit if spirit is not None else sp["spectre_spirit"]
        new_pct = pct if pct is not None else sp["companion_spirit_pct"]
        if (locs, new_spirit, new_pct) == (prev_locs, spirit, pct):
            continue
        cur.execute(
            "UPDATE spectres SET spectre_spirit = ?, companion_spirit_pct = ?, "
            "spawn_locations_json = ? WHERE id = ?",
            (new_spirit, new_pct, json.dumps(locs, ensure_ascii=False), sid),
        )
        cur.execute(
            "UPDATE knowledge_fts SET body = ? WHERE doc_type = 'spectre' AND doc_id = ?",
            (_spectre_body(name, category, new_spirit, new_pct, locs), sid),
        )
        updated += 1
    return inserted, updated
