# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PathOfBuilding-PoE2 Lua table parsers for Gems, Skills, Uniques, Essences, and Veiled mods."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from poe2brain.knowledge.meta_catalog import _SKIP_CONST_STATS
from poe2brain.knowledge.tree import extract_granted_skill_fields, parse_lua_skill_entries

SKILL_DAMAGE_BASE_EFFECTIVENESS: float = 3.885209


def _lua_round(val: float) -> int:
    """Match LuaJIT PoB2 `round(x)` (half-up for non-negative values)."""
    return int(math.floor(val + 0.5))


def compute_gem_stat_requirement(
    level_req: int | None,
    weight: int,
    *,
    is_support: bool = False,
) -> int:
    """Replicate PoB2 `calcLib.getGemStatRequirement(level, multi, isSupport)`."""
    if is_support or weight <= 0 or level_req is None or level_req <= 0:
        return 0
    raw = (5.0 + (level_req - 3) * 1.7) * ((weight / 100.0) ** 0.9)
    req = _lua_round(raw) + 4
    return 0 if req < 8 else req


GENERATED_UNIQUE_SPECS: list[tuple[str, str, str, list[str], list[str]]] = [
    (
        "Against the Darkness",
        "Time-Lost Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Radius: Small",
            "Source: Drops from Zarokh, the Temporal (Trial of the Sekhemas)",
            (
                "Small Passive Skills in Radius also grant 1 random mod "
                "(+Spirit, +Attributes, +% Extra Elemental Damage, +% Resistances)"
            ),
            "Notable Passive Skills in Radius also grant 1 random mod",
        ],
    ),
    (
        "From Nothing",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Radius: Small",
            "Source: Drops from The King in the Mists (Crux of Nothingness)",
            (
                "Passives in radius of a random Keystone can be Allocated "
                "without being connected to your tree"
            ),
            "Corrupted",
        ],
    ),
    (
        "Prism of Belief",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Arbiter of Ash (The Burning Monolith)",
            "+(1-3) to Level of all [Random Active Skill] Skills",
            "Corrupted",
        ],
    ),
    (
        "Megalomaniac",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Kosis, The Revelation (Simulacrum)",
            "Allocates 2 to 3 random Passive Tree Notables without connection",
            "Corrupted",
        ],
    ),
    (
        "Flesh Crucible",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "Source: Drops from Atziri's Vault (Vaal Temple)",
            "Grants a random Keystone Passive Skill and a Vivisection drawback modifier",
            "Corrupted",
        ],
    ),
    (
        "Grip of Kulemak",
        "Abyssal Signet",
        "ring",
        ["Inflict Abyssal Wasting on Hit"],
        [
            "League: Rise of the Abyssal",
            "Rolls 4 Abyssal Passage unique modifiers",
        ],
    ),
    (
        "Heart of the Well",
        "Diamond",
        "jewel",
        [],
        [
            "Limited to: 1",
            "League: Rise of the Abyssal",
            "Rolls 4 Desecrated unique modifiers",
        ],
    ),
    (
        "Loreweave",
        "Ornate Ringmail",
        "body",
        [],
        [
            "League: Runes of Aldur",
            (
                "Rolls large-range Physical Damage, Accuracy, Mana, Rarity, "
                "Gem Quality, Cast Speed, Max Resistances override, plus 3 random mods"
            ),
        ],
    ),
]


_POB_COLOR_TAG_RE = re.compile(
    r"\b(?:unique|normal|magic|rare|crafted|fractured|corrupted)\{([^}]*)\}"
)
_REQUIRES_LEVEL_RE = re.compile(r"^Requires\s+Level\s+(\d+)\b", re.IGNORECASE)
_SELECTED_VARIANT_RE = re.compile(r"^Selected(?:\s+Alt)?\s+Variant(?:\s+\w+)?\s*:\s*(\d+)")


