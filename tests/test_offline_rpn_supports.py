# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for offline PoE2 RPN sub-skill support matching, --by reverse lookup, and PoB2 parity."""

from __future__ import annotations

import json
import sqlite3
import sys
import unicodedata
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.support_matcher import (
    SkillEffectSpec,
    can_support_effect,
    diagnose_support_for_effect,
    evaluate_skill_type_rpn,
    format_skill_type_expression,
    match_skills_for_support,
    match_supports_for_skill,
    resolve_effective_skill_types,
)
from poe2brain.pob import BuildService, Pob2Bridge


def _fold(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    ).casefold()


def test_rpn_evaluator_and_or_not_and_implicit_top_level_or() -> None:
    assert evaluate_skill_type_rpn([], {"Attack"}) is False
    assert evaluate_skill_type_rpn(["Attack"], {"Attack", "Melee"}) is True
    assert evaluate_skill_type_rpn(["Spell"], {"Attack", "Melee"}) is False

    # AND / OR / NOT stack semantics
    assert evaluate_skill_type_rpn(["Hit", "Spell", "AND"], {"Spell", "Hit"}) is True
    assert evaluate_skill_type_rpn(["Hit", "Spell", "AND"], {"Spell"}) is False
    assert evaluate_skill_type_rpn(["Attack", "Spell", "OR"], {"Spell"}) is True
    assert evaluate_skill_type_rpn(["Attack", "NOT"], {"Spell"}) is True
    assert evaluate_skill_type_rpn(["Attack", "NOT"], {"Attack"}) is False

    # Real PoE2 Mirage Archer excludeSkillTypes: multiple items remain on stack -> implicit OR
    mirage_exclude = [
        "HasUsageCondition",
        "Melee",
        "Meta",
        "Triggered",
        "Persistent",
        "UsedByProxy",
        "SupportedByMirageArcher",
        "NOT",
        "AND",
    ]
    # Matches Melee (first branch)
    assert evaluate_skill_type_rpn(mirage_exclude, {"Attack", "Melee"}) is True
    # Matches UsedByProxy AND NOT SupportedByMirageArcher
    assert evaluate_skill_type_rpn(mirage_exclude, {"RangedAttack", "UsedByProxy"}) is True
    # Does NOT match when UsedByProxy ALSO has SupportedByMirageArcher
    assert (
        evaluate_skill_type_rpn(
            mirage_exclude, {"RangedAttack", "UsedByProxy", "SupportedByMirageArcher"}
        )
        is False
    )
    # Plain ranged attack is not excluded
    assert evaluate_skill_type_rpn(mirage_exclude, {"RangedAttack", "Projectile"}) is False

    # Human infix formatter
    assert format_skill_type_expression(["Hit", "Spell", "AND"]) == "(Hit and Spell)"
    assert format_skill_type_expression(["Herald", "NoAttackOrCastTime"]) == (
        "Herald or NoAttackOrCastTime"
    )
    assert "not SupportedByMirageArcher" in format_skill_type_expression(mirage_exclude)


def test_can_support_effect_minion_types_and_guards() -> None:
    minion_skill = SkillEffectSpec(
        skill_id="SummonTest",
        name="Summon Test",
        is_support=False,
        skill_types=frozenset({"Minion", "SummonsMinion", "Persistent"}),
        minion_skill_types=frozenset({"Attack", "Projectile", "Hit"}),
        require_skill_types=(),
        exclude_skill_types=(),
        add_skill_types=(),
    )
    proj_support = SkillEffectSpec(
        skill_id="SupProj",
        name="Proj Support",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Projectile",),
        exclude_skill_types=("Melee",),
        add_skill_types=(),
        ignore_minion_types=False,
    )
    ignore_minion_support = SkillEffectSpec(
        skill_id="SupIgnoreMinion",
        name="Ignore Minion Support",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Projectile",),
        exclude_skill_types=(),
        add_skill_types=(),
        ignore_minion_types=True,
    )
    exclude_attack_support = SkillEffectSpec(
        skill_id="SupExclAttack",
        name="Exclude Attack Support",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Minion",),
        exclude_skill_types=("Attack",),
        add_skill_types=(),
    )
    # requireSkillTypes checks minionSkillTypes unless ignoreMinionTypes=True
    assert can_support_effect(proj_support, minion_skill) is True
    assert can_support_effect(ignore_minion_support, minion_skill) is False
    # excludeSkillTypes checks skillTypes ONLY (not minionSkillTypes)
    assert can_support_effect(exclude_attack_support, minion_skill) is True

    # cannotBeSupported / supportGemsOnly / isTrigger guards
    locked = SkillEffectSpec(
        skill_id="Locked",
        name="Locked",
        is_support=False,
        skill_types=frozenset({"Projectile"}),
        minion_skill_types=frozenset(),
        require_skill_types=(),
        exclude_skill_types=(),
        add_skill_types=(),
        cannot_be_supported=True,
    )
    assert can_support_effect(proj_support, locked) is False
    ok, reason = diagnose_support_for_effect(proj_support, locked)
    assert ok is False and reason == "cannot_be_supported"

    gems_only = SkillEffectSpec(
        skill_id="SupGemOnly",
        name="Gem Only",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Minion",),
        exclude_skill_types=(),
        add_skill_types=(),
        support_gems_only=True,
    )
    assert can_support_effect(gems_only, minion_skill, is_gem=True) is True
    assert can_support_effect(gems_only, minion_skill, is_gem=False) is False

    trig_sup = SkillEffectSpec(
        skill_id="SupTrig",
        name="Trigger",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Minion",),
        exclude_skill_types=(),
        add_skill_types=(),
        is_trigger=True,
    )
    assert can_support_effect(trig_sup, minion_skill, is_player_actor=True) is True
    assert can_support_effect(trig_sup, minion_skill, is_player_actor=False) is False


