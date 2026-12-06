# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression & acceptance tests for Website-Gap W06 (poe2db) & W08 (quests/milestones/gems)."""

from __future__ import annotations

import json
import sqlite3

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.mcp.knowledge_tools import poe2_search_knowledge

runner = CliRunner()


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService()


def _invoke_json(*args: str) -> dict:
    res = runner.invoke(app, [*args, "--json", "--full"])
    assert res.exit_code == 0, f"CLI failed ({res.exit_code}): {res.output}"
    return json.loads(res.stdout)


# ---------------------------------------------------------------------------
# W06b: Unique Variant: Pre 0.2.0 Corruption Fix + Drop Source + Boss Tables
# ---------------------------------------------------------------------------


def test_sqlite_uniques_have_zero_variant_header_corruption() -> None:
    con = sqlite3.connect(get_gamedata_db_path())
    try:
        bad = con.execute(
            "SELECT name, base_type FROM uniques "
            "WHERE base_type LIKE 'Variant:%' OR base_type LIKE 'Source:%' "
            "OR base_type LIKE '{variant:%'"
        ).fetchall()
        assert bad == [], f"Found corrupted unique base_type rows: {bad}"
    finally:
        con.close()


def test_fixed_chase_uniques_base_type_current_mods_and_drop_source(ks: KnowledgeService) -> None:
    howa = ks.inspect_unique("Hand of Wisdom and Action")
    assert howa.base_type == "Spiral Wraps"
    assert any("1% increased Attack Speed per 20 Dexterity" in m for m in howa.explicits)
    assert not any("3% increased Attack Speed" in m for m in howa.explicits)
    assert not any(m == "Furtive Wraps" for m in howa.explicits)
    assert howa.drop_source is not None and "Xesht" in howa.drop_source
    assert howa.is_chanceable is False

    oaksworn = ks.inspect_unique("Oaksworn")
    assert oaksworn.base_type == "Sigil Crest Shield"
    assert any("(20-30)% increased Block chance" in m for m in oaksworn.explicits)
    assert oaksworn.is_chanceable is True

    pillar = ks.inspect_unique("Pillar of the Caged God")
    assert pillar.base_type == "Long Quarterstaff"
    assert any("1% increased Attack Speed per 10 Dexterity" in m for m in pillar.explicits)
    assert pillar.is_chanceable is True

    temporalis = ks.inspect_unique("Temporalis")
    assert temporalis.drop_source is not None
    assert "Zarokh" in temporalis.drop_source and "Last Flame" in temporalis.drop_source
    assert temporalis.is_chanceable is False

    ingenuity = ks.inspect_unique("Ingenuity")
    assert ingenuity.drop_source is not None and "King in the Mists" in ingenuity.drop_source
    assert ingenuity.is_chanceable is False

    olroth = ks.inspect_unique("Olroth's Resolve")
    assert olroth.drop_source is not None and "Olroth" in olroth.drop_source
    assert olroth.is_chanceable is False

    morior = ks.inspect_unique("Morior Invictus")
    assert morior.drop_source is not None and "Arbiter of Ash" in morior.drop_source
    assert morior.is_chanceable is False

    mahuxotl = ks.inspect_unique("Mahuxotl's Machination")
    assert mahuxotl.drop_source is not None and "Trialmaster" in mahuxotl.drop_source
    assert mahuxotl.is_chanceable is False

    adorned = ks.inspect_unique("The Adorned")
    assert adorned.drop_source is not None and "Trialmaster" in adorned.drop_source
    assert adorned.is_chanceable is False

    astramentis = ks.inspect_unique("Astramentis")
    assert astramentis.drop_source is not None and "Chanceable" in astramentis.drop_source
    assert astramentis.is_chanceable is True


def test_wiki_boss_complete_pinnacle_drop_tables() -> None:
    all_bosses = _invoke_json("wiki", "boss")
    boss_names = {b["name"] for b in all_bosses["bosses"]}
    for required in (
        "Arbiter of Ash",
        "Xesht, We That Are One",
        "The King in the Mists",
        "Olroth, Origin of the Fall",
        "Zarokh, the Temporal",
        "The Trialmaster",
    ):
        assert required in boss_names

    xesht = _invoke_json("wiki", "boss", "Xesht")
    assert xesht["boss_count"] == 1
    xesht_drops = {d["name"] for d in xesht["bosses"][0]["drops"]}
    assert {
        "Hand of Wisdom and Action",
        "Controlled Metamorphosis",
        "Skin of the Loyal",
        "Choir of the Storm",
        "Xoph's Blood",
        "The Pandemonius",
        "Beyond Reach",
    } <= xesht_drops

    arbiter = _invoke_json("wiki", "boss", "Arbiter of Ash")
    arbiter_drops = {d["name"] for d in arbiter["bosses"][0]["drops"]}
    assert {
        "Morior Invictus",
        "Prism of Belief",
        "Sine Aequo",
        "Ab Aeterno",
        "Solus Ipse",
    } <= arbiter_drops

    zarokh = _invoke_json("wiki", "boss", "Zarokh")
    zarokh_drops = {d["name"]: d for d in zarokh["bosses"][0]["drops"]}
    assert "Temporalis" in zarokh_drops and "Against the Darkness" in zarokh_drops
    assert "Last Flame" in (zarokh_drops["Temporalis"]["special_condition"] or "")


