# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache as lru_cache
from typing import TYPE_CHECKING, Any

from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.affinities import SOVEREIGN
from poe2brain.knowledge.db import GamedataDB as GamedataDB
from poe2brain.models.builds import (  # noqa: F401
    ActiveSkillTelemetry,
    BuildStats,
    CampaignSettings,
    DefenseAvoidance,
    DefenseLayersBreakdown,
    DefenseMitigation,
    DefenseRecovery,
    DewateredAudit,
    QuestRewardStatus,
    SkillPartTelemetry,
    SkillWeaponSetBinding,
    SpiritReservationEntry,
    StrippedPobFlag,
    UnmodeledMechanicWarning,
    VaalLimbAudit,
    WeaponSwapAudit,
    normalize_weapon_set_label,
    weapon_sets_overlap,
)
from poe2brain.pob.audit_campaign import (  # noqa: F401
    _audit_permanent_campaign_quests,
    _has_spirit_disabled_modifier,
    _is_removed_qimah_quest,
    _load_permanent_campaign_quests,
)
from poe2brain.pob.audit_drift import (
    _collect_build_1_0_entity_deltas,
    _detect_pob2_1_0_calc_drift,
    is_pob2_1_0_calc_drift_active,
)
from poe2brain.pob.audit_items import (  # noqa: F401
    _BONDED_LINE_RE,
    _CHARM_PRESERVE_RE,
    _CHARM_SLOT_RE,
    _MUNDANE_CHARM_PATTERNS,
    _UNIQUE_CHARM_NAMES,
    _VAAL_LIMB_SLOT_XML_RE,
    _VAAL_LIMB_SLOTS,
    _detect_duplicate_lineage_supports,
    _detect_inactive_bonded_items,
    _detect_reverie_constant_life_flask,
    _detect_vaal_limbs,
    _filter_unparsed_modifiers,
    _find_equipped_herbalism,
    _has_bonded_unlock,
    _has_fox_idol_equipped,
    _has_shaman_bonded_unlock,
    _is_bonded_modifier_line,
    _is_mundane_charm_unparsed_line,
    _item_has_fox_idol,
    _load_bonded_augment_index,
    _load_lineage_support_index,
    _simulate_vaal_limb_death_loss,
    _strip_vaal_limbs_from_xml,
)
from poe2brain.pob.audit_patch_rules import (
    _MELTING_MAELSTROM_RULE,
    _OFFICIAL_1_0_SOURCE_NOTE_EN,
    _OFFICIAL_1_0_SOURCE_NOTE_ZH,
)
from poe2brain.pob.audit_patch_rules import _POB2_1_0_REMOVED_SUPPORTS as _POB2_1_0_REMOVED_SUPPORTS
from poe2brain.pob.audit_session import session_findings
from poe2brain.pob.audit_spirit import (  # noqa: F401
    _alternate_build_stats,
    _audit_spirit_reservations,
    _audit_weapon_swaps,
    _detect_duplicate_item_granted_spirit_groups,
    _format_spirit_breakdown_entry,
    _reservation_details,
    _resolve_audit_ws2_flags,
)
from poe2brain.pob.audit_synergies import (  # noqa: F401
    _CONDITIONAL_PADDING_SUPPORTS,
    _ELE_EXPOSURE_SKILL_NEEDLES,
    _ELE_PEN_SUPPORT_NEEDLES,
    _ELE_PEN_TEXT_RE,
    _ELE_RES_CURSE_NEEDLES,
    _UNMODELED_SKILL_RULES,
    _collect_enabled_active_skill_names,
    _detect_conditional_support_padding,
    _detect_resist_inversion_and_ignore_anti_synergies,
    _detect_resource_and_stealth_conflicts,
    _detect_unmodeled_poe2_mechanics,
    audit_affinities,
    detect_1_0_blindspots,
    detect_unmodeled_combo_factors,
    has_alt_quality_ascendancy_scaling,
)
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks, _find_pragmatism, _to_zh_locale
from poe2brain.pob.poe2db_export import unverified_item_resistances
from poe2brain.pob.slim import campaign_settings
from poe2brain.pob.stats import _elemental_resistances, _to_build_stats
from poe2brain.pob.stats import _spirit_reading as _spirit_reading

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


def _defense_layers(
    raw: Mapping[str, Any],
    keystones: Sequence[str],
    charms: list[str],
    pragmatism: bool,
    unknown_resists: set[str],
) -> DefenseLayersBreakdown:
    """Keep measured zeros and gaps distinct before BuildStats applies display defaults."""
    disabling = [
        name
        for name, flag in (
            ("Vaal Pact", "VaalPact"),
            ("Zealot's Oath", "ZealotsOath"),
            ("Chaos Inoculation", "ChaosInoculation"),
            ("Oasis", "Oasis"),
        )
        if name in keystones or raw.get(flag)
    ]
    disabled_by = "Oasis" if "Oasis" in disabling else "Pragmatism" if pragmatism else None
    active_charms = charms if raw.get("CharmLimit") is not None else None

    def resist(element: str, suffix: str = "") -> float | None:
        return None if element in unknown_resists else raw.get(element + "Resist" + suffix)

    return DefenseLayersBreakdown(
        avoidance=DefenseAvoidance(
            evade_chance=raw.get("EvadeChance"),
            block_chance=raw.get("BlockChance"),
            effective_block_chance=raw.get("EffectiveBlockChance"),
            block_chance_max=raw.get("BlockChanceMax"),
            deflect_chance=raw.get("DeflectChance"),
            deflect_effect=raw.get("DeflectEffect"),
        ),
        mitigation=DefenseMitigation(
            armour=raw.get("Armour"),
            physical_damage_reduction=raw.get("PhysicalDamageReduction"),
            fire_resist=resist("Fire"),
            cold_resist=resist("Cold"),
            lightning_resist=resist("Lightning"),
            chaos_resist=resist("Chaos"),
            fire_resist_overcap=resist("Fire", "OverCap"),
            cold_resist_overcap=resist("Cold", "OverCap"),
            lightning_resist_overcap=resist("Lightning", "OverCap"),
            chaos_resist_overcap=resist("Chaos", "OverCap"),
            max_hits={
                kind.lower(): raw.get(kind + "MaximumHitTaken")
                for kind in ("Physical", "Fire", "Cold", "Lightning", "Chaos")
            },
            runic_ward=raw.get("Ward"),
            sorcery_ward=raw.get("sharedElementalAegis"),
        ),
        recovery=DefenseRecovery(
            life_regen=raw.get("LifeRegenRecovery"),
            es_regen=raw.get("EnergyShieldRegenRecovery"),
            es_recharge=raw.get("EnergyShieldRecharge"),
            es_recharge_delay=raw.get("EnergyShieldRechargeDelay"),
            life_leech_rate=raw.get("LifeLeechGainRate"),
            active_charms=[] if disabled_by else active_charms,
            charms_disabled_by=disabled_by,
            recovery_disabling_keystones=disabling,
        ),
    )


