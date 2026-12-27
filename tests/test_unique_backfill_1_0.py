# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Integrity gate for the PoE2DB 1.0 blank-unique and Act 5 spectre overlays."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from poe2brain.config import BUNDLED_DATA_DIR, REPO_ROOT
from poe2brain.knowledge.service import KnowledgeService

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_gamedata  # noqa: E402
from gamedata.poe2db_overlays import (  # noqa: E402
    SPECTRES_OVERLAY,
    UNIQUE_MODS_OVERLAY,
    apply_unique_mods_overlay,
    build_spectres_overlay,
    build_unique_mods_overlay,
    parse_spectre_varieties,
    parse_unique_popup,
)

KEY_UNIQUES = (
    "The Thaumic Draw",
    "Cradle of Blood",
    "Greentusk",
    "Pale Sovereign's Demand",
    "The Flame of Hope",
)


@pytest.fixture(scope="module")
def conn() -> sqlite3.Connection:
    return sqlite3.connect(BUNDLED_DATA_DIR / "poe2.sqlite")


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService()


def test_empty_live_unique_pct_at_most_two_percent(conn: sqlite3.Connection) -> None:
    total = conn.execute("SELECT COUNT(*) FROM uniques WHERE is_live_poe2 = 1").fetchone()[0]
    blank = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM uniques WHERE is_live_poe2 = 1 AND "
            "(explicits_json IS NULL OR TRIM(explicits_json) IN ('', '[]')) ORDER BY name"
        )
    ]
    empty_live_unique_pct = 100.0 * len(blank) / total
    assert empty_live_unique_pct <= 2.0, (
        f"empty_live_unique_pct={empty_live_unique_pct:.2f}% > 2%: {blank}"
    )


def test_remaining_blank_uniques_are_documented(conn: sqlite3.Connection) -> None:
    overlay = json.loads((BUNDLED_DATA_DIR / UNIQUE_MODS_OVERLAY).read_text(encoding="utf-8"))
    blank = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM uniques WHERE is_live_poe2 = 1 AND explicits_json = '[]'"
        )
    }
    for name in blank:
        assert overlay["uniques"][name]["note"], name


@pytest.mark.parametrize("name", KEY_UNIQUES)
def test_key_1_0_uniques_have_explicits_and_are_searchable(
    conn: sqlite3.Connection, ks: KnowledgeService, name: str
) -> None:
    uid, explicits = conn.execute(
        "SELECT id, explicits_json FROM uniques WHERE name = ? AND is_live_poe2 = 1", (name,)
    ).fetchone()
    assert json.loads(explicits)
    source = conn.execute(
        "SELECT mod_source, source_url FROM unique_mod_sources WHERE unique_id = ?", (uid,)
    ).fetchone()
    if name in {"Greentusk", "Cradle of Blood", "Pale Sovereign's Demand"}:
        from poe2brain.config import POB2_PINNED_COMMIT

        assert source[0] == "pob2" and POB2_PINNED_COMMIT in source[1]
    else:
        assert source[0] == "poe2db_overlay" and source[1].startswith("https://poe2db.tw/us/")
    top = ks.search(name, limit=1)[0]
    assert (top.kind, top.title) == ("unique", name)


def test_backfilled_mod_text_is_full_text_searchable(ks: KnowledgeService) -> None:
    hits = ks.search("Bloodwell", category="unique", limit=5)
    assert "Cradle of Blood" in {h.title for h in hits}
    thaumic = ks.search("The Thaumic Draw", limit=1)[0]
    assert thaumic.metadata["base_type"] == "Volant Quiver"
    assert "Archmage" in thaumic.summary


