# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Companion and spectre search, boss encounters, and drops."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.uniques import (
    _UNIQUE_DROP_SOURCE_OVERRIDES,
    _resolve_unique_drop_meta,
)
from poe2brain.knowledge.mechanics import FTS_STOPWORDS, _clean_unique_lines, extract_query_tokens
from poe2brain.knowledge.zh_aliases import translate_zh_query
from poe2brain.models.knowledge import (
    BossCatalogReport,
    BossDropItem,
    BossDropTable,
    CompanionSearchReport,
    CompanionSummary,
)


def _row_to_companion(row: sqlite3.Row) -> CompanionSummary:
    cat = str(row["monster_category"] or "")
    return CompanionSummary(
        id=str(row["id"]),
        name=str(row["name"]),
        monster_category=cat,
        is_tameable_beast=(cat.lower() == "beast"),
        spectre_spirit=int(row["spectre_spirit"]) if row["spectre_spirit"] is not None else None,
        companion_spirit_pct=(
            float(row["companion_spirit_pct"])
            if row["companion_spirit_pct"] is not None
            else None
        ),
        life_mult=float(row["life_mult"] or 1.0),
        damage_mult=float(row["damage_mult"] or 1.0),
        attack_time=float(row["attack_time"] or 1.5),
        move_speed=int(row["move_speed"] or 0),
        resists=json.loads(row["resists_json"]) if row["resists_json"] else {},
        spawn_locations=json.loads(row["spawn_locations_json"])
        if row["spawn_locations_json"]
        else [],
        monster_tags=json.loads(row["monster_tags_json"]) if row["monster_tags_json"] else [],
        skills=json.loads(row["skills_json"]) if row["skills_json"] else [],
    )


def inspect_companion(
    db: GamedataDB,
    query: str | None = None,
    *,
    tameable: bool = False,
    category: str | None = None,
    max_spirit: int | None = None,
    max_spirit_pct: float | None = None,
    limit: int = 15,
) -> CompanionSearchReport:
    """Search PoE2 Spectres & Tame Beast companions from verified SQLite gamedata."""
    total_row = db.query_one("SELECT COUNT(*) AS c FROM spectres")
    beasts_row = db.query_one(
        "SELECT COUNT(*) AS c FROM spectres WHERE lower(monster_category) = 'beast'"
    )
    total_catalog = int(total_row["c"]) if total_row is not None else 0
    total_beasts = int(beasts_row["c"]) if beasts_row is not None else 0

    clean_q = translate_zh_query(query.strip()) if (query and query.strip()) else None
    clean_cat = category.strip() if (category and category.strip()) else None

    if limit <= 0:
        return CompanionSearchReport(
            patch=POE2_PATCH,
            query=clean_q,
            tameable_only=tameable,
            category=clean_cat,
            total_catalog=total_catalog,
            total_tameable_beasts=total_beasts,
            matched_count=0,
            count=0,
            companions=[],
        )

    where_clauses: list[str] = []
    params: list[Any] = []
    if tameable:
        where_clauses.append("lower(monster_category) = 'beast'")
    elif clean_cat:
        where_clauses.append("lower(monster_category) = lower(?)")
        params.append(clean_cat)
    if max_spirit is not None:
        where_clauses.append("spectre_spirit IS NOT NULL AND spectre_spirit <= ?")
        params.append(int(max_spirit))
    if max_spirit_pct is not None:
        where_clauses.append("companion_spirit_pct IS NOT NULL AND companion_spirit_pct <= ?")
        params.append(float(max_spirit_pct))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = db.query_all(f"SELECT * FROM spectres {where_sql}", params)

    scored: list[tuple[float, CompanionSummary]] = []
    if clean_q:
        q_low = clean_q.lower()
        q_tokens = [
            t.lower() for t in extract_query_tokens(clean_q) if t.lower() not in FTS_STOPWORDS
        ]
        if not q_tokens:
            q_tokens = [q_low]
        for r in rows:
            name_low = str(r["name"] or "").lower()
            cat_low = str(r["monster_category"] or "").lower()
            loc_low = str(r["spawn_locations_json"] or "").lower()
            tags_low = str(r["monster_tags_json"] or "").lower()
            skills_low = str(r["skills_json"] or "").lower()
            id_low = str(r["id"] or "").lower()
            hay = f"{name_low} {cat_low} {loc_low} {tags_low} {skills_low} {id_low}"
            if not all(tok in hay for tok in q_tokens):
                continue
            pts = 0.0
            if name_low == q_low:
                pts += 100.0
            elif name_low.startswith(q_low):
                pts += 65.0
            elif q_low in name_low:
                pts += 45.0
            if all(tok in name_low for tok in q_tokens):
                pts += 30.0
            if any(tok in loc_low for tok in q_tokens):
                pts += 18.0
            if any(tok in tags_low or tok in skills_low for tok in q_tokens):
                pts += 12.0
            comp = _row_to_companion(r)
            if comp.spawn_locations:
                pts += 5.0
            pts += comp.damage_mult * 2.0 + comp.life_mult
            scored.append((pts, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                -(1 if x[1].spawn_locations else 0),
                x[1].companion_spirit_pct or 999.0,
                x[1].name,
            )
        )
    else:
        for r in rows:
            comp = _row_to_companion(r)
            # Prioritize monsters with known spawn locations, then strong damage/life & efficiency
            has_spawn = 1.0 if comp.spawn_locations else 0.0
            score = has_spawn * 100.0 + comp.damage_mult * 10.0 + comp.life_mult * 4.0
            scored.append((score, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                x[1].companion_spirit_pct or 999.0,
                x[1].spectre_spirit or 999,
                x[1].name,
            )
        )

    matched_count = len(scored)
    top_companions = [comp for _sc, comp in scored[:limit]]

    tame_row = db.query_one(
        "SELECT description FROM gems "
        "WHERE lower(name) = 'tame beast' AND description IS NOT NULL LIMIT 1"
    )
    tame_rule = (
        str(tame_row["description"])
        if tame_row is not None and tame_row["description"]
        else CompanionSearchReport.model_fields["tame_beast_rule"].default
    )

    return CompanionSearchReport(
        patch=POE2_PATCH,
        query=clean_q,
        tameable_only=tameable,
        category=clean_cat,
        total_catalog=total_catalog,
        total_tameable_beasts=total_beasts,
        matched_count=matched_count,
        count=len(top_companions),
        companions=top_companions,
        tame_beast_rule=tame_rule,
    )


