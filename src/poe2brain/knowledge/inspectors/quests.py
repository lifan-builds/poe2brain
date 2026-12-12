# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Campaign quest rewards and progression milestones."""

from __future__ import annotations

import json
import re

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.knowledge import (
    MilestoneCheckpoint,
    MilestoneReport,
    QuestChecklistReport,
    QuestRewardEntry,
)

_SPIRIT_BONUS_RE = re.compile(r"\+(\d+)\s+to\s+Spirit\b", re.IGNORECASE)


def _classify_quest_categories(reward_kind: str, stat_text: str, quest_points: int) -> list[str]:
    cats: list[str] = []
    st_low = stat_text.lower()
    if reward_kind == "choice":
        cats.append("choice")
    if reward_kind == "skill_points" or quest_points > 0:
        cats.append("skill")
    if "spirit" in st_low:
        cats.append("spirit")
    if "resistance" in st_low:
        cats.append("resist")
    if "maximum life" in st_low or "maximum mana" in st_low:
        cats.append("life_mana")
    if not cats:
        cats.append(reward_kind)
    return cats


def inspect_quests(
    db: GamedataDB,
    *,
    act: int | None = None,
    kind: str = "all",
) -> QuestChecklistReport:
    """Return all 29 permanent PoE2 campaign quest rewards with Act and kind filters."""
    kind_norm = (kind or "all").strip().lower()
    valid_kinds = ("all", "spirit", "resist", "skill", "choice")
    if kind_norm not in valid_kinds:
        raise ValueError(
            f"Invalid quest kind {kind!r}; expected one of {', '.join(valid_kinds)}."
        )

    all_rows = db.query_all(
        """
        SELECT * FROM quest_rewards
        ORDER BY act ASC, area_level ASC, quest_key ASC
        """
    )

    total_spirit = 0
    total_skill_pts = 0
    fixed_resists: list[str] = []
    choice_count = 0
    entries: list[QuestRewardEntry] = []

    for r in all_rows:
        r_act = int(r["act"])
        r_kind = str(r["reward_kind"])
        st_txt = str(r["stat_text"])
        qp = int(r["quest_points"] or 0)
        opts = json.loads(r["options_json"] or "[]")
        cats = _classify_quest_categories(r_kind, st_txt, qp)

        # Catalog-wide totals (always reflect the complete 29-row campaign baseline)
        if r_kind == "permanent_stat":
            sp_m = _SPIRIT_BONUS_RE.search(st_txt)
            if sp_m:
                total_spirit += int(sp_m.group(1))
            if "resistance" in st_txt.lower():
                fixed_resists.append(f"{r['act_label']} ({r['source']}): {st_txt}")
        if qp > 0:
            total_skill_pts += qp
        if r_kind == "choice":
            choice_count += 1

        if act is not None and r_act != act:
            continue
        if kind_norm != "all" and kind_norm not in cats:
            continue

        entries.append(
            QuestRewardEntry(
                quest_key=str(r["quest_key"]),
                act=r_act,
                act_label=str(r["act_label"]),
                area=str(r["area"]),
                area_level=int(r["area_level"]),
                source=str(r["source"]),
                reward_kind=r_kind,
                stat_text=st_txt,
                options=opts,
                quest_points=qp,
                categories=cats,
            )
        )

    return QuestChecklistReport(
        patch=POE2_PATCH,
        act_filter=act,
        kind_filter=kind_norm,
        total_catalog_quests=len(all_rows),
        count=len(entries),
        total_spirit_bonus=total_spirit,
        total_weapon_set_skill_points=total_skill_pts,
        fixed_resist_bonuses=fixed_resists,
        choice_quests_count=choice_count,
        quests=entries,
    )


