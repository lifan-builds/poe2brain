# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pure-stdlib fast-path CLI dispatcher for `poe2 craft ... --json` commands.

Bypasses Typer/Click/Rich startup overhead (~130-150 ms) for all JSON crafting
subcommands (`odds`, `sweetspot`, `plan`, `plan-v2`, `next`, `omens`, `profit`),
and executes `craft sweetspot` and clean-base offline `craft odds` directly over
SQLite with zero Pydantic/config imports (<35 ms wall clock).
"""

from __future__ import annotations

import os
import sys
from typing import Any

# Top-level imports are intentionally limited to `os`, `sys`, and `typing.Any`
# (already loaded by Python startup).

_LARGE_PAYLOAD_THRESHOLD_BYTES = 16_384
_DEFAULT_LEAGUE_FALLBACK = "Forbidden Rites"

_LANGUAGE_ALIASES: dict[str, str] = {
    "en": "en",
    "en-us": "en",
    "us": "en",
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "tw": "zh-TW",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hant": "zh-TW",
}

_LEVER_ALIASES: dict[str, str] = {
    "transmute": "orb_of_transmutation",
    "transmutation": "orb_of_transmutation",
    "greater_transmute": "greater_orb_of_transmutation",
    "perfect_transmute": "perfect_orb_of_transmutation",
    "augment": "orb_of_augmentation",
    "augmentation": "orb_of_augmentation",
    "greater_augment": "greater_orb_of_augmentation",
    "perfect_augment": "perfect_orb_of_augmentation",
    "regal": "regal_orb",
    "greater_regal": "greater_regal_orb",
    "perfect_regal": "perfect_regal_orb",
    "exalt": "exalted_orb",
    "exalted": "exalted_orb",
    "greater_exalt": "greater_exalted_orb",
    "greater_exalted": "greater_exalted_orb",
    "perfect_exalt": "perfect_exalted_orb",
    "perfect_exalted": "perfect_exalted_orb",
    "chaos": "chaos_orb",
    "greater_chaos": "greater_chaos_orb",
    "perfect_chaos": "perfect_chaos_orb",
    "annul": "orb_of_annulment",
    "annulment": "orb_of_annulment",
    "alchemy": "orb_of_alchemy",
    "fracture": "fracturing_orb",
    "fracturing": "fracturing_orb",
    "whittling": "omen_of_whittling",
}

_REMOVED_LEVER_HINT = (
    "Use active PoE2 crafting levers: Greater/Perfect Basic Orbs, "
    "Lesser/Normal/Greater Essences (Magic->Rare), Sinistral/Dextral Crystallisation + "
    "Perfect Essence or Verisium Alloy (Rare->Rare), Omen of Whittling, "
    "Fracturing Orb, or Ancient Bone Desecration + Omen of Light."
)


# ---------------------------------------------------------------------------
# Pure-stdlib path/env/notice/output helpers (mirroring cli/__init__.py)
# ---------------------------------------------------------------------------


def _fast_repo_root() -> str:
    # __file__ is <repo>/src/poe2brain/cli/_fast_craft.py -> parents[3] is <repo>
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    )


def _fast_bundled_data_dir() -> str:
    pkg_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    dev_dir = os.path.join(_fast_repo_root(), "data")
    if os.path.isdir(dev_dir):
        return dev_dir
    return os.path.join(pkg_dir, "_data")


def _fast_patch() -> str:
    override = os.environ.get("POE2BRAIN_PATCH", "").strip()
    if override:
        return override
    db_path = _fast_gamedata_db_path()
    if os.path.isfile(db_path):
        import sqlite3

        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                row = con.execute("SELECT value FROM meta WHERE key = 'patch'").fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
            finally:
                con.close()
        except (sqlite3.Error, OSError):
            pass
    return "unknown"


def _fast_default_league() -> str:
    return os.environ.get("POE2BRAIN_LEAGUE", _DEFAULT_LEAGUE_FALLBACK)


def _fast_cache_dir() -> str:
    override = os.environ.get("POE2BRAIN_CACHE_DIR")
    if override:
        return os.path.realpath(os.path.expanduser(override))
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".cache", "poe2brain"))


def _fast_game_realm() -> str | None:
    path = os.path.join(_fast_cache_dir(), "realm")
    try:
        with open(path, encoding="utf-8") as fh:
            val = fh.read().strip()
        return val if val in ("international", "cn") else None
    except OSError:
        return None


def _fast_preferred_lang() -> str:
    env_lang = os.environ.get("POE2BRAIN_LANG", "").strip().lower()
    if env_lang in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[env_lang]
    path = os.path.join(_fast_cache_dir(), "lang")
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read().strip().lower()
        if raw in _LANGUAGE_ALIASES:
            return _LANGUAGE_ALIASES[raw]
    except OSError:
        pass
    if _fast_game_realm() == "cn":
        return "zh-CN"
    return "en"


def _fast_gamedata_db_path() -> str:
    data_dir = _fast_bundled_data_dir()
    unversioned = os.path.join(data_dir, "poe2.sqlite")
    if os.path.isfile(unversioned):
        return unversioned
    env_patch = os.environ.get("POE2BRAIN_PATCH", "").strip()
    if env_patch:
        exact = os.path.join(data_dir, f"poe2_{env_patch}.sqlite")
        if os.path.isfile(exact):
            return exact
    try:
        names = [
            n
            for n in os.listdir(data_dir)
            if n.startswith("poe2_")
            and n.endswith(".sqlite")
            and os.path.isfile(os.path.join(data_dir, n))
        ]
    except OSError:
        return unversioned
    if not names:
        return unversioned

    def _ver_key(name: str) -> tuple[int, tuple[int, ...], str]:
        mid = name[5:-7]
        parts = mid.split(".")
        if parts and all(p.isdigit() for p in parts):
            return (1, tuple(int(p) for p in parts), name)
        return (0, (), name)

    names.sort(key=_ver_key, reverse=True)
    return os.path.join(data_dir, names[0])


def _parse_version_tuple(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0, 0, 0)
    nums: list[int] = []
    cur = ""
    for ch in raw:
        if ch.isdigit():
            cur += ch
        elif cur:
            nums.append(int(cur))
            cur = ""
    if cur:
        nums.append(int(cur))
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _fast_attach_runtime_notices(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Attach runtime notices in pure stdlib, or return None to fall back to Typer."""
    from poe2brain import __version__

    cache_path = os.path.join(_fast_cache_dir(), "update_check.json")
    if os.path.isfile(cache_path):
        import json

        try:
            with open(cache_path, encoding="utf-8") as fh:
                cached = json.load(fh)
        except (OSError, ValueError):
            cached = {}
        if isinstance(cached, dict):
            live = str(
                cached.get("live_poe2_patch") or cached.get("latest_poe2_patch") or ""
            ).strip()
            if live and _parse_version_tuple(live) > _parse_version_tuple(_fast_patch()):
                return None
            auto_to = str(cached.get("auto_updated_to") or "").strip()
            if auto_to and _parse_version_tuple(auto_to) > _parse_version_tuple(__version__):
                return None

    if _fast_game_realm() is None:
        return {
            **payload,
            "_runtime_notices": [
                {
                    "code": "game_realm_unset",
                    "message": (
                        "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                        "国际服 (international), then call poe2_init "
                        "(or `poe2 init <cn|international>`)."
                    ),
                    "action": "poe2_init",
                }
            ],
        }
    return payload