def test_act5_spectres_backfilled(conn: sqlite3.Connection) -> None:
    overlay = json.loads((BUNDLED_DATA_DIR / SPECTRES_OVERLAY).read_text(encoding="utf-8"))
    ids = set(overlay["spectres"])
    present = {
        r[0]
        for r in conn.execute(
            f"SELECT id FROM spectres WHERE id IN ({','.join('?' * len(ids))})", tuple(ids)
        )
    }
    assert present == ids
    act5 = conn.execute(
        "SELECT COUNT(*) FROM spectres WHERE spawn_locations_json LIKE '%(Act 5)%'"
    ).fetchone()[0]
    assert act5 >= len(ids)
    urchin = conn.execute(
        "SELECT spectre_spirit, companion_spirit_pct, spawn_locations_json FROM spectres "
        "WHERE id = 'Metadata/Monsters/Urchins/SlumsUrchin'"
    ).fetchone()
    assert urchin[:2] == (36, 24.0)
    assert "Slums of Theopolis (Act 5)" in json.loads(urchin[2])


_UNIQUE_HTML = """
<div class="newItemPopup UniquePopup item-popup--poe2">
 <div class="itemName"><span class="lc">Test Edge</span></div>
 <div class="itemName typeLine"><span class="lc">Arced Blade</span></div>
 <div class="Stats">
  <div class="requirements">Requires: <span>Level 27</span>, 33 Str</div>
  <div class="implicitMod">Grants Skill: Level 12 <a href="/us/Parry">Parry</a></div>
  <div class="implicitMod">Has <span class='mod-value'>+3</span> to Evasion<br>
   <span class="secondary">local level requirement override [1]</span></div>
  <div class="explicitMod"><span class='mod-value'>(80<span class="ndash">—</span>120)</span>%
   increased Physical Damage</div>
  <div class="explicitMod">Grenade Skills have <span class='mod-value'>+</span>
   <span class='mod-value'>1</span> Cooldown Uses<br/>Second line</div>
  <div class="explicitMod"><span class="secondary">visual glow [1]</span></div>
 </div>
</div>
"""


def test_parse_unique_popup_normalizes_ranges_and_drops_hidden_stats() -> None:
    parsed = parse_unique_popup(_UNIQUE_HTML, "Test Edge")
    assert parsed == {
        "base_type": "Arced Blade",
        "req_level": 27,
        "implicits": ["Grants Skill: Level 12 Parry", "Has +3 to Evasion"],
        "explicits": [
            "(80-120)% increased Physical Damage",
            "Grenade Skills have +1 Cooldown Uses",
            "Second line",
        ],
        "granted_skills": [{"name": "Parry", "level": 12}],
    }
    assert parse_unique_popup(_UNIQUE_HTML, "Other Item") is None


_MONSTER_HTML = """\
<div class="property"><img alt="CategoryUndead" class="size24" />Undead</div>
<span data-tabname="Slumborn Urchin <small>SlumsUrchin</small>" \
data-category="MonsterVarieties"></span>
<table><tr><th>Spectre<td><span class='fa-solid fa-check'></span>
<tr><th>Area<td><a class="WorldAreas" href="Slums_of_Theopolis">Slums of Theopolis</a>,
 <a class="WorldAreas" href="The_Ziggurat_Refuge">The Ziggurat Refuge</a>
<tr><th>Tags<td><i>humanoid</i>, <i>undead</i><tr><th>Packs<td></table>
<div class="th"><img data-bs-title="Spectre">Reservation</div><div>36</div>
<div class="th"><img data-bs-title="Tame Beast">Reservation</div><div>24%</div>
<pre>minions["Metadata/Monsters/Urchins/SlumsUrchin"] = {
    fireResist = 0,
    coldResist = 0,
    lightningResist = 0,
    chaosResist = 0,
    name = "Slumborn Urchin",
    life = 0.65,
    damage = 0.72,
    attackTime = 1.32,
    skillList = {
        "MeleeAtAnimationSpeedComboTEMP",
        "DTTUrchinKid",
    },
}</pre>
"""


def test_parse_spectre_varieties_reads_reservation_and_pob_block() -> None:
    [row] = parse_spectre_varieties(_MONSTER_HTML, {"Slums of Theopolis": 5})
    assert row["id"] == "Metadata/Monsters/Urchins/SlumsUrchin"
    assert (row["name"], row["monster_category"]) == ("Slumborn Urchin", "Undead")
    assert (row["spectre_spirit"], row["companion_spirit_pct"]) == (36, 24.0)
    assert (row["life_mult"], row["damage_mult"], row["attack_time"]) == (0.65, 0.72, 1.32)
    assert row["spawn_locations"] == ["Slums of Theopolis (Act 5)", "The Ziggurat Refuge"]
    assert row["monster_tags"] == ["humanoid", "undead"]
    assert row["skills"] == ["MeleeAtAnimationSpeedComboTEMP", "DTTUrchinKid"]