# ---------------------------------------------------------------------------
# W06a: Forward + Order-Sensitive Reverse `poe2 wiki anoint`
# ---------------------------------------------------------------------------


def test_wiki_anoint_forward_and_order_sensitive_reverse() -> None:
    fwd = _invoke_json("wiki", "anoint", "Marked for Sickness", "--offline-prices")
    assert fwd["mode"] == "forward"
    assert fwd["offline_prices"] is True
    assert len(fwd["matches"]) == 1
    m = fwd["matches"][0]
    assert m["notable_name"] == "Marked for Sickness"
    assert m["emotions_short"] == ["Guilt", "Disgust", "Isolation"]
    assert m["emotions_liquid"] == [
        "Diluted Liquid Guilt",
        "Liquid Disgust",
        "Concentrated Liquid Isolation",
    ]
    assert m["emotions_legacy"] == [
        "Distilled Guilt",
        "Distilled Disgust",
        "Distilled Isolation",
    ]
    assert len(m["stats"]) >= 1

    # Order-sensitive reverse #1: Paranoia, Paranoia, Envy -> Bond of the Wolf
    rev1 = _invoke_json(
        "wiki", "anoint", "--emotions", "Paranoia,Paranoia,Envy", "--offline-prices"
    )
    assert rev1["mode"] == "reverse"
    assert rev1["matches"][0]["notable_name"] == "Bond of the Wolf"
    other_names_1 = {p["notable_name"] for p in rev1["other_permutations"]}
    assert "Unbreaking" in other_names_1

    # Order-sensitive reverse #2: Paranoia, Envy, Paranoia -> Unbreaking
    rev2 = _invoke_json(
        "wiki",
        "anoint",
        "--emotions",
        "Distilled Paranoia, Liquid Envy, Paranoia",
        "--offline-prices",
    )
    assert rev2["mode"] == "reverse"
    assert rev2["matches"][0]["notable_name"] == "Unbreaking"
    assert rev2["matches"][0]["notable_name"] != rev1["matches"][0]["notable_name"]

    # Positional 3-emotion reverse auto-detection
    rev3 = _invoke_json(
        "wiki",
        "anoint",
        "Diluted Liquid Guilt, Liquid Disgust, Concentrated Liquid Isolation",
        "--offline-prices",
    )
    assert rev3["mode"] == "reverse"
    assert rev3["matches"][0]["notable_name"] == "Marked for Sickness"


# ---------------------------------------------------------------------------
# W06d: Breach Catalysts (`poe2 wiki catalysts`)
# ---------------------------------------------------------------------------


def test_wiki_catalysts_catalog_and_filters() -> None:
    full = _invoke_json("wiki", "catalysts")
    assert full["total_catalysts"] >= 24
    assert full["count"] == full["total_catalysts"]
    assert full["quality_cap_pct"] == 20
    assert len(full["usage_rules"]) >= 4

    by_name = {c["name"]: c for c in full["catalysts"]}
    assert "chaos" in by_name["Chayula's Catalyst"]["mod_tags"]
    assert "attack" in by_name["Reaver Catalyst"]["mod_tags"]
    assert "life" in by_name["Flesh Catalyst"]["mod_tags"]
    assert "speed" in by_name["Skittering Catalyst"]["mod_tags"]
    assert by_name["Refined Chayula's Catalyst"]["is_refined_jewel_catalyst"] is True
    assert by_name["Refined Chayula's Catalyst"]["target_slot"] == "Jewel"

    chaos_only = _invoke_json("wiki", "catalysts", "chaos")
    assert chaos_only["count"] == 2
    assert {c["name"] for c in chaos_only["catalysts"]} == {
        "Chayula's Catalyst",
        "Refined Chayula's Catalyst",
    }

    jewellery_only = _invoke_json("wiki", "catalysts", "--target", "jewellery")
    assert jewellery_only["count"] >= 12
    assert all(not c["is_refined_jewel_catalyst"] for c in jewellery_only["catalysts"])


# ---------------------------------------------------------------------------
# W06c & W08a: Gem Unlock Reqs, Per-Level Scaling & Active/Support Dedup
# ---------------------------------------------------------------------------