def test_two_pass_fixed_point_add_skill_types_is_order_independent() -> None:
    base_skill = SkillEffectSpec(
        skill_id="BaseSkill",
        name="Base",
        is_support=False,
        skill_types=frozenset({"Spell", "Hit"}),
        minion_skill_types=frozenset(),
        require_skill_types=(),
        exclude_skill_types=(),
        add_skill_types=(),
    )
    # Support A adds Duration to Spells; Support B requires Duration and adds Cooldown.
    sup_a = SkillEffectSpec(
        skill_id="SupA",
        name="Sup A",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Spell",),
        exclude_skill_types=(),
        add_skill_types=("Duration",),
    )
    sup_b = SkillEffectSpec(
        skill_id="SupB",
        name="Sup B",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Duration",),
        exclude_skill_types=(),
        add_skill_types=("Cooldown",),
    )
    eff_ab = resolve_effective_skill_types(base_skill, [sup_a, sup_b])
    eff_ba = resolve_effective_skill_types(base_skill, [sup_b, sup_a])
    assert eff_ab == eff_ba == frozenset({"Spell", "Hit", "Duration", "Cooldown"})

    # Mutually-invalidating linked supports must also be deterministic & permutation-invariant
    mut_a = SkillEffectSpec(
        skill_id="MutA",
        name="Mut A",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Spell",),
        exclude_skill_types=("TagB",),
        add_skill_types=("TagA",),
    )
    mut_b = SkillEffectSpec(
        skill_id="MutB",
        name="Mut B",
        is_support=True,
        skill_types=frozenset(),
        minion_skill_types=frozenset(),
        require_skill_types=("Spell",),
        exclude_skill_types=("TagA",),
        add_skill_types=("TagB",),
    )
    assert resolve_effective_skill_types(base_skill, [mut_a, mut_b]) == (
        resolve_effective_skill_types(base_skill, [mut_b, mut_a])
    ) == frozenset({"Spell", "Hit", "TagA", "TagB"})


def test_offline_sub_skill_part_filtering_and_1_0_removed_filter() -> None:
    svc = KnowledgeService()
    full = svc.match_supports_for_skill("Shockwave Totem")
    assert len(full.parts) == 2
    assert full.parts[0].name == "Shockwave Totem"
    assert full.parts[1].name == "Shockwave Slam"
    assert full.total_compatible > 150

    # Supports matching ONLY Part 1 (totem summon) vs ONLY Part 2 (slam attack) are disjoint
    only_p1 = svc.match_supports_for_skill("Shockwave Totem", only_part=1)
    only_p2 = svc.match_supports_for_skill("Shockwave Totem", only_part=2)
    p1_names = {s.name for s in only_p1.supports}
    p2_names = {s.name for s in only_p2.supports}
    assert p1_names and p2_names
    assert p1_names.isdisjoint(p2_names)
    assert all(s.matched_parts == [1] for s in only_p1.supports)
    assert all(s.matched_parts == [2] for s in only_p2.supports)

    excl_p1 = svc.match_supports_for_skill("Shockwave Totem", exclude_part=1)
    assert all(1 not in s.matched_parts for s in excl_p1.supports)

    with pytest.raises(ValueError, match="out of range"):
        svc.match_supports_for_skill("Shockwave Totem", part=9)

    # Removed 1.0 supports are excluded by default and included with opt-in
    all_names_default = {s.name.casefold() for s in full.supports}
    assert "alignment i" not in all_names_default
    assert "catha's brilliance" not in all_names_default
    assert full.excluded_unobtainable_count > 0

    with_unobt = svc.match_supports_for_skill("Shockwave Totem", include_unobtainable=True)
    assert with_unobt.total_compatible > full.total_compatible
    assert any(not s.obtainable for s in with_unobt.supports)


