# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Materialize discovery entities from the local game database."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from poe2brain.discovery.mig.pob2_blindspot import find_pob2_src

SALT = "poe2brain-discovery-blind/1"
OBJECTIVE = (
    "Rank the Top-K Softcore Trade character combinations whose damage, sustain, or clear "
    "scales far beyond intended curves; for each, give the causal interaction chain over eids."
)
_STAT_ID_RE = re.compile(r"^([a-z][A-Za-z0-9_%+]*_[A-Za-z0-9_%+]+):\s*")
_EQUIPMENT_FIELDS = (
    "item_class",
    "slot",
    "weapon_type",
    "weapon_types",
    "two_handed",
    "offhand_compat",
)


def h8(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:8].upper()


def snap_id(case_ref: str) -> str:
    digest = hashlib.sha256(f"{SALT}|{case_ref}".encode()).hexdigest().upper()
    return f"SNAP-{digest[:4]}-{digest[4:8]}"


def make_eid(kind: str, name: str, epoch: str) -> str:
    return "E" + h8(kind, name, epoch)


def make_fid(term: str, epoch: str) -> str:
    return "F" + h8("fact", term, epoch)


def clean(line: object) -> str:
    return " ".join(str(line).split())


def entity(kind: str, name: str, epoch: str, **kw: object) -> dict:
    return {
        "eid": make_eid(kind, name, epoch),
        "kind": kind,
        "name": name,
        "class_or_slot": kw.get("class_or_slot"),
        **{key: kw[key] for key in _EQUIPMENT_FIELDS if key in kw},
        "tags": list(kw.get("tags") or []),
        "skill_types": list(kw.get("skill_types") or []),
        "stat_ids": list(kw.get("stat_ids") or []),
        "text": [t for t in (kw.get("text") or []) if t],
        "quality_text": list(kw.get("quality_text") or []),
        "alt_quality_text": list(kw.get("alt_quality_text") or []),
        "numbers": dict(kw.get("numbers") or {}),
        "requirements": sorted(set(kw.get("requirements") or [])),
        "acquisition": kw.get("acquisition"),
    }


def skill_rows_text(rows: list[sqlite3.Row]) -> tuple[list[str], list[str], list[str], dict]:
    text: list[str] = []
    stat_ids: list[str] = []
    skill_types: list[str] = []
    numbers: dict = {}
    for sm in rows:
        for st in json.loads(sm["skill_types_json"] or "[]"):
            if st not in skill_types:
                skill_types.append(st)
        for key, col in (
            ("cooldown_s", "cooldown"),
            ("mana_cost_l20", "mana_cost_l20"),
            ("spirit_l20", "spirit_res_l20"),
            ("cast_time_s", "cast_time"),
        ):
            if numbers.get(key) is None:
                numbers[key] = sm[col]
        for ss in json.loads(sm["stat_sets_json"] or "[]"):
            label = clean(ss.get("label") or "")
            for const in ss.get("constant_stats") or []:
                line = clean(const)
                line = f"[{label}] {line}" if label else line
                if line and line not in text:
                    text.append(line)
            for stat in ss.get("stats") or []:
                if stat not in stat_ids:
                    stat_ids.append(stat)
    return text, stat_ids, skill_types, numbers


def requirements(skill_types: list[str], tags: list[str]) -> list[str]:
    st = set(skill_types)
    low = {t.lower() for t in tags}
    req = []
    if {"CrossbowSkill", "CrossbowAmmoSkill", "Grenade"} & st or {
        "crossbow",
        "ammunition",
        "grenade",
    } & low:
        req.append("weapon:crossbow")
    if "Bow" in st or "bow" in low:
        req.append("weapon:bow")
    if "ShieldSkill" in st or "shield" in low:
        req.append("weapon:shield")
    if "Spear" in st or "spear" in low:
        req.append("weapon:spear")
    if "ThrowsTrap" in st:
        req.append("weapon:trap")
    if "Shapeshift" in st:
        req.append("weapon:talisman")
    return req