def test_wiki_gem_unlocks_scaling_and_deduplication() -> None:
    ice_shot = _invoke_json("wiki", "gem", "Ice Shot")
    assert ice_shot["gem_kind"] == "active"
    assert ice_shot["support_tier"] is None
    assert ice_shot["uncut_gem_tier"] == 9
    assert ice_shot["required_level"] == 31
    assert ice_shot["req_dex"] == 57
    assert ice_shot["req_str"] == 0
    assert ice_shot["req_int"] == 0
    assert ice_shot["tier_variants"] == ["Ice Shot"]
    assert len(ice_shot["quality_20_effects"]) >= 1

    levels_ice = {s["gem_level"]: s for s in ice_shot["level_scaling"]}
    for lv in (1, 9, 10, 18, 20, 21):
        assert lv in levels_ice
    assert levels_ice[20]["attack_damage_pct"] > levels_ice[18]["attack_damage_pct"]
    assert levels_ice[21]["attack_damage_pct"] > levels_ice[20]["attack_damage_pct"]
    assert levels_ice[20]["req_dex"] > levels_ice[9]["req_dex"]

    comet = _invoke_json("wiki", "gem", "Comet", "--level", "1,18,20,21")
    assert comet["gem_kind"] == "active"
    assert comet["support_tier"] is None
    assert comet["uncut_gem_tier"] == 11
    assert comet["required_level"] == 41
    assert comet["req_int"] == 74
    levels_comet = {s["gem_level"]: s for s in comet["level_scaling"]}
    assert set(levels_comet.keys()) == {1, 18, 20, 21}
    assert levels_comet[18]["damage_type"] == "cold"
    assert levels_comet[20]["damage_min"] > levels_comet[18]["damage_min"]
    assert levels_comet[21]["damage_max"] > levels_comet[20]["damage_max"]
    assert any("+10" in q for q in comet["quality_20_effects"])

    pierce = _invoke_json("wiki", "gem", "Pierce")
    assert pierce["gem_kind"] == "support"
    assert pierce["support_tier"] == 1
    assert pierce["tier_variants"] == ["Pierce I", "Pierce II", "Pierce III"]


# ---------------------------------------------------------------------------
# W06e & W08b/c: 29-Row Quest Checklist, Progression Milestones & Relic CLI
# ---------------------------------------------------------------------------


def test_wiki_quests_29_rows_and_filters() -> None:
    all_q = _invoke_json("wiki", "quests")
    assert all_q["total_catalog_quests"] == 29
    assert all_q["count"] == 29
    assert all_q["total_spirit_bonus"] == 100
    assert all_q["total_weapon_set_skill_points"] == 24
    assert all_q["choice_quests_count"] == 8
    assert len(all_q["fixed_resist_bonuses"]) == 3

    spirit_q = _invoke_json("wiki", "quests", "--kind", "spirit")
    assert spirit_q["count"] == 3
    sources = {q["source"].lower() for q in spirit_q["quests"]}
    assert {"king in the mists", "ignagduk", "lythara"} <= sources

    act3_q = _invoke_json("wiki", "quests", "--act", "3")
    assert act3_q["count"] >= 4
    assert all(q["act"] == 3 for q in act3_q["quests"])

    choice_q = _invoke_json("wiki", "quests", "--kind", "choice")
    assert choice_q["count"] == 8


def test_wiki_milestones_stages() -> None:
    all_m = _invoke_json("wiki", "milestones")
    assert all_m["count"] >= 5
    stages = {cp["stage"] for cp in all_m["checkpoints"]}
    assert stages == {"campaign", "early-maps", "t15", "pinnacle"}

    t15 = _invoke_json("wiki", "milestones", "--stage", "t15")
    assert t15["count"] == 1
    assert t15["checkpoints"][0]["stage"] == "t15"
    assert "75%" in t15["checkpoints"][0]["elemental_res_target"]


def test_wiki_relic_blocked_cells_cli() -> None:
    data = _invoke_json(
        "wiki",
        "relic",
        "--mode",
        "plan",
        "--goal",
        "honour_cap",
        "--cols",
        "5",
        "--rows",
        "4",
        "--blocked-cells",
        "0,0;4,0",
    )
    pack = data["packed_altar"]
    assert pack["cols"] == 5
    assert pack["rows"] == 4
    assert pack["usable_cells"] == 18
    assert [tuple(c) for c in pack["blocked_cells"]] == [(0, 0), (4, 0)]


def test_mcp_search_knowledge_routes_new_categories() -> None:
    boss_res = poe2_search_knowledge("Xesht", category="boss")
    assert boss_res["boss_count"] == 1

    anoint_res = poe2_search_knowledge("Marked for Sickness", category="anoint")
    assert anoint_res["matches"][0]["notable_name"] == "Marked for Sickness"

    cat_res = poe2_search_knowledge("chaos", category="catalysts")
    assert cat_res["count"] == 2

    q_res = poe2_search_knowledge("spirit", category="quests")
    assert q_res["count"] == 3

    m_res = poe2_search_knowledge("pinnacle", category="milestones")
    assert m_res["checkpoints"][0]["stage"] == "pinnacle"