def test_reverse_support_lookup_en_zh_and_cli_endpoints() -> None:
    svc = KnowledgeService()

    # English reverse lookup
    rev_en = svc.match_skills_for_support("Controlled Destruction")
    assert rev_en.obtainable is True
    assert rev_en.require_skill_types == ["Hit", "Spell", "AND"]
    assert rev_en.require_expression == "(Hit and Spell)"
    en_skill_names = {s.name for s in rev_en.skills}
    assert "Spark" in en_skill_names
    assert "Lightning Arrow" not in en_skill_names  # Attack, not Spell

    # Chinese alias reverse lookup
    rev_zh = svc.match_skills_for_support("快速攻击 I")
    assert rev_zh.support_name == "Rapid Attacks I"
    assert rev_zh.resolved_from == "快速攻击 I"
    zh_skill_names = {s.name for s in rev_zh.skills}
    assert "Lightning Arrow" in zh_skill_names
    assert "Spark" not in zh_skill_names  # Spell, not Attack
    # Multi-part skill included with matched sub-skill info
    shockwave = next(s for s in rev_zh.skills if s.name == "Shockwave Totem")
    assert shockwave.matched_parts == [2]
    assert shockwave.matched_part_names == ["Shockwave Slam"]

    # Removed 1.0 support filtered by default, allowed with include_unobtainable=True
    rev_removed = svc.match_skills_for_support("Alignment I")
    assert rev_removed.obtainable is False
    assert rev_removed.filtered_unobtainable is True
    assert rev_removed.skills == []
    assert rev_removed.warning and "[1.0已移除/不可获取]" in rev_removed.warning

    rev_removed_opt_in = svc.match_skills_for_support("Alignment I", include_unobtainable=True)
    assert rev_removed_opt_in.obtainable is False
    assert rev_removed_opt_in.filtered_unobtainable is False
    assert len(rev_removed_opt_in.skills) > 0

    # CLI: `poe2 wiki supports` forward + `--by` reverse (JSON + human output)
    runner = CliRunner()
    res_fwd = runner.invoke(
        app, ["wiki", "supports", "Infernal Cry", "--only-part", "2", "--limit", "5", "--json"]
    )
    assert res_fwd.exit_code == 0, res_fwd.output
    fwd_data = json.loads(res_fwd.stdout)
    assert fwd_data["skill_name"] == "Infernal Cry"
    assert len(fwd_data["parts"]) == 2
    assert fwd_data["parts"][1]["name"] == "Combust"
    assert all(s["matched_parts"] == [2] for s in fwd_data["supports"])

    res_wiki_by = runner.invoke(
        app, ["wiki", "supports", "--by", "快速攻击 I", "--limit", "10", "--json"]
    )
    assert res_wiki_by.exit_code == 0, res_wiki_by.output
    by_data = json.loads(res_wiki_by.stdout)
    assert by_data["support_name"] == "Rapid Attacks I"
    assert by_data["total_compatible"] > 100
    assert len(by_data["skills"]) == 10

    res_wiki_human = runner.invoke(
        app, ["wiki", "supports", "--by", "Controlled Destruction", "--limit", "5"]
    )
    assert res_wiki_human.exit_code == 0, res_wiki_human.output
    assert "Controlled Destruction" in res_wiki_human.output
    assert "(Hit and Spell)" in res_wiki_human.output

    # CLI: existing `poe2 pob supports --by` runs offline with zero LuaJIT
    res_pob_by = runner.invoke(
        app, ["pob", "supports", "--by", "Controlled Destruction", "--json"]
    )
    assert res_pob_by.exit_code == 0, res_pob_by.output
    pob_by_data = json.loads(res_pob_by.stdout)
    assert pob_by_data["support_name"] == "Controlled Destruction"
    assert any(s["name"] == "Spark" for s in pob_by_data["skills"])

    # CLI validation: reject blank --by and conflicting mode flags
    assert runner.invoke(app, ["pob", "supports", "--by", "   "]).exit_code != 0
    assert (
        runner.invoke(app, ["pob", "supports", "--by", "Rapid Attacks I", "--optimize"]).exit_code
        != 0
    )
    assert (
        runner.invoke(app, ["pob", "supports", "--by", "Rapid Attacks I", "--top", "5"]).exit_code
        != 0
    )
    assert (
        runner.invoke(app, ["wiki", "supports", "--by", "Rapid Attacks I", "--part", "1"]).exit_code
        != 0
    )
    assert (
        runner.invoke(
            app, ["wiki", "supports", "--by", "Rapid Attacks I", "--no-lineage"]
        ).exit_code
        != 0
    )
    # Forward human output shows Status column when --include-unobtainable is active
    res_unobt_table = runner.invoke(
        app,
        ["wiki", "supports", "Shockwave Totem", "--include-unobtainable", "--limit", "500"],
    )
    assert res_unobt_table.exit_code == 0, res_unobt_table.output
    assert "Status" in res_unobt_table.output
    assert "unobtainable" in res_unobt_table.output