_PINNACLE_BOSS_SPECS: tuple[dict[str, Any], ...] = (
    {
        "boss_key": "arbiter_of_ash",
        "name": "Arbiter of Ash",
        "encounter": "The Burning Monolith",
        "mechanic": "Atlas Citadel Pinnacle",
        "entry_item": "Faded + Ancient + Weathered Crisis Fragments (1 of each)",
        "source_like": "%arbiter of ash%",
        "aliases": ("arbiter", "arbiter of ash", "burning monolith", "monolith", "citadel"),
        "notes": [
            "Drop table scales with Atlas Pinnacle Difficulty (T0-T4); "
            "Prism of Belief & Sacred Flame unlock at higher difficulties.",
            "High Movement Speed (>=30%) is mandatory to reach Flame Corridor safe zones.",
        ],
    },
    {
        "boss_key": "xesht",
        "name": "Xesht, We That Are One",
        "encounter": "Twisted Domain",
        "mechanic": "Breach",
        "entry_item": "Breachstone (300 Breach Splinters)",
        "source_like": "%xesht%",
        "aliases": ("xesht", "xesht, we that are one", "twisted domain", "breach", "breachstone"),
        "notes": [
            "Drops Hand of Wisdom and Action (Spiral Wraps), Controlled Metamorphosis, "
            "Skin of the Loyal, Choir of the Storm, The Pandemonius, Xoph's Blood, Beyond Reach.",
            "Hands slam deals heavy Physical + Chaos/Lightning damage; cap Chaos Res.",
        ],
    },
    {
        "boss_key": "king_in_the_mists",
        "name": "The King in the Mists",
        "encounter": "Crux of Nothingness",
        "mechanic": "Ritual",
        "entry_item": "An Audience with the King",
        "source_like": "%king in the mists%",
        "aliases": (
            "king in the mists",
            "the king in the mists",
            "king",
            "crux",
            "crux of nothingness",
            "ritual",
        ),
        "notes": [
            "Drops Ingenuity (Utility Belt), From Nothing (Diamond), Pragmatism, "
            "and The Burden of Shadows.",
            "Respect red/purple wisp dance debuff (stand still vs keep moving).",
        ],
    },
    {
        "boss_key": "olroth",
        "name": "Olroth, Origin of the Fall",
        "encounter": "Expedition Logbook (Knights of the Sun)",
        "mechanic": "Expedition",
        "entry_item": "Expedition Logbook (Area Level 79+, Olroth boss node)",
        "source_like": "%olroth%",
        "aliases": ("olroth", "olroth, origin of the fall", "expedition", "logbook"),
        "notes": [
            "Drops Olroth's Resolve (Ultimate Life Flask), Svalinn, Heroic Tragedy, "
            "Keeper of the Arc, and Olrovasara.",
            "Never detonate 'Immune to <your damage type>' or 'Monsters cannot be Crit' remnants.",
        ],
    },
    {
        "boss_key": "zarokh",
        "name": "Zarokh, the Temporal",
        "encounter": "Trial of the Sekhemas (Floor 4)",
        "mechanic": "Trial of the Sekhemas",
        "entry_item": "Djinn Barya (4-Trial, Area Level 75+)",
        "source_like": "%zarokh%",
        "aliases": ("zarokh", "zarokh, the temporal", "sekhema", "sekhemas", "sanctum"),
        "notes": [
            "Temporalis requires The Last Flame Incense Relic (No-Hit / 1 Max Honour run).",
            "Against the Darkness requires The Desperate Alliance Vase Relic.",
            "Cap Honour Resistance at 75% and stack >=30% Movement Speed for Hourglass phase.",
        ],
    },
    {
        "boss_key": "trialmaster",
        "name": "The Trialmaster",
        "encounter": "The Trial of Chaos (Room 10 Pinnacle)",
        "mechanic": "Ultimatum / Trial of Chaos",
        "entry_item": "Deadly Fate + Victorious Fate + Cowardly Fate (10-Wave Inscribed Ultimatum)",
        "source_like": "%trialmaster%",
        "aliases": (
            "trialmaster",
            "the trialmaster",
            "trial of chaos",
            "ultimatum",
            "chaos trial",
        ),
        "notes": [
            "Drops The Adorned, Mahuxotl's Machination, Hateforge, Glimpse of Chaos, "
            "and Zerphi's Genesis.",
            "Requires all 3 Fate fragments farmed from 10-room Trial of Chaos runs.",
        ],
    },
    {
        "boss_key": "kosis",
        "name": "Kosis, The Revelation",
        "encounter": "Simulacrum (Waves 1-15)",
        "mechanic": "Delirium",
        "entry_item": "Simulacrum (300 Simulacrum Splinters)",
        "source_like": "%kosis%",
        "aliases": ("kosis", "simulacrum", "delirium", "omniphobia"),
        "notes": [
            "Drops Megalomaniac (Diamond), Melting Maelstrom, Perfidy, Assailum, "
            "and Collapsing Horizon.",
        ],
    },
    {
        "boss_key": "atziri_vault",
        "name": "Atziri's Vault",
        "encounter": "Vaal Temple",
        "mechanic": "Vaal Temple",
        "entry_item": "Vaal Temple Encounter",
        "source_like": "%atziri%",
        "aliases": ("atziri", "atziri's vault", "vaal temple"),
        "notes": [
            "Drops Flesh Crucible, Atziri's Splendour, Atziri's Step, Atziri's Rule, "
            "Atziri's Contempt, and Drillneck.",
        ],
    },
)