_MILESTONE_CHECKPOINTS: tuple[MilestoneCheckpoint, ...] = (
    MilestoneCheckpoint(
        stage="campaign",
        sub_stage="Acts 1-2 (Early Campaign)",
        area_level_range="1-32",
        character_level_range="1-32",
        elemental_res_target="30%-50% Fire/Cold/Lightning (prioritize boss element per Act)",
        chaos_res_target="0%+ (optional before Act 3)",
        life_target="350-750 Life",
        es_target="200-500 ES (or hybrid 600+ combined)",
        phys_max_hit_target="700-1,500",
        ele_max_hit_target="1,200-2,500",
        spirit_target="30 Spirit (King in the Mists, Act 1 Freythorn)",
        mitigation_targets=[
            "Socket Iron/Elemental Runes in weapon & armour as soon as drops appear",
            "Equip 1-2 defensive Charms (Freeze / Stun / Bleed) after Act 2 Valley of the Titans",
        ],
        movement_speed_target="10%-20% on Boots",
        single_target_dps_target="500-4,000 DPS",
        key_priorities=[
            "Complete Act 1 Beira (+10% Cold), King in the Mists (+30 Spirit), "
            "Candlemass (+20 Life).",
            "Upgrade weapon base every ~8-10 levels; vendor-check for flat damage + "
            "% Phys / +Spell Levels.",
        ],
    ),
    MilestoneCheckpoint(
        stage="campaign",
        sub_stage="Acts 3-6 (Mid/Late Campaign -> Endgame Entry)",
        area_level_range="33-64",
        character_level_range="33-65",
        elemental_res_target=(
            "60%-75% all Elemental (offsets Act resistance penalties up to -60% endgame)"
        ),
        chaos_res_target="0%-20%+",
        life_target="1,400-1,800+ Life",
        es_target="1,500-2,500+ ES (for pure ES / hybrid)",
        phys_max_hit_target="2,500-3,800",
        ele_max_hit_target="5,500-8,500",
        spirit_target=(
            "100 Spirit (Act 1 King in the Mists +30, Act 3 Ignagduk +30, +40 Acts 5-6)"
        ),
        mitigation_targets=[
            "40%+ Evasion OR 35%+ Armour OR 25%+ Block / Deflection",
            "Complete first 2 Ascendancy Trials (4 Ascendancy Points) before mapping",
        ],
        movement_speed_target="20%-25% on Boots",
        single_target_dps_target="10,000-30,000 DPS",
        key_priorities=[
            "Collect all permanent campaign bonuses (`poe2 wiki quests`): "
            "+100 Spirit, +24 Weapon Set Passive Points, +10% Cold/Lightning/Fire.",
            "Unlock 4-link (Greater Jeweller's Orb) on main clear/boss skill.",
        ],
    ),
    MilestoneCheckpoint(
        stage="early-maps",
        sub_stage="Early Maps (Waystone Tiers T1-T5)",
        area_level_range="65-69",
        character_level_range="65-78",
        elemental_res_target=(
            "75% Fire / 75% Cold / 75% Lightning (strictly capped; +10% overcap ideal)"
        ),
        chaos_res_target=">= 0% (25%+ strongly recommended; Chaos deals 2x damage to ES in PoE2!)",
        life_target="2,000-2,600+ Life",
        es_target="3,500-4,500+ ES (pure ES / CI)",
        phys_max_hit_target=">= 4,500",
        ele_max_hit_target=">= 12,000",
        spirit_target=(
            "100-130+ Spirit (all 3 campaign Spirit bosses + optional amulet/chest Spirit)"
        ),
        mitigation_targets=[
            "Evasion builds: 55%+ Evade Chance + 25%+ Deflection",
            "Armour builds: 6,000+ Armour (prioritize 'Armour also applies to Elemental Damage')",
            "Block builds: 35%-50% Block (cap 50% in PoE2 0.3+) or ES recharge/leech recovery",
        ],
        movement_speed_target="25%-30% on Boots",
        single_target_dps_target="40,000-120,000 DPS",
        key_priorities=[
            "Fix uncapped resists via Runes/Rings before pushing Waystone tiers "
            "(`poe2 pob fix-gaps`).",
            "Complete 3rd Ascendancy Trial (6 Ascendancy Points) and upgrade main skill "
            "to 4-5 links (Lv 17-18 gem).",
        ],
    ),
    MilestoneCheckpoint(
        stage="t15",
        sub_stage="Endgame Juiced Maps (Waystone Tiers T15-T16)",
        area_level_range="79-82",
        character_level_range="85-95",
        elemental_res_target=(
            "75%+ Elemental with +30% Overcap (105% uncapped vs -30% Exposure / Elemental "
            "Weakness) or 78%+ Max Res"
        ),
        chaos_res_target=">= 50% (75% ideal; Chaos Inoculation = immune)",
        life_target="2,800-3,500+ Life",
        es_target="6,000-8,500+ ES (CI/ES) or 4,500+ Hybrid Life+ES",
        phys_max_hit_target=">= 10,000 (13,000+ HC)",
        ele_max_hit_target=">= 25,000 (35,000+ HC)",
        spirit_target="130-180+ Spirit (supports Meta-Trigger / Herald / Reservation loop)",
        mitigation_targets=[
            "Evasion/Deflection: 65%+ Evade + 40%+ Deflection (40% hit reduction, cap 95%)",
            "Armour: 15,000+ Armour + 'Armour applies to Elemental' (PoE2 ArmourRatio=10)",
            "50% Block cap (Tower/Crest Shield, Targe, or Buckler) + up to 6 Charm slots "
            "(Bleed/Freeze/Stun coverage)",
            "Use `poe2 wiki regex --domain waystone --avoid-hazards` to filter brick mods",
        ],
        movement_speed_target="30%-35% on Boots",
        single_target_dps_target="300,000-1,200,000 DPS",
        key_priorities=[
            "Complete 4th Ascendancy Trial (8 Ascendancy Points) and 5-link "
            "(Perfect Jeweller's Orb) Lv 19-20 main skill.",
            "Anoint Amulet (`poe2 wiki anoint`), apply 20% Catalysts "
            "(`poe2 wiki catalysts`), and socket ilvl 81-82 gear.",
        ],
    ),
    MilestoneCheckpoint(
        stage="pinnacle",
        sub_stage="T4 Pinnacle Bosses (Arbiter, Xesht, King, Olroth, Zarokh, Trialmaster)",
        area_level_range="82+",
        character_level_range="90-100",
        elemental_res_target=(
            "75%+ Elemental (+30% Overcap vs -30% Exposure or 80%+ Max Elemental Res)"
        ),
        chaos_res_target="75% Chaos Resistance (or Chaos Inoculation)",
        life_target="3,200-4,500+ Life (with strong mitigation/leech)",
        es_target="8,000-12,000+ ES (CI/ES)",
        phys_max_hit_target=">= 15,000 (20,000+ HC / Trialmaster)",
        ele_max_hit_target=">= 40,000 (55,000+ HC / Arbiter)",
        spirit_target="150-220+ Spirit",
        mitigation_targets=[
            "Crit-damage reduction or 65%+ Evasion + 50%+ Deflection / 50% Block / 20k+ Armour",
            "Sekhema Zarokh: 75% Honour Resistance + 18-slot Relic Altar (`poe2 wiki relic`; "
            "Ward damage causes Honour loss in 1.0.0)",
            "Sustained recovery (Life/ES Leech, Recoup, or high Regen/Recharge) "
            "for multi-phase fights",
        ],
        movement_speed_target=(
            ">= 30%-35% (mandatory for Arbiter flame corridors & Zarokh hourglass)"
        ),
        single_target_dps_target="1,500,000-5,000,000+ DPS (10M+ for instant phase skips)",
        key_priorities=[
            "Verify build against `poe2 pob audit --overcap 30` and `poe2 pob hc-audit` "
            "before spending Crisis Fragments / Breachstones.",
            "Lv 20-21 (+20% Quality) main skill gems and endgame Lineage Supports "
            "where applicable.",
        ],
    ),
)