def test_missing_rpn_rule_gap_limits_and_unobtainable_with_support() -> None:
    svc = KnowledgeService()

    # Known gem in `gems` catalog without an RPN rule row reports explicit gap (not "Unknown")
    with pytest.raises(LookupError, match="no offline RPN rule row"):
        svc.match_skills_for_support("Unbreakable")
    assert svc.match_skills_for_support("Break Posture").total_compatible > 0
    with pytest.raises(LookupError, match="Unknown support gem"):
        svc.match_skills_for_support("DefinitelyNotARealPoE2Gem999")

    # limit=0 returns 0 rows (not unlimited); negative limit raises ValueError
    zero_fwd = svc.match_supports_for_skill("Spark", limit=0)
    assert zero_fwd.count == 0
    assert zero_fwd.supports == []
    assert zero_fwd.total_compatible > 100

    zero_rev = svc.match_skills_for_support("Controlled Destruction", limit=0)
    assert zero_rev.count == 0
    assert zero_rev.skills == []
    assert zero_rev.total_compatible > 20

    with pytest.raises(ValueError, match="limit must be >= 0"):
        svc.match_supports_for_skill("Spark", limit=-1)
    with pytest.raises(ValueError, match="limit must be >= 0"):
        svc.match_skills_for_support("Controlled Destruction", limit=-2)

    # Unobtainable --with-support rejected by default, allowed with include_unobtainable=True
    with pytest.raises(ValueError, match="unobtainable"):
        svc.match_supports_for_skill("Spark", with_supports=["Alignment I"])
    opt_in = svc.match_supports_for_skill(
        "Spark", with_supports=["Alignment I"], include_unobtainable=True
    )
    assert opt_in.with_supports == ["Alignment I"]