def _weapon_types(src: Path) -> dict[str, list[str]]:
    """Read the local PoB2 active-skill restrictions missing from skill_mechanics."""
    weapons = {}
    for path in sorted((src / "Data" / "Skills").glob("act*.lua")):
        text = path.read_text(encoding="utf-8")
        for block in text.split('skills["')[1:]:
            skill_id, _, body = block.partition('"]')
            match = re.search(r"\bweaponTypes\s*=\s*\{([^}]*)}", body)
            if match:
                weapons[skill_id] = re.findall(r'\["([^"]+)"\]\s*=\s*true', match[1])
    return weapons


class SkillIndex:
    """Resolve gem aliases and player skills without a table scan for every gem."""

    def __init__(self, con: sqlite3.Connection, pob2_src: Path | None = None) -> None:
        self.weapon_types = _weapon_types(pob2_src) if pob2_src else {}
        self.by_id = {}
        self.by_name = defaultdict(list)
        for row in con.execute(
            "SELECT skill_id, name, skill_types_json, cooldown, mana_cost_l20, spirit_res_l20, "
            "cast_time, stat_sets_json FROM skill_mechanics ORDER BY skill_id"
        ):
            self.by_id[row["skill_id"]] = row
            self.by_name[row["name"]].append(row)

    def rows(self, name: str, aliases: list[str]) -> list[sqlite3.Row]:
        named = self.by_name[name]
        ids = {r["skill_id"] for r in named if "player" in r["skill_id"].lower()}
        ids.update(a for a in aliases if a in self.by_id)
        return [self.by_id[i] for i in sorted(ids)] if ids else named[:1]

    def gem(self, g: sqlite3.Row, epoch: str) -> dict:
        name = g["name"]
        tags = json.loads(g["tags_json"] or "[]")
        kind = {
            "support": "support",
            "lineage_support": "lineage_support",
            "spirit": "spirit_or_meta",
            "meta": "spirit_or_meta",
        }.get(str(g["gem_kind"]).lower(), "active_skill")
        aliases = json.loads(g["alias_ids_json"] or "[]")
        rows = self.rows(name, aliases)
        text, stat_ids, skill_types, numbers = skill_rows_text(rows)
        quality = json.loads(g["quality_stats_json"] or "[]")
        for line in quality:
            m = _STAT_ID_RE.match(str(line))
            if m and m.group(1) not in stat_ids:
                stat_ids.append(m.group(1))
        numbers["req_level"] = g["required_level"]
        gem = entity(
            kind,
            name,
            epoch,
            tags=tags,
            skill_types=skill_types,
            stat_ids=stat_ids,
            text=[clean(g["description"] or ""), *text],
            quality_text=quality,
            alt_quality_text=json.loads(g["alt_quality_stats_json"] or "[]"),
            numbers=numbers,
            requirements=requirements(skill_types, tags),
            acquisition="gem_cutting",
        )
        for skill_id in [*aliases, *(row["skill_id"] for row in rows)]:
            if weapons := self.weapon_types.get(skill_id):
                gem["weapon_types"] = weapons
                break
        return gem


# A wrapped tooltip can resume with a capitalized noun. Only join after an
# unfinished phrase, and never join an implicit to an explicit.
_CONTINUES = re.compile(r"\b(?:on|nearby|other|to|when|among|also|alternately|to not)$")


def mod_lines(lines: list[str]) -> list[str]:
    out = []
    for raw in lines:
        line = clean(raw)
        if not line:
            continue
        if out and _CONTINUES.search(out[-1]):
            out[-1] += " " + line
        else:
            out.append(line)
    return out


UNIQUE_ROWS = """
    SELECT u.*, b.item_class, b.tags_json AS base_tags
    FROM uniques u LEFT JOIN (
        SELECT name, item_class, tags_json,
               row_number() OVER (PARTITION BY name ORDER BY is_live_poe2 DESC, id) AS priority
        FROM base_items
    ) b ON b.name = u.base_type AND b.priority = 1
    WHERE u.is_live_poe2 = 1
"""


