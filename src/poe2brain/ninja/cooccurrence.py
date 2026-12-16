# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Ladder co-occurrence anomaly radar (PMI / Lift over uniques, skills, supports, keystones).

Records come only from ToS-compliant sources: the local `BuildStore` (build-index release,
GGG OAuth ladder, public `pob/raw` refreshes) or a user-supplied file (JSON / NDJSON character
records, or a browser-saved poe.ninja `SearchResult` protobuf plus its NDIC dictionaries).
poe.ninja's `/api/protected/` builds search is never called.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import combinations
from pathlib import Path
from typing import Any

from poe2brain.config import get_cache_dir
from poe2brain.ninja.protobuf import decode_ndic_dictionary, decode_search_result

ENTITY_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("unique", ("unique_items", "uniques")),
    ("skill", ("active_skills", "skills")),
    ("support", ("support_gems", "supports")),
    ("keystone", ("keystones",)),
)
_KIND_ALIASES: dict[str, str] = {
    alias: kind for kind, keys in ENTITY_FIELDS for alias in (kind, *keys)
}
_IDENTITY_COLUMNS = frozenset({"name", "account", "level", "class", "ascendancy"})
_TM_LABEL_RE = re.compile(r"^(hour|day|week|month)-\d+$", re.IGNORECASE)

Entity = tuple[str, str]


def record_entities(record: Mapping[str, Any]) -> frozenset[Entity]:
    """Return the `(kind, name)` entities a character record uses."""
    out: set[Entity] = set()
    for kind, keys in ENTITY_FIELDS:
        for key in keys:
            values = record.get(key) or ()
            out.update((kind, str(v).strip()) for v in values if str(v).strip())
    for kind, value in (record.get("entities") or {}).items():
        out.update((_KIND_ALIASES.get(kind.lower(), kind), str(v)) for v in value)
    return frozenset(out)


def _identity(record: Mapping[str, Any]) -> tuple[str, str] | None:
    account, character = record.get("account"), record.get("character")
    return (str(account).casefold(), str(character).casefold()) if account and character else None


def _ascendancy(record: Mapping[str, Any]) -> str:
    return str(
        record.get("ascendancy_name") or record.get("ascendancy") or record.get("class_name")
        or record.get("class") or ""
    )


def _level(record: Mapping[str, Any]) -> int:
    return int(record.get("level") or 0)


def filter_records(
    records: Iterable[Mapping[str, Any]], *, min_level: int, ascendancy: str | None
) -> list[Mapping[str, Any]]:
    asc = (ascendancy or "").strip().casefold()
    return [
        r
        for r in records
        if _level(r) >= min_level and (not asc or _ascendancy(r).casefold() == asc)
    ]


def _pair_counts(
    records: Sequence[Mapping[str, Any]], min_count: int
) -> tuple[Counter[Entity], dict[tuple[Entity, Entity], list[int]]]:
    entity_sets = [record_entities(r) for r in records]
    singles: Counter[Entity] = Counter(e for ents in entity_sets for e in ents)
    frequent = {e for e, c in singles.items() if c >= min_count}
    pair_levels: dict[tuple[Entity, Entity], list[int]] = defaultdict(list)
    for record, ents in zip(records, entity_sets, strict=True):
        for pair in combinations(sorted(ents & frequent), 2):
            pair_levels[pair].append(_level(record))
    return singles, pair_levels