def audit_build(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    keep: Sequence[str] | None = None,
    skill_group: int | None = None,
    overcap_target: int = 30,
    lang: str | None = None,
) -> DewateredAudit:
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

    params: dict[str, Any] = {"slot": slot, "apply": apply_dewater}
    if keep:
        params["keep"] = list(keep)
    timeout_s = max(service.bridge.request_timeout, 120.0)
    if skill_group is not None:
        sg_int = int(skill_group)
        if apply_dewater:
            exported = service.bridge.call("export_build_xml", {"slot": slot})
            service.bridge.call(
                "load_build_xml",
                {"slot": slot, "xml": exported["xml"], "skillGroup": sg_int},
            )
            res = service.bridge.call("audit_build", params, timeout=timeout_s)
        else:
            with service.ephemeral_slot("audit_sg") as work_slot:
                exported = service.bridge.call("export_build_xml", {"slot": slot})
                service.bridge.call(
                    "load_build_xml",
                    {"slot": work_slot, "xml": exported["xml"], "skillGroup": sg_int},
                )
                res = service.bridge.call(
                    "audit_build",
                    {**params, "slot": work_slot},
                    timeout=timeout_s,
                )
    else:
        res = service.bridge.call("audit_build", params, timeout=timeout_s)

    char_info = res.get("character")
    skills_info = res.get("skills") or {}
    tree_info = res.get("tree")
    sust_stats_raw = res.get("sustainableStats") or {}

    if isinstance(res.get("items"), list):
        summary_items = res["items"]
    else:
        summary_items = (
            service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False}).get(
                "items"
            )
            or []
        )

    unmodeled_1_0_raw = res.get("unmodeled10Elements") or []
    renamed_gems_1_0_raw = res.get("renamedGems10") or []
    quality_clamped_raw = res.get("qualityClampedItems") or []

    raw_stats = _to_build_stats(
        res.get("rawStats") or {},
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
        unmodeled_1_0_elements=unmodeled_1_0_raw,
        renamed_gems_1_0=renamed_gems_1_0_raw,
        quality_clamped_items=quality_clamped_raw,
    )
    sust_stats = _to_build_stats(
        sust_stats_raw,
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
        unmodeled_1_0_elements=unmodeled_1_0_raw,
        renamed_gems_1_0=renamed_gems_1_0_raw,
        quality_clamped_items=quality_clamped_raw,
    )
    ws_raw = res.get("weaponSwap") or {}
    alternates = _alternate_build_stats(ws_raw, sust_stats, char_info, skills_info, tree_info)

    raw_unparsed = res.get("unparsedModifiers") or []
    filtered_unparsed = _filter_unparsed_modifiers(
        raw_unparsed,
        sust_stats=sust_stats,
        tree_info=tree_info,
        items=summary_items,
    )

    has_reverie_life_flask, reverie_flask_name = _detect_reverie_constant_life_flask(
        summary_items,
        raw_unparsed,
        lua_flag=bool(res.get("hasReverieConstantLifeFlask")),
    )
    herbalism_gem = _find_equipped_herbalism(skills_info)

    sovereign = None
    maelstrom = None
    non_unique_life_flask_slots: set[str] = set()
    any_life_flask_slots: set[str] = set()
    for it in summary_items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        if slot_nm.startswith("Jewel ") and it.get("title") == SOVEREIGN:
            sovereign = it
        if not slot_nm.startswith("Flask"):
            continue
        title = str(it.get("title") or it.get("name") or "").split(",", 1)[0].strip()
        if title.lower() == _MELTING_MAELSTROM_RULE[0]:
            maelstrom = title
        comb = f"{it.get('name') or ''} {it.get('baseName') or ''}".lower()
        if "life flask" in comb or "生命药剂" in comb:
            any_life_flask_slots.add(slot_nm)
            if str(it.get("rarity") or "").strip().upper() != "UNIQUE":
                non_unique_life_flask_slots.add(slot_nm)

    stripped: list[StrippedPobFlag] = []
    for c in res.get("culprits") or []:
        flag_key = str(c.get("key") or c.get("id") or "unknown")
        if has_reverie_life_flask and (
            flag_key in non_unique_life_flask_slots or flag_key == "conditionUsingFlask"
        ):
            continue
        stripped.append(
            StrippedPobFlag(
                flag=flag_key,
                raw_value=c.get("originalValue"),
                sustainable_value=c.get("sustainableValue"),
                dps_inflation_pct=round(float(c.get("dpsInflationPct") or 0.0), 2),
                ehp_inflation_pct=round(float(c.get("ehpInflationPct") or 0.0), 2),
                reason=str(c.get("label") or c.get("category") or ""),
            )
        )

    ambiguous_grants = [str(x) for x in (skills_info.get("ambiguousGrantedSkills") or [])]
    unresolved_eq = [str(x) for x in (skills_info.get("unresolvedEquipment") or [])]
    unplaced_chakra = [str(x) for x in (skills_info.get("unplacedChakraRunes") or [])]
    empty_chakra = int(skills_info.get("emptyChakraSlots") or 0)
    warnings: list[str] = []
    campaign, campaign_warning = campaign_settings(res.get("config"), raw_stats.level)
    if campaign:
        raw_stats.campaign = sust_stats.campaign = CampaignSettings.model_validate(campaign)
    if campaign_warning:
        warnings.append(
            _loc(
                campaign_warning,
                f"campaign_resistance_penalty: PoB2 对该 {raw_stats.level} 级角色使用终局抗性惩罚"
                "（-60%）。若角色仍在剧情中，面板抗性会低于游戏内实际值：请在 PoB2 配置中选择与"
                "游戏内角色面板一致的惩罚，并只勾选已完成的任务奖励。",
            )
        )
    for raw_warn in sust_stats.import_warnings:
        if zh and ambiguous_grants and "appear on equipped item/passive grants" in raw_warn:
            warnings.append(
                _to_zh_locale(
                    f"技能「{'、'.join(ambiguous_grants)}」同时出现在已装备物品/天赋赋予技能"
                    "与独立技能组中，两者目前均已启用（若仅使用装备赋予版本，请检查是否重复"
                    "保留精魂）。",
                    lang,
                )
            )
        elif (
            zh and unresolved_eq and raw_warn.startswith("Planner slots without full PoB item text")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下装备槽缺少完整 PoB 装备文本（{'、'.join(unresolved_eq)}），已暂留空；"
                    "其余天赋、技能与有效装备均已正常加载。",
                    lang,
                )
            )
        elif (
            zh and unplaced_chakra and raw_warn.startswith("Chakra runes without slot coordinates")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下符文纹身缺少槽位坐标（{'、'.join(unplaced_chakra)}），"
                    "其效果依赖槽位位置或超出空槽上限，未计入面板。",
                    lang,
                )
            )
        elif zh and empty_chakra > 0 and raw_warn.startswith("Runic Meridians unlocks"):
            warnings.append(
                _to_zh_locale(
                    f"「符文经络」解锁了 {empty_chakra} 个身体纹身符文槽，当前均为空"
                    "（外部/WeGame 分享接口常省略身体纹身符文，可能导致护盾/闪避/回复"
                    "/移速低于游戏内）。",
                    lang,
                )
            )
        elif zh and raw_warn.startswith("skill_group_mismatch:"):
            continue
        else:
            warnings.append(raw_warn)
    warning_codes: list[str] = []
    if ambiguous_grants:
        warning_codes.append("ambiguous_granted_skills")
    skill_weapon_sets, spirit_reservations, spirit_breakdown_raw = _reservation_details(
        skills_info, sust_stats_raw
    )
    unselected_quests = [
        q
        for q in (
            QuestRewardStatus.model_validate(raw_q)
            for raw_q in (res.get("unselectedQuestRewards") or [])
        )
        if not _is_removed_qimah_quest(q)
    ]
    if sust_stats.level >= 65 and unselected_quests:
        warning_codes.append("unselected_quest_rewards")
        quest_labels = [f"{q.act}: {q.area}" for q in unselected_quests[:4]]
        more = f" (+{len(unselected_quests) - 4} more)" if len(unselected_quests) > 4 else ""
        more_zh = f" 等共 {len(unselected_quests)} 项" if len(unselected_quests) > 4 else ""
        warnings.append(
            _loc(
                f"{len(unselected_quests)} permanent campaign quest reward(s) are unselected "
                f"in this export ({', '.join(quest_labels)}{more}) — exported resistances, "
                "attributes, or Spirit may be lower than in-game.",
                f"导出档中有 {len(unselected_quests)} 项剧情永久奖励未勾选"
                f"（{'、'.join(quest_labels)}{more_zh}），面板抗性、属性或精魂可能低于游戏内实际值。",
            )
        )

    loaded_tree_version = (
        str(tree_info.get("treeVersion") or "").strip() if isinstance(tree_info, Mapping) else None
    ) or None
    drift_1_0_active = is_pob2_1_0_calc_drift_active(loaded_tree_version=loaded_tree_version)
    drift_items = summary_items
    drift_config: Mapping[str, Any] = (
        res.get("config") if isinstance(res.get("config"), Mapping) else {}
    )
    if drift_1_0_active and (
        not drift_config
        or (
            bool(summary_items)
            and not any(isinstance(it, Mapping) and it.get("raw") for it in summary_items)
        )
    ):
        try:
            full_summary = service.bridge.call(
                "get_build_summary", {"slot": slot, "includeItemRaw": True}
            )
            if isinstance(full_summary, Mapping):
                if isinstance(full_summary.get("items"), list):
                    drift_items = full_summary["items"]
                if not drift_config and isinstance(full_summary.get("config"), Mapping):
                    drift_config = full_summary["config"]
        except (Pob2BridgeError, OSError, ValueError, TypeError):
            pass

    unknown_resists = unverified_item_resistances(filtered_unparsed)
    perm_q_codes, perm_q_warns = _audit_permanent_campaign_quests(
        sust_stats=sust_stats,
        char_info=char_info if isinstance(char_info, Mapping) else None,
        items=summary_items,
        unselected_quests=unselected_quests,
        unknown_resists=unknown_resists,
        loc=_loc,
    )
    warning_codes.extend(perm_q_codes)
    warnings.extend(perm_q_warns)
    if unknown_resists:
        warning_codes.append("unverified_item_resistances")
        warnings.append(
            _loc(
                "PoB could not calculate an equipment resistance modifier. Verify the source "
                "with the original item text or a converted PoE2DB character page before "
                "recommending resistance upgrades.",
                "PoB2 未能识别部分装备的抗性词缀，建议先核对游戏内原装备文本后再补抗性。",
            )
        )
    needs_skill_confirmation = (
        not sust_stats.skill_group_confirmed
        and sust_stats.source_skill_group != sust_stats.calculated_skill_group
    )
    if needs_skill_confirmation:
        warning_codes.append("skill_group_mismatch")
        if not any("skill_group_mismatch" in w for w in warnings):
            warnings.append(
                _loc(
                    f"The saved build selected skill group #{sust_stats.source_skill_group} "
                    f"({sust_stats.source_main_skill}). PoB2 used group "
                    f"#{sust_stats.calculated_skill_group} ({sust_stats.main_skill}). "
                    "Confirm the intended skill before choosing upgrades.",
                    f"原存档选中技能组 #{sust_stats.source_skill_group}"
                    f"（{sust_stats.source_main_skill}），"
                    f"PoB2 实际按技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）计算，换装前请确认主攻技能。",
                )
            )

    duplicate_lineages = _detect_duplicate_lineage_supports(skills_info)
    for lineage_name, locations in duplicate_lineages:
        warning_codes.append("duplicate_lineage_support")
        warnings.append(
            _loc(
                f"Duplicate Lineage Support '{lineage_name}' (max 1 copy per character) socketed "
                f"in {len(locations)} groups ({', '.join(locations)}) — PoE2 forbids equipping "
                "more than one copy of the same Lineage Support gem per character.",
                f"重复镶嵌血脉辅助「{lineage_name}」（每角色限带 1 颗），"
                f"出现在 {len(locations)} 组技能中（{'、'.join(locations)}），"
                "PoE2 禁止同角色装备多颗相同血脉辅助。",
            )
        )

    duplicate_granted_spirit = _detect_duplicate_item_granted_spirit_groups(
        spirit_breakdown_raw, spirit_reservations
    )
    for dup in duplicate_granted_spirit:
        warning_codes.append("duplicate_item_granted_spirit_skill")
        sup_note = (
            f" ({dup['manual_flat']} base + {dup['manual_support_flat']} supports)"
            if dup["manual_support_flat"] > 0
            else ""
        )
        m_grp = f"#{dup['manual_group']}" if dup["manual_group"] is not None else "manual"
        g_grp = f"#{dup['grant_group']}" if dup["grant_group"] is not None else "item-granted"
        warnings.append(
            _loc(
                f"Duplicate Spirit skill '{dup['skill_name']}': manual group {m_grp} reserves "
                f"{dup['manual_total']} Spirit{sup_note} alongside item-granted group {g_grp} "
                f"from {dup['grant_source']} (0 base Spirit) — disable the manual group or move "
                "supports onto the item-granted skill to reclaim Spirit.",
                f"重复精魂技能「{dup['skill_name']}」：手动技能组 {m_grp} 保留 "
                f"{dup['manual_total']} 精魂，与装备 {dup['grant_source']} 自带技能组 "
                f"{g_grp}（0 基础精魂）重复，建议关闭手动组以回收精魂。",
            )
        )

    total_dps_inf = float(res.get("totalDpsInflationPct") or 0.0)
    total_ehp_inf = float(res.get("totalEhpInflationPct") or 0.0)
    if total_dps_inf >= 25.0:
        warning_codes.append("dps_inflated")
        warnings.append(
            _loc(
                f"Configured DPS is inflated by +{total_dps_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板秒伤较可持续巅峰首领基准虚高 +{total_dps_inf:.1f}%。",
            )
        )
    if total_ehp_inf >= 25.0:
        warning_codes.append("ehp_inflated")
        warnings.append(
            _loc(
                f"Configured EHP is inflated by +{total_ehp_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板有效生命较可持续巅峰首领基准虚高 +{total_ehp_inf:.1f}%。",
            )
        )

    ws2_populated, ws2_tree_configured = _resolve_audit_ws2_flags(
        sust_stats_raw, ws_raw, summary_items, skills_info
    )
    is_dual_ws_spirit_overlap, shared_sets = _audit_spirit_reservations(
        sust_stats,
        alternates,
        ws_raw,
        spirit_reservations,
        spirit_breakdown_raw,
        ws2_populated,
        ws2_tree_configured,
        warning_codes,
        warnings,
        _loc,
    )
    if not apply_dewater and not res.get("restoredVerified", True):
        warning_codes.append("snapshot_drift")
        warnings.append("Warning: Post-audit snapshot verification drifted.")

    combo_diag = res.get("comboDiagnostics") or {}
    verglas_pct = float(combo_diag.get("verglasExtraColdPct") or 0)
    if combo_diag.get("verglasActive") and verglas_pct > 0:
        warning_codes.append("unmodeled_verglas_crystal_life")
        icl_val = int(round(float(combo_diag.get("maxIceCrystalLife") or 0)))
        icl_sk = combo_diag.get("iceCrystalSkill") or "Frost Wall"
        v_pct = int(combo_diag["verglasExtraColdPct"])
        warnings.append(
            f"Unmodeled PoB2 interaction: {icl_sk} has {icl_val:,} Ice Crystal Life, "
            f"granting +{v_pct}% of Damage as Extra Cold via Verglas on crystal shatter "
            f"(not included in PoB2 {sust_stats.main_skill} tooltip)."
        )
    if combo_diag.get("mirrorOfRefractionActive"):
        warning_codes.append("unmodeled_mirror_of_refraction")
        warnings.append(
            _loc(
                "1.0 Nerf: Mirror of Refraction (Atziri's Rule) can NO LONGER create "
                "additional Projectiles from shattering Mirrors "
                "(https://pathofexile2.com/community/post/683).",
                "1.0 削弱：折射之镜（阿兹里的法则）在 1.0 不再通过击碎镜面产生额外投射物。",
            )
        )
    higher_groups = combo_diag.get("higherDpsGroups") or []
    if higher_groups and not sust_stats.skill_group_confirmed:
        top_alt = higher_groups[0]
        warning_codes.append("higher_dps_skill_group_available")
        warnings.append(
            f"Skill group #{top_alt['groupIndex']} ({top_alt['skillName']}) deals "
            f"{float(top_alt['sustainableDps']):,.0f} sustainable Pinnacle DPS vs "
            f"group #{sust_stats.calculated_skill_group} ({sust_stats.main_skill}, "
            f"{sust_stats.effective_dps:,.0f}) — pass --skill-group {top_alt['groupIndex']} "
            f"if {top_alt['skillName']} is your primary damage skill."
        )

    support_padding_flags = _detect_conditional_support_padding(
        skills_info, sust_stats, items=drift_items, tree_info=tree_info
    )
    for sp_warn in support_padding_flags:
        if sp_warn.startswith("Conditional support"):
            warning_codes.append("conditional_support_padding")
        elif sp_warn.startswith("Inflated attack/cast speed"):
            warning_codes.append("unsustainable_speed_padding")
        warnings.append(f"[PADDING] {sp_warn}")

    inv_anti_synergies = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills_info,
        items=summary_items,
        tree_info=tree_info,
        sust_stats=sust_stats,
        config_raw=res.get("config") if isinstance(res.get("config"), Mapping) else None,
        lang=lang,
    )
    for anti_code, anti_msg in inv_anti_synergies:
        if anti_code not in warning_codes:
            warning_codes.append(anti_code)
            warnings.append(anti_msg)

    for code, message in _detect_resource_and_stealth_conflicts(
        sust_stats, skills_info, tree_info, drift_items, _loc
    ):
        warning_codes.append(code)
        warnings.append(message)

    if herbalism_gem and not has_reverie_life_flask:
        stripped_life_flasks = [
            sf
            for sf in stripped
            if sf.flag in any_life_flask_slots
            or sf.flag == "conditionUsingFlask"
            or ("life flask" in sf.reason.lower())
        ]
        if stripped_life_flasks:
            flask_lbl = stripped_life_flasks[0].flag
            warning_codes.append("herbalism_flask_uptime_padding")
            warnings.append(
                f"[PADDING] {herbalism_gem} amplifies temporary Life Flask recovery — active "
                f"Life Flask uptime ({flask_lbl}) was stripped as padded EHP / fake flask uptime "
                "(only permanent with Reverie + a non-unique Life Flask)."
            )

    resist_overcaps: dict[str, float] = {}
    for elem in ("Fire", "Cold", "Lightning", "Chaos"):
        ov_key = f"{elem}ResistOverCap"
        if ov_key in sust_stats_raw:
            ov_val = max(0.0, float(sust_stats_raw.get(ov_key) or 0.0))
            resist_overcaps[elem.lower()] = round(ov_val, 1)

    inactive_bonded_items = _detect_inactive_bonded_items(
        sust_stats, tree_info, summary_items, raw_unparsed
    )
    equipped_vaal_limbs = _detect_vaal_limbs(summary_items)
    vaal_limb_audit: VaalLimbAudit | None = (
        _simulate_vaal_limb_death_loss(service, slot, raw_stats, equipped_vaal_limbs, lang=lang)
        if equipped_vaal_limbs
        else None
    )

    hc_risks, pinnacle_ready, charms = _evaluate_hc_rip_risks(
        sust_stats,
        raw_pob_stats=sust_stats_raw,
        items=drift_items,
        alternate_stats=max(
            (alt for alt in alternates.values() if alt.spirit_calculated),
            key=lambda alt: alt.spirit_unreserved,
            default=None,
        ),
        unknown_resists=unknown_resists,
        overcap_target=overcap_target,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        loaded_tree_version=loaded_tree_version,
        patch_overlay=str(res.get("patchOverlay") or "1.0"),
        lang=lang,
    )
    if is_dual_ws_spirit_overlap:
        hc_risks = [r for r in hc_risks if r.risk_id != "negative_spirit_reservation"]
        pinnacle_ready = not unknown_resists and not any(
            r.severity in ("critical", "high") for r in hc_risks
        )
    sev_zh_map = {"critical": "严重", "high": "高危", "medium": "注意", "info": "提示"}
    for risk in hc_risks:
        if risk.risk_id.startswith("uncapped_"):
            warnings.append(risk.title)
        elif risk.risk_id in (
            "thin_resist_overcap",
            "brass_dome_max_res_cap",
            "inactive_bonded_augments",
            "vaal_limbs_lost_on_death",
            "corrupted_blood_1_0_burst_doubler",
            "charm_slots_1_0_capacity",
        ):
            warning_codes.append(risk.risk_id)
            warnings.append(f"{risk.title} — {risk.summary}")
        elif risk.risk_id == "negative_life_regen":
            warning_codes.append("negative_life_regen")
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")
        elif risk.severity in ("critical", "high") and risk.risk_id in (
            "bleed_poison_es_bypass",
            "chaos_2x_es_vulnerability",
            "low_chaos_mitigation",
            "low_pinnacle_phys_max_hit",
            "unmet_attribute_requirements",
            "unpayable_mana_cost",
        ):
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")

    # Attribute headroom margins (catches razor-thin gear-swap bricks)
    attr_margins: dict[str, int] = {}
    for attr_label, have_v, req_v in (
        ("str", sust_stats.str_total, sust_stats.req_str),
        ("dex", sust_stats.dex_total, sust_stats.req_dex),
        ("int", sust_stats.int_total, sust_stats.req_int),
    ):
        if req_v > 0:
            attr_margins[attr_label] = int(have_v - req_v)

    weapon_swap_audit = _audit_weapon_swaps(
        sust_stats,
        alternates,
        ws_raw,
        ws2_populated,
        shared_sets,
        unknown_resists,
        warning_codes,
        warnings,
    )

    bottlenecks: list[str] = []
    bottleneck_codes: list[str] = []
    if duplicate_lineages:
        first_lin, first_locs = duplicate_lineages[0]
        bottleneck_codes.append("duplicate_lineage_support")
        bottlenecks.append(
            _loc(
                f"Illegal duplicate Lineage Support '{first_lin}' across {', '.join(first_locs)} "
                "(max 1 copy per character in PoE2).",
                f"重复装备血脉辅助「{first_lin}」（{'、'.join(first_locs)}），每角色限带 1 颗。",
            )
        )
    if weapon_swap_audit and weapon_swap_audit.swap_warnings:
        bottleneck_codes.append("weapon_swap_trap")
        bottlenecks.append(
            _loc(
                f"Weapon Swap Trap: {weapon_swap_audit.swap_warnings[0]}",
                f"切武器陷阱：{weapon_swap_audit.swap_warnings[0]}",
            )
        )
    neg_regen_risk = next((r for r in hc_risks if r.risk_id == "negative_life_regen"), None)
    if neg_regen_risk is not None:
        bottleneck_codes.append("negative_life_regen")
        bottlenecks.append(
            _loc(
                f"{neg_regen_risk.title} — offset life degen with regen, leech, "
                "or constant Life Flask.",
                f"{neg_regen_risk.title} — 建议通过生命回复、生命偷取或持续生命药剂抵消扣血。",
            )
        )
    tight_attrs = [f"{k.upper()} +{v}" for k, v in attr_margins.items() if 0 <= v <= 10]
    if tight_attrs:
        bottleneck_codes.append("thin_attribute_margin")
        bottlenecks.append(
            _loc(
                f"Razor-thin attribute margin ({', '.join(tight_attrs)}) — "
                "swapping jewelry/weapons may silently disable gems or armour.",
                f"属性余量极小（{'、'.join(tight_attrs)}），更换饰品或武器时可能导致技能或装备失效。",
            )
        )
    uncapped_ele = [
        f"{rn} {val:g}% / {val + missing:g}%"
        for rn, (val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    ]
    if uncapped_ele:
        bottleneck_codes.append("uncapped_elemental_resistances")
        bottlenecks.append(
            _loc(
                f"Cap Elemental Resistances first ({', '.join(uncapped_ele)}) "
                "via equipment or runes.",
                f"优先补满元素抗性（{'、'.join(uncapped_ele)}），可通过装备或符文解决。",
            )
        )
    if (
        not sust_stats.chaos_immune
        and "Chaos" not in unknown_resists
        and sust_stats.level >= 75
        and sust_stats.chaos_resist < 50.0
    ):
        bottleneck_codes.append("low_chaos_resist")
        bottlenecks.append(
            _loc(
                f"Low Chaos Resistance ({sust_stats.chaos_resist:.0f}%) — Chaos deals 2x to ES; "
                "prioritize Chaos Res on Amethyst Ring / Belt / Soul Cores.",
                f"混沌抗性偏低（{sust_stats.chaos_resist:.0f}%）——PoE2 混沌伤害对护盾造成双倍损耗，"
                "优先通过紫晶戒指、腰带或塔卡提灵魂核心补足。",
            )
        )
    if not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > 0:
        bottleneck_codes.append("unsustainable_mana")
        bottlenecks.append(
            _loc(
                f"Unsustainable Mana ({sust_stats.mana_regen:.0f}/s vs "
                f"{sust_stats.mana_per_second_cost:.0f}/s cost) — check `poe2 pob calc-breakdown "
                "ManaCost` or Mana Remnants / Efficiency support.",
                f"魔力续航不足（回复 {sust_stats.mana_regen:.0f}/秒 vs 消耗 "
                f"{sust_stats.mana_per_second_cost:.0f}/秒），建议排查耗蓝或补充魔力残片/降耗辅助。",
            )
        )
    if sust_stats.level >= 75 and sust_stats.phys_max_hit < 6000.0:
        bottleneck_codes.append("low_phys_max_hit")
        bottlenecks.append(
            _loc(
                f"Low Pinnacle Physical Max Hit ({sust_stats.phys_max_hit:,.0f} < 6,000) — "
                "run `poe2 pob hc-audit` for highest-EHP defensive passives/gear.",
                f"巅峰物理最大承伤过低（{sust_stats.phys_max_hit:,.0f} < 6,000），"
                "建议运行 `poe2 pob hc-audit` 排查高性价比防御天赋与装备。",
            )
        )
    if sust_stats.level >= 70 and 0.0 < sust_stats.movement_speed_mod < 1.2:
        bottleneck_codes.append("slow_mobility")
        bottlenecks.append(
            _loc(
                f"Slow map mobility ({(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% MS) — "
                "upgrade Boots MS (30–35%) or add a travel skill (Blink/Shattering Palm/Pounce).",
                f"刷图移速偏慢（{(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% 移速），"
                "建议升级高移速鞋子（30–35%）或携带位移技能。",
            )
        )
    if sust_stats.level >= 78 and sust_stats.item_rarity_pct > 165.0:
        bottleneck_codes.append("over_invested_iir")
        bottlenecks.append(
            _loc(
                f"Over-invested Player IIR ({sust_stats.item_rarity_pct:.0f}% > 150% soft cap) — "
                "PoE2 Item Rarity hits steep diminishing returns past ~125–150%; "
                "reclaim suffixes for DPS/EHP/MS.",
                f"物品稀有度（IIR {sust_stats.item_rarity_pct:.0f}%）超过 150% 边际软上限，"
                "可将溢出后缀转投伤害、防御或移速。",
            )
        )
    elif sust_stats.level >= 78 and 0.0 <= sust_stats.item_rarity_pct < 35.0:
        warning_codes.append("low_player_iir")
        warnings.append(
            _loc(
                f"Low Player Item Rarity ({sust_stats.item_rarity_pct:.0f}% IIR) — "
                "for endgame mapping (Breach/Wildwood/Expedition), targeting ~100–125% IIR "
                "on rings/helm gives the steepest drop-tier gain.",
                f"角色物品稀有度偏低（{sust_stats.item_rarity_pct:.0f}% IIR），"
                "终局刷图建议在戒指/头盔适当堆至约 100–125% IIR。",
            )
        )
    elif sust_stats.item_rarity_pct < 0.0:
        warning_codes.append("negative_player_iir")
        warnings.append(
            _loc(
                f"Negative Player Item Rarity ({sust_stats.item_rarity_pct:+.0f}% IIR) — "
                "configured for white/Exceptional ilvl 82 crafting-base farming "
                "rather than raw currency/unique drops.",
                f"角色物品稀有度为负（{sust_stats.item_rarity_pct:+.0f}% IIR），"
                "当前偏向刷白底/高物等底材而非通货与传奇掉落。",
            )
        )
    if total_dps_inf >= 30.0:
        top_culprit = stripped[0].flag if stripped else "config"
        bottleneck_codes.append("high_pob_inflation")
        bottlenecks.append(
            _loc(
                f"High PoB inflation (+{total_dps_inf:.0f}%, top culprit: {top_culprit}) — "
                "evaluate upgrades against sustainable Pinnacle DPS rather than padded tooltip.",
                f"PoB2 面板虚高明显（+{total_dps_inf:.0f}%，主因：{top_culprit}），"
                "请以脱水后的可持续巅峰秒伤评估换装收益。",
            )
        )
    if support_padding_flags:
        bottleneck_codes.append("support_padding")
        bottlenecks.append(support_padding_flags[0])

    buff_prov_raw = res.get("buffProvenance") or {}
    buff_provenance: dict[str, list[str]] = {
        str(k): [str(v) for v in vals]
        for k, vals in buff_prov_raw.items()
        if isinstance(vals, list) and vals
    }
    flag_to_prov = {
        "multiplierRage": "Rage",
        "usePowerCharges": "PowerCharges",
        "useFrenzyCharges": "FrenzyCharges",
        "conditionEnemyCriticalWeakness": "CriticalWeakness",
        "conditionEnemyLightningExposure": "Exposure",
        "conditionEnemyColdExposure": "Exposure",
        "conditionEnemyFireExposure": "Exposure",
    }
    for sf in stripped:
        pkey = flag_to_prov.get(sf.flag.removeprefix("config:"))
        if pkey and pkey in buff_provenance:
            sf.backed_by = list(buff_provenance[pkey])

    telem_raw = res.get("activeSkillTelemetry")
    active_skill_telemetry = None
    if isinstance(telem_raw, Mapping) and telem_raw.get("skillName"):
        active_skill_telemetry = ActiveSkillTelemetry(
            skill_name=str(telem_raw.get("skillName") or ""),
            totem_limit=int(telem_raw.get("totemLimit") or 0),
            triggered_by=(str(telem_raw["triggeredBy"]) if telem_raw.get("triggeredBy") else None),
            trigger_rate_cap=round(float(telem_raw.get("triggerRateCap") or 0.0), 3),
            skill_trigger_rate=round(float(telem_raw.get("skillTriggerRate") or 0.0), 3),
            parts=[
                SkillPartTelemetry(
                    part_index=int(p.get("partIndex") or idx),
                    label=str(p.get("label") or f"Part {idx}"),
                    combined_dps=round(float(p.get("combinedDps") or 0.0), 2),
                    average_damage=round(float(p.get("averageDamage") or 0.0), 2),
                    speed=round(float(p.get("speed") or 0.0), 3),
                    hit_chance=round(float(p.get("hitChance") or 100.0), 1),
                )
                for idx, p in enumerate(telem_raw.get("parts") or [], start=1)
                if isinstance(p, Mapping)
            ],
        )
        if active_skill_telemetry.totem_limit > 1 and sust_stats.full_dps <= 0:
            warning_codes.append("totem_per_totem_dps")
            warnings.append(
                _loc(
                    f"Per-totem PoB2 DPS: active totem limit is "
                    f"{active_skill_telemetry.totem_limit} while FullDPS is not enabled — "
                    f"multiply single-totem DPS (~{sust_stats.effective_dps:,.0f}) by active "
                    "totems placed on boss.",
                    f"单图腾 PoB2 秒伤：当前图腾上限为 {active_skill_telemetry.totem_limit} "
                    f"且未启用 FullDPS，请将单图腾秒伤（约 {sust_stats.effective_dps:,.0f}）"
                    "乘以实战放置的图腾数量。",
                )
            )
        active_parts = [p for p in active_skill_telemetry.parts if p.combined_dps > 0]
        if len(active_parts) >= 2:
            part_summary = ", ".join(f"{p.label}: {p.combined_dps:,.0f}" for p in active_parts[:4])
            warning_codes.append("multi_part_skill_dps")
            warnings.append(
                _loc(
                    f"Multi-part skill ({active_skill_telemetry.skill_name}: {part_summary}) — "
                    "sheet DPS reflects one part only; overlapping hits or combo stages may "
                    "scale real boss/clear damage higher.",
                    f"多段技能（{active_skill_telemetry.skill_name}：{part_summary}）——"
                    "面板秒伤仅反映其中一段，重叠命中或连段机制在实战首领/清图时可能更高。",
                )
            )

    if bool(res.get("hasHeadhunter")):
        warning_codes.append("unmodeled_headhunter_buffs")
        warnings.append(
            _loc(
                "Headhunter equipped — PoB2 cannot simulate dynamic rare-monster stolen "
                "modifiers; mapping DPS/speed/EHP will far exceed static boss sheet stats.",
                "已装备猎首（Headhunter）——PoB2 无法模拟动态偷取稀有怪词缀，实际刷图伤害"
                "/移速/有效生命远高于静态首领面板。",
            )
        )

    active_combo_skills = _collect_enabled_active_skill_names(sust_stats, skills_info)
    sheet_dps_unreliable, unmodeled_combo_factors, combo_warnings = detect_unmodeled_combo_factors(
        active_combo_skills,
        has_alt_quality_ascendancy=has_alt_quality_ascendancy_scaling(sust_stats, tree_info),
    )

    unmodeled_mechanics = _detect_unmodeled_poe2_mechanics(
        sust_stats,
        skills_info,
        has_headhunter=bool(res.get("hasHeadhunter")),
        tree_info=tree_info,
        precomputed_combo_warnings=combo_warnings,
    )
    if sheet_dps_unreliable and "sheet_dps_unreliable" not in warning_codes:
        warning_codes.append("sheet_dps_unreliable")
        factor_skills = list(
            dict.fromkeys(cw.skill_or_item for cw in combo_warnings if cw.skill_or_item)
        )
        sk_summary = ", ".join(factor_skills)
        sk_summary_zh = "、".join(factor_skills)
        warnings.append(
            _loc(
                f"Sheet DPS unreliable ({sk_summary}): PoB2 omits {len(unmodeled_combo_factors)} "
                "unmodeled multi-fragment, DoT-acceleration, resource/heat, or ground-inheritance "
                "multiplier(s), so reported sheet DPS does not reflect full combo output — never "
                "discard or rank this build by raw EffectiveDPS/FullDPS alone.",
                f"面板秒伤不可靠（{sk_summary_zh}）：PoB2 未建模 {len(unmodeled_combo_factors)} "
                "项碎片合并、加速持续伤、资源/热量翻倍或地面伤害继承乘区，"
                "报告面板无法反映完整联动输出，切勿仅凭裸 EffectiveDPS/FullDPS 淘汰或排序该构筑。",
            )
        )
    blindspots, blindspot_unreliable = detect_1_0_blindspots(
        sust_stats,
        skills_info,
        drift_items,
        tree_info,
        weapon_set_count=ws_raw.get("weaponSetCount"),
    )
    unmodeled_mechanics.extend(blindspots)
    if blindspot_unreliable:
        sheet_dps_unreliable = True
        warning_codes.append("sheet_dps_unreliable")
    if drift_1_0_active:
        unmodeled_mechanics.extend(
            _detect_pob2_1_0_calc_drift(
                sust_stats,
                skills_info,
                raw_pob_stats=sust_stats_raw,
                items=drift_items,
                tree_info=tree_info,
                buff_provenance=buff_provenance,
                stripped_flags=stripped,
                active_skill_telemetry=active_skill_telemetry,
                config_input=drift_config,
                quality_clamped_items=quality_clamped_raw,
                loaded_tree_version=loaded_tree_version,
                patch_overlay=str(res.get("patchOverlay") or "1.0"),
                lang=lang,
            )
        )
    elif maelstrom:
        # Native 1.0 data still leaves the flask's end-of-effect self-hit unmodeled.
        _, code, severity, en, zh_msg = _MELTING_MAELSTROM_RULE
        unmodeled_mechanics.append(
            UnmodeledMechanicWarning(
                code=code, skill_or_item=maelstrom, severity=severity, reason=_loc(en, zh_msg)
            )
        )
    unmodeled_1_0_elements = list(
        dict.fromkeys(
            str(x).strip()
            for x in (
                *unmodeled_1_0_raw,
                *sust_stats.unmodeled_1_0_elements,
            )
            if str(x).strip()
        )
    )
    if unmodeled_1_0_elements and "unmodeled_1_0_elements" not in warning_codes:
        warning_codes.append("unmodeled_1_0_elements")
        if not any(w.startswith("unmodeled_1_0_elements:") for w in warnings):
            warnings.append(
                _loc(
                    "Build includes PoE2 1.0.0 element(s) outside upstream PoB2 native data "
                    f"({', '.join(unmodeled_1_0_elements[:8])}).",
                    "构筑包含上游 PoB2 暂未原生建模的 1.0.0 元素"
                    f"（{'、'.join(unmodeled_1_0_elements[:8])}）。",
                )
            )
    patch_1_0_entity_deltas = _collect_build_1_0_entity_deltas(
        sust_stats=sust_stats,
        skills_block=skills_info,
        items=drift_items,
        tree_info=tree_info,
        config_input=drift_config,
        unmodeled_1_0_elements=unmodeled_1_0_elements,
        loaded_tree_version=loaded_tree_version,
    )
    if patch_1_0_entity_deltas and "patch_1_0_entity_deltas" not in warning_codes:
        warning_codes.append("patch_1_0_entity_deltas")
        delta_highlights = [
            f"{d['name']} ({d['entity_type']}: {d['change_type']})"
            for d in patch_1_0_entity_deltas[:6]
        ]
        more_d = (
            f" (+{len(patch_1_0_entity_deltas) - 6} more)"
            if len(patch_1_0_entity_deltas) > 6
            else ""
        )
        warnings.append(
            _loc(
                f"PoE2 1.0.0 patch-note deltas detected on {len(patch_1_0_entity_deltas)} "
                f"equipped/allocated build entities: {', '.join(delta_highlights)}{more_d} "
                f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                f"检测到当前构筑有 {len(patch_1_0_entity_deltas)} 个已装备/已点出实体在 1.0.0 "
                f"补丁中发生变动：{'、'.join(delta_highlights)}{more_d} "
                f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
            )
        )
    if has_reverie_life_flask:
        synergy_label = (
            f"Reverie + {reverie_flask_name} + {herbalism_gem}"
            if herbalism_gem
            else f"Reverie + {reverie_flask_name}"
        )
        herb_note = (
            f" {herbalism_gem} is exempt from fake-flask-uptime / padded-EHP warnings."
            if herbalism_gem
            else ""
        )
        herb_note_zh = (
            f" {herbalism_gem} 已豁免虚假药剂覆盖/虚高有效生命告警。" if herbalism_gem else ""
        )
        reverie_1_0_en = (
            " 1.0 nerf: Reverie now has 60–70% less Life Flask Recovery (was 40–60%, divinable; "
            "https://pathofexile2.com/community/post/683)."
        )
        reverie_1_0_zh = " 1.0 削弱：Reverie 生命药剂回复总降由 40–60% 恶化至 60–70%（可神圣洗）。"
        unmodeled_mechanics.append(
            UnmodeledMechanicWarning(
                code="reverie_constant_life_flask_synergy",
                skill_or_item=synergy_label,
                severity="info",
                reason=_loc(
                    f"Reverie applies non-unique Life Flask ({reverie_flask_name}) constantly — "
                    f"permanent Life Flask recovery synergy.{herb_note}{reverie_1_0_en} Note: "
                    "PoB2 does not natively model Reverie's constant Life Flask or less-recovery "
                    "modifiers in sheet regen/EHP.",
                    f"Reverie 持续施加非传奇生命药剂（{reverie_flask_name}）的常驻回复联动。"
                    f"{herb_note_zh}{reverie_1_0_zh}注：PoB2 面板回复/有效生命未原生模拟 "
                    "Reverie 常驻药剂及降低回复词缀。",
                ),
            )
        )
    for um in unmodeled_mechanics:
        if um.code not in warning_codes:
            warning_codes.append(um.code)
            tag = "[CRITICAL] " if um.severity == "critical" else ""
            warnings.append(
                _loc(
                    f"{tag}Unmodeled PoB2 mechanic ({um.skill_or_item}): {um.reason}",
                    f"{tag}PoB2 未建模机制（{um.skill_or_item}）：{um.reason}",
                )
            )

    session = session_findings(
        {**res, "items": drift_items, "config": drift_config}, level=raw_stats.level
    )
    unmodeled_mechanics.extend(session.warnings)
    for finding in session.warnings:
        warning_codes.append(finding.code)
        warnings.append(f"[{finding.severity.upper()}] {finding.skill_or_item}: {finding.reason}")
        if finding.code == "unparsed_heat_passive":
            sheet_dps_unreliable = True
            warning_codes.append("sheet_dps_unreliable")

    affinities = audit_affinities(sovereign, summary_items, sust_stats, skills_info, tree_info)
    for progress in affinities:
        if progress.conflicts:
            warning_codes.append("affinity_conflict")
            warnings.extend(
                f"{progress.name} / {source} — {reason}"
                for source, reason in progress.conflicts.items()
            )

    return DewateredAudit(
        affinities=affinities,
        slot_name=slot,
        patch_overlay=str(res.get("patchOverlay") or ("1.0" if drift_1_0_active else "off")),
        configured_boss=res.get("configuredBoss"),
        audited_boss=res.get("auditedBoss"),
        raw_stats=raw_stats,
        sustainable_pinnacle_stats=sust_stats,
        defense_layers=_defense_layers(
            sust_stats_raw,
            sust_stats.keystones,
            charms,
            _find_pragmatism(drift_items) is not None,
            unknown_resists,
        ),
        dps_inflation_pct=round(total_dps_inf, 2),
        ehp_inflation_pct=round(total_ehp_inf, 2),
        stripped_flags=stripped,
        unparsed_modifiers=filtered_unparsed,
        skill_weapon_sets=skill_weapon_sets,
        spirit_reservations=spirit_reservations,
        unselected_quest_rewards=unselected_quests,
        active_skill_telemetry=active_skill_telemetry,
        buff_provenance=buff_provenance,
        unmodeled_mechanics=unmodeled_mechanics,
        sheet_dps_unreliable=sheet_dps_unreliable,
        unmodeled_combo_factors=unmodeled_combo_factors,
        unmodeled_1_0_elements=unmodeled_1_0_elements,
        patch_1_0_entity_deltas=patch_1_0_entity_deltas,
        warnings=warnings,
        warning_codes=list(dict.fromkeys(warning_codes)),
        bottlenecks=[] if needs_skill_confirmation else bottlenecks[:6],
        bottleneck_codes=[] if needs_skill_confirmation else bottleneck_codes[:6],
        hc_rip_risks=hc_risks,
        attribute_margins=attr_margins,
        resist_overcaps=resist_overcaps,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        weapon_swap_audit=weapon_swap_audit,
        pinnacle_ready=pinnacle_ready,
    )