def test_apply_unique_overlay_fills_blank_rows_and_is_idempotent() -> None:
    db = sqlite3.connect(":memory:")
    cur = db.cursor()
    cur.execute(
        "CREATE TABLE uniques (id TEXT PRIMARY KEY, name TEXT, base_type TEXT, "
        "slot_category TEXT, req_level INTEGER, implicits_json TEXT, explicits_json TEXT, "
        "is_live_poe2 INTEGER, drop_source TEXT)"
    )
    cur.execute(
        "CREATE VIRTUAL TABLE knowledge_fts USING fts5(doc_type, doc_id, title, category, body)"
    )
    cur.executemany(
        "INSERT INTO uniques VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("sword:Test Edge:1_0_dat", "Test Edge", "Sword", "sword", None, "[]", "[]", 1, None),
            ("ring:Kept:x", "Kept", "Ring", "ring", 5, "[]", '["+1 to Strength"]', 1, None),
        ],
    )
    cur.execute(
        "INSERT INTO knowledge_fts VALUES ('unique', 'sword:Test Edge:1_0_dat', 'Test Edge', "
        "'sword', '')"
    )
    entry = {
        "source_url": "https://poe2db.tw/us/Test_Edge",
        **parse_unique_popup(_UNIQUE_HTML, "Test Edge"),
    }
    overlay = {"uniques": {"Test Edge": entry, "Kept": {**entry, "base_type": "Gold Ring"}}}

    def body(*args: object) -> str:
        return repr(args)

    assert apply_unique_mods_overlay(cur, overlay, body) == 1
    assert apply_unique_mods_overlay(cur, overlay, body) == 1
    rows = dict(cur.execute("SELECT name, base_type || '|' || req_level FROM uniques"))
    assert rows == {"Test Edge": "Arced Blade|27", "Kept": "Ring|5"}
    assert cur.execute("SELECT COUNT(*) FROM unique_mod_sources").fetchone()[0] == 1
    assert "Physical Damage" in cur.execute("SELECT body FROM knowledge_fts").fetchone()[0]


def test_refresh_keeps_previous_entry_when_popup_is_missing() -> None:
    entry = {"source_url": "https://poe2db.tw/us/Test_Edge", "explicits": ["+1 to Strength"]}
    previous = {"uniques": {"Test Edge": entry}}
    page = "<html><body>maintenance</body></html>"
    overlay = build_unique_mods_overlay(["Test Edge"], lambda _slug: page, previous=previous)
    assert overlay["uniques"]["Test Edge"] == entry
    with pytest.raises(ValueError, match="No UniquePopup titled 'New Item'"):
        build_unique_mods_overlay(["New Item"], lambda _slug: page, previous=previous)
    documented = build_unique_mods_overlay(
        ["Test Edge"], lambda _slug: _UNIQUE_HTML.replace("explicitMod", "x"), previous=previous
    )
    assert documented["uniques"]["Test Edge"]["explicits"] == []


def test_apply_replaces_unknown_base_placeholder_only() -> None:
    db = sqlite3.connect(":memory:")
    cur = db.cursor()
    cur.execute(
        "CREATE TABLE uniques (id TEXT PRIMARY KEY, name TEXT, base_type TEXT, "
        "slot_category TEXT, req_level INTEGER, implicits_json TEXT, explicits_json TEXT, "
        "is_live_poe2 INTEGER, drop_source TEXT)"
    )
    cur.execute(
        "CREATE VIRTUAL TABLE knowledge_fts USING fts5(doc_type, doc_id, title, category, body)"
    )
    cur.executemany(
        "INSERT INTO uniques VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("sword:Test Edge:Unknown Base", "Test Edge", "Unknown Base", "sword", None, "[]",
             "[]", 1, None),
            ("sword:Kept Base:Shortsword", "Kept Base", "Shortsword", "sword", None, "[]", "[]",
             1, None),
        ],
    )
    entry = {
        "source_url": "https://poe2db.tw/us/Test_Edge",
        **parse_unique_popup(_UNIQUE_HTML, "Test Edge"),
    }
    overlay = {"uniques": {"Test Edge": entry, "Kept Base": entry}}
    assert apply_unique_mods_overlay(cur, overlay, lambda *a: repr(a)) == 2
    assert dict(cur.execute("SELECT name, base_type FROM uniques")) == {
        "Test Edge": "Arced Blade",
        "Kept Base": "Shortsword",
    }