def find_anomalies(
    records: Sequence[Mapping[str, Any]],
    *,
    ascendancy: str | None = None,
    min_level: int = 88,
    max_share: float = 0.5,
    min_count: int = 15,
    min_lift: float = 12.0,
    limit: int = 25,
    previous: Sequence[Mapping[str, Any]] | None = None,
    compare_interval_hours: float | None = None,
) -> dict[str, Any]:
    """Rank rare-but-tightly-coupled entity pairs among characters at or above `min_level`.

    `lift = P(A,B) / (P(A) * P(B))`, `pmi = log2(lift)`, `share_pct = count / N * 100`.
    `share_change_pct` compares the pair's share within the matched panel: sampled characters
    whose `(account, character)` also appears in `previous`. `velocity_24h` repeats it only
    when `compare_interval_hours` is exactly 24; otherwise it is `None`.
    """
    sample = filter_records(records, min_level=min_level, ascendancy=ascendancy)
    n = len(sample)
    singles, pair_levels = _pair_counts(sample, min_count)
    panel_n = None
    panel_now: dict[tuple[Entity, Entity], int] = {}
    panel_prev: dict[tuple[Entity, Entity], int] = {}
    if previous is not None:
        prev_by_id = {key: r for r in previous if (key := _identity(r))}
        panel = [(r, prev_by_id[key]) for r in sample if (key := _identity(r)) in prev_by_id]
        panel_n = len(panel)
        panel_now = {p: len(lv) for p, lv in _pair_counts([c for c, _ in panel], 1)[1].items()}
        panel_prev = {p: len(lv) for p, lv in _pair_counts([o for _, o in panel], 1)[1].items()}

    rows: list[dict[str, Any]] = []
    for (a, b), levels in pair_levels.items():
        count = len(levels)
        share_pct = 100.0 * count / n
        lift = count * n / (singles[a] * singles[b])
        if count < min_count or share_pct > max_share or lift < min_lift:
            continue
        prev_count = panel_prev.get((a, b), 0) if panel_n else None
        change = (
            round((panel_now.get((a, b), 0) / prev_count - 1.0) * 100.0, 1)
            if prev_count
            else None
        )
        rows.append(
            {
                "kind_a": a[0],
                "entity_a": a[1],
                "kind_b": b[0],
                "entity_b": b[1],
                "count": count,
                "count_a": singles[a],
                "count_b": singles[b],
                "share_pct": round(share_pct, 3),
                "median_level": statistics.median(levels),
                "lift": round(lift, 2),
                "pmi": round(math.log2(lift), 3),
                "previous_count": prev_count,
                "share_change_pct": change,
                "velocity_24h": change if compare_interval_hours == 24.0 else None,
            }
        )
    rows.sort(key=lambda r: (-r["lift"], -r["count"], r["entity_a"], r["entity_b"]))

    notes: list[str] = []
    needed = math.ceil(min_count * 100.0 / max_share) if max_share > 0 else None
    if needed is not None and n < needed:
        notes.append(
            f"Small sample: {n} characters at Lv{min_level}+ cannot surface any pair with "
            f"count >= {min_count} and share <= {max_share}%; at least {needed} are needed. "
            "No combos are reported rather than extrapolated."
        )
    return {
        "sample_size": n,
        "total_records": len(records),
        "previous_sample_size": panel_n,
        "compare_interval_hours": compare_interval_hours,
        "entities_considered": sum(1 for c in singles.values() if c >= min_count),
        "small_sample": bool(needed is not None and n < needed),
        "filters": {
            "ascendancy": ascendancy,
            "min_level": min_level,
            "max_share": max_share,
            "min_count": min_count,
            "min_lift": min_lift,
            "limit": limit,
        },
        "anomalies": rows[:limit],
        "notes": notes,
    }


def _search_result_records(path: Path) -> list[dict[str, Any]]:
    blob = path.read_bytes()
    dictionaries: dict[str, list[str]] = {}
    for ref in decode_search_result(blob).dictionaries:
        found = [
            c for c in (path.parent / ref.hash, path.parent / f"{ref.hash}.ndic") if c.is_file()
        ]
        if not found:
            raise FileNotFoundError(
                f"SearchResult references NDIC dictionary {ref.id!r}; save "
                f"/api/lookup/poe2/builds/dictionary/{ref.hash} as {path.parent / ref.hash}"
            )
        dictionaries[ref.id] = decode_ndic_dictionary(found[0].read_bytes())
    result = decode_search_result(blob, dictionaries)
    records: list[dict[str, Any]] = []
    for row in result.roster:
        entities = {
            _KIND_ALIASES.get(col.lower(), col): [val]
            for col, val in row.items()
            if col not in _IDENTITY_COLUMNS and isinstance(val, str) and val
        }
        records.append(
            {
                "account": row.get("account"),
                "character": row.get("name"),
                "ascendancy": row.get("class"),
                "level": row.get("level"),
                "entities": entities,
            }
        )
    return records


def load_records_file(path: Path) -> list[dict[str, Any]]:
    """Load character records from JSON (list or `{"builds": [...]}`), NDJSON, or protobuf."""
    raw = path.read_bytes()
    if raw.lstrip()[:1] not in (b"[", b"{"):
        return _search_result_records(path)
    text = raw.decode("utf-8")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(payload, list):
        return payload
    for key in ("builds", "records"):
        if key in payload:
            return list(payload[key])
    return [payload]


