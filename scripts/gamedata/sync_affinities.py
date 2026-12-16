# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Refresh only the 1.0 Affinity overlay and its Trade2 options.

Run with uv run python -m scripts.gamedata.sync_affinities.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

from poe2brain.config import BUNDLED_DATA_DIR
from poe2brain.http import Poe2HttpClient

from .poe2db_overlays import POE2DB_US_BASE_URL, _parse_dom, fetch_poe2db_page, write_overlay

SLUG = "Pale_Sovereigns_Demand"
STATS = "https://www.pathofexile.com/api/trade2/data/stats"
CN_STATS = "https://poe.game.qq.com/api/trade2/data/stats"
TW_STATS = "https://pathofexile.tw/api/trade2/data/stats"


def option_labels(payload: dict) -> dict[str, str]:
    return {
        entry["id"]: entry["text"]
        for group in payload["result"]
        if group["id"] == "explicit"
        for entry in group["entries"]
        if "|" in entry["id"]
    }


def refresh(directory: Path, page: str, en: dict, cn: dict, tw: dict) -> None:
    by_label = {label: key for key, label in en.items()}
    rows = []
    for card in _parse_dom(page).find_all_class("flex-grow-1"):
        name = str(card.children[0]).strip()
        if not name.endswith(" Affinity"):
            continue
        tier = name.split()[0]
        stat_id = by_label["Grants " + name]
        effects = [n.text() for n in card.find_all_class("explicitMod")]
        tag = card.children[1].text().removeprefix("Tag: ")
        rows.append(
            {
                "slug": name.removesuffix(" Affinity").lower().replace(" ", "_"),
                "tier": tier,
                "tag": tag,
                "required_count": len(effects),
                "name_en": name,
                "name_zh": cn[stat_id],
                "name_tw": tw.get(stat_id),
                "effect_text": "\n".join(effects),
                "trade_stat_id": stat_id,
            }
        )
    ids = {r["trade_stat_id"] for r in rows}
    if len(ids) != 97 or len(rows) != len(ids):
        raise ValueError("Incomplete or duplicate 1.0 Affinity options")
    path = directory / "ee2/trade2_official_stats.json"
    official = json.loads(path.read_text(encoding="utf-8"))
    existing = {row["id"]: row for row in official["explicit"]}
    for key in sorted(ids):
        if key in existing:
            existing[key]["text"] = en[key]
        else:
            official["explicit"].append({"id": key, "text": en[key]})
    write_overlay(
        directory,
        Path("overlays/affinity_catalog_1_0.json"),
        {
            "patch": "1.0.0.2",
            "sources": [POE2DB_US_BASE_URL + SLUG, STATS, CN_STATS, TW_STATS],
            "affinities": rows,
        },
    )
    path.write_text(
        json.dumps(official, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    manifest_path = path.with_name("ee2_manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["official_trade2_stat_count"] = sum(len(entries) for entries in official.values())
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    with closing(Poe2HttpClient()) as http:
        refresh(
            BUNDLED_DATA_DIR,
            fetch_poe2db_page(SLUG),
            *(option_labels(http.get_json(url)) for url in (STATS, CN_STATS, TW_STATS)),
        )