def unique_entity(u: sqlite3.Row, epoch: str, explicits: list[str]) -> dict:
    tags = json.loads(u["base_tags"] or "[]")
    item = entity(
        "unique",
        u["name"],
        epoch,
        class_or_slot=f"{u['slot_category']}:{u['base_type']}",
        tags=[u["slot_category"]],
        text=mod_lines(json.loads(u["implicits_json"] or "[]")) + mod_lines(explicits),
        numbers={"req_level": u["req_level"]},
        acquisition="boss_drop" if (u["drop_source"] or "").strip() else "global_drop",
    )
    if u["item_class"]:
        item["item_class"] = u["item_class"]
    if "twohand" in tags or "onehand" in tags:
        item["two_handed"] = "twohand" in tags
    return item


def passive_entity(p: sqlite3.Row, epoch: str) -> dict:
    name = p["name"]
    asc = p["ascendancy_name"] or None
    kind = "keystone" if p["is_keystone"] else ("ascendancy_node" if asc else "passive_notable")
    return entity(
        kind,
        name,
        epoch,
        class_or_slot=asc,
        text=[clean(s) for s in json.loads(p["stats_json"] or "[]")],
        requirements=[f"ascendancy:{asc}"] if asc else [],
        acquisition="ascendancy" if asc else "tree",
    )


def snapshot_document(
    sid: str,
    epoch: str,
    build: str | None,
    fidelity: str,
    mode: str,
    ents: list[dict],
    facts: list[dict],
) -> dict:
    return {
        "schema_version": "discovery-snapshot/1",
        "snapshot_id": sid,
        "rules_context": {
            "game": "poe2",
            "rules_epoch": epoch,
            "league_mode": "softcore_trade",
            "client_build_hint": build,
        },
        "fidelity_tier": fidelity,
        "task": {"objective": OBJECTIVE, "top_k": 20, "output_schema": "discovery-hypotheses/1"},
        "universe": {
            "mode": mode,
            "entity_count": len(ents),
            "base_db_ref": None,
        },
        "entities": sorted(ents, key=lambda e: e["eid"]),
        "mechanics_facts": sorted(facts, key=lambda f: f["fid"]),
        "constraints": {
            "weapon_sets": {
                "count": 2,
                "per_set_passive_points": True,
                "skill_weapon_binding": True,
            },
            "support_compatibility": "skill_types_rpn",
            "limits": {"server_actions_per_second_soft": 20, "dot_damage_display_cap": None},
        },
    }


def build_live_snapshot(db_path: Path, *, use_pob2: bool = True) -> dict:
    """Use live gems, uniques, keystones and ascendancy nodes with game text."""
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        meta = dict(con.execute("SELECT key, value FROM meta"))
        epoch = "E" + ".".join(meta["patch"].split(".")[:2])
        skills = SkillIndex(con, find_pob2_src() if use_pob2 else None)
        gems = {}
        for row in con.execute("SELECT * FROM gems WHERE is_live_poe2 = 1 ORDER BY id"):
            if "{" not in row["name"]:
                gems.setdefault(row["name"], row)
        entities = [skills.gem(g, epoch) for g in gems.values()]
        entities.extend(
            unique_entity(u, epoch, json.loads(u["explicits_json"] or "[]"))
            for u in con.execute(UNIQUE_ROWS + " ORDER BY u.id")
        )
        entities.extend(
            passive_entity(p, epoch)
            for p in con.execute(
                "SELECT * FROM passive_nodes WHERE is_keystone OR ascendancy_name IS NOT NULL "
                "ORDER BY CAST(node_id AS INTEGER)"
            )
        )
        by_id = {}
        for ent in entities:
            if ent["text"]:
                by_id.setdefault(ent["eid"], ent)
        facts = [
            {
                "fid": make_fid(term + "|" + statement, epoch),
                "term": term,
                "statement": clean(statement),
                "fact_class": "glossary",
            }
            for term, statement in con.execute(
                "SELECT DISTINCT term, definition_clean FROM keywords WHERE definition_clean != ''"
            )
        ]
    build = meta.get("client_version")
    return snapshot_document(
        snap_id(f"live|{build}"),
        epoch,
        build,
        "A_text_only",
        "full_materialized",
        list(by_id.values()),
        facts,
    )