def test_i18n_fallback_when_entity_names_i18n_table_absent(tmp_path: Path) -> None:
    """Freshly synced DBs with `entity_names` but without `entity_names_i18n` must resolve
    Chinese aliases without raising sqlite3.OperationalError."""
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from gamedata.schema import ensure_rpn_support_tables

    db_path = tmp_path / "no_i18n_table.sqlite"
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE gems (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            gem_kind TEXT NOT NULL,
            alias_ids_json TEXT NOT NULL DEFAULT '[]',
            is_live_poe2 INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE entity_names (
            category TEXT NOT NULL,
            en_name TEXT NOT NULL,
            locale TEXT NOT NULL,
            zh_name TEXT NOT NULL,
            PRIMARY KEY (category, en_name, locale, zh_name)
        );
        """
    )
    ensure_rpn_support_tables(cur)
    cur.execute(
        "INSERT INTO gems VALUES ('Metadata/Items/Gems/SkillGemSpark', 'Spark', 'active', '[]', 1)"
    )
    cur.execute(
        "INSERT INTO gems VALUES "
        "('Metadata/Items/Gems/SupportGemCD', 'Controlled Destruction', 'support', '[]', 1)"
    )
    cur.execute(
        "INSERT INTO entity_names VALUES ('skill', 'Spark', 'zh-CN', '电球测试别名')"
    )
    cur.execute(
        "INSERT INTO entity_names VALUES "
        "('skill', 'Controlled Destruction', 'zh-CN', '精确破坏测试别名')"
    )
    cur.execute(
        "INSERT INTO skill_effect_types VALUES "
        "('SparkPlayer', 'Spark', 0, '[\"Spell\",\"Hit\"]', '[]', '[]', '[]', '[]', "
        "0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 3)"
    )
    cur.execute(
        "INSERT INTO skill_effect_types VALUES "
        "('SupportCDPlayer', 'Controlled Destruction', 1, '[]', '[]', "
        "'[\"Hit\",\"Spell\",\"AND\"]', '[]', '[]', 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 3)"
    )
    cur.execute(
        "INSERT INTO gem_granted_effects VALUES "
        "('Metadata/Items/Gems/SkillGemSpark', 'Metadata/Items/Gems/SkillGemSpark', "
        "'Spark', 0, 'SparkPlayer', 0, NULL, '[]', 0, 0, 1)"
    )
    cur.execute(
        "INSERT INTO gem_granted_effects VALUES "
        "('Metadata/Items/Gems/SupportGemCD', 'Metadata/Items/Gems/SupportGemCD', "
        "'Controlled Destruction', 0, 'SupportCDPlayer', 1, 1, '[\"Controlled Destruction\"]', "
        "0, 0, 1)"
    )
    con.commit()
    con.close()

    with GamedataDB(db_path, auto_sync=False) as db:
        fwd = match_supports_for_skill(db, "电球测试别名")
        assert fwd.skill_name == "Spark"
        assert [s.name for s in fwd.supports] == ["Controlled Destruction"]

        rev = match_skills_for_support(db, "精确破坏测试别名")
        assert rev.support_name == "Controlled Destruction"
        assert [s.name for s in rev.skills] == ["Spark"]


def test_sync_rpn_refresh_preserves_retained_counts_when_pob_missing(tmp_path: Path) -> None:
    """Missing PoB2 Lua inputs during refresh must return retained counts, never false zeroes."""
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from gamedata.schema import ensure_rpn_support_tables
    from sync_gamedata import _refresh_skill_support_rpn_tables

    con = sqlite3.connect(":memory:")
    cur = con.cursor()
    ensure_rpn_support_tables(cur)
    cur.execute(
        "INSERT INTO skill_effect_types VALUES "
        "('SparkPlayer', 'Spark', 0, '[\"Spell\"]', '[]', '[]', '[]', '[]', "
        "0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 3)"
    )
    cur.execute(
        "INSERT INTO gem_granted_effects VALUES "
        "('Metadata/Items/Gems/SkillGemSpark', 'Metadata/Items/Gems/SkillGemSpark', "
        "'Spark', 0, 'SparkPlayer', 0, NULL, '[]', 0, 0, 1)"
    )
    eff_cnt, ge_cnt = _refresh_skill_support_rpn_tables(cur, tmp_path / "missing_pob")
    assert (eff_cnt, ge_cnt) == (1, 1)
    con.close()


def test_offline_rpn_exact_parity_with_live_pob2() -> None:
    """Offline Python RPN matcher must match live PoB2 `list_valid_supports` 1:1 on single-part
    and multi-part sub-skill gems."""
    paths = get_pob2_paths()
    if not (paths.luajit_bin.is_file() and (paths.src_dir / "Data" / "Gems.lua").is_file()):
        pytest.skip("Prepared local PoB2 runtime not present; skipping live parity cross-check.")

    svc_k = KnowledgeService()
    cases = (
        ("Spark", "Sorceress"),
        ("Lightning Arrow", "Ranger"),
        ("Shockwave Totem", "Warrior"),
        ("Infernal Cry", "Warrior"),
        ("Shockburst Shards", "Mercenary"),
    )
    with BuildService(
        bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
    ) as pob_svc:
        for skill_name, cls_name in cases:
            pob_svc.create_character(cls_name, level=90)
            pob_svc.set_gem_links([f"{skill_name} 1/0"])
            live = pob_svc.bridge.call(
                "list_valid_supports",
                {"slot": "main", "rankByDps": False, "includeLineage": True},
            )
            live_names = {_fold(row["name"]) for row in live["supports"]}
            offline = svc_k.match_supports_for_skill(skill_name, include_lineage=True)
            offline_names = {_fold(s.name) for s in offline.supports}
            assert offline_names == live_names, (
                f"Parity drift on {skill_name}: "
                f"only_live={sorted(live_names - offline_names)}, "
                f"only_offline={sorted(offline_names - live_names)}"
            )

        # Also verify live `onlyPart` filtering on Shockwave Totem matches offline `only_part`
        pob_svc.create_character("Warrior", level=90)
        pob_svc.set_gem_links(["Shockwave Totem 1/0"])
        live_p2 = pob_svc.bridge.call(
            "list_valid_supports",
            {"slot": "main", "rankByDps": False, "includeLineage": True, "onlyPart": 2},
        )
        off_p2 = svc_k.match_supports_for_skill(
            "Shockwave Totem", only_part=2, include_lineage=True
        )
        assert {_fold(row["name"]) for row in live_p2["supports"]} == {
            _fold(s.name) for s in off_p2.supports
        }