def _extract_fast_controls(
    args: list[str],
) -> tuple[bool, bool, list[str], str | None, int | None, list[str]] | None:
    """Extract universal output flags from anywhere in argv; return None to fall back."""
    compact = False
    full = False
    fields_raw: list[str] = []
    json_out: str | None = None
    max_bytes: int | None = None
    cleaned: list[str] = []

    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        if tok in ("--", "--help", "-h", "--open-browser"):
            return None
        if tok == "--compact":
            compact = True
            i += 1
            continue
        if tok == "--full":
            full = True
            i += 1
            continue
        if tok == "--fields":
            if i + 1 >= n:
                return None
            fields_raw.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("--fields="):
            fields_raw.append(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--json-out":
            if i + 1 >= n:
                return None
            json_out = args[i + 1]
            i += 2
            continue
        if tok.startswith("--json-out="):
            json_out = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--max-bytes":
            if i + 1 >= n:
                return None
            try:
                parsed = int(args[i + 1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 2
            continue
        if tok.startswith("--max-bytes="):
            try:
                parsed = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    return compact, full, fields_raw, json_out, max_bytes, cleaned


def _emit_fast_json(
    payload: Any,
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
    include_runtime_notices: bool = True,
) -> bool:
    import json

    if include_runtime_notices and isinstance(payload, dict):
        attached = _fast_attach_runtime_notices(payload)
        if attached is None:
            return False
        payload = attached

    env_limit = "" if full else os.environ.get("POE2BRAIN_MAX_JSON_BYTES", "").strip()
    needs_guard = bool(
        compact or fields_raw or json_out is not None or max_bytes is not None or env_limit
    )
    if needs_guard:
        from pathlib import Path

        from poe2brain.output_guard import (
            OutputControls,
            parse_fields_spec,
            serialize_json_payload,
        )

        controls = OutputControls(
            compact=compact,
            fields=parse_fields_spec(fields_raw),
            json_out=Path(json_out) if json_out is not None else None,
            max_bytes=max_bytes,
            full=full,
        )
        serialized = serialize_json_payload(payload, controls)
    else:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)

    sys.stdout.write(serialized + "\n")
    sys.stdout.flush()
    if not full and len(serialized.encode("utf-8")) > _LARGE_PAYLOAD_THRESHOLD_BYTES:
        kb = len(serialized.encode("utf-8")) / 1024.0
        sys.stderr.write(
            f"[poe2-hint] JSON output is {kb:.1f} KB — "
            "narrow with --fields, --compact, --json-out <file>, or pass --full to silence.\n"
        )
        sys.stderr.flush()
    return True


def _emit_domain_error(
    exc: Exception,
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int:
    from poe2brain.output_guard import classify_error_code

    err_type = type(exc).__name__
    msg = str(exc)
    if err_type == "RemovedLeverError":
        payload: dict[str, Any] = {
            "ok": False,
            "error": msg,
            "error_type": "RemovedLeverError",
            "lever_name": getattr(exc, "lever_name", None),
            "patch_note": getattr(exc, "patch_note", None),
            "hint": _REMOVED_LEVER_HINT,
        }
    elif isinstance(exc, LookupError) and not isinstance(exc, KeyError):
        payload = {
            "ok": False,
            "error": msg,
            "error_type": err_type,
            "hint": (
                "Run 'poe2 wiki ascendancy' / poe2_inspect_ascendancy() with no arguments to list "
                "all playable PoE2 classes and Ascendancies."
            ),
        }
    elif "http" in err_type.lower() or "timeout" in err_type.lower():
        payload = {
            "ok": False,
            "error": msg,
            "error_type": err_type,
            "hint": "Upstream PoE2 trade/economy HTTP call failed or timed out; retry shortly.",
        }
    else:
        payload = {
            "ok": False,
            "error": msg,
            "error_type": err_type,
            "hint": "Verify input parameters against 'poe2 wiki' or SKILL.md.",
        }
    payload["error_code"] = classify_error_code(exc, error_type=err_type, message=msg)
    _emit_fast_json(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=False,
    )
    return 1


# ---------------------------------------------------------------------------
# Pure-stdlib zero-Pydantic SQLite engine for `craft sweetspot` & `craft odds`
# ---------------------------------------------------------------------------


def _norm_key(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _strip_numbers_to_pattern(text: str) -> str:
    import re

    t = re.sub(r"\(\d+(?:\.\d+)?\s*[-\u2013]\s*\d+(?:\.\d+)?\)", "#", text)
    t = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", t)
    t = re.sub(r"[+-]+#", "#", t)
    t = re.sub(r"\s+", " ", t).strip().lower()
    return t


def _extract_primary_roll_bounds(stat_text: str) -> tuple[float, float] | None:
    import re

    m = re.search(r"\((\d+(?:\.\d+)?)\s*[-\u2013]\s*(\d+(?:\.\d+)?)\)", stat_text)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        return (min(lo, hi), max(lo, hi))
    m2 = re.search(r"(?<![a-zA-Z])[+-]?(\d+(?:\.\d+)?)", stat_text)
    if m2:
        v = float(m2.group(1))
        return (v, v)
    return None


def _sql_resolve_base(conn: Any, base_str: str) -> dict[str, Any]:
    import json
    import re

    clean = base_str.strip()
    for prefix in ("Superior ", "Exceptional ", "Runeforged ", "Runemastered "):
        if clean.startswith(prefix):
            clean = clean[len(prefix) :].strip()
    if clean.lower() == "precursor tablet":
        clean = "Irradiated Tablet"
    elif "precursor tablet" in clean.lower():
        clean = re.sub(r"\bPrecursor\s+Tablet\b", "Tablet", clean, flags=re.I).strip()

    row = conn.execute(
        """
        SELECT id, name, item_class, poe2db_slug, drop_level,
               max_prefixes, max_suffixes, tags_json, is_live_poe2
        FROM base_items
        WHERE lower(name) = lower(?) AND poe2db_slug IS NOT NULL
        ORDER BY is_live_poe2 DESC, drop_level DESC
        LIMIT 1
        """,
        (clean,),
    ).fetchone()

    if row is None:
        slug_rows = conn.execute(
            """
            SELECT id, name, item_class, poe2db_slug, drop_level,
                   max_prefixes, max_suffixes, tags_json, is_live_poe2
            FROM base_items
            WHERE lower(poe2db_slug) = lower(?)
            ORDER BY is_live_poe2 DESC, drop_level DESC
            """,
            (clean.replace(" ", "_"),),
        ).fetchall()
        if slug_rows:
            slug_rows.sort(
                key=lambda r: (
                    sum(1 for t in json.loads(r[7]) if t.startswith("no_")),
                    -int(r[8]),
                    -int(r[4]),
                )
            )
            row = slug_rows[0]

    if row is None:
        stripped = re.sub(r"^(Expert|Advanced)\s+", "", clean, flags=re.I)
        row = conn.execute(
            """
            SELECT id, name, item_class, poe2db_slug, drop_level,
                   max_prefixes, max_suffixes, tags_json, is_live_poe2
            FROM base_items
            WHERE lower(name) LIKE '%' || lower(?) || '%' AND poe2db_slug IS NOT NULL
            ORDER BY is_live_poe2 DESC, drop_level DESC
            LIMIT 1
            """,
            (stripped,),
        ).fetchone()

    if row is None:
        slug_probe = clean.replace(" ", "_")
        srow = conn.execute(
            "SELECT base_group_slug FROM mod_tiers WHERE lower(base_group_slug) = lower(?) LIMIT 1",
            (slug_probe,),
        ).fetchone()
        if srow is not None:
            canon_slug = str(srow[0])
            is_small = any(
                k in canon_slug for k in ("Tablet", "Ruby", "Emerald", "Sapphire", "Diamond")
            )
            max_ps = (
                2 if is_small else (1 if "Flask" in canon_slug or canon_slug == "Charms" else 3)
            )
            return {
                "id": f"Slug/{canon_slug}",
                "name": canon_slug.replace("_", " "),
                "item_class": canon_slug,
                "poe2db_slug": canon_slug,
                "drop_level": 1,
                "max_prefixes": max_ps,
                "max_suffixes": max_ps,
                "tags": ("default",),
            }
        raise ValueError(f"Could not resolve PoE2 base item or class slug: {base_str!r}")

    return {
        "id": str(row[0]),
        "name": str(row[1]),
        "item_class": str(row[2]),
        "poe2db_slug": str(row[3]),
        "drop_level": int(row[4]),
        "max_prefixes": int(row[5]),
        "max_suffixes": int(row[6]),
        "tags": tuple(json.loads(row[7])),
    }


def _sql_load_levers(conn: Any) -> list[dict[str, Any]]:
    import json

    rows = conn.execute(
        """
        SELECT lever_id, name, category, min_mod_level_floor, max_item_level,
               is_active_drop_in_patch, target_classes_json, forced_mods_json
        FROM crafting_levers
        """
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "lever_id": str(r[0]),
                "name": str(r[1]),
                "category": str(r[2]),
                "min_mod_level_floor": int(r[3]) if r[3] is not None else None,
                "max_item_level": int(r[4]) if r[4] is not None else None,
                "is_active": bool(r[5]),
                "target_item_classes": tuple(json.loads(r[6])) if r[6] else (),
                "forced_mods": json.loads(r[7]) if r[7] else {},
            }
        )
    return out


def _sql_resolve_lever(levers: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    """Resolve an active lever by name/id/alias; return None if legacy/removed/unknown."""
    q_norm = _norm_key(query)
    if not q_norm:
        return None
    alias_id = _LEVER_ALIASES.get(q_norm)
    by_id = {lv["lever_id"]: lv for lv in levers}
    by_name = {_norm_key(lv["name"]): lv for lv in levers}

    hit = (
        by_id.get(alias_id)
        if alias_id is not None
        else (by_id.get(q_norm) or by_name.get(q_norm))
    )
    if hit is None:
        matches = [
            lv
            for lv in levers
            if q_norm in lv["lever_id"] or q_norm in _norm_key(lv["name"])
        ]
        if len(matches) == 1:
            hit = matches[0]
    if hit is None or not hit["is_active"]:
        return None
    return hit


def _sql_load_mod_tiers(conn: Any, base_slug: str) -> list[dict[str, Any]]:
    import json

    rows = conn.execute(
        """
        SELECT mod_id, mod_type, family_id, families_json, source_pool,
               affix_side, affix_name, display_tier, required_level, weight,
               boss_tag, adds_tags_json, spawn_weights_json, mod_tags_json, stat_text
        FROM mod_tiers
        WHERE base_group_slug = ?
        ORDER BY affix_side, mod_type, display_tier
        """,
        (base_slug,),
    ).fetchall()
    parsed: list[dict[str, Any]] = []
    for r in rows:
        sw_raw = json.loads(r[12])
        sw_tuples = tuple((str(x["tag"]), int(x["weight"])) for x in sw_raw if isinstance(x, dict))
        parsed.append(
            {
                "mod_id": str(r[0]),
                "mod_type": str(r[1]),
                "family_id": str(r[2]),
                "families": tuple(json.loads(r[3])),
                "source_pool": str(r[4]),
                "affix_side": str(r[5]),
                "affix_name": str(r[6] or ""),
                "display_tier": int(r[7]),
                "required_level": int(r[8]),
                "weight": int(r[9]),
                "boss_tag": str(r[10]) if r[10] is not None else None,
                "adds_tags": tuple(json.loads(r[11])),
                "spawn_weights": sw_tuples,
                "mod_tags": tuple(json.loads(r[13])),
                "stat_text": str(r[14]),
            }
        )
    return parsed


def _sql_resolve_target(
    all_mods: list[dict[str, Any]],
    base_slug: str,
    target_str: str,
    ilvl: int,
) -> dict[str, Any] | None:
    """Resolve target query matching PoolCatalog.resolve_target; return None to fall back."""
    import re

    query = target_str.strip()
    max_tier: int | None = 1
    explicit_tier_given = False
    tm = re.match(r"^[Tt](?:ier\s*)?(\d+)\+?\s+(.+)$", query)
    if tm:
        explicit_tier_given = True
        max_tier = int(tm.group(1))
        query = tm.group(2).strip()

    requested_val: float | None = None
    if not explicit_tier_given:
        vm = re.search(r"(?<![a-zA-Z])[+-]?(\d+(?:\.\d+)?)", query)
        if vm:
            requested_val = float(vm.group(1))

    candidates = [m for m in all_mods if m["affix_side"] in ("prefix", "suffix")]
    if not candidates:
        raise ValueError(f"No prefix/suffix modifiers found for base_slug={base_slug!r}")

    q_low = query.lower()
    exact_id = [
        m
        for m in candidates
        if m["mod_id"].lower() == q_low or m["mod_id"].rstrip("_").lower() == q_low.rstrip("_")
    ]
    if exact_id:
        hit = exact_id[0]
        same_ladder = [
            m
            for m in candidates
            if m["source_pool"] == hit["source_pool"]
            and m["mod_type"] == hit["mod_type"]
            and m["display_tier"] <= hit["display_tier"]
            and m["required_level"] <= ilvl
        ]
        chosen = same_ladder or [hit]
        return {
            "label": f"{hit['stat_text']} (T{hit['display_tier']}+)",
            "affix_side": hit["affix_side"],
            "mod_type": hit["mod_type"],
            "family_id": hit["family_id"],
            "matching_mod_ids": frozenset(m["mod_id"] for m in chosen),
            "matching_entries": tuple(chosen),
        }

    by_type = [
        m
        for m in candidates
        if m["mod_type"].lower() == q_low or m["family_id"].lower() == q_low
    ]
    if not by_type:
        raw_tokens = [
            tok.lstrip("+")
            for tok in re.split(r"\s+", re.sub(r"[^a-z0-9+%]+", " ", q_low))
            if tok.lstrip("+")
        ]
        word_tokens = [t for t in raw_tokens if not re.fullmatch(r"\d+%?", t)]
        scored: list[tuple[int, str, str]] = []
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for m in candidates:
            grouped.setdefault((m["source_pool"], m["mod_type"]), []).append(m)

        for (spool, mtype), mlist in grouped.items():
            sample_text = " ".join(
                f"{x['stat_text']} {x['affix_name']} {x['mod_type']} {x['boss_tag'] or ''}"
                for x in mlist
            ).lower()
            tok_ok = raw_tokens and all(t in sample_text for t in raw_tokens)
            word_ok = (
                not tok_ok
                and requested_val is not None
                and len(word_tokens) >= 2
                and all(t in sample_text for t in word_tokens)
                and any(
                    (b := _extract_primary_roll_bounds(x["stat_text"])) is not None
                    and b[0] <= requested_val <= b[1]
                    for x in mlist
                )
            )
            if q_low in sample_text or tok_ok or word_ok:
                pool_bonus = 100 if spool == "normal" else (60 if spool == "desecrated" else 40)
                exact_sub = 50 if any(q_low in x["stat_text"].lower() for x in mlist) else 0
                shortest = min(len(x["stat_text"]) for x in mlist)
                scored.append((pool_bonus + exact_sub - shortest, spool, mtype))

        if not scored:
            # May match a forced essence/alloy mod not present in mod_tiers for base_slug
            return None
        scored.sort(reverse=True)
        best_pool, best_type = scored[0][1], scored[0][2]
        by_type = [
            m for m in candidates if m["source_pool"] == best_pool and m["mod_type"] == best_type
        ]
    else:
        normal_only = [m for m in by_type if m["source_pool"] == "normal"]
        if normal_only:
            first_type = normal_only[0]["mod_type"]
            by_type = [m for m in normal_only if m["mod_type"] == first_type]

    ilvl_ok = [m for m in by_type if m["required_level"] <= ilvl]
    if not ilvl_ok:
        raise ValueError(
            f"Target {query!r} on {base_slug!r} requires higher item level than ilvl={ilvl}"
        )
    ilvl_ok.sort(key=lambda m: m["display_tier"])
    best_avail = ilvl_ok[0]["display_tier"]
    eff_max_tier = (
        max(best_avail, max_tier) if max_tier is not None else ilvl_ok[-1]["display_tier"]
    )
    chosen = [m for m in ilvl_ok if m["display_tier"] <= eff_max_tier]
    if requested_val is not None and not explicit_tier_given:
        val_hits = [
            m
            for m in ilvl_ok
            if (b := _extract_primary_roll_bounds(m["stat_text"])) is not None
            and b[1] >= requested_val
        ]
        if val_hits:
            chosen = val_hits
            eff_max_tier = max(m["display_tier"] for m in chosen)

    top = chosen[0]
    top_line_pat = _strip_numbers_to_pattern(top["stat_text"].splitlines()[0])
    chosen_bounds = [
        b[0] for m in chosen if (b := _extract_primary_roll_bounds(m["stat_text"])) is not None
    ]
    min_roll_floor = (
        requested_val
        if requested_val is not None
        else (min(chosen_bounds) if chosen_bounds else None)
    )
    chosen_ids = {m["mod_id"] for m in chosen}
    for cand in candidates:
        if cand["mod_id"] in chosen_ids or cand["required_level"] > ilvl:
            continue
        if cand["source_pool"] == top["source_pool"] and cand["mod_type"] == top["mod_type"]:
            continue
        if cand["affix_side"] != top["affix_side"] or cand["family_id"] != top["family_id"]:
            continue
        if cand["source_pool"] not in ("essence", "perfect_essence", "alloy", "desecrated"):
            continue
        matching_line = next(
            (
                ln
                for ln in cand["stat_text"].splitlines()
                if _strip_numbers_to_pattern(ln) == top_line_pat
            ),
            None,
        )
        if matching_line is None:
            continue
        if min_roll_floor is not None:
            cb = _extract_primary_roll_bounds(matching_line)
            if cb is not None and cb[1] >= min_roll_floor:
                chosen.append(cand)
                chosen_ids.add(cand["mod_id"])

    label = f"{top['stat_text']} (<=T{eff_max_tier})"
    return {
        "label": label,
        "affix_side": top["affix_side"],
        "mod_type": top["mod_type"],
        "family_id": top["family_id"],
        "matching_mod_ids": frozenset(m["mod_id"] for m in chosen),
        "matching_entries": tuple(chosen),
    }


def _sql_is_tag_eligible(mod: dict[str, Any], effective_tags: set[str]) -> bool:
    sw = mod["spawn_weights"]
    if not sw:
        mtags = mod["mod_tags"]
        if "fire" in mtags and "caster" in mtags and "no_fire_spell_mods" in effective_tags:
            return False
        if "cold" in mtags and "caster" in mtags and "no_cold_spell_mods" in effective_tags:
            return False
        if (
            "lightning" in mtags
            and "caster" in mtags
            and "no_lightning_spell_mods" in effective_tags
        ):
            return False
        if "chaos" in mtags and "caster" in mtags and "no_chaos_spell_mods" in effective_tags:
            return False
        if (
            "physical" in mtags
            and "caster" in mtags
            and "no_physical_spell_mods" in effective_tags
        ):
            return False
        return True
    for tag, weight in sw:
        if tag in effective_tags:
            if tag == "default":
                return weight > 0 or mod["weight"] > 0
            return weight > 0
    return True


def _sql_eligible_pool(
    all_mods: list[dict[str, Any]],
    base_tags: set[str],
    *,
    ilvl: int,
    source_pool: str,
    side_constraint: str | None,
    min_mod_level: int,
    blocked_families: frozenset[str] = frozenset(),
) -> list[tuple[dict[str, Any], int]]:
    if source_pool == "desecrated_combined":
        pool_set = ("normal", "desecrated")
    else:
        pool_set = (source_pool,)

    eff_tags = set(base_tags)
    eff_tags.add("default")

    raw_eligible: list[tuple[dict[str, Any], int]] = []
    for m in all_mods:
        if m["source_pool"] not in pool_set:
            continue
        side = m["affix_side"]
        if side not in ("prefix", "suffix"):
            continue
        if side_constraint is not None and side != side_constraint:
            continue
        if m["required_level"] > ilvl or m["weight"] <= 0:
            continue
        if blocked_families and any(f in blocked_families for f in m["families"]):
            continue
        if not _sql_is_tag_eligible(m, eff_tags):
            continue
        raw_eligible.append((m, m["weight"]))

    if min_mod_level <= 1:
        return raw_eligible

    by_family: dict[tuple[str, str], list[tuple[dict[str, Any], int]]] = {}
    for m, w in raw_eligible:
        by_family.setdefault((m["family_id"], m["affix_side"]), []).append((m, w))

    filtered: list[tuple[dict[str, Any], int]] = []
    for entries in by_family.values():
        meets = [(m, w) for m, w in entries if m["required_level"] >= min_mod_level]
        if meets:
            filtered.extend(meets)
        else:
            best_req = max(m["required_level"] for m, _ in entries)
            filtered.extend((m, w) for m, w in entries if m["required_level"] == best_req)
    return filtered


def _sql_confidence_tries(
    hit_probability: float,
    step_cost_exalted: float | None = None,
) -> dict[str, Any]:
    import math

    p = float(hit_probability)
    if p <= 0.0:
        return {
            "tries_mean": None,
            "tries_63": None,
            "tries_80": None,
            "tries_90": None,
            "cost_63_ex": None,
            "cost_80_ex": None,
            "cost_90_ex": None,
        }
    if p >= 1.0:
        t63 = t80 = t90 = 1
        t_mean = 1.0
    else:
        log_q = math.log1p(-p)
        t_mean = round(1.0 / p, 3)
        t63 = max(1, int(math.ceil(math.log(1.0 - 0.63212) / log_q)))
        t80 = max(1, int(math.ceil(math.log(0.20) / log_q)))
        t90 = max(1, int(math.ceil(math.log(0.10) / log_q)))

    return {
        "tries_mean": t_mean,
        "tries_63": t63,
        "tries_80": t80,
        "tries_90": t90,
        "cost_63_ex": round(step_cost_exalted * t63, 3) if step_cost_exalted is not None else None,
        "cost_80_ex": round(step_cost_exalted * t80, 3) if step_cost_exalted is not None else None,
        "cost_90_ex": round(step_cost_exalted * t90, 3) if step_cost_exalted is not None else None,
    }


def _sql_simulate_odds_trials(
    hit_probability: float,
    step_cost_exalted: float | None,
    n_trials: int,
    *,
    seed: int = 42,
) -> dict[str, Any]:
    import math
    import random

    if n_trials < 1:
        raise ValueError(f"--simulate must be >= 1, got {n_trials}")
    p = float(hit_probability)
    if p <= 0.0:
        return {
            "sim_trials": n_trials,
            "sim_mean_tries": None,
            "sim_p50_tries": None,
            "sim_p80_tries": None,
            "sim_p90_tries": None,
            "sim_mean_cost_ex": None,
            "sim_p80_cost_ex": None,
        }
    if p >= 1.0:
        c1 = round(step_cost_exalted, 3) if step_cost_exalted is not None else None
        return {
            "sim_trials": n_trials,
            "sim_mean_tries": 1.0,
            "sim_p50_tries": 1,
            "sim_p80_tries": 1,
            "sim_p90_tries": 1,
            "sim_mean_cost_ex": c1,
            "sim_p80_cost_ex": c1,
        }

    rng = random.Random(seed)
    log_q = math.log1p(-p)
    samples: list[int] = []
    total_tries = 0
    for _ in range(n_trials):
        u = rng.random()
        if u < 1e-15:
            u = 1e-15
        tries = 1 + int(math.floor(math.log(u) / log_q))
        samples.append(tries)
        total_tries += tries

    samples.sort()

    def _q(prob: float) -> int:
        idx = min(n_trials - 1, max(0, int(math.ceil(prob * n_trials)) - 1))
        return samples[idx]

    mean_tries_raw = total_tries / n_trials
    p50 = _q(0.50)
    p80 = _q(0.80)
    p90 = _q(0.90)
    return {
        "sim_trials": n_trials,
        "sim_mean_tries": round(mean_tries_raw, 3),
        "sim_p50_tries": p50,
        "sim_p80_tries": p80,
        "sim_p90_tries": p90,
        "sim_mean_cost_ex": (
            round(step_cost_exalted * mean_tries_raw, 3)
            if step_cost_exalted is not None
            else None
        ),
        "sim_p80_cost_ex": (
            round(step_cost_exalted * p80, 3) if step_cost_exalted is not None else None
        ),
    }


def _sql_single_draw_hit_prob(
    eligible: list[tuple[dict[str, Any], int]],
    target_mod_ids: set[str],
    *,
    side_split: bool = False,
) -> float:
    if not eligible:
        return 0.0
    if not side_split:
        tot_w = sum(w for _, w in eligible if w > 0)
        if tot_w <= 0:
            return 0.0
        hit_w = sum(w for m, w in eligible if w > 0 and m["mod_id"] in target_mod_ids)
        return hit_w / tot_w

    w_p = h_p = w_s = h_s = 0
    for m, w in eligible:
        if w <= 0:
            continue
        is_hit = m["mod_id"] in target_mod_ids
        if m["affix_side"] == "prefix":
            w_p += w
            if is_hit:
                h_p += w
        elif m["affix_side"] == "suffix":
            w_s += w
            if is_hit:
                h_s += w
    if w_p > 0 and w_s > 0:
        return 0.5 * (h_p / w_p) + 0.5 * (h_s / w_s)
    if w_p > 0:
        return h_p / w_p
    if w_s > 0:
        return h_s / w_s
    return 0.0


def _sql_build_block_summary(
    *,
    blocked_groups: list[str],
    eval_dicts: list[dict[str, Any]],
    unblocked_eval_dicts: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    primary = eval_dicts[0] if eval_dicts else {}
    blocked_p = float(primary.get("hit_probability") or 0.0)
    if not blocked_groups or not unblocked_eval_dicts:
        return {
            "blocked_groups": list(blocked_groups),
            "blocked_weight": 0,
            "unblocked_hit_probability": round(blocked_p, 6),
            "blocked_hit_probability": round(blocked_p, 6),
            "probability_gain_pct": 0.0,
        }
    primary_lid = primary.get("lever_id")
    base_ev = next(
        (e for e in unblocked_eval_dicts if e.get("lever_id") == primary_lid),
        unblocked_eval_dicts[0],
    )
    unblocked_p = float(base_ev.get("hit_probability") or 0.0)
    unblocked_w = int(base_ev.get("eligible_pool_weight") or 0)
    blocked_w = int(primary.get("eligible_pool_weight") or 0)
    removed_w = max(0, unblocked_w - blocked_w) if eval_dicts else 0
    gain_pct = (
        round(((blocked_p - unblocked_p) / unblocked_p) * 100.0, 2) if unblocked_p > 0.0 else 0.0
    )
    return {
        "blocked_groups": list(blocked_groups),
        "blocked_weight": removed_w,
        "unblocked_hit_probability": round(unblocked_p, 6),
        "blocked_hit_probability": round(blocked_p, 6),
        "probability_gain_pct": gain_pct,
    }


def _sql_exact_three_choice_unveil_prob(
    eligible: list[tuple[dict[str, Any], int]],
    target_mod_ids: set[str],
) -> float:
    total_w = 0
    hit_w = 0
    n_miss = 0
    miss_counts: dict[int, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        total_w += w
        if m["mod_id"] in target_mod_ids:
            hit_w += w
        else:
            n_miss += 1
            miss_counts[w] = miss_counts.get(w, 0) + 1
    if total_w <= 0 or hit_w <= 0:
        return 0.0
    if n_miss < 3:
        return 1.0

    miss_w_sum = total_w - hit_w
    weight_counts = list(miss_counts.items())
    n_g = len(weight_counts)
    p_all_three_miss = 0.0
    for i in range(n_g):
        wi, ci = weight_counts[i]
        rem1 = total_w - wi
        if rem1 <= 0:
            continue
        p1 = (ci * wi) / total_w
        inner = 0.0
        if ci >= 2:
            rem2 = rem1 - wi
            rem_miss_w = miss_w_sum - 2 * wi
            if rem2 > 0 and rem_miss_w > 0:
                inner += (((ci - 1) * wi) / rem1) * (rem_miss_w / rem2)
        for j in range(n_g):
            if i == j:
                continue
            wj, cj = weight_counts[j]
            rem2 = rem1 - wj
            rem_miss_w = miss_w_sum - wi - wj
            if rem2 > 0 and rem_miss_w > 0:
                inner += ((cj * wj) / rem1) * (rem_miss_w / rem2)
        p_all_three_miss += p1 * inner
    return max(0.0, min(1.0, 1.0 - p_all_three_miss))


def _sql_eval_alchemy_hit_prob(
    elig_all: list[tuple[dict[str, Any], int]],
    target_mod_ids: set[str],
    max_p: int,
    max_s: int,
    *,
    side_split: bool = False,
) -> tuple[float, int, int]:
    tw = sum(w for _, w in elig_all)
    hw = sum(w for m, w in elig_all if m["mod_id"] in target_mod_ids)
    if tw <= 0 or hw <= 0:
        return 0.0, tw, hw

    elig_p = [(m, w) for m, w in elig_all if m["affix_side"] == "prefix"]
    elig_s = [(m, w) for m, w in elig_all if m["affix_side"] == "suffix"]

    def _side_stats(pool: list[tuple[dict[str, Any], int]]) -> tuple[float, float, float, float]:
        f_tot: dict[str, int] = {}
        f_hit: dict[str, int] = {}
        for m, w in pool:
            if w <= 0:
                continue
            fid = m["family_id"]
            f_tot[fid] = f_tot.get(fid, 0) + w
            if m["mod_id"] in target_mod_ids:
                f_hit[fid] = f_hit.get(fid, 0) + w
        w_sum = float(sum(f_tot.values()))
        m_sum = float(sum(f_tot[f] - f_hit.get(f, 0) for f in f_tot))
        if m_sum <= 0.0:
            return w_sum, 0.0, 0.0, 0.0
        e_w_rem = sum((f_tot[f] - f_hit.get(f, 0)) * f_tot[f] for f in f_tot) / m_sum
        e_m_rem = sum((f_tot[f] - f_hit.get(f, 0)) ** 2 for f in f_tot) / m_sum
        return w_sum, m_sum, e_w_rem, e_m_rem

    w_p, m_p, ew_p, em_p = _side_stats(elig_p)
    w_s, m_s, ew_s, em_s = _side_stats(elig_s)

    dp: dict[tuple[int, int], float] = {(0, 0): 1.0}
    n_draws = min(4, max_p + max_s)
    for _ in range(n_draws):
        nxt_dp: dict[tuple[int, int], float] = {}
        for (pu, su), prob_miss_so_far in dp.items():
            if prob_miss_so_far <= 0.0:
                continue
            rem_wp = max(0.0, w_p - pu * ew_p) if pu < max_p else 0.0
            rem_mp = max(0.0, min(rem_wp, m_p - pu * em_p)) if pu < max_p else 0.0
            rem_ws = max(0.0, w_s - su * ew_s) if su < max_s else 0.0
            rem_ms = max(0.0, min(rem_ws, m_s - su * em_s)) if su < max_s else 0.0
            denom = rem_wp + rem_ws
            if denom <= 0.0:
                nxt_dp[(pu, su)] = nxt_dp.get((pu, su), 0.0) + prob_miss_so_far
                continue
            if side_split and rem_wp > 0.0 and rem_ws > 0.0:
                if rem_mp > 0.0:
                    nxt_dp[(pu + 1, su)] = nxt_dp.get(
                        (pu + 1, su), 0.0
                    ) + prob_miss_so_far * 0.5 * (rem_mp / rem_wp)
                if rem_ms > 0.0:
                    nxt_dp[(pu, su + 1)] = nxt_dp.get(
                        (pu, su + 1), 0.0
                    ) + prob_miss_so_far * 0.5 * (rem_ms / rem_ws)
            else:
                if rem_mp > 0.0:
                    nxt_dp[(pu + 1, su)] = nxt_dp.get((pu + 1, su), 0.0) + prob_miss_so_far * (
                        rem_mp / denom
                    )
                if rem_ms > 0.0:
                    nxt_dp[(pu, su + 1)] = nxt_dp.get((pu, su + 1), 0.0) + prob_miss_so_far * (
                        rem_ms / denom
                    )
        dp = nxt_dp
    return max(0.0, min(1.0, 1.0 - sum(dp.values()))), tw, hw


def _sql_load_ref_prices(conn: Any) -> dict[str, float]:
    prices: dict[str, float] = {}
    for key, kind, exalted in conn.execute(
        "SELECT key, kind, exalted FROM reference_crafting_prices"
    ):
        if str(kind) != "category" and float(exalted) > 0:
            prices[_norm_key(str(key))] = float(exalted)
    prices.setdefault("exalted_orb", 1.0)
    prices.setdefault("exalted", 1.0)
    return prices


def _try_sql_sweetspot(
    *,
    base: str,
    targets: list[str],
    lever_name: str,
    min_ilvl: int,
    max_ilvl: int,
) -> dict[str, Any] | None:
    """Zero-Pydantic SQLite exact implementation of `find_craft_sweetspot` (<30 ms)."""
    if not (
        base.isascii()
        and lever_name.isascii()
        and all(t.isascii() for t in targets)
        and targets
        and min_ilvl >= 1
        and max_ilvl >= min_ilvl
    ):
        return None

    import sqlite3

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        base_entry = _sql_resolve_base(conn, base)
        levers = _sql_load_levers(conn)
        lever = _sql_resolve_lever(levers, lever_name)
        if lever is None:
            return None
        if lever["category"] not in ("orb", "bone") or lever["min_mod_level_floor"] is None:
            return None

        eff_max_ilvl = max_ilvl
        if lever["max_item_level"] is not None:
            eff_max_ilvl = min(eff_max_ilvl, lever["max_item_level"])
            if eff_max_ilvl < min_ilvl:
                raise ValueError(
                    f"{lever['name']} has max item level {lever['max_item_level']}, "
                    f"below min_ilvl={min_ilvl}."
                )

        is_bone = lever["category"] == "bone"
        pool_mode = "desecrated_combined" if is_bone else "normal"
        active_pools = ("normal", "desecrated") if is_bone else ("normal",)
        floor = lever["min_mod_level_floor"] or 1

        all_mods = _sql_load_mod_tiers(conn, base_entry["poe2db_slug"])
        specs: list[dict[str, Any]] = []
        for t in targets:
            sp = _sql_resolve_target(all_mods, base_entry["poe2db_slug"], t, max(100, eff_max_ilvl))
            if sp is None:
                return None
            specs.append(sp)

        all_target_ids: set[str] = set()
        target_family_ids: set[str] = set()
        sides_set: set[str] = set()
        per_target_min_unlocks: list[int] = []
        for sp in specs:
            rollable = [
                e
                for e in sp["matching_entries"]
                if e["source_pool"] in active_pools and e["weight"] > 0
            ]
            if not rollable:
                raise ValueError(
                    f"Target {sp['label']!r} has no weighted rollable tiers for {lever['name']} "
                    f"on {base_entry['name']} ({base_entry['poe2db_slug']})."
                )
            per_target_min_unlocks.append(min(e["required_level"] for e in rollable))
            all_target_ids.update(e["mod_id"] for e in rollable)
            target_family_ids.add(sp["family_id"])
            sides_set.add(sp["affix_side"])

        unlock_ilvl = max(min_ilvl, max(per_target_min_unlocks))
        if unlock_ilvl > eff_max_ilvl:
            raise ValueError(
                f"Targets require ilvl >= {unlock_ilvl}, exceeding max_ilvl={eff_max_ilvl}."
            )

        if sides_set == {"prefix"}:
            side_constraint: str | None = "prefix"
        elif sides_set == {"suffix"}:
            side_constraint = "suffix"
        else:
            side_constraint = None

        raw_levels: set[int] = {
            m["required_level"]
            for m in all_mods
            if m["source_pool"] in active_pools
            and m["weight"] > 0
            and m["affix_side"] in sides_set
            and unlock_ilvl <= m["required_level"] <= eff_max_ilvl
        }
        raw_levels.add(unlock_ilvl)
        for anchor in (75, 81, 82, 84):
            if unlock_ilvl <= anchor <= eff_max_ilvl:
                raw_levels.add(anchor)
        candidate_ilvls = sorted(raw_levels)
        base_tags = set(base_entry["tags"])

        def _eval_at_ilvl(
            ilvl_val: int,
        ) -> tuple[list[tuple[dict[str, Any], int]], int, int, float]:
            elig = _sql_eligible_pool(
                all_mods,
                base_tags,
                ilvl=ilvl_val,
                source_pool=pool_mode,
                side_constraint=side_constraint,
                min_mod_level=floor,
            )
            tot_w = sum(w for _, w in elig)
            hit_w = sum(w for m, w in elig if m["mod_id"] in all_target_ids)
            if is_bone:
                prob = _sql_exact_three_choice_unveil_prob(elig, all_target_ids)
            else:
                prob = (hit_w / tot_w) if tot_w > 0 else 0.0
            return elig, tot_w, hit_w, prob

        breakpoints: list[dict[str, Any]] = []
        exact_probs: dict[int, float] = {}
        elig_by_ilvl: dict[int, list[tuple[dict[str, Any], int]]] = {}

        for cand_ilvl in candidate_ilvls:
            elig, tot_w, hit_w, prob = _eval_at_ilvl(cand_ilvl)
            exact_probs[cand_ilvl] = prob
            elig_by_ilvl[cand_ilvl] = elig
            new_dil_w: dict[str, int] = {}
            new_dil_tot = 0
            for m, w in elig:
                if m["required_level"] == cand_ilvl and m["mod_id"] not in all_target_ids:
                    new_dil_tot += w
                    fid = m["family_id"]
                    new_dil_w[fid] = new_dil_w.get(fid, 0) + w
            sorted_fams = [
                fam for fam, _ in sorted(new_dil_w.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
            breakpoints.append(
                {
                    "ilvl": cand_ilvl,
                    "eligible_pool_weight": tot_w,
                    "target_weight": hit_w,
                    "hit_probability_pct": round(prob * 100.0, 4),
                    "expected_attempts": round(1.0 / prob, 3) if prob > 0.0 else None,
                    "newly_unlocked_dilution_families": sorted_fams,
                    "newly_unlocked_dilution_weight": new_dil_tot,
                }
            )

        best_bp = max(
            breakpoints,
            key=lambda bp: (round(exact_probs[bp["ilvl"]], 10), -bp["ilvl"]),
        )
        opt_ilvl: int = best_bp["ilvl"]
        opt_prob = exact_probs[opt_ilvl]

        def _ref_prob(ref_ilvl: int) -> float | None:
            if ref_ilvl < unlock_ilvl:
                return None
            if lever["max_item_level"] is not None and ref_ilvl > lever["max_item_level"]:
                return None
            if ref_ilvl in exact_probs:
                return exact_probs[ref_ilvl]
            _, _, _, p = _eval_at_ilvl(ref_ilvl)
            return p

        p82 = _ref_prob(82)
        p84 = _ref_prob(84)
        imp82 = (
            round(((opt_prob - p82) / p82) * 100.0, 2) if (p82 is not None and p82 > 0) else None
        )
        imp84 = (
            round(((opt_prob - p84) / p84) * 100.0, 2) if (p84 is not None and p84 > 0) else None
        )

        elig_opt_ids = {m["mod_id"] for m, _ in elig_by_ilvl[opt_ilvl]}
        elig_max = elig_by_ilvl[candidate_ilvls[-1]]
        traps_acc: dict[tuple[str, str], dict[str, Any]] = {}
        for m, w in elig_max:
            if m["mod_id"] in all_target_ids or m["mod_id"] in elig_opt_ids:
                continue
            if m["required_level"] <= opt_ilvl:
                continue
            key = (m["family_id"], m["affix_side"])
            if key not in traps_acc:
                st_txt = m["stat_text"]
                traps_acc[key] = {
                    "stat_text": st_txt.splitlines()[0] if st_txt else m["family_id"],
                    "unlock_ilvl": m["required_level"],
                    "avoided_weight": w,
                    "tier_count": 1,
                }
            else:
                rec = traps_acc[key]
                rec["avoided_weight"] += w
                rec["tier_count"] += 1
                if m["required_level"] < rec["unlock_ilvl"]:
                    rec["unlock_ilvl"] = m["required_level"]

        dilution_traps = [
            {
                "family_id": fam_id,
                "affix_side": side,
                "stat_text": str(info["stat_text"]),
                "unlock_ilvl": int(info["unlock_ilvl"]),
                "avoided_weight": int(info["avoided_weight"]),
                "tier_count": int(info["tier_count"]),
            }
            for (fam_id, side), info in sorted(
                traps_acc.items(),
                key=lambda kv: (-int(kv[1]["avoided_weight"]), int(kv[1]["unlock_ilvl"]), kv[0][0]),
            )
        ]

        warnings: list[str] = []
        if opt_ilvl < base_entry["drop_level"]:
            warnings.append(
                f"{base_entry['name']} has base drop_level={base_entry['drop_level']}; "
                f"optimal ilvl {opt_ilvl} applies to lower-drop-level bases in "
                f"{base_entry['poe2db_slug']} (or re-run with min_ilvl={base_entry['drop_level']})."
            )

        return {
            "base_type": base_entry["name"],
            "base_group_slug": base_entry["poe2db_slug"],
            "base_drop_level": base_entry["drop_level"],
            "lever_name": lever["name"],
            "lever_min_mod_level_floor": floor,
            "target_descriptions": [sp["label"] for sp in specs],
            "target_families": sorted(target_family_ids),
            "affix_sides_evaluated": sorted(sides_set),
            "unlock_ilvl": unlock_ilvl,
            "min_ilvl": min_ilvl,
            "max_ilvl": eff_max_ilvl,
            "optimal_ilvl": opt_ilvl,
            "optimal_hit_probability_pct": best_bp["hit_probability_pct"],
            "optimal_expected_attempts": best_bp["expected_attempts"],
            "ilvl82_hit_probability_pct": round(p82 * 100.0, 4) if p82 is not None else None,
            "ilvl84_hit_probability_pct": round(p84 * 100.0, 4) if p84 is not None else None,
            "improvement_vs_ilvl82_pct": imp82,
            "improvement_vs_ilvl84_pct": imp84,
            "dilution_traps_avoided": dilution_traps,
            "breakpoints": breakpoints,
            "warnings": warnings,
        }
    finally:
        conn.close()


def _try_sql_mods(
    *,
    base: str,
    ilvl: int,
    side: str | None,
    tag: str | None,
    min_tier: int | None,
    source_pool: str,
) -> dict[str, Any] | None:
    """Zero-Pydantic SQLite exact implementation of `list_mod_pool` (<30 ms)."""
    if not base.isascii():
        return None

    side_norm: str | None = None
    if side is not None and side.strip():
        s_low = side.strip().lower()
        if s_low in ("prefix", "prefixes", "p"):
            side_norm = "prefix"
        elif s_low in ("suffix", "suffixes", "s"):
            side_norm = "suffix"
        else:
            raise ValueError(f"Unsupported affix side {side!r} (expected 'prefix' or 'suffix').")

    if min_tier is not None and min_tier < 1:
        raise ValueError(f"min_tier must be >= 1, got {min_tier}")

    pool_norm = source_pool.strip().lower()
    if pool_norm not in ("normal", "desecrated", "all"):
        raise ValueError(
            f"Unsupported source_pool {source_pool!r} (expected 'normal', 'desecrated', or 'all')."
        )

    tag_norm = tag.strip().lower() if (tag is not None and tag.strip()) else None

    import sqlite3

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        base_entry = _sql_resolve_base(conn, base)
        all_mods = _sql_load_mod_tiers(conn, base_entry["poe2db_slug"])
        eff_tags = set(base_entry["tags"])
        eff_tags.add("default")
        pools_to_scan = ("normal", "desecrated") if pool_norm == "all" else (pool_norm,)

        eligible_all: list[dict[str, Any]] = []
        for m in all_mods:
            if m["source_pool"] not in pools_to_scan:
                continue
            if m["affix_side"] not in ("prefix", "suffix"):
                continue
            if m["required_level"] > ilvl or m["weight"] <= 0:
                continue
            if not _sql_is_tag_eligible(m, eff_tags):
                continue
            eligible_all.append(m)

        total_prefix_weight = sum(m["weight"] for m in eligible_all if m["affix_side"] == "prefix")
        total_suffix_weight = sum(m["weight"] for m in eligible_all if m["affix_side"] == "suffix")
        total_weight = total_prefix_weight + total_suffix_weight

        def _build_side_groups(target_side: str, side_total: int) -> list[dict[str, Any]]:
            if side_norm is not None and side_norm != target_side:
                return []
            grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for m in eligible_all:
                if m["affix_side"] != target_side:
                    continue
                if tag_norm is not None and tag_norm not in {t.lower() for t in m["mod_tags"]}:
                    continue
                if min_tier is not None and m["display_tier"] > min_tier:
                    continue
                grouped.setdefault((m["family_id"], m["mod_type"]), []).append(m)

            families_out: list[dict[str, Any]] = []
            for (fam_id, mod_type), entries in grouped.items():
                entries.sort(key=lambda e: (e["display_tier"], e["required_level"], e["mod_id"]))
                fam_weight = sum(e["weight"] for e in entries)
                fam_tags: list[str] = []
                seen_tags: set[str] = set()
                tiers_out: list[dict[str, Any]] = []
                for e in entries:
                    for tg in e["mod_tags"]:
                        if tg not in seen_tags:
                            seen_tags.add(tg)
                            fam_tags.append(tg)
                    tiers_out.append(
                        {
                            "mod_id": e["mod_id"],
                            "display_tier": e["display_tier"],
                            "mod_name": e["affix_name"],
                            "stat_text": e["stat_text"],
                            "min_ilvl": e["required_level"],
                            "weight": e["weight"],
                            "side_share_pct": (
                                round((e["weight"] / side_total) * 100.0, 4)
                                if side_total > 0
                                else 0.0
                            ),
                            "pool_share_pct": (
                                round((e["weight"] / total_weight) * 100.0, 4)
                                if total_weight > 0
                                else 0.0
                            ),
                            "tags": list(e["mod_tags"]),
                        }
                    )
                families_out.append(
                    {
                        "family_id": fam_id,
                        "mod_type": mod_type,
                        "affix_side": target_side,
                        "stat_template": (
                            tiers_out[0]["stat_text"].splitlines()[0] if tiers_out else ""
                        ),
                        "tier_count": len(tiers_out),
                        "family_weight": fam_weight,
                        "side_share_pct": (
                            round((fam_weight / side_total) * 100.0, 4) if side_total > 0 else 0.0
                        ),
                        "pool_share_pct": (
                            round((fam_weight / total_weight) * 100.0, 4)
                            if total_weight > 0
                            else 0.0
                        ),
                        "tags": fam_tags,
                        "tiers": tiers_out,
                    }
                )
            families_out.sort(key=lambda f: (-f["family_weight"], f["family_id"], f["mod_type"]))
            return families_out

        prefixes = _build_side_groups("prefix", total_prefix_weight)
        suffixes = _build_side_groups("suffix", total_suffix_weight)
        prefix_tier_count = sum(f["tier_count"] for f in prefixes)
        suffix_tier_count = sum(f["tier_count"] for f in suffixes)

        return {
            "base_type": base_entry["name"],
            "base_group_slug": base_entry["poe2db_slug"],
            "item_class": base_entry["item_class"],
            "ilvl": ilvl,
            "source_pool": pool_norm,
            "side_filter": side_norm,
            "tag_filter": tag_norm,
            "min_tier_filter": min_tier,
            "total_prefix_weight": total_prefix_weight,
            "total_suffix_weight": total_suffix_weight,
            "total_weight": total_weight,
            "prefix_family_count": len(prefixes),
            "suffix_family_count": len(suffixes),
            "prefix_tier_count": prefix_tier_count,
            "suffix_tier_count": suffix_tier_count,
            "total_tier_count": prefix_tier_count + suffix_tier_count,
            "prefixes": prefixes,
            "suffixes": suffixes,
        }
    finally:
        conn.close()


def _try_sql_odds(
    *,
    base: str,
    ilvl: int,
    lever: str | None,
    targets: list[str],
    omens: list[str],
    blocks: list[str],
    side_split: bool,
    simulate: int | None,
    protect_existing: bool,
    league: str,
    offline_prices: bool,
    sim_seed: int = 42,
) -> dict[str, Any] | None:
    """Zero-Pydantic SQLite exact implementation for clean-base offline `craft odds` (<35 ms)."""
    if simulate is not None and simulate < 1:
        raise ValueError(f"--simulate must be >= 1, got {simulate}")
    realm = _fast_game_realm()
    if not (offline_prices or realm == "cn"):
        return None
    if omens or not targets:
        return None
    if not (
        base.isascii()
        and (lever is None or lever.isascii())
        and all(t.isascii() for t in targets)
        and all(b.isascii() for b in blocks)
    ):
        return None

    import sqlite3

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        levers = _sql_load_levers(conn)
        lv_entry: dict[str, Any] | None = None
        if lever is not None:
            lv_entry = _sql_resolve_lever(levers, lever)
            if lv_entry is None:
                return None
            # Only handle standard single-step weighted orbs on clean bases directly
            lv_name = lv_entry["name"]
            if lv_entry["category"] != "orb" or any(
                k in lv_name for k in ("Chaos", "Annulment", "Fracturing", "Vaal", "Divine")
            ):
                return None
            if lv_entry["max_item_level"] is not None and ilvl > lv_entry["max_item_level"]:
                return None

        base_entry = _sql_resolve_base(conn, base)
        all_mods = _sql_load_mod_tiers(conn, base_entry["poe2db_slug"])
        specs: list[dict[str, Any]] = []
        for t in targets:
            sp = _sql_resolve_target(all_mods, base_entry["poe2db_slug"], t, ilvl)
            if sp is None:
                return None
            specs.append(sp)

        blocked_groups: list[str] = []
        seen_bg: set[str] = set()
        blocked_fams_set: set[str] = set()
        for b in blocks:
            bsp = _sql_resolve_target(all_mods, base_entry["poe2db_slug"], b, ilvl)
            if bsp is None:
                return None
            if bsp["family_id"] not in seen_bg:
                seen_bg.add(bsp["family_id"])
                blocked_groups.append(bsp["family_id"])
            blocked_fams_set.add(bsp["family_id"])
            for entry in bsp["matching_entries"]:
                blocked_fams_set.update(entry["families"])
        blocked_fams = frozenset(blocked_fams_set)

        target_ids: set[str] = set()
        for sp in specs:
            target_ids.update(sp["matching_mod_ids"])

        ref_prices = _sql_load_ref_prices(conn)
        base_tags = set(base_entry["tags"])
        price_source = (
            "offline_reference_not_tencent_prices"
            if realm == "cn"
            else "fallback_reference"
        )
        quote_league = None if realm == "cn" else league

        if lv_entry is None:
            assumed_rarity = "normal"
            # Exact Normal-rarity operator set from ActionTransitionKernel.enumerate_legal_actions
            cand_levers: list[tuple[dict[str, Any], tuple[dict[str, Any], ...]]] = []
            for lv in levers:
                if not lv["is_active"] or lv["category"] != "orb":
                    continue
                if "Transmutation" in lv["name"]:
                    cand_levers.append((lv, ()))
            for lv in levers:
                if not lv["is_active"] or lv["category"] != "orb":
                    continue
                if "Alchemy" in lv["name"]:
                    cand_levers.append((lv, ()))
                    for om_name in ("Omen of Sinistral Alchemy", "Omen of Dextral Alchemy"):
                        om_lv = _sql_resolve_lever(levers, om_name)
                        if om_lv is not None:
                            om_px = ref_prices.get(om_lv["lever_id"]) or ref_prices.get(
                                _norm_key(om_lv["name"])
                            )
                            if om_px and om_px > 0:
                                # Priced Sinistral/Dextral Alchemy -> delegate to canonical pool
                                return None
        else:
            lv_name = lv_entry["name"]
            if "Transmutation" in lv_name or "Alchemy" in lv_name:
                assumed_rarity = "normal"
            elif "Augmentation" in lv_name or "Regal" in lv_name:
                assumed_rarity = "magic"
            else:
                assumed_rarity = "rare"
            cand_levers = [(lv_entry, ())]

        def _eval_cand_list(
            fams_to_block: frozenset[str],
            *,
            run_sim: int | None,
        ) -> list[dict[str, Any]]:
            out_evals: list[dict[str, Any]] = []
            for lv, _ in cand_levers:
                lv_name = lv["name"]
                step_cost = ref_prices.get(lv["lever_id"]) or ref_prices.get(_norm_key(lv_name))
                if step_cost is None or step_cost <= 0:
                    if lever is not None:
                        raise ValueError(
                            f"Missing positive market price for {lv_name!r} (+ []); "
                            "refusing to price unknown currencies at 0."
                        )
                    continue

                if "Alchemy" in lv_name:
                    elig = _sql_eligible_pool(
                        all_mods,
                        base_tags,
                        ilvl=ilvl,
                        source_pool="normal",
                        side_constraint=None,
                        min_mod_level=1,
                        blocked_families=fams_to_block,
                    )
                    p_hit, tot_w, hit_w = _sql_eval_alchemy_hit_prob(
                        elig,
                        target_ids,
                        base_entry["max_prefixes"],
                        base_entry["max_suffixes"],
                        side_split=side_split,
                    )
                    note = "4-mod Rare opener"
                    if side_split:
                        note += ", side_split=50/50"
                else:
                    floor = lv["min_mod_level_floor"] or 1
                    elig = _sql_eligible_pool(
                        all_mods,
                        base_tags,
                        ilvl=ilvl,
                        source_pool="normal",
                        side_constraint=None,
                        min_mod_level=floor,
                        blocked_families=fams_to_block,
                    )
                    tot_w = sum(w for _, w in elig)
                    hit_w = sum(w for m, w in elig if m["mod_id"] in target_ids)
                    p_hit = _sql_single_draw_hit_prob(elig, target_ids, side_split=side_split)
                    note_parts = [f"floor={floor}"]
                    has_both = (
                        any(m["affix_side"] == "prefix" for m, w in elig if w > 0)
                        and any(m["affix_side"] == "suffix" for m, w in elig if w > 0)
                    )
                    if side_split and has_both:
                        note_parts.append("side_split=50/50")
                    note = ", ".join(note_parts)

                if lever is None and p_hit <= 0.0:
                    continue

                exp_att = (1.0 / p_hit) if p_hit > 0.0 else None
                exp_cost = (step_cost * exp_att) if exp_att is not None else None
                ci = _sql_confidence_tries(p_hit, step_cost)
                sim_d = (
                    _sql_simulate_odds_trials(p_hit, step_cost, run_sim, seed=sim_seed)
                    if run_sim is not None
                    else {
                        "sim_trials": None,
                        "sim_mean_tries": None,
                        "sim_p50_tries": None,
                        "sim_p80_tries": None,
                        "sim_p90_tries": None,
                        "sim_mean_cost_ex": None,
                        "sim_p80_cost_ex": None,
                    }
                )
                out_evals.append(
                    {
                        "lever_id": lv["lever_id"],
                        "action_label": lv_name,
                        "step_cost_exalted": round(step_cost, 4),
                        "hit_probability": round(p_hit, 6),
                        "expected_attempts_to_hit": (
                            round(exp_att, 3) if exp_att is not None else None
                        ),
                        "expected_cost_to_hit_exalted": (
                            round(exp_cost, 3) if exp_cost is not None else None
                        ),
                        **ci,
                        **sim_d,
                        "eligible_pool_weight": tot_w,
                        "target_weight": hit_w,
                        "notes": note,
                    }
                )

            inf = float("inf")
            out_evals.sort(
                key=lambda e: (
                    e["expected_cost_to_hit_exalted"]
                    if e["expected_cost_to_hit_exalted"] is not None
                    else inf,
                    -e["hit_probability"],
                )
            )
            return out_evals

        unblocked_eval_dicts = (
            _eval_cand_list(frozenset(), run_sim=None) if blocked_fams else None
        )
        eval_dicts = _eval_cand_list(blocked_fams, run_sim=simulate)
        primary = eval_dicts[0] if eval_dicts else {}
        block_meta = _sql_build_block_summary(
            blocked_groups=blocked_groups,
            eval_dicts=eval_dicts,
            unblocked_eval_dicts=unblocked_eval_dicts,
        )
        return {
            **primary,
            "base_type": base_entry["name"],
            "ilvl": ilvl,
            "league": quote_league,
            "price_source": price_source,
            "assumed_rarity": assumed_rarity,
            "protect_existing_targets": protect_existing,
            "side_split": side_split,
            **block_meta,
            "targets": list(targets),
            "evaluations": eval_dicts,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Pure-stdlib flag parsing helpers
# ---------------------------------------------------------------------------


def _take_opt_value(args: list[str], i: int, tok: str) -> tuple[str | None, int]:
    """Return `(value, next_index)` for `--flag val` or `--flag=val`; `(None, i)` if missing."""
    if "=" in tok:
        return tok.split("=", 1)[1], i + 1
    if i + 1 >= len(args):
        return None, i
    return args[i + 1], i + 2


def _read_item_file_or_text(
    *,
    file_path: str | None,
    item_text: str | None,
    allow_empty: bool = False,
) -> str | None:
    if file_path is not None:
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"Item file not found: {file_path}")
        with open(file_path, encoding="utf-8") as fh:
            return fh.read()
    if item_text is not None and item_text.strip():
        return item_text
    if allow_empty:
        return None
    raise ValueError('Provide item text via --text "<ctrl_c>" or --file <path>.')


def _resolve_live_or_offline_prices(
    league: str, *, offline_only: bool
) -> tuple[dict[str, float] | None, str]:
    if _fast_game_realm() == "cn":
        return None, "offline_reference_not_tencent_prices"
    if offline_only:
        return None, "fallback_reference"
    import httpx

    from poe2brain.trade.economy import EconomyService

    try:
        with EconomyService() as econ:
            bulk = econ.get_bulk_crafting_prices(league)
            prices: dict[str, float] = {}
            for slug, quote in bulk.items():
                if quote is not None and quote.exalted > 0:
                    prices[slug] = float(quote.exalted)
                    prices[quote.name] = float(quote.exalted)
            rates = econ.get_reference_rates(league)
            prices["Exalted Orb"] = 1.0
            if rates.divine_exalted > 0:
                prices["Divine Orb"] = float(rates.divine_exalted)
            if rates.chaos_exalted > 0:
                prices["Chaos Orb"] = float(rates.chaos_exalted)
            if prices:
                return prices, f"live_economy:{league}"
    except (httpx.HTTPError, OSError):
        pass
    return None, "fallback_reference"


# ---------------------------------------------------------------------------
# Subcommand handlers (all return int | None; None => fall back to Typer)
# ---------------------------------------------------------------------------


def _handle_craft_mods(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    base: str | None = None
    ilvl = 82
    side: str | None = None
    tag: str | None = None
    min_tier: int | None = None
    source_pool = "normal"
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--base" or tok.startswith("--base="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            base = val
        elif tok == "--ilvl" or tok.startswith("--ilvl="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                ilvl = int(val)
            except ValueError:
                return None
        elif tok == "--side" or tok.startswith("--side="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            side = val
        elif tok == "--tag" or tok.startswith("--tag="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            tag = val
        elif tok == "--min-tier" or tok.startswith("--min-tier="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                min_tier = int(val)
            except ValueError:
                return None
        elif tok == "--source-pool" or tok.startswith("--source-pool="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            source_pool = val
        else:
            return None

    if not json_output or base is None:
        return None

    try:
        payload = _try_sql_mods(
            base=base,
            ilvl=ilvl,
            side=side,
            tag=tag,
            min_tier=min_tier,
            source_pool=source_pool,
        )
        if payload is None:
            from poe2brain.crafting.pool import ModPoolEngine

            with ModPoolEngine() as eng:
                payload = eng.list_mod_pool(
                    base,
                    ilvl=ilvl,
                    side=side,
                    tag=tag,
                    min_tier=min_tier,
                    source_pool=source_pool,
                )
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(payload, **ctrl_kw):
        return None
    return 0


def _handle_craft_sweetspot(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    base: str | None = None
    targets: list[str] = []
    lever = "Exalted Orb"
    min_ilvl = 1
    max_ilvl = 84
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--base" or tok.startswith("--base="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            base = val
        elif tok == "--target" or tok.startswith("--target="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            targets.append(val)
        elif tok == "--lever" or tok.startswith("--lever="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            lever = val
        elif tok == "--min-ilvl" or tok.startswith("--min-ilvl="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                min_ilvl = int(val)
            except ValueError:
                return None
        elif tok == "--max-ilvl" or tok.startswith("--max-ilvl="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                max_ilvl = int(val)
            except ValueError:
                return None
        else:
            return None

    if not json_output or base is None or not targets:
        return None

    try:
        payload = _try_sql_sweetspot(
            base=base,
            targets=targets,
            lever_name=lever,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
        )
        if payload is None:
            from poe2brain.crafting.next_step import find_craft_sweetspot
            from poe2brain.crafting.pool import ModPoolEngine

            with ModPoolEngine() as eng:
                report = find_craft_sweetspot(
                    eng,
                    base=base,
                    target_mods=targets,
                    lever_name=lever,
                    min_ilvl=min_ilvl,
                    max_ilvl=max_ilvl,
                )
            payload = report.model_dump(mode="json")
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(payload, **ctrl_kw):
        return None
    return 0


def _exec_odds_canonical(
    *,
    base: str,
    ilvl: int,
    lever: str | None,
    targets: list[str],
    omens: list[str],
    blocks: list[str],
    side_split: bool,
    simulate: int | None,
    item_text: str | None,
    protect_existing_targets: bool,
    league: str,
    offline_prices: bool,
    sim_seed: int = 42,
) -> dict[str, Any]:
    """Canonical `craft odds` execution directly against `crafting.*` (zero Typer)."""
    from poe2brain.crafting.planner import CraftingPlanner, PriceBook
    from poe2brain.crafting.pool import (
        CraftingMod,
        CraftingState,
        ModPoolEngine,
        compute_confidence_tries,
        simulate_odds_trials,
    )
    from poe2brain.models.common import AffixSide
    from poe2brain.models.crafting import CraftActionEval
    from poe2brain.models.items import ItemRarity

    if simulate is not None and simulate < 1:
        raise ValueError(f"--simulate must be >= 1, got {simulate}")

    with ModPoolEngine() as engine:
        planner = CraftingPlanner(engine)
        lv_entry = engine.resolve_lever(lever) if lever else None
        omen_entries = [engine.resolve_lever(om) for om in omens]
        base_entry = engine.resolve_base(base)

        prices, price_source = _resolve_live_or_offline_prices(league, offline_only=offline_prices)
        quote_league = None if _fast_game_realm() == "cn" else league

        if item_text:
            from poe2brain.trade.item_parser import parse_clipboard_item

            parsed_item = parse_clipboard_item(item_text)
            state = engine.parse_state_from_item(parsed_item)
        else:
            assumed_rarity = ItemRarity.NORMAL
            if lv_entry is not None:
                if "Transmutation" in lv_entry.name or "Alchemy" in lv_entry.name:
                    assumed_rarity = ItemRarity.NORMAL
                elif (
                    "Augmentation" in lv_entry.name
                    or "Regal" in lv_entry.name
                    or lv_entry.category == "essence"
                ):
                    assumed_rarity = ItemRarity.MAGIC
                else:
                    assumed_rarity = ItemRarity.RARE
            state = CraftingState(base=base_entry, ilvl=ilvl, rarity=assumed_rarity)

            if lv_entry is not None and not state.mods:
                needs_removable = (
                    "Chaos" in lv_entry.name
                    or "Annulment" in lv_entry.name
                    or lv_entry.category in ("perfect_or_corrupted_essence", "alloy")
                )
                if needs_removable:
                    has_light = any(o.lever_id == "omen_of_light" for o in omen_entries)
                    req_side = next(
                        (
                            o.omen_side_constraint
                            for o in omen_entries
                            if o.omen_side_constraint is not None
                        ),
                        AffixSide.PREFIX,
                    )
                    state.mods.append(
                        CraftingMod(
                            mod_id="__synthetic_removable__",
                            mod_type="__synthetic_removable__",
                            family_id="__synthetic_removable__",
                            families=("__synthetic_removable__",),
                            affix_side=req_side,
                            display_tier=9,
                            required_level=1,
                            stat_text="Synthetic removable modifier",
                            is_desecrated=has_light,
                        )
                    )
                elif "Fracturing" in lv_entry.name:
                    target_id = "__target__"
                    if targets:
                        sp0 = engine.resolve_target(base_entry.poe2db_slug, targets[0], ilvl)
                        if sp0.matching_entries:
                            state.mods.append(CraftingMod.from_entry(sp0.matching_entries[0]))
                            target_id = sp0.matching_entries[0].mod_id
                    while len(state.mods) < 4:
                        idx = len(state.mods)
                        state.mods.append(
                            CraftingMod(
                                mod_id=f"__filler_{idx}__" if idx > 0 else target_id,
                                mod_type=f"__filler_{idx}__",
                                family_id=f"__filler_{idx}__",
                                families=(f"__filler_{idx}__",),
                                affix_side=AffixSide.PREFIX if idx < 2 else AffixSide.SUFFIX,
                                display_tier=8,
                                required_level=1,
                                stat_text=f"Filler modifier #{idx}",
                            )
                        )

        blocked_groups: list[str] = []
        blocked_fams: frozenset[str] = frozenset()
        if blocks:
            blocked_groups, blocked_fams = engine.resolve_blocked_families(
                base_entry.poe2db_slug, blocks, state.ilvl
            )
        eval_state = state.clone()
        if blocked_fams:
            eval_state.extra_blocked_families = eval_state.extra_blocked_families | blocked_fams

        eff_targets = list(targets)
        if not eff_targets:
            if lv_entry is not None and lv_entry.forced_mods:
                forced = engine._lookup_forced_mod_entry(base_entry, lv_entry)
                if forced is not None:
                    eff_targets = [forced.mod_id]
            if not eff_targets:
                pool_name = (
                    "desecrated"
                    if (
                        lv_entry is not None
                        and any(b in lv_entry.name for b in ("Jawbone", "Rib", "Collarbone"))
                    )
                    else "normal"
                )
                t1_mods = [
                    m
                    for m in engine.get_mod_tiers(base_entry.poe2db_slug, pool_name)
                    if m.display_tier == 1 and m.required_level <= ilvl and m.weight > 0
                ][:6]
                if t1_mods:
                    evals = []
                    unblocked_evals = []
                    for m in t1_mods:
                        step_evals = planner.evaluate_step(
                            base_entry.name,
                            ilvl,
                            [m.mod_id],
                            starting_state=eval_state,
                            lever=lever,
                            omens=omens or None,
                            currency_prices_ex=prices,
                            use_fallback_prices=True,
                            protect_existing_targets=protect_existing_targets,
                            side_split=side_split,
                            simulate=simulate,
                            sim_seed=sim_seed,
                        )
                        if step_evals:
                            raw_note = step_evals[0].notes or ""
                            note_str = (
                                f"{m.stat_text} (T1, ilvl {m.required_level}); {raw_note}"
                            ).strip("; ")
                            evals.append(step_evals[0].model_copy(update={"notes": note_str}))
                        if blocked_fams and not unblocked_evals:
                            unb = planner.evaluate_step(
                                base_entry.name,
                                ilvl,
                                [m.mod_id],
                                starting_state=state,
                                lever=lever,
                                omens=omens or None,
                                currency_prices_ex=prices,
                                use_fallback_prices=True,
                                protect_existing_targets=protect_existing_targets,
                                side_split=side_split,
                            )
                            if unb:
                                unblocked_evals.append(unb[0].model_dump(mode="json"))
                    eval_dicts = [e.model_dump(mode="json") for e in evals]
                    primary = eval_dicts[0] if eval_dicts else {}
                    block_meta = _sql_build_block_summary(
                        blocked_groups=blocked_groups,
                        eval_dicts=eval_dicts,
                        unblocked_eval_dicts=unblocked_evals or None,
                    )
                    return {
                        **primary,
                        "base_type": base_entry.name,
                        "ilvl": ilvl,
                        "league": quote_league,
                        "price_source": price_source,
                        "assumed_rarity": state.rarity.value,
                        "side_split": side_split,
                        **block_meta,
                        "evaluations": eval_dicts,
                    }

        if (
            lv_entry is not None
            and "Fracturing" in lv_entry.name
            and eff_targets
            and not item_text
            and len(state.mods) >= 4
        ):
            sp0 = engine.resolve_target(base_entry.poe2db_slug, eff_targets[0], ilvl)
            res_f = engine.evaluate_action(
                eval_state, set(sp0.matching_mod_ids), lv_entry.name, omens or None
            )
            pb = PriceBook.build(prices, use_fallback_prices=True)
            cost_f = pb.action_cost(res_f.lever, res_f.omens, use_category_fallback=True)
            exp_att = (1.0 / res_f.hit_probability) if res_f.hit_probability > 0 else None
            ci_f = compute_confidence_tries(res_f.hit_probability, cost_f)
            sim_f = (
                simulate_odds_trials(res_f.hit_probability, cost_f, simulate, seed=sim_seed)
                if simulate is not None
                else {}
            )
            ev_obj = CraftActionEval(
                lever_id=res_f.lever.lever_id,
                action_label=res_f.lever.name,
                step_cost_exalted=round(cost_f, 4) if cost_f is not None else None,
                hit_probability=round(res_f.hit_probability, 6),
                expected_attempts_to_hit=round(exp_att, 3) if exp_att else None,
                expected_cost_to_hit_exalted=(
                    round(cost_f * exp_att, 3) if (cost_f is not None and exp_att) else None
                ),
                **ci_f,
                **sim_f,
                eligible_pool_weight=res_f.eligible_pool_weight,
                target_weight=res_f.target_weight,
                notes=res_f.notes,
            )
            dumped = ev_obj.model_dump(mode="json")
            block_meta = _sql_build_block_summary(
                blocked_groups=blocked_groups,
                eval_dicts=[dumped],
                unblocked_eval_dicts=[dumped] if blocked_fams else None,
            )
            return {
                **dumped,
                "base_type": base_entry.name,
                "ilvl": ilvl,
                "league": quote_league,
                "price_source": price_source,
                "assumed_rarity": state.rarity.value,
                "side_split": side_split,
                **block_meta,
                "evaluations": [dumped],
            }

        unblocked_eval_dicts: list[dict[str, Any]] | None = None
        if blocked_fams:
            unb_evals = planner.evaluate_step(
                base_entry.name,
                ilvl,
                eff_targets,
                starting_state=state,
                lever=lever,
                omens=omens or None,
                currency_prices_ex=prices,
                use_fallback_prices=True,
                protect_existing_targets=protect_existing_targets,
                side_split=side_split,
            )
            unblocked_eval_dicts = [e.model_dump(mode="json") for e in unb_evals]

        evals = planner.evaluate_step(
            base_entry.name,
            ilvl,
            eff_targets,
            starting_state=eval_state,
            lever=lever,
            omens=omens or None,
            currency_prices_ex=prices,
            use_fallback_prices=True,
            protect_existing_targets=protect_existing_targets,
            side_split=side_split,
            simulate=simulate,
            sim_seed=sim_seed,
        )
        eval_dicts = [e.model_dump(mode="json") for e in evals]
        primary = eval_dicts[0] if eval_dicts else {}
        block_meta = _sql_build_block_summary(
            blocked_groups=blocked_groups,
            eval_dicts=eval_dicts,
            unblocked_eval_dicts=unblocked_eval_dicts,
        )
        return {
            **primary,
            "base_type": base_entry.name,
            "ilvl": ilvl,
            "league": quote_league,
            "price_source": price_source,
            "assumed_rarity": state.rarity.value,
            "protect_existing_targets": protect_existing_targets,
            "side_split": side_split,
            **block_meta,
            "targets": eff_targets,
            "evaluations": eval_dicts,
        }


def _handle_craft_odds(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    base: str | None = None
    ilvl = 82
    lever: str | None = None
    targets: list[str] = []
    omens: list[str] = []
    blocks: list[str] = []
    side_split = False
    simulate: int | None = None
    item_text: str | None = None
    file_path: str | None = None
    protect_existing = True
    league = _fast_default_league()
    offline_prices = False
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--offline-prices":
            offline_prices = True
            i += 1
        elif tok == "--protect-existing":
            protect_existing = True
            i += 1
        elif tok == "--no-protect-existing":
            protect_existing = False
            i += 1
        elif tok == "--side-split":
            side_split = True
            i += 1
        elif tok == "--no-side-split":
            side_split = False
            i += 1
        elif tok == "--base" or tok.startswith("--base="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            base = val
        elif tok == "--ilvl" or tok.startswith("--ilvl="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                ilvl = int(val)
            except ValueError:
                return None
        elif tok == "--lever" or tok.startswith("--lever="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            lever = val
        elif tok == "--target" or tok.startswith("--target="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            targets.append(val)
        elif tok == "--omen" or tok.startswith("--omen="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            omens.append(val)
        elif tok == "--block" or tok.startswith("--block="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            blocks.append(val)
        elif tok == "--simulate" or tok.startswith("--simulate="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                simulate = int(val)
            except ValueError:
                return None
        elif tok == "--item-text" or tok.startswith("--item-text="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            item_text = val
        elif tok == "--file" or tok.startswith("--file="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            file_path = val
        elif tok == "--league" or tok.startswith("--league="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            league = val
        else:
            return None

    if not json_output or base is None:
        return None

    clean_targets = [t.strip() for t in targets if t.strip()]
    clean_omens = [o.strip() for o in omens if o.strip()]
    clean_blocks = [b.strip() for b in blocks if b.strip()]

    try:
        raw_item = _read_item_file_or_text(
            file_path=file_path, item_text=item_text, allow_empty=True
        )
        payload: dict[str, Any] | None = None
        if raw_item is None:
            payload = _try_sql_odds(
                base=base,
                ilvl=ilvl,
                lever=lever,
                targets=clean_targets,
                omens=clean_omens,
                blocks=clean_blocks,
                side_split=side_split,
                simulate=simulate,
                protect_existing=protect_existing,
                league=league,
                offline_prices=offline_prices,
            )
        if payload is None:
            payload = _exec_odds_canonical(
                base=base,
                ilvl=ilvl,
                lever=lever,
                targets=clean_targets,
                omens=clean_omens,
                blocks=clean_blocks,
                side_split=side_split,
                simulate=simulate,
                item_text=raw_item,
                protect_existing_targets=protect_existing,
                league=league,
                offline_prices=offline_prices,
            )
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(payload, **ctrl_kw):
        return None
    return 0


def _handle_craft_plan(
    rest: list[str], ctrl_kw: dict[str, Any], *, force_v2: bool
) -> int | None:
    base: str | None = None
    targets: list[str] = []
    flexes: list[str] = []
    jackpots: list[str] = []
    blocks: list[str] = []
    v2 = force_v2
    ilvl = 82
    buy_exalted: float | None = None
    base_cost_exalted = 0.0
    sims = 3000
    item_text: str | None = None
    file_path: str | None = None
    league = _fast_default_league()
    offline_prices = False
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--offline-prices":
            offline_prices = True
            i += 1
        elif tok == "--v2" and not force_v2:
            v2 = True
            i += 1
        elif tok == "--auto-target-slot" or tok.startswith("--auto-target-slot="):
            # Delegate PoB2 auto-target-slot workflow to Typer / mcp_server
            return None
        elif tok == "--base" or tok.startswith("--base="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            base = val
        elif (
            tok in ("--target", "--want")
            or tok.startswith("--target=")
            or tok.startswith("--want=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            targets.append(val)
        elif tok == "--flex" or tok.startswith("--flex="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            flexes.append(val)
        elif tok == "--jackpot" or tok.startswith("--jackpot="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            jackpots.append(val)
        elif tok == "--block" or tok.startswith("--block="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            blocks.append(val)
        elif tok == "--ilvl" or tok.startswith("--ilvl="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                ilvl = int(val)
            except ValueError:
                return None
        elif tok == "--buy-exalted" or tok.startswith("--buy-exalted="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                buy_exalted = float(val)
            except ValueError:
                return None
        elif (
            tok in ("--base-cost-exalted", "--base-cost")
            or tok.startswith("--base-cost-exalted=")
            or tok.startswith("--base-cost=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                base_cost_exalted = float(val)
            except ValueError:
                return None
        elif tok == "--sims" or tok.startswith("--sims="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                sims = int(val)
            except ValueError:
                return None
        elif tok == "--item-text" or tok.startswith("--item-text="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            item_text = val
        elif (
            tok in ("--file", "--item-file")
            or tok.startswith("--file=")
            or tok.startswith("--item-file=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            file_path = val
        elif tok == "--league" or tok.startswith("--league="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            league = val
        elif not force_v2 and (
            tok in ("--pob-slot", "--max-targets")
            or tok.startswith("--pob-slot=")
            or tok.startswith("--max-targets=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
        else:
            return None

    if not json_output:
        return None
    if force_v2 and base is None:
        return None

    clean_targets = [t.strip() for t in targets if t.strip()]
    clean_flex = [f.strip() for f in flexes if f.strip()]
    clean_jackpot = [j.strip() for j in jackpots if j.strip()]
    clean_blocks = [b.strip() for b in blocks if b.strip()]
    use_v2 = bool(v2 or clean_flex or clean_jackpot)

    try:
        raw_item = _read_item_file_or_text(
            file_path=file_path, item_text=item_text, allow_empty=True
        )
        if not base:
            raise ValueError(
                "Provide --base / base (or pass --auto-target-slot / auto_target_slot)."
            )
        if not clean_targets and not clean_flex:
            raise ValueError(
                "Provide at least one target modifier via --target/--want or --flex "
                "(or pass --auto-target-slot / auto_target_slot)."
            )

        from poe2brain.crafting.pool import ModPoolEngine

        with ModPoolEngine() as engine:
            prices, price_source = _resolve_live_or_offline_prices(
                league, offline_only=offline_prices
            )
            for t in clean_targets:
                t_low = t.lower()
                if "homogenis" in t_low or "homogeniz" in t_low or "recombinat" in t_low:
                    engine.resolve_lever(t)

            starting_state = None
            if raw_item:
                from poe2brain.trade.item_parser import parse_clipboard_item

                starting_state = parse_clipboard_item(raw_item)

            if use_v2:
                from poe2brain.crafting.hypergraph import plan_craft_v2

                plan_v2 = plan_craft_v2(
                    engine,
                    base=base,
                    ilvl=ilvl,
                    want_mods=clean_targets,
                    flex_exprs=clean_flex,
                    jackpot_exprs=clean_jackpot,
                    blocked_mods=clean_blocks,
                    currency_prices_ex=prices,
                    price_source=price_source,
                    starting_state=starting_state,
                    base_cost_ex=base_cost_exalted,
                    buy_price_ex=buy_exalted,
                    league=league,
                    n_sims=sims,
                    use_fallback_prices=True,
                )
                out = plan_v2.model_dump(mode="json")
            else:
                from poe2brain.crafting.planner import CraftingPlanner

                planner = CraftingPlanner(engine)
                plan = planner.plan_craft(
                    base=base,
                    ilvl=ilvl,
                    target_mods=clean_targets,
                    currency_prices_ex=prices,
                    blocked_mods=clean_blocks or None,
                    starting_state=starting_state,
                    base_cost_ex=base_cost_exalted,
                    buy_price_ex=buy_exalted,
                    league=league,
                    n_sims=sims,
                    use_fallback_prices=True,
                )
                out = plan.model_dump(mode="json")

        out["price_source"] = price_source
        if _fast_game_realm() == "cn":
            out["league"] = None
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(out, **ctrl_kw):
        return None
    return 0


def _handle_craft_next(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    targets: list[str] = []
    flexes: list[str] = []
    jackpots: list[str] = []
    v2 = False
    item_text: str | None = None
    file_path: str | None = None
    buy_exalted: float | None = None
    base_cost_exalted: float | None = None
    protect_existing = True
    max_options = 8
    league = _fast_default_league()
    offline_prices = False
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--v2":
            v2 = True
            i += 1
        elif tok == "--offline-prices":
            offline_prices = True
            i += 1
        elif tok == "--protect-existing":
            protect_existing = True
            i += 1
        elif tok == "--no-protect-existing":
            protect_existing = False
            i += 1
        elif (
            tok in ("--target", "--want")
            or tok.startswith("--target=")
            or tok.startswith("--want=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            targets.append(val)
        elif tok == "--flex" or tok.startswith("--flex="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            flexes.append(val)
        elif tok == "--jackpot" or tok.startswith("--jackpot="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            jackpots.append(val)
        elif tok == "--item-text" or tok.startswith("--item-text="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            item_text = val
        elif (
            tok in ("--file", "--item-file")
            or tok.startswith("--file=")
            or tok.startswith("--item-file=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            file_path = val
        elif tok == "--buy-exalted" or tok.startswith("--buy-exalted="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                buy_exalted = float(val)
            except ValueError:
                return None
        elif (
            tok in ("--base-cost-exalted", "--base-cost")
            or tok.startswith("--base-cost-exalted=")
            or tok.startswith("--base-cost=")
        ):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                base_cost_exalted = float(val)
            except ValueError:
                return None
        elif tok == "--max-options" or tok.startswith("--max-options="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                max_options = int(val)
            except ValueError:
                return None
        elif tok == "--league" or tok.startswith("--league="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            league = val
        else:
            return None

    if not json_output:
        return None

    try:
        raw = _read_item_file_or_text(file_path=file_path, item_text=item_text, allow_empty=False)
        assert raw is not None
        from poe2brain.crafting.next_step import recommend_craft_next
        from poe2brain.crafting.planner import CraftingPlanner
        from poe2brain.crafting.pool import ModPoolEngine

        with ModPoolEngine() as engine:
            planner = CraftingPlanner(engine)
            report = recommend_craft_next(
                engine,
                planner,
                item_text=raw,
                target_mods=[t.strip() for t in targets if t.strip()],
                flex_exprs=[f.strip() for f in flexes if f.strip()],
                jackpot_exprs=[j.strip() for j in jackpots if j.strip()],
                use_v2=v2,
                buy_price_ex=buy_exalted,
                base_cost_ex=base_cost_exalted,
                league=league,
                offline_prices=offline_prices,
                protect_existing=protect_existing,
                max_options=max_options,
            )
            out = report.model_dump(mode="json")
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(out, **ctrl_kw):
        return None
    return 0


def _handle_craft_omens(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    league = _fast_default_league()
    offline_prices = True
    include_legacy = True
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--offline-prices":
            offline_prices = True
            i += 1
        elif tok == "--live-prices":
            offline_prices = False
            i += 1
        elif tok == "--include-legacy":
            include_legacy = True
            i += 1
        elif tok == "--active-only":
            include_legacy = False
            i += 1
        elif tok == "--league" or tok.startswith("--league="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            league = val
        else:
            return None

    if not json_output:
        return None

    try:
        from poe2brain.crafting.auto_target import list_crafting_omens

        report = list_crafting_omens(
            league=league,
            offline_prices=offline_prices,
            include_legacy=include_legacy,
        )
        out = report.model_dump(mode="json")
        if _fast_game_realm() == "cn":
            out["league"] = None
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(out, **ctrl_kw):
        return None
    return 0


def _handle_craft_profit(rest: list[str], ctrl_kw: dict[str, Any]) -> int | None:
    budget = "all"
    max_divine: float | None = None
    live_trade = True
    offline_prices = False
    max_trade_queries = 8
    sims = 3000
    league = _fast_default_league()
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--live-trade":
            live_trade = True
            i += 1
        elif tok == "--no-live-trade":
            live_trade = False
            i += 1
        elif tok == "--offline-prices":
            offline_prices = True
            i += 1
        elif tok == "--budget" or tok.startswith("--budget="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            budget = val
        elif tok == "--max-divine" or tok.startswith("--max-divine="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                max_divine = float(val)
            except ValueError:
                return None
        elif tok == "--max-trade-queries" or tok.startswith("--max-trade-queries="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                max_trade_queries = int(val)
            except ValueError:
                return None
        elif tok == "--sims" or tok.startswith("--sims="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            try:
                sims = int(val)
            except ValueError:
                return None
        elif tok == "--league" or tok.startswith("--league="):
            val, i = _take_opt_value(rest, i, tok)
            if val is None:
                return None
            league = val
        else:
            return None

    if not json_output:
        return None

    try:
        norm_budget = budget.strip().lower()
        if norm_budget not in ("all", "low", "mid", "high"):
            raise ValueError(
                f"Unsupported budget tier {budget!r} (expected 'all', 'low', 'mid', or 'high')."
            )
        tier_arg: Any = None if norm_budget == "all" else norm_budget

        from poe2brain.crafting.planner import CraftingPlanner
        from poe2brain.crafting.pool import ModPoolEngine
        from poe2brain.crafting.profit import CraftProfitScanner, format_craft_profit_slim

        with ModPoolEngine() as engine:
            scanner = CraftProfitScanner(planner=CraftingPlanner(engine))
            report = scanner.scan(
                league=league,
                budget_tier=tier_arg,
                max_budget_divine=max_divine,
                live_economy=not offline_prices,
                live_trade=(live_trade and not offline_prices),
                max_trade_queries=max_trade_queries,
                n_sims=sims,
            )
            if ctrl_kw["full"]:
                out: dict[str, Any] = {**report.model_dump(mode="json"), "_payload_mode": "full"}
            else:
                out = format_craft_profit_slim(report)
    except (ValueError, FileNotFoundError, LookupError, OSError, RuntimeError) as exc:
        return _emit_domain_error(exc, **ctrl_kw)

    if not _emit_fast_json(out, **ctrl_kw):
        return None
    return 0


def try_fast_craft(argv: list[str]) -> int | None:
    """Fast-path dispatcher for `poe2 craft ... --json` CLI invocations.

    Returns an integer exit code (`0` or `1`) when handled, or `None` to fall
    back cleanly to the full Typer CLI.
    """
    if not argv:
        return None

    parsed = _extract_fast_controls(argv)
    if parsed is None:
        return None
    compact, full, fields_raw, json_out, max_bytes, cleaned = parsed
    if len(cleaned) < 2 or cleaned[0] != "craft":
        return None

    # Fall back to Typer when Chinese output localization is active so
    # `chinese_build_report` runs identically.
    if _fast_preferred_lang() != "en":
        return None

    sub = cleaned[1]
    rest = cleaned[2:]
    ctrl_kw: dict[str, Any] = {
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if sub == "mods":
        return _handle_craft_mods(rest, ctrl_kw)
    if sub == "sweetspot":
        return _handle_craft_sweetspot(rest, ctrl_kw)
    if sub == "odds":
        return _handle_craft_odds(rest, ctrl_kw)
    if sub == "plan":
        return _handle_craft_plan(rest, ctrl_kw, force_v2=False)
    if sub == "plan-v2":
        return _handle_craft_plan(rest, ctrl_kw, force_v2=True)
    if sub == "next":
        return _handle_craft_next(rest, ctrl_kw)
    if sub == "omens":
        return _handle_craft_omens(rest, ctrl_kw)
    if sub == "profit":
        return _handle_craft_profit(rest, ctrl_kw)
    return None