def inspect_boss(db: GamedataDB, name: str | None = None) -> BossCatalogReport:
    """Return complete PoE2 pinnacle boss drop tables hydrated from SQLite `uniques`."""
    clean_q = name.strip() if (name and name.strip()) else None
    q_low = clean_q.lower() if clean_q else None

    if q_low:
        matched_specs = [
            spec
            for spec in _PINNACLE_BOSS_SPECS
            if q_low == spec["boss_key"]
            or q_low == spec["name"].lower()
            or any(q_low == a or q_low in a or a in q_low for a in spec["aliases"])
            or q_low in spec["name"].lower()
            or q_low in spec["encounter"].lower()
        ]
        if not matched_specs:
            available = ", ".join(s["name"] for s in _PINNACLE_BOSS_SPECS)
            raise LookupError(
                f"No PoE2 {POE2_PATCH} pinnacle boss found matching '{clean_q}'. "
                f"Available bosses: {available}."
            )
    else:
        matched_specs = list(_PINNACLE_BOSS_SPECS)

    cols = {str(r["name"]) for r in db.query_all("PRAGMA table_info(uniques)")}
    has_drop_src = "drop_source" in cols

    bosses: list[BossDropTable] = []
    for spec in matched_specs:
        if has_drop_src:
            u_rows = db.query_all(
                """
                SELECT name, base_type, slot_category, explicits_json, drop_source
                FROM uniques
                WHERE lower(COALESCE(drop_source, '')) LIKE ?
                ORDER BY name ASC
                """,
                (spec["source_like"],),
            )
        else:
            u_rows = []

        drops: list[BossDropItem] = []
        seen_names: set[str] = set()
        for ur in u_rows:
            uname = str(ur["name"])
            if uname.lower() in seen_names:
                continue
            seen_names.add(uname.lower())
            base_t = str(ur["base_type"])
            slot_c = str(ur["slot_category"])
            raw_src = str(ur["drop_source"]) if ur["drop_source"] else f"Drops from {spec['name']}"
            drop_src, is_ch = _resolve_unique_drop_meta(uname, base_t, slot_c, raw_src)
            override = _UNIQUE_DROP_SOURCE_OVERRIDES.get(uname.lower())
            special_cond = override[2] if override else None
            exps, _ = _clean_unique_lines(json.loads(ur["explicits_json"] or "[]"))
            drops.append(
                BossDropItem(
                    name=uname,
                    base_type=base_t,
                    slot_category=slot_c,
                    drop_source=drop_src,
                    is_chanceable=is_ch,
                    special_condition=special_cond,
                    key_mods=exps[:4],
                )
            )

        bosses.append(
            BossDropTable(
                boss_key=str(spec["boss_key"]),
                name=str(spec["name"]),
                encounter=str(spec["encounter"]),
                mechanic=str(spec["mechanic"]),
                entry_item=str(spec["entry_item"]),
                drop_count=len(drops),
                drops=drops,
                notes=list(spec["notes"]),
            )
        )

    return BossCatalogReport(
        patch=POE2_PATCH,
        query=clean_q,
        boss_count=len(bosses),
        bosses=bosses,
    )