_STAGE_ALIASES: dict[str, str] = {
    "all": "all",
    "campaign": "campaign",
    "acts": "campaign",
    "leveling": "campaign",
    "early-maps": "early-maps",
    "early_maps": "early-maps",
    "earlymaps": "early-maps",
    "maps": "early-maps",
    "t1-t5": "early-maps",
    "t15": "t15",
    "t15-t16": "t15",
    "endgame": "t15",
    "pinnacle": "pinnacle",
    "boss": "pinnacle",
    "bosses": "pinnacle",
    "uber": "pinnacle",
}


def inspect_milestones(*, stage: str = "all") -> MilestoneReport:
    """Return deterministic PoE2 Campaign -> Early Maps -> T15 -> Pinnacle checkpoints."""
    raw_stage = (stage or "all").strip().lower()
    norm_stage = _STAGE_ALIASES.get(raw_stage)
    if norm_stage is None:
        raise ValueError(
            f"Invalid milestone stage {stage!r}; expected all, campaign, "
            "early-maps, t15, or pinnacle."
        )
    if norm_stage == "all":
        selected = list(_MILESTONE_CHECKPOINTS)
    else:
        selected = [cp for cp in _MILESTONE_CHECKPOINTS if cp.stage == norm_stage]
    return MilestoneReport(
        patch=POE2_PATCH,
        stage_filter=norm_stage,
        count=len(selected),
        checkpoints=selected,
    )