def timemachine_records(
    svc: Any,
    records: Sequence[Mapping[str, Any]],
    *,
    overview_slug: str,
    label: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch each character's public Time Machine PoB2 export (paced, cached) for `label`."""
    from poe2brain.ninja.fetchers import try_fetch_char_pob
    from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code

    out: list[dict[str, Any]] = []
    missing = 0
    for rec in records:
        if not (rec.get("account") and rec.get("character")):
            missing += 1
            continue
        code, _status = try_fetch_char_pob(
            svc,
            ov_slug=overview_slug,
            account=str(rec["account"]),
            character=str(rec["character"]),
            timemachine=label,
        )
        if code is None:
            missing += 1
            continue
        insp = inspect_pob2_xml_or_code(code)
        out.append(
            {
                "account": rec["account"],
                "character": rec["character"],
                "ascendancy_name": insp.ascendancy_name or insp.class_name,
                "level": insp.level,
                "unique_items": insp.unique_items,
                "active_skills": insp.active_skills,
                "support_gems": insp.support_gems,
                "keystones": insp.keystones,
            }
        )
    notes = (
        [f"{missing} characters had no {label} Time Machine export; excluded from the panel."]
        if missing
        else []
    )
    return out, notes


def cache_anomalies(report: Mapping[str, Any], db_path: Path | None = None) -> Path:
    """Persist the ranked pairs to `ninja_cooccurrence` in the runtime cache (never gamedata)."""
    path = db_path or get_cache_dir() / "ninja_cooccurrence.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    filters = report["filters"]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ninja_cooccurrence ("
            "league TEXT NOT NULL, ascendancy TEXT NOT NULL, kind_a TEXT NOT NULL, "
            "entity_a TEXT NOT NULL, kind_b TEXT NOT NULL, entity_b TEXT NOT NULL, "
            "count INTEGER NOT NULL, share_pct REAL NOT NULL, median_level REAL NOT NULL, "
            "lift REAL NOT NULL, pmi REAL NOT NULL, velocity_24h REAL, sample_size INTEGER "
            "NOT NULL, computed_at TEXT NOT NULL, PRIMARY KEY (league, ascendancy, kind_a, "
            "entity_a, kind_b, entity_b))"
        )
        conn.executemany(
            "INSERT OR REPLACE INTO ninja_cooccurrence VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            [
                (
                    report["league"],
                    filters["ascendancy"] or "",
                    r["kind_a"],
                    r["entity_a"],
                    r["kind_b"],
                    r["entity_b"],
                    r["count"],
                    r["share_pct"],
                    r["median_level"],
                    r["lift"],
                    r["pmi"],
                    r["velocity_24h"],
                    report["sample_size"],
                )
                for r in report["anomalies"]
            ],
        )
    return path


def run_anomaly_radar(
    svc: Any | None,
    *,
    league: str,
    ascendancy: str | None = None,
    min_level: int = 88,
    max_share: float = 0.5,
    min_count: int = 15,
    min_lift: float = 12.0,
    limit: int = 25,
    compare_snapshot: str | None = None,
    input_path: Path | None = None,
) -> dict[str, Any]:
    """Load records (BuildStore or `input_path`), rank anomalies, and cache the summary."""
    from poe2brain.ninja.fetchers import _league_family_specs, _time_machine_age_hours

    notes: list[str] = []
    ladder_total: int | None = None
    overview_slug: str | None = None
    if input_path is not None:
        records: list[Mapping[str, Any]] = list(load_records_file(input_path))
        source = "input_file"
    else:
        req_mode, family = _league_family_specs(league)
        snap = svc.get_snapshot_state(league=league).primary
        ladder_total = snap.total_characters or None
        overview_slug = snap.snapshot_name or family[req_mode][2]
        records, _updated, load_notes, _matched = svc._load_builds_for_query(
            league_name=family[req_mode][0], mode=req_mode, snapshot_name=overview_slug
        )
        notes.extend(load_notes)
        source = "build_store"

    previous: list[dict[str, Any]] | None = None
    interval_hours: float | None = None
    if compare_snapshot:
        snap_path = Path(compare_snapshot).expanduser()
        if snap_path.is_file():
            previous = load_records_file(snap_path)
        elif _TM_LABEL_RE.match(compare_snapshot) and svc is not None and overview_slug:
            current = filter_records(records, min_level=min_level, ascendancy=ascendancy)
            previous, tm_notes = timemachine_records(
                svc, current, overview_slug=overview_slug, label=compare_snapshot.lower()
            )
            interval_hours = _time_machine_age_hours(compare_snapshot)
            notes.extend(tm_notes)
        else:
            raise ValueError(
                f"--compare-snapshot {compare_snapshot!r} is neither a records file nor a "
                "Time Machine label (hour-N/day-N/week-N) usable with the BuildStore source."
            )

    report = find_anomalies(
        records,
        ascendancy=ascendancy,
        min_level=min_level,
        max_share=max_share,
        min_count=min_count,
        min_lift=min_lift,
        limit=limit,
        previous=previous,
        compare_interval_hours=interval_hours,
    )
    if ladder_total and len(records) < ladder_total:
        notes.append(
            f"BuildStore covers {len(records):,} of {ladder_total:,} live ladder characters; "
            "lift is relative to this sample, not the full ladder."
        )
    report = {
        "league": league,
        "source": source,
        "input_path": str(input_path) if input_path else None,
        "ladder_total_characters": ladder_total,
        "compare_snapshot": compare_snapshot,
        **report,
        "notes": [*notes, *report["notes"]],
    }
    cache_anomalies(report)
    return report