def test_refresh_reads_bundled_db_and_tolerates_missing_campaign_areas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with sqlite3.connect(tmp_path / "poe2.sqlite") as conn:
        conn.execute(
            "CREATE TABLE uniques (name TEXT, explicits_json TEXT, is_live_poe2 INTEGER)"
        )
        conn.execute("INSERT INTO uniques VALUES ('Blank One', '[]', 1)")
    seen: dict[str, Any] = {}

    def _fake_uniques(names: Any, previous: Any = None) -> dict[str, Any]:
        seen["names"] = sorted(names)
        return {"uniques": {}}

    def _no_spectres(*_: Any) -> dict[str, Any]:
        raise AssertionError("spectre overlay must not be rebuilt without campaign_areas")

    monkeypatch.setattr(sync_gamedata, "build_unique_mods_overlay", _fake_uniques)
    monkeypatch.setattr(sync_gamedata, "build_spectres_overlay", _no_spectres)
    sync_gamedata.refresh_poe2db_overlays(tmp_path)
    assert seen["names"] == ["Blank One"]
    assert (tmp_path / UNIQUE_MODS_OVERLAY).is_file()
    assert not (tmp_path / SPECTRES_OVERLAY).exists()


def test_spectre_refresh_rejects_unparseable_crawl_and_keeps_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    maintenance = "<html><body>PoE2DB is under maintenance</body></html>"
    with pytest.raises(ValueError, match="No monster links"):
        build_spectres_overlay(["Slums of Theopolis"], {}, lambda _slug: maintenance)
    area = '<a class="MonsterVarieties" href="/us/Slumborn_Urchin">Slumborn Urchin</a>'
    pages = {"Slums_of_Theopolis": area, "Slumborn_Urchin": maintenance}
    with pytest.raises(ValueError, match="No MonsterVarieties"):
        build_spectres_overlay(["Slums of Theopolis"], {}, pages.__getitem__)
    pages["Slumborn_Urchin"] = _MONSTER_HTML
    overlay = build_spectres_overlay(
        ["Slums of Theopolis"], {"Slums of Theopolis": 5}, pages.__getitem__
    )
    assert list(overlay["spectres"]) == ["Metadata/Monsters/Urchins/SlumsUrchin"]

    with sqlite3.connect(tmp_path / "poe2.sqlite") as conn:
        conn.execute("CREATE TABLE uniques (name TEXT, explicits_json TEXT, is_live_poe2 INT)")
        conn.execute("CREATE TABLE campaign_areas (name TEXT, act INT)")
        conn.execute("INSERT INTO campaign_areas VALUES ('Slums of Theopolis', 5)")
    tracked = tmp_path / SPECTRES_OVERLAY
    tracked.parent.mkdir(parents=True)
    tracked.write_text('{"spectres": {"kept": {}}}')
    monkeypatch.setattr(sync_gamedata, "build_unique_mods_overlay", lambda *a, **k: {})

    def _maintenance_crawl(act5: Any, acts: Any) -> Any:
        return build_spectres_overlay(act5, acts, lambda _slug: maintenance)

    monkeypatch.setattr(sync_gamedata, "build_spectres_overlay", _maintenance_crawl)
    with pytest.raises(ValueError, match="No monster links"):
        sync_gamedata.refresh_poe2db_overlays(tmp_path)
    assert tracked.read_text() == '{"spectres": {"kept": {}}}'