def _clean_pob_source_text(raw: str) -> str:
    cleaned = _POB_COLOR_TAG_RE.sub(r"\1", raw)
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_pob_uniques(
    uniques_dir: Path,
    live_names: set[str],
    *,
    ee2_unique_icons: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> list[tuple]:
    rows: list[tuple] = []
    if not uniques_dir.exists():
        return rows
    block_re = re.compile(r"\[\[(.*?)\]\]", re.S)
    version_tag_re = re.compile(r"\{version:([0-9,]+)\}")
    variant_tag_re = re.compile(r"\{variant:([0-9,]+)\}")
    tags_prefix_re = re.compile(r"\{tags:[^}]+\}")
    icon_map = ee2_unique_icons or {}

    meta_header_prefixes = (
        "Variant:",
        "Version:",
        "Selected Version",
        "Source:",
        "League:",
        "Has Alt Variant",
        "Selected Variant",
        "Selected Alt Variant",
        "Allow Duplicate Variants",
    )

    seen_ids: set[str] = set()
    for lua_file in sorted(uniques_dir.rglob("*.lua")):
        if lua_file.name == "Generated.lua":
            continue
        slot_category = lua_file.stem
        content = lua_file.read_text(encoding="utf-8", errors="replace")
        for block in block_re.findall(content):
            lines = [
                ln.strip()
                for ln in block.strip().splitlines()
                if ln.strip() and not ln.strip().startswith("--")
            ]
            if len(lines) < 2:
                continue
            name = lines[0]

            versions = [
                line.split(":", 1)[1].strip() for line in lines if line.startswith("Version:")
            ]
            selected_version = next(
                (
                    int(m[1])
                    for line in lines
                    if (m := re.fullmatch(r"Selected Version:\s*(\d+)", line))
                ),
                None,
            )
            current = selected_version or (
                versions.index("Current") + 1 if "Current" in versions else len(versions)
            )
            variants: list[str] = []
            selected_variants: set[int] = set()
            source_parts: list[str] = []
            league_parts: list[str] = []
            has_alt_meta = False

            for ln in lines[1:]:
                if ln.startswith("Variant:"):
                    variants.append(ln.split(":", 1)[1].strip())
                elif ln.startswith("Source:"):
                    src_txt = _clean_pob_source_text(ln.split(":", 1)[1].strip())
                    if src_txt and src_txt not in source_parts:
                        source_parts.append(src_txt)
                elif ln.startswith("League:"):
                    lg_txt = _clean_pob_source_text(ln.split(":", 1)[1].strip())
                    if lg_txt and lg_txt not in league_parts:
                        league_parts.append(lg_txt)
                elif ln.startswith(("Has Alt Variant", "Allow Duplicate Variants")):
                    has_alt_meta = True
                else:
                    sm = _SELECTED_VARIANT_RE.match(ln)
                    if sm:
                        selected_variants.add(int(sm.group(1)))
                        has_alt_meta = True

            allowed_variants: set[int] | None = None
            if selected_variants:
                allowed_variants = selected_variants
            elif variants:
                current_idx: int | None = None
                for idx_v, v_label in enumerate(variants, start=1):
                    if v_label.lower() == "current":
                        current_idx = idx_v
                allowed_variants = {current_idx if current_idx is not None else len(variants)}

            has_variants_flag = 1 if (variants or has_alt_meta) else 0
            drop_source: str | None = None
            if source_parts:
                drop_source = "; ".join(source_parts)
            elif league_parts:
                drop_source = f"League: {'; '.join(league_parts)}"

            base_type: str | None = None
            implicits: list[str] = []
            explicits: list[str] = []
            implicit_count = 0
            in_implicits = False
            req_level: int | None = None

            for ln in lines[1:]:
                if ln.startswith(meta_header_prefixes):
                    continue
                version = version_tag_re.search(ln)
                if version:
                    if str(current) not in version[1].split(","):
                        # PoB counts physical implicit lines before selecting a version.
                        if in_implicits:
                            implicit_count -= 1
                            in_implicits = len(implicits) < implicit_count
                        continue
                    ln = version_tag_re.sub("", ln)
                if ln.startswith("LevelReq:"):
                    try:
                        req_level = int(ln.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                    continue
                rl_m = _REQUIRES_LEVEL_RE.match(ln)
                if rl_m:
                    req_level = int(rl_m.group(1))
                    continue
                if ln.startswith("Implicits:"):
                    try:
                        implicit_count = int(ln.split(":", 1)[1].strip())
                        in_implicits = implicit_count > 0
                    except ValueError:
                        implicit_count = 0
                    continue

                vm = variant_tag_re.search(ln)
                if vm and allowed_variants is not None:
                    mod_variants = {int(x) for x in vm.group(1).split(",") if x.isdigit()}
                    if not (mod_variants & allowed_variants):
                        continue
                    ln = variant_tag_re.sub("", ln)

                ln = tags_prefix_re.sub("", ln).strip()
                ln = re.sub(r"^\{[^}]+\}", "", ln).strip()
                if not ln:
                    continue

                if base_type is None:
                    base_type = ln
                    continue

                if in_implicits and len(implicits) < implicit_count:
                    implicits.append(ln)
                    if len(implicits) >= implicit_count:
                        in_implicits = False
                else:
                    # Some multi-line modifiers are split at a verb in PoB's display text.
                    if explicits and explicits[-1].endswith(" to gain"):
                        explicits[-1] += " " + ln
                    else:
                        explicits.append(ln)

            if not base_type:
                continue

            uid = f"{slot_category}:{name}:{base_type}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)
            is_live = 1 if name in live_names else 0
            dds_file, art_leaf = icon_map.get(name, (None, None))
            rows.append(
                (
                    uid,
                    name,
                    base_type,
                    slot_category,
                    req_level,
                    json.dumps(implicits, ensure_ascii=False),
                    json.dumps(explicits, ensure_ascii=False),
                    is_live,
                    dds_file,
                    art_leaf,
                    drop_source,
                    has_variants_flag,
                )
            )

    # Also include PoB2's programmatically generated uniques from Special/Generated.lua
    gen_file = uniques_dir / "Special" / "Generated.lua"
    if gen_file.exists():
        gen_text = gen_file.read_text(encoding="utf-8", errors="replace")
        for g_name, g_base, g_slot, g_imp, g_exp in GENERATED_UNIQUE_SPECS:
            if f'"{g_name}"' not in gen_text:
                continue
            uid = f"{g_slot}:{g_name}:{g_base}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)
            is_live = 1 if (g_name in live_names or g_slot == "jewel") else 0
            dds_file, art_leaf = icon_map.get(g_name, (None, None))
            gen_source: str | None = None
            for line in g_exp:
                if line.startswith("Source:"):
                    gen_source = line.split(":", 1)[1].strip()
                    break
                if line.startswith("League:") and gen_source is None:
                    gen_source = line.strip()
            rows.append(
                (
                    uid,
                    g_name,
                    g_base,
                    g_slot,
                    None,
                    json.dumps(g_imp, ensure_ascii=False),
                    json.dumps(g_exp, ensure_ascii=False),
                    is_live,
                    dds_file,
                    art_leaf,
                    gen_source,
                    0,
                )
            )
    return rows


def parse_pob_essences(essence_lua: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not essence_lua.exists():
        return out
    text = essence_lua.read_text(encoding="utf-8", errors="replace")
    entry_re = re.compile(
        r'\["(Metadata/[^"]+)"\]\s*=\s*\{\s*name\s*=\s*"([^"]+)",\s*'
        r'type\s*=\s*"([^"]+)",\s*tierLevel\s*=\s*(\d+),\s*mods\s*=\s*\{([^}]*)\}',
        re.S,
    )
    pair_re = re.compile(r'\["([^"]+)"\]\s*=\s*"([^"]+)"')
    for meta_id, name, etype, tier_lvl, mods_body in entry_re.findall(text):
        mods_map = dict(pair_re.findall(mods_body))
        out[name] = {
            "metadata_id": meta_id,
            "essence_type": etype,
            "tier_level": int(tier_lvl),
            "forced_mods": mods_map,
        }
    return out


def parse_pob_skills(skills_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not skills_dir.is_dir():
        return out
    stat_pair_re = re.compile(r'\{\s*"([^"]+)"\s*,\s*([+-]?\d+(?:\.\d+)?)')
    for lua_file in sorted(skills_dir.glob("*.lua")):
        text = lua_file.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r'\nskills\["([^"]+)"\]\s*=\s*\{', "\n" + text)
        for i in range(1, len(chunks), 2):
            skill_id = chunks[i]
            body = chunks[i + 1]
            desc_m = re.search(r'\bdescription\s*=\s*"([^"]*)"', body)
            is_lineage = bool(re.search(r"\n\tisLineage\s*=\s*true\b", body))
            is_legacy = bool(re.search(r"\n\tlegacy\s*=\s*true\b", body))
            is_hidden = bool(re.search(r"\n\thidden\s*=\s*true\b", body))
            from_item = bool(re.search(r"\n\tfromItem\s*=\s*true\b", body))
            from_tree = bool(re.search(r"\n\tfromTree\s*=\s*true\b", body))
            color_m = re.search(r"\n\tcolor\s*=\s*(\d+)\b", body)
            skill_color = int(color_m.group(1)) if color_m else None
            q_block = re.search(r"\bqualityStats\s*=\s*\{(.*?)\n\t\},", body, re.S)
            aq_block = re.search(r"\baltQualityStats\s*=\s*\{(.*?)\n\t\},", body, re.S)
            cs_block = re.search(r"\bconstantStats\s*=\s*\{(.*?)\n\t\t\t\},", body, re.S)
            q_stats = (
                [
                    f"{s}: {v} per 1% quality"
                    for s, v in stat_pair_re.findall(q_block.group(1))
                    if s != "dummy_stat_display_nothing"
                ]
                if q_block
                else []
            )
            aq_stats = (
                [
                    f"{s}: {v} per 1% quality"
                    for s, v in stat_pair_re.findall(aq_block.group(1))
                    if s != "dummy_stat_display_nothing"
                ]
                if aq_block
                else []
            )
            c_stats = (
                [f"{s}: {v}" for s, v in stat_pair_re.findall(cs_block.group(1))]
                if cs_block
                else []
            )
            out[skill_id] = {
                "description": desc_m.group(1).strip() if desc_m else None,
                "is_lineage": is_lineage,
                "is_legacy": is_legacy,
                "is_hidden": is_hidden,
                "from_item": from_item,
                "from_tree": from_tree,
                "color": skill_color,
                "quality_stats": q_stats,
                "alt_quality_stats": aq_stats,
                "constant_stats": c_stats,
            }
    return out


def _fold_gem_name(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    ).casefold().strip()


def parse_pob_gems(gems_lua: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not gems_lua.exists():
        return out
    text = gems_lua.read_text(encoding="utf-8", errors="replace")
    chunks = re.split(r'\n\t\["(Metadata/[^"]+)"\]\s*=\s*\{', text)
    for i in range(1, len(chunks), 2):
        meta_id = chunks[i]
        body = chunks[i + 1]
        name_m = re.search(r'name\s*=\s*"([^"]+)"', body)
        base_name = re.search(r'baseTypeName\s*=\s*"([^"]+)"', body)
        game_id_m = re.search(r'\bgameId\s*=\s*"([^"]+)"', body)
        gtype_m = re.search(r'gemType\s*=\s*"([^"]+)"', body)
        ge_m = re.search(r'\bgrantedEffectId\s*=\s*"([^"]+)"', body)
        add_ge_ids = list(
            dict.fromkeys(
                re.findall(
                    r'\b(?:additionalGrantedEffectId\d*|secondaryGrantedEffectId)\s*=\s*"([^"]+)"',
                    body,
                )
            )
        )
        disp_order_m = re.search(r"\bgrantedEffectDisplayOrder\s*=\s*\{([^}]*)\}", body)
        disp_order = (
            [int(x) for x in re.findall(r"\d+", disp_order_m.group(1))]
            if disp_order_m
            else []
        )
        fam_m = re.search(r'\bgemFamily\s*=\s*(\{[^}]*\}|"[^"]+")', body)
        gem_families = (
            list(dict.fromkeys(re.findall(r'"([^"]+)"', fam_m.group(1)))) if fam_m else []
        )
        tier_m = re.search(r"\btier\s*=\s*(\d+)", body, re.IGNORECASE)
        tags_m = re.search(r"tags\s*=\s*\{([^}]*)\}", body)
        tag_list = re.findall(r"([a-zA-Z0-9_]+)\s*=\s*true", tags_m.group(1)) if tags_m else []
        req_str = int(m.group(1)) if (m := re.search(r"reqStr\s*=\s*(\d+)", body)) else 0
        req_dex = int(m.group(1)) if (m := re.search(r"reqDex\s*=\s*(\d+)", body)) else 0
        req_int = int(m.group(1)) if (m := re.search(r"reqInt\s*=\s*(\d+)", body)) else 0
        out[meta_id] = {
            "name": name_m.group(1) if name_m else meta_id.split("/")[-1],
            "base_type_name": base_name[1] if base_name else None,
            "game_id": game_id_m.group(1) if game_id_m else None,
            "gem_type": gtype_m.group(1) if gtype_m else "Unknown",
            "granted_effect_id": ge_m.group(1) if ge_m else None,
            "additional_granted_effect_ids": add_ge_ids,
            "granted_effect_display_order": disp_order,
            "gem_families": gem_families,
            "tier": int(tier_m.group(1)) if tier_m else None,
            "tags": tag_list,
            "is_lineage_tag": "lineage" in tag_list,
            "req_weights": {"str": req_str, "dex": req_dex, "int": req_int},
        }
    return out


def parse_pob_skill_effect_types(skills_dir: Path) -> list[tuple]:
    """Parse PoB2 `Data/Skills/*.lua` RPN support expressions and active/sub-skill types."""
    rows: list[tuple] = []
    if not skills_dir.is_dir():
        return rows
    st_re = re.compile(r"SkillType\.([A-Za-z0-9_]+)")
    seen_ids: dict[str, tuple] = {}
    for lua_file in sorted(skills_dir.glob("*.lua")):
        text = lua_file.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r'\n[ \t]*skills\["([^"]+)"\]\s*=\s*\{', "\n" + text)
        for i in range(1, len(chunks), 2):
            sid = chunks[i]
            body = chunks[i + 1]
            nm_m = re.search(r'\n\t+name\s*=\s*"([^"]*)"', body)
            raw_name = nm_m.group(1) if nm_m else sid
            name = "Command" if raw_name == "Command: {0} " else (raw_name.strip() or sid)

            def _types(field: str, src: str = body) -> list[str]:
                m = re.search(rf"\n\t+{field}\s*=\s*\{{([^}}]*)\}}", src)
                return st_re.findall(m.group(1)) if m else []

            def _flag(field: str, src: str = body) -> int:
                return 1 if re.search(rf"\n\t+{field}\s*=\s*true\b", src) else 0

            color_m = re.search(r"\n\t+color\s*=\s*(\d+)\b", body)
            color = int(color_m.group(1)) if color_m else None
            has_stat_sets = 1 if re.search(r"\bstatSets\s*=\s*\{\s*\n\t+\[1\]\s*=", body) else 0
            skill_types = list(dict.fromkeys(_types("skillTypes")))
            minion_skill_types = list(dict.fromkeys(_types("minionSkillTypes")))
            require_skill_types = _types("requireSkillTypes")
            exclude_skill_types = _types("excludeSkillTypes")
            add_skill_types = list(dict.fromkeys(_types("addSkillTypes")))

            seen_ids[sid] = (
                sid,
                name,
                _flag("support"),
                json.dumps(skill_types, ensure_ascii=False),
                json.dumps(minion_skill_types, ensure_ascii=False),
                json.dumps(require_skill_types, ensure_ascii=False),
                json.dumps(exclude_skill_types, ensure_ascii=False),
                json.dumps(add_skill_types, ensure_ascii=False),
                _flag("cannotBeSupported"),
                _flag("ignoreMinionTypes"),
                _flag("supportGemsOnly"),
                _flag("isTrigger"),
                _flag("hideFromSideBar"),
                has_stat_sets,
                _flag("isLineage"),
                _flag("legacy"),
                _flag("hidden"),
                _flag("fromItem"),
                _flag("fromTree"),
                color,
            )
    rows.extend(seen_ids[sid] for sid in sorted(seen_ids))
    return rows


def _reorder_granted_effects(
    effect_ids: list[str], display_order: Sequence[int]
) -> list[str]:
    if not display_order or len(effect_ids) <= 1:
        return effect_ids
    reordered: list[str] = []
    used: set[int] = set()
    for pos, raw_idx in enumerate(display_order):
        if 0 <= raw_idx < len(effect_ids) and raw_idx not in used:
            reordered.append(effect_ids[raw_idx])
            used.add(raw_idx)
        elif pos < len(effect_ids) and pos not in used:
            reordered.append(effect_ids[pos])
            used.add(pos)
    for idx, eff in enumerate(effect_ids):
        if idx not in used:
            reordered.append(eff)
    return reordered


def build_gem_granted_effect_rows(
    pob_gems: Mapping[str, dict[str, Any]],
    skill_effect_rows: Sequence[tuple],
    sqlite_gems: Sequence[tuple],
) -> list[tuple]:
    """Map PoB2 gem entries to canonical SQLite `gems` rows with ordered primary + sub-effects.

    `sqlite_gems` rows are tuples of:
    `(id, name, gem_kind, support_tier, is_live_poe2, alias_ids_json)`.
    """
    effect_by_id: dict[str, tuple] = {str(r[0]): r for r in skill_effect_rows}

    def _id_variants(raw_id: str) -> tuple[str, ...]:
        low = raw_id.casefold()
        if "/gems/" in low:
            return (low, low.replace("/gems/", "/gem/"))
        if "/gem/" in low:
            return (low, low.replace("/gem/", "/gems/"))
        return (low,)

    sql_by_id: dict[str, tuple] = {}
    sql_by_name_kind: dict[tuple[str, bool], list[tuple]] = {}
    for row in sqlite_gems:
        gid, gname, gkind, _tier, is_live, aliases_raw = row
        is_sup = str(gkind) in ("support", "lineage_support")
        sql_by_name_kind.setdefault((_fold_gem_name(str(gname)), is_sup), []).append(row)
        identifiers = [str(gid)]
        try:
            identifiers.extend(str(a) for a in json.loads(aliases_raw or "[]"))
        except (TypeError, ValueError):
            pass
        for ident in identifiers:
            for key in _id_variants(ident):
                prev = sql_by_id.get(key)
                if prev is None or (int(is_live) > int(prev[4])):
                    sql_by_id[key] = row

    chosen_by_gem_id: dict[str, tuple[tuple[int, int, int, str], list[tuple]]] = {}
    for pob_gem_id, pg in sorted(pob_gems.items()):
        ge_id = str(pg.get("granted_effect_id") or "").strip()
        if not ge_id or ge_id not in effect_by_id:
            continue
        primary_eff = effect_by_id[ge_id]
        eff_is_support = bool(primary_eff[2])
        is_support_gem = eff_is_support or ("support" in str(pg.get("gem_type") or "").lower())

        # Match canonical SQLite gem row (by id, gameId, or folded name + kind)
        matched_sql: tuple | None = None
        for probe in (pob_gem_id, pg.get("game_id")):
            if not probe:
                continue
            for key in _id_variants(str(probe)):
                if key in sql_by_id:
                    cand = sql_by_id[key]
                    cand_is_sup = str(cand[2]) in ("support", "lineage_support")
                    if cand_is_sup == is_support_gem:
                        matched_sql = cand
                        break
            if matched_sql is not None:
                break
        if matched_sql is None:
            name_key = (_fold_gem_name(str(pg.get("name") or "")), is_support_gem)
            name_hits = sql_by_name_kind.get(name_key)
            if name_hits:
                matched_sql = max(
                    name_hits,
                    key=lambda r: (
                        int(r[4]),
                        0 if "Unique" in str(r[0]) else 1,
                        1 if "/Gems/" in str(r[0]) else 0,
                    ),
                )

        gem_id = str(matched_sql[0]) if matched_sql is not None else pob_gem_id
        gem_name = (
            str(matched_sql[1]) if matched_sql is not None else str(pg.get("name") or pob_gem_id)
        )

        ordered_ids: list[str] = [ge_id]
        for raw_sub in pg.get("additional_granted_effect_ids") or ():
            sub_id = str(raw_sub or "").strip()
            if sub_id and sub_id in effect_by_id and sub_id not in ordered_ids:
                ordered_ids.append(sub_id)
        # Replicate PoB2 Data.lua Barbs sub-effect attachment
        pob_name = str(pg.get("name") or "")
        if pob_name.startswith("Barbs I"):
            barbs_id = "TriggeredBarbsPlayer"
            if pob_name == "Barbs II":
                barbs_id += "Two"
            elif pob_name == "Barbs III":
                barbs_id += "Three"
            if barbs_id in effect_by_id and barbs_id not in ordered_ids:
                ordered_ids.append(barbs_id)
        ordered_ids = _reorder_granted_effects(
            ordered_ids, pg.get("granted_effect_display_order") or ()
        )

        raw_tier = pg.get("tier")
        if raw_tier is None and matched_sql is not None and matched_sql[3] is not None:
            raw_tier = int(matched_sql[3])
        support_tier = int(raw_tier) if (is_support_gem and raw_tier is not None) else None

        is_lineage = int(
            bool(pg.get("is_lineage_tag"))
            or bool(primary_eff[14])
            or (matched_sql is not None and str(matched_sql[2]) == "lineage_support")
        )
        eff_color = primary_eff[19]
        is_kalguuran = int(
            is_support_gem
            and (support_tier or 0) == 0
            and eff_color == 4
            and not is_lineage
        )

        # Availability aligns strictly with PoB2 optimizers.lua + PR #24 SQLite is_live_poe2.
        # Live Kalguuran Runesmithing supports (color=4, Tier=0) are active in 1.0 even when
        # absent from the uncut support gem drop table.
        eff_unavailable = bool(
            primary_eff[15] or primary_eff[16] or primary_eff[17] or primary_eff[18]
        )
        if is_support_gem and (support_tier or 0) <= 0 and not is_lineage and not is_kalguuran:
            eff_unavailable = True
        sql_live = bool(matched_sql[4]) if matched_sql is not None else True
        is_live = 0 if (eff_unavailable or (not sql_live and not is_kalguuran)) else 1

        gem_families_json = json.dumps(list(pg.get("gem_families") or ()), ensure_ascii=False)
        eff_rows = [
            (
                gem_id,
                pob_gem_id,
                gem_name,
                order_idx,
                sid,
                1 if is_support_gem else 0,
                support_tier,
                gem_families_json,
                is_lineage,
                is_kalguuran,
                is_live,
            )
            for order_idx, sid in enumerate(ordered_ids)
        ]

        rank_key = (
            is_live,
            1 if pob_gem_id.casefold() == gem_id.casefold() else 0,
            0 if "Unique" in pob_gem_id else 1,
            pob_gem_id,
        )
        prev_choice = chosen_by_gem_id.get(gem_id)
        if prev_choice is None or rank_key > prev_choice[0]:
            chosen_by_gem_id[gem_id] = (rank_key, eff_rows)

    out_rows: list[tuple] = []
    for gem_id in sorted(chosen_by_gem_id):
        out_rows.extend(chosen_by_gem_id[gem_id][1])
    return out_rows


def merge_gem_pob_quality_stats(
    gem_entry: dict[str, Any],
    pob_skills: dict[str, dict[str, Any]],
    *,
    primary_skill_id: str | None = None,
    extra_skill_ids: list[str] | tuple[str, ...] = (),
    is_support: bool = False,
) -> tuple[list[str], list[str]]:
    """Merge `qualityStats` and `altQualityStats` across primary + `additionalGrantedEffectId*`."""
    ge_id = primary_skill_id or gem_entry.get("granted_effect_id")
    ordered_ids: list[str] = []
    for raw_id in (
        ge_id,
        *(gem_entry.get("additional_granted_effect_ids") or ()),
        *extra_skill_ids,
    ):
        sid = str(raw_id or "").strip()
        if sid and sid not in ordered_ids:
            ordered_ids.append(sid)

    q_stats: list[str] = []
    aq_stats: list[str] = []
    for sid in ordered_ids:
        ps = pob_skills.get(sid)
        if not ps:
            continue
        for qs in ps.get("quality_stats") or ():
            if qs and "dummy_stat_display_nothing" not in qs and qs not in q_stats:
                q_stats.append(str(qs))
        for aqs in ps.get("alt_quality_stats") or ():
            if aqs and "dummy_stat_display_nothing" not in aqs and aqs not in aq_stats:
                aq_stats.append(str(aqs))

    ps_primary = pob_skills.get(str(ge_id)) if ge_id else None
    if ps_primary and not q_stats and is_support and ps_primary.get("constant_stats"):
        q_stats = [
            str(cs)
            for cs in ps_primary["constant_stats"]
            if cs and "dummy_stat_display_nothing" not in str(cs)
        ]
    return q_stats, aq_stats


def parse_verisium_crafts(vc_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not vc_lua.exists():
        return rows
    text = vc_lua.read_text(encoding="utf-8", errors="replace")
    top_re = re.compile(r'\t\["([^"]+)"\]\s*=\s*\{(.*?)\n\t\},', re.S)
    sub_re = re.compile(r'\["baseTypeId"\]\s*=\s*"([^"]+)",\s*\["name"\]\s*=\s*"([^"]+)"', re.S)
    idx = 0
    for src_base, body in top_re.findall(text):
        for target_id, out_name in sub_re.findall(body):
            idx += 1
            payload = json.dumps(
                {"source_base": src_base, "target_metadata_id": target_id},
                ensure_ascii=False,
            )
            rows.append((f"verisium_transform_{idx}", payload, out_name, "verisium_base_transform"))
    return rows


_STAT_DMG_MIN_RE = re.compile(
    r"^(?:spell|attack|secondary)_minimum_(?:base|added)_([a-z]+)_damage$"
)
_STAT_DMG_MAX_RE = re.compile(
    r"^(?:spell|attack|secondary)_maximum_(?:base|added)_([a-z]+)_damage$"
)
_LEADING_NUMS_RE = re.compile(r"^\s*((?:[+-]?\d+(?:\.\d+)?\s*,\s*)+)")


def _parse_stat_set_levels(sbody: str, stat_keys: list[str]) -> dict[int, dict[str, Any]]:
    """Extract per-level resolved numeric stats from a PoB2 `statSets[1]` block."""
    be_m = re.search(r"\bbaseEffectiveness\s*=\s*([0-9.]+)", sbody)
    ie_m = re.search(r"\bincrementalEffectiveness\s*=\s*([0-9.]+)", sbody)
    die_m = re.search(r"\bdamageIncrementalEffectiveness\s*=\s*([0-9.]+)", sbody)
    base_eff = float(be_m.group(1)) if be_m else 1.0
    inc_eff = float(ie_m.group(1)) if ie_m else 0.0
    dmg_inc_eff = float(die_m.group(1)) if die_m else 0.0

    lvl_block_m = re.search(r"\n\t\t\tlevels\s*=\s*\{(.*?)\n\t\t\t\},", sbody, re.S)
    if not lvl_block_m or not stat_keys:
        return {}

    lvl_re = re.compile(r"\[(\d+)\]\s*=\s*\{([^\n]+)\}")
    out: dict[int, dict[str, Any]] = {}
    for lnum_s, lbody in lvl_re.findall(lvl_block_m.group(1)):
        lvl = int(lnum_s)
        if lvl > 25:
            continue
        nums_m = _LEADING_NUMS_RE.match(lbody)
        if not nums_m:
            continue
        raw_vals = [
            float(x.strip()) for x in nums_m.group(1).split(",") if x.strip()
        ]
        interp_m = re.search(r"statInterpolation\s*=\s*\{([^}]*)\}", lbody)
        interps = (
            [int(x) for x in re.findall(r"\d+", interp_m.group(1))]
            if interp_m
            else []
        )
        alvl_m = re.search(r"actorLevel\s*=\s*([0-9.]+)", lbody)
        actor_level = float(alvl_m.group(1)) if alvl_m else float(lvl)

        avail_eff: float | None = None
        resolved: dict[str, int | float] = {}
        for idx, raw_v in enumerate(raw_vals):
            if idx >= len(stat_keys):
                break
            skey = stat_keys[idx]
            mode = interps[idx] if idx < len(interps) else 1
            if mode == 3:
                if avail_eff is None:
                    avail_eff = (
                        SKILL_DAMAGE_BASE_EFFECTIVENESS
                        * base_eff
                        * (1.0 + inc_eff * (actor_level - 1.0))
                        * ((1.0 + dmg_inc_eff) ** (actor_level - 1.0))
                    )
                val: int | float = _lua_round(avail_eff * raw_v)
            else:
                val = int(raw_v) if raw_v.is_integer() else round(raw_v, 2)
            resolved[skey] = val

        dmg_min: int | float | None = None
        dmg_max: int | float | None = None
        dmg_type: str | None = None
        extra: dict[str, int | float] = {}
        for skey, sval in resolved.items():
            m_min = _STAT_DMG_MIN_RE.match(skey)
            if m_min and dmg_min is None:
                dmg_min = sval
                dmg_type = m_min.group(1)
                continue
            m_max = _STAT_DMG_MAX_RE.match(skey)
            if m_max and dmg_max is None:
                dmg_max = sval
                if dmg_type is None:
                    dmg_type = m_max.group(1)
                continue
            if len(extra) < 6:
                extra[skey] = sval

        entry: dict[str, Any] = {}
        if dmg_min is not None and dmg_max is not None:
            entry["damage_min"] = dmg_min
            entry["damage_max"] = dmg_max
            entry["damage_type"] = dmg_type
        if extra:
            entry["stats"] = extra
        if entry:
            out[lvl] = entry
    return out


def parse_pob_skill_mechanics(skills_dir: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not skills_dir.is_dir():
        return rows
    lvl_re = re.compile(r"\[(\d+)\]\s*=\s*\{([^\n]+)\}")
    st_re = re.compile(r"SkillType\.([A-Za-z0-9_]+)")
    set_re = re.compile(
        r"\[\d+\]\s*=\s*\{\s*label\s*=\s*\"([^\"]+)\"(.*?)(?=\n\t\t\[\d+\]\s*=\s*\{|\n\t\},?)",
        re.S,
    )
    for lua_file in sorted(skills_dir.glob("*.lua")):
        text = lua_file.read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r'\nskills\["([^"]+)"\]\s*=\s*\{', text)
        for i in range(1, len(chunks), 2):
            sid = chunks[i]
            body = chunks[i + 1]
            nm_m = re.search(r'\n\tname\s*=\s*"([^"]+)"', body)
            if not nm_m:
                continue
            name = nm_m.group(1)
            cast_m = re.search(r"\n\tcastTime\s*=\s*([0-9.]+)", body)
            cast_time = float(cast_m.group(1)) if cast_m else None
            st_m = re.search(r"\n\tskillTypes\s*=\s*\{([^}]*)\}", body)
            skill_types = st_re.findall(st_m.group(1)) if st_m else []

            levels_block_m = re.search(r"\n\tlevels\s*=\s*\{(.*?)\n\t\},", body, re.S)
            lvl_rows: dict[int, str] = {}
            if levels_block_m:
                for lnum, lbody in lvl_re.findall(levels_block_m.group(1)):
                    lvl_rows[int(lnum)] = lbody
            l1 = lvl_rows.get(1, "")
            l20 = lvl_rows.get(20) or lvl_rows.get(max(lvl_rows) if lvl_rows else 1, "")

            def _num(pat: str, src: str) -> float | None:
                m = re.search(pat, src)
                return float(m.group(1)) if m else None

            crit = _num(r"critChance\s*=\s*([0-9.]+)", l20 or l1)
            cd = _num(r"cooldown\s*=\s*([0-9.]+)", l20 or l1)
            sp1 = _num(r"spiritReservationFlat\s*=\s*([0-9.]+)", l1)
            sp20 = _num(r"spiritReservationFlat\s*=\s*([0-9.]+)", l20)
            mn1 = _num(r"Mana\s*=\s*([0-9.]+)", l1)
            mn20 = _num(r"Mana\s*=\s*([0-9.]+)", l20)

            stat_sets = []
            primary_ss_levels: dict[int, dict[str, Any]] = {}
            const_pair_re = re.compile(r'\{\s*"([^"]+)"\s*,\s*([+-]?[0-9.]+)\s*\}')
            for ss_idx, (label, sbody) in enumerate(set_re.findall(body)):
                be_m = re.search(r"baseEffectiveness\s*=\s*([0-9.]+)", sbody)
                stats_m = re.search(r"\n\t\t\tstats\s*=\s*\{(.*?)\n\t\t\t\},", sbody, re.S)
                stat_keys = re.findall(r'"([^"]+)"', stats_m.group(1)) if stats_m else []
                cstats_m = re.search(r"\n\t\t\tconstantStats\s*=\s*\{(.*?)\n\t\t\t\},", sbody, re.S)
                const_stats: list[str] = []
                if cstats_m:
                    for c_id, c_val in const_pair_re.findall(cstats_m.group(1)):
                        f_val = float(c_val)
                        v_str = str(int(f_val)) if f_val.is_integer() else f"{f_val:g}"
                        const_stats.append(f"{c_id}: {v_str}")
                stat_sets.append(
                    {
                        "label": label,
                        "base_effectiveness": round(float(be_m.group(1)), 4) if be_m else None,
                        "stats": stat_keys,
                        "constant_stats": const_stats,
                    }
                )
                if ss_idx == 0 and stat_keys:
                    primary_ss_levels = _parse_stat_set_levels(sbody, stat_keys)

            level_scaling: list[dict[str, Any]] = []
            for glvl in sorted(lvl_rows):
                if glvl > 25:
                    continue
                lsrc = lvl_rows[glvl]
                req_lvl_f = _num(r"levelRequirement\s*=\s*([0-9.]+)", lsrc)
                mana_f = _num(r"Mana\s*=\s*([0-9.]+)", lsrc)
                spir_f = _num(r"spiritReservationFlat\s*=\s*([0-9.]+)", lsrc)
                crit_f = _num(r"critChance\s*=\s*([0-9.]+)", lsrc)
                cd_f = _num(r"cooldown\s*=\s*([0-9.]+)", lsrc)
                bm_f = _num(r"baseMultiplier\s*=\s*([0-9.]+)", lsrc)
                as_f = _num(r"attackSpeedMultiplier\s*=\s*([+-]?[0-9.]+)", lsrc)
                snap: dict[str, Any] = {
                    "gem_level": glvl,
                    "required_level": max(1, int(req_lvl_f)) if req_lvl_f is not None else None,
                }
                if mana_f is not None:
                    snap["mana_cost"] = int(mana_f)
                if spir_f is not None:
                    snap["spirit_cost"] = int(spir_f)
                if crit_f is not None:
                    snap["crit_chance"] = round(crit_f, 2)
                if cd_f is not None:
                    snap["cooldown"] = round(cd_f, 3)
                if bm_f is not None:
                    snap["attack_damage_pct"] = round(bm_f * 100.0, 1)
                if as_f is not None:
                    snap["attack_speed_multiplier_pct"] = int(as_f) if as_f.is_integer() else as_f
                ss_snap = primary_ss_levels.get(glvl)
                if ss_snap:
                    snap.update(ss_snap)
                level_scaling.append(snap)

            rows.append(
                (
                    sid,
                    name,
                    cast_time,
                    crit,
                    int(sp1) if sp1 is not None else None,
                    int(sp20) if sp20 is not None else None,
                    int(mn1) if mn1 is not None else None,
                    int(mn20) if mn20 is not None else None,
                    cd,
                    json.dumps(skill_types, ensure_ascii=False),
                    json.dumps(stat_sets, ensure_ascii=False),
                    json.dumps(level_scaling, ensure_ascii=False),
                )
            )
    return rows


def parse_pob_anoints(
    pob_data_dir: Path,
    *,
    tree_json: Path | None = None,
) -> list[tuple]:
    """Parse Passive Tree Notable Instill (Anoint) recipes from standalone JSON or PoB2 TreeData."""
    target_tree: Path | None = None
    if tree_json is not None and tree_json.is_file():
        target_tree = tree_json
    else:
        tree_root = pob_data_dir.parent / "TreeData"
        if not tree_root.is_dir():
            return []
        ver_re = re.compile(r"^(\d+)_(\d+)(?:_(\d+))?$")
        candidates: list[tuple[tuple[int, ...], Path]] = []
        for child in tree_root.iterdir():
            if not child.is_dir():
                continue
            m = ver_re.match(child.name)
            tj = child / "tree.json"
            if m and tj.is_file():
                ver_tuple = tuple(int(p) for p in m.groups() if p is not None)
                candidates.append((ver_tuple, tj))
        if not candidates:
            return []
        candidates.sort(key=lambda x: x[0], reverse=True)
        target_tree = candidates[0][1]

    tree = json.loads(target_tree.read_text(encoding="utf-8", errors="replace"))
    nodes = tree.get("nodes") or {}
    if isinstance(nodes, list):
        node_iter = ((str(idx), node) for idx, node in enumerate(nodes))
    elif isinstance(nodes, Mapping):
        node_iter = sorted(nodes.items(), key=lambda kv: str(kv[0]))
    else:
        return []

    rows: list[tuple] = []
    for nid, node in node_iter:
        if not isinstance(node, dict):
            continue
        recipe = node.get("recipe")
        name = str(node.get("name") or "").strip()
        if not name or not isinstance(recipe, list) or len(recipe) != 3:
            continue
        e1, e2, e3 = (str(x).strip() for x in recipe)
        stats = [str(s).strip() for s in (node.get("stats") or []) if str(s).strip()]
        skill_id = str(node.get("skill")) if node.get("skill") is not None else str(nid)
        rows.append(
            (
                skill_id,
                name,
                e1,
                e2,
                e3,
                f"{e1.lower()}|{e2.lower()}|{e3.lower()}",
                json.dumps(stats, ensure_ascii=False),
            )
        )
    return rows


def parse_pob_spectres(spectres_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not spectres_lua.is_file():
        return rows
    text = spectres_lua.read_text(encoding="utf-8", errors="replace")
    chunks = re.split(r'\nminions\["([^"]+)"\]\s*=\s*\{', text)
    for i in range(1, len(chunks), 2):
        mid = chunks[i]
        body = chunks[i + 1]
        nm_m = re.search(r'\n\tname\s*=\s*"([^"]+)"', body)
        if not nm_m:
            continue
        name = nm_m.group(1)

        def _f(key: str, src: str = body) -> float | None:
            m = re.search(rf"\n\t{key}\s*=\s*(-?[0-9.]+)", src)
            return float(m.group(1)) if m else None

        cat_m = re.search(r'\n\tmonsterCategory\s*=\s*"([^"]+)"', body)
        tags_m = re.search(r"\n\tmonsterTags\s*=\s*\{([^}]*)\}", body)
        loc_m = re.search(r"\n\tspawnLocation\s*=\s*\{(.*?)\n\t\},", body, re.S)
        sk_m = re.search(r"\n\tskillList\s*=\s*\{(.*?)\n\t\},", body, re.S)
        sp_res = _f("spectreReservation")
        comp_res = _f("companionReservation")
        resists = {
            "fire": int(_f("fireResist") or 0),
            "cold": int(_f("coldResist") or 0),
            "lightning": int(_f("lightningResist") or 0),
            "chaos": int(_f("chaosResist") or 0),
        }
        locs = re.findall(r'"([^"]+)"', loc_m.group(1)) if loc_m else []
        mtags = re.findall(r'"([^"]+)"', tags_m.group(1)) if tags_m else []
        mskills = re.findall(r'"([^"]+)"', sk_m.group(1)) if sk_m else []
        rows.append(
            (
                mid,
                name,
                cat_m.group(1) if cat_m else "Monster",
                int(sp_res) if sp_res is not None else None,
                round(comp_res, 2) if comp_res is not None else None,
                _f("life") or 1.0,
                _f("damage") or 1.0,
                _f("attackTime") or 1.0,
                int(_f("baseMovementSpeed") or 0),
                json.dumps(resists, ensure_ascii=False),
                json.dumps(locs, ensure_ascii=False),
                json.dumps(mtags, ensure_ascii=False),
                json.dumps(mskills, ensure_ascii=False),
            )
        )
    return rows


def parse_pob_veiled_mods(veiled_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not veiled_lua.is_file():
        return rows
    text = veiled_lua.read_text(encoding="utf-8", errors="replace")
    line_re = re.compile(r'^\t\["([^"]+)"\]\s*=\s*\{(.*)\},\s*$', re.M)
    for idx, (mid, body) in enumerate(line_re.findall(text)):
        aff_m = re.search(r'affix\s*=\s*"([^"]*)"', body)
        grp_m = re.search(r'group\s*=\s*"([^"]+)"', body)
        lvl_m = re.search(r"level\s*=\s*(\d+)", body)
        wk_m = re.search(r"weightKey\s*=\s*\{([^}]*)\}", body)
        mt_m = re.search(r"modTags\s*=\s*\{([^}]*)\}", body)
        # First unnamed string literal after affix = "..." is the stat text
        after_aff = body[aff_m.end() :] if aff_m else body
        st_m = re.search(r',\s*"([^"]+)"', after_aff)
        if not st_m:
            continue
        stat_txt = st_m.group(1)
        fam = grp_m.group(1) if grp_m else mid
        wkeys = re.findall(r'"([^"]+)"', wk_m.group(1)) if wk_m else []
        mtags = re.findall(r'"([^"]+)"', mt_m.group(1)) if mt_m else []
        is_suf = "suffix" in mid.lower() or "suffix" in " ".join(wkeys).lower()
        side = "suffix" if is_suf else "prefix"
        pool_tag = next((k for k in wkeys if k != "default"), "abyssal_veiled")
        rows.append(
            (
                f"Abyssal_Unveiled:veiled:{mid}:{idx}",
                "Abyssal_Unveiled",
                "veiled",
                mid,
                fam,
                fam,
                json.dumps([fam], ensure_ascii=False),
                side,
                aff_m.group(1) if aff_m else "",
                1,
                1,
                int(lvl_m.group(1)) if lvl_m else 1,
                1000,
                "equal_unmeasured",
                pool_tag,
                None,
                0,
                0,
                "[]",
                json.dumps({k: 1000 for k in wkeys if k != "default"}, ensure_ascii=False),
                json.dumps(mtags, ensure_ascii=False),
                "[]",
                stat_txt,
            )
        )
    return rows


def parse_pob_quest_rewards(quests_lua: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not quests_lua.is_file():
        return rows
    text = quests_lua.read_text(encoding="utf-8", errors="replace")
    for idx, block in enumerate(re.findall(r"\n\t\{(.*?)\n\t\}", text, re.S), start=1):
        act_m = re.search(r'\["Act"\]\s*=\s*(\d+)', block)
        desc_m = re.search(r'\["Description"\]\s*=\s*"([^"]+)"', block)
        area_m = re.search(r'\["Area"\]\s*=\s*"([^"]+)"', block)
        info_m = re.search(r'\["Info"\]\s*=\s*"([^"]+)"', block)
        alvl_m = re.search(r'\["AreaLevel"\]\s*=\s*(\d+)', block)
        stat_m = re.search(r'\["Stat"\]\s*=\s*"([^"]+)"', block)
        qp_m = re.search(r'\["questPoints"\]\s*=\s*(\d+)', block)
        opts_m = re.search(r'\["Options"\]\s*=\s*\{(.*?)\n\t\t\}', block, re.S)
        desc = desc_m.group(1) if desc_m else f"Act {act_m.group(1) if act_m else 0}"
        area = area_m.group(1) if area_m else ""
        info = info_m.group(1) if info_m else ""
        opts = [
            s.replace("\\n\\t", "; ").strip()
            for s in (re.findall(r'"([^"]+)"', opts_m.group(1)) if opts_m else [])
        ]
        kind = "choice" if opts else ("skill_points" if qp_m else "permanent_stat")
        stat_txt = stat_m.group(1).replace("\\n\\t", "; ") if stat_m else " / ".join(opts)
        qkey = f"quest:{idx}:{desc}:{area}:{info}"
        rows.append(
            (
                qkey,
                int(act_m.group(1)) if act_m else 0,
                desc,
                area,
                int(alvl_m.group(1)) if alvl_m else 1,
                info,
                kind,
                stat_txt,
                json.dumps(opts, ensure_ascii=False),
                int(qp_m.group(1)) if qp_m else 0,
            )
        )
    return rows


def parse_pob_augment_meta(mod_runes_lua: Path) -> dict[str, dict[str, object]]:
    """Extract authoritative `limitId` (e.g. `AncientAugment`) and socket capability flags from
    PathOfBuilding-PoE2's `Data/ModRunes.lua`."""
    meta: dict[str, dict[str, object]] = {}
    if not mod_runes_lua.is_file():
        return meta
    text = mod_runes_lua.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r'\n\t\["([^"]+)"\]\s*=\s*\{', text)
    for idx in range(1, len(blocks) - 1, 2):
        name = blocks[idx].strip()
        body = blocks[idx + 1]
        type_m = re.search(r'type\s*=\s*"([^"]+)"', body)
        limit_m = re.search(r"\blimit\s*=\s*(\d+)", body)
        limit_id_m = re.search(r'limitId\s*=\s*"([^"]+)"', body)
        rules: dict[str, bool] = {}
        for lua_key, py_key in (
            ("canSocketInUniqueItems", "can_socket_in_unique_items"),
            ("canSocketInJewellery", "can_socket_in_jewellery"),
            ("canSocketInCorruptedSanctified", "can_socket_in_corrupted_sanctified"),
            ("canSocketInChakraSlots", "can_socket_in_chakra_slots"),
            ("isSocketBound", "is_socket_bound"),
        ):
            if f"{lua_key} = true" in body:
                rules[py_key] = True
            elif f"{lua_key} = false" in body:
                rules[py_key] = False
        meta[name] = {
            "type": type_m.group(1) if type_m else None,
            "limit": int(limit_m.group(1)) if limit_m else None,
            "limit_id": limit_id_m.group(1) if limit_id_m else None,
            "socket_rules": rules,
        }
    return meta


def parse_pob_granted_skills(skills_dir: Path) -> list[tuple]:
    """Parse ascendancy/item granted skills from `other.lua` and `minion.lua` via Lua parser."""
    rows: list[tuple] = []
    if not skills_dir.is_dir():
        return rows
    seen_names: set[str] = set()
    for fname in ("other.lua", "minion.lua"):
        fpath = skills_dir / fname
        if not fpath.is_file():
            continue
        parsed = parse_lua_skill_entries(fpath.read_text(encoding="utf-8", errors="ignore"))
        for skill_id, entry in parsed.items():
            rec = extract_granted_skill_fields(
                skill_id, entry, fname, skip_const_stats=_SKIP_CONST_STATS
            )
            if rec is None:
                continue
            key = rec["name"].lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            rows.append(
                (
                    rec["skill_id"],
                    rec["name"],
                    rec["source"],
                    rec["description"],
                    rec["base_effectiveness"],
                    rec["base_multiplier_l20"],
                    rec["cooldown"],
                    json.dumps(rec["constant_stats"], ensure_ascii=False),
                )
            )
    return rows
