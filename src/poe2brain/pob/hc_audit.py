# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence, Set
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.i18n.resolver import _normalize_locale, is_zh_language
from poe2brain.models.builds import (
    BuildStats,
    DefensivePassiveRespecOption,
    HcRipAuditReport,
    HcRipRisk,
    SekhemaZarokhReadiness,
    TrialOfChaosReadiness,
    TrialReadinessReport,
    TrialVerdict,
    VaalLimbAudit,
)
from poe2brain.pob.slots import CHARM_SLOTS
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading
from poe2brain.pob.upgrades import estimate_poe2_gold_respec

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

SLAM_MAX_HIT_TARGET = 12_000
ZAROKH_PHYS_TARGET = 6_000

_ZH_ELEM_NAMES: dict[str, str] = {
    "Fire": "火焰",
    "Cold": "冰霜",
    "Lightning": "闪电",
    "Chaos": "混沌",
}


def _to_zh_locale(text: str, lang: str | None) -> str:
    if not text or not lang:
        return text
    if _normalize_locale(lang) == "zh-TW":
        return text.translate(get_locale_catalog().s2t_char_table)
    return text


def _find_brass_dome(items: Sequence[Mapping[str, Any]] | None) -> Mapping[str, Any] | None:
    for it in items or ():
        if not isinstance(it, Mapping):
            continue
        name = it.get("name") or ""
        title = it.get("title") or ""
        base = it.get("baseName") or ""
        combined = f"{name} {title} {base}".lower()
        if "the brass dome" in combined or "黄铜穹顶" in combined or "黃銅穹頂" in combined:
            return it
    return None


def _find_pragmatism(items: Sequence[Mapping[str, Any]] | None) -> Mapping[str, Any] | None:
    for it in items or ():
        if not isinstance(it, Mapping):
            continue
        name = it.get("name") or ""
        title = it.get("title") or ""
        raw_low = str(it.get("raw") or "").lower()
        combined = f"{name} {title}".lower()
        if "pragmatism" in combined or "charms cannot be used" in raw_low:
            return it
    return None


def _evaluate_hc_rip_risks(
    sust_stats: BuildStats,
    *,
    raw_pob_stats: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    alternate_stats: BuildStats | None = None,
    unknown_resists: Set[str] = frozenset(),
    overcap_target: int = 30,
    inactive_bonded_items: Sequence[str] = (),
    vaal_limb_audit: VaalLimbAudit | None = None,
    loaded_tree_version: str | None = None,
    patch_overlay: str = "1.0",
    lang: str | None = None,
) -> tuple[list[HcRipRisk], bool, list[str]]:
    """Evaluate PoE2 1.0.0 Pinnacle Boss & Hardcore one-shot / sustain hazards."""
    from poe2brain.pob.audit_drift import is_pob2_1_0_calc_drift_active
    from poe2brain.pob.audit_patch_rules import (
        _OFFICIAL_1_0_SOURCE_NOTE_EN,
        _OFFICIAL_1_0_SOURCE_NOTE_ZH,
    )

    is_pre_1_0_tree = is_pob2_1_0_calc_drift_active(loaded_tree_version=loaded_tree_version)
    overlay_active = str(patch_overlay or "off").strip().lower() == "1.0"
    raw = raw_pob_stats or {}
    risks: list[HcRipRisk] = []
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

    has_ci = (
        ("Chaos Inoculation" in sust_stats.keystones)
        or bool(raw.get("ChaosInoculation"))
        or (sust_stats.life == 1.0 and sust_stats.chaos_resist >= 100.0)
    )

    oasis = "Oasis" in sust_stats.keystones or bool(raw.get("Oasis"))
    pragmatism = _find_pragmatism(items)
    usable_slots = () if oasis else CHARM_SLOTS[: int(raw.get("CharmLimit", 0))]
    charms = [
        item.get("baseName") or item["name"]
        for item in items or ()
        if item.get("slot") in usable_slots and item.get("active")
    ]
    has_bleed_charm = "Staunching Charm" in charms
    has_poison_charm = "Antidote Charm" in charms

    for res_name, (value, missing) in _elemental_resistances(sust_stats).items():
        if missing > 0 and res_name not in unknown_resists:
            cap = value + missing
            zh_elem = _ZH_ELEM_NAMES.get(res_name, res_name)
            risks.append(
                HcRipRisk(
                    risk_id=f"uncapped_{res_name.lower()}_resist",
                    severity="critical" if value < 0 else "high",
                    title=_loc(
                        f"Uncapped {res_name} Resistance ({value:g}% / {cap:g}%)",
                        f"{zh_elem}抗性未满上限（{value:g}% / {cap:g}%）",
                    ),
                    summary=_loc(
                        f"The active setup is {missing:g} points below its {res_name} cap.",
                        f"当前配置距离{zh_elem}抗性上限还差 {missing:g}%。",
                    ),
                    metric_value=value,
                    threshold_value=cap,
                    mitigation=_loc(
                        f"Raise {res_name} Resistance on equipment or runes.",
                        f"通过装备词缀或符文补足{zh_elem}抗性。",
                    ),
                )
            )

    eff_overcap_target = overcap_target
    if eff_overcap_target > 0:
        thin_overcaps: list[tuple[str, float]] = []
        for res_name, (_value, missing) in _elemental_resistances(sust_stats).items():
            ov_key = f"{res_name}ResistOverCap"
            if missing > 0 or res_name in unknown_resists or ov_key not in raw:
                continue
            ov_val = max(0.0, float(raw.get(ov_key) or 0.0))
            if ov_val < float(eff_overcap_target):
                thin_overcaps.append((res_name, ov_val))
        if thin_overcaps:
            thin_overcaps.sort(key=lambda pair: pair[1])
            min_ov = thin_overcaps[0][1]
            en_list = ", ".join(f"{nm} +{val:g}%" for nm, val in thin_overcaps)
            zh_list = "、".join(
                f"{_ZH_ELEM_NAMES.get(nm, nm)} +{val:g}%" for nm, val in thin_overcaps
            )
            exp_pct = 30
            risks.append(
                HcRipRisk(
                    risk_id="thin_resist_overcap",
                    severity="medium",
                    title=_loc(
                        f"Thin Elemental Resist Overcap (< +{eff_overcap_target}%: {en_list})",
                        f"元素抗性溢出余量不足（低于 +{eff_overcap_target}%：{zh_list}）",
                    ),
                    summary=_loc(
                        f"Capped elemental resistance overcap ({en_list}) is below the "
                        f"+{eff_overcap_target}% target. Overcap buffers resistance reductions "
                        f"from Exposure (-{exp_pct}%) and curses. Penetration applies separately "
                        "to Hits after the cap.",
                        f"当前元素抗性溢出余量（{zh_list}）低于 +{eff_overcap_target}% 安全缓冲，"
                        f"溢出可抵消元素曝露（-{exp_pct}%）或诅咒减抗。穿透在抗性封顶后单独作用于击中。",
                    ),
                    metric_value=round(min_ov, 1),
                    threshold_value=float(eff_overcap_target),
                    mitigation=_loc(
                        f"Add resistance suffixes, runes, or catalysts to reach at least "
                        f"+{eff_overcap_target}% overcap on all elemental resistances.",
                        "通过装备后缀、符文或催化剂将三元素抗性溢出"
                        f"补足至至少 +{eff_overcap_target}%。",
                    ),
                )
            )

    brass_dome = _find_brass_dome(items)
    if brass_dome is not None:
        caps = [val + miss for (val, miss) in _elemental_resistances(sust_stats).values()]
        obs_cap = min(caps) if caps else 75.0
        penalty = max(0.0, 75.0 - obs_cap)
        penalty_en = (
            f" (-{penalty:g}% max elemental res -> {obs_cap:g}% cap)"
            if penalty > 0.0
            else f" (current cap {obs_cap:g}%)"
        )
        penalty_zh = (
            f"（最大元素抗性 -{penalty:g}%，当前上限 {obs_cap:g}%）"
            if penalty > 0.0
            else f"（当前上限 {obs_cap:g}%）"
        )
        bd_range_en = "-10% to -5%"
        bd_range_zh = "-10% 至 -5%"
        bd_best_roll = "-5%"
        risks.append(
            HcRipRisk(
                risk_id="brass_dome_max_res_cap",
                severity="info",
                title=_loc(
                    f"The Brass Dome Max-Res Cap Rule{penalty_en}",
                    f"黄铜穹顶最大抗性上限说明{penalty_zh}",
                ),
                summary=_loc(
                    f"The Brass Dome rolls {bd_range_en} to all Maximum Elemental Resistances "
                    f"(lowering this build's elemental cap to {obs_cap:g}%) in exchange for "
                    "'Take no Extra Damage from Critical Hits' — resistances at "
                    f"{obs_cap:g}% are capped, not missing resistance.",
                    f"传奇胸甲「黄铜穹顶」自带 {bd_range_zh} 全最大元素抗性（当前元素抗性上限为 "
                    f"{obs_cap:g}%），用于换取「不承受暴击的额外伤害」——抗性停在 {obs_cap:g}% "
                    "属于上限封顶，而非未堆满基础抗性。",
                ),
                metric_value=round(obs_cap, 1),
                threshold_value=75.0,
                mitigation=_loc(
                    f"Upgrade to a {bd_best_roll} roll Brass Dome or add +% Maximum Elemental "
                    "Resistance on tree/jewels if you want 75%+ max res.",
                    f"若需恢复 75%+ 上限，可换用 {bd_best_roll} 数值的黄铜穹顶"
                    "或在天赋/珠宝补充最大元素抗性。",
                ),
            )
        )

    if sust_stats.life_regen < -0.5:
        degen = abs(sust_stats.life_regen)
        pct_per_sec = degen / max(sust_stats.life_unreserved, 1.0) * 100.0
        regen_sev: Literal["high", "medium"] = (
            "high" if (degen >= 30.0 or pct_per_sec >= 2.0) else "medium"
        )
        risks.append(
            HcRipRisk(
                risk_id="negative_life_regen",
                severity=regen_sev,
                title=_loc(
                    f"Net Life Degeneration ({sust_stats.life_regen:+.2f} Life/s, "
                    f"-{pct_per_sec:.1f}%/s)",
                    f"净生命流失（{sust_stats.life_regen:+.2f} 生命/秒，-{pct_per_sec:.1f}%/秒）",
                ),
                summary=_loc(
                    f"Net Life Regeneration is negative ({sust_stats.life_regen:+.2f}/s out of "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life), draining health "
                    "continuously between hits or during boss invulnerability phases.",
                    f"当前净生命回复为负值（{sust_stats.life_regen:+.2f}/秒，未保留生命 "
                    f"{sust_stats.life_unreserved:,.0f}），在脱战或首领无敌阶段会持续扣血。",
                ),
                metric_value=round(sust_stats.life_regen, 2),
                threshold_value=0.0,
                mitigation=_loc(
                    "Offset the degen source with flat/% Life Regeneration, Life Leech, "
                    "or a constant/high-uptime Life Flask.",
                    "通过固定/百分比生命回复、生命偷取或高覆盖率生命药剂抵消持续扣血。",
                ),
            )
        )

    if inactive_bonded_items:
        asc_lbl = sust_stats.ascendancy_name or sust_stats.class_name or "non-Shaman"
        items_en = ", ".join(inactive_bonded_items[:6])
        extra_cnt = len(inactive_bonded_items) - 6
        more_en = f" (+{extra_cnt} more)" if extra_cnt > 0 else ""
        more_zh = f" 等共 {len(inactive_bonded_items)} 件" if extra_cnt > 0 else ""
        risks.append(
            HcRipRisk(
                risk_id="inactive_bonded_augments",
                severity="info",
                title=_loc(
                    f"{len(inactive_bonded_items)} Item(s) With Inactive Bonded Runes/Idols "
                    f"(Non-Shaman: {asc_lbl})",
                    f"{len(inactive_bonded_items)} 件装备镶嵌了未生效的羁绊符文/雕像"
                    f"（非萨满：{asc_lbl}）",
                ),
                summary=_loc(
                    f"Equipped items ({items_en}{more_en}) carry Bonded augment modifiers "
                    "that do not activate without Shaman's 'Wisdom of the Maji' ascendancy "
                    "(or a Fox Idol socketed in the same item for Idols).",
                    f"装备（{items_en}{more_zh}）带有羁绊（Bonded）词缀，但当前未点出萨满升华"
                    "「玛吉之智」（或同件装备未镶嵌狐狸雕像以激活雕像羁绊），这些羁绊词缀不会生效。",
                ),
                metric_value=float(len(inactive_bonded_items)),
                threshold_value=0.0,
                mitigation=_loc(
                    "Evaluate those augments by their base slot effect only, socket a Fox Idol "
                    "alongside Idols in the same item, or swap to non-Bonded runes with higher "
                    "base value.",
                    "请仅按基础插槽词缀评估这些符文/雕像，或在同装备配合狐狸雕像激活雕像羁绊，或更换更高收益的常规符文。",
                ),
            )
        )

    if vaal_limb_audit is not None and vaal_limb_audit.limb_count > 0:
        limbs_str = ", ".join(vaal_limb_audit.equipped_limbs)
        impact_en = ""
        impact_zh = ""
        if (
            vaal_limb_audit.dps_loss_on_death is not None
            and vaal_limb_audit.dps_loss_pct is not None
        ):
            impact_en = (
                f" (losing them drops DPS by -{vaal_limb_audit.dps_loss_on_death:,.0f} / "
                f"-{vaal_limb_audit.dps_loss_pct:.1f}%"
            )
            impact_zh = (
                f"（死亡失去后预计损失 {vaal_limb_audit.dps_loss_on_death:,.0f} 秒伤 / "
                f"-{vaal_limb_audit.dps_loss_pct:.1f}%"
            )
            if (
                vaal_limb_audit.ehp_loss_on_death is not None
                and vaal_limb_audit.ehp_loss_pct is not None
                and abs(vaal_limb_audit.ehp_loss_on_death) >= 1.0
            ):
                impact_en += (
                    f", EHP by -{vaal_limb_audit.ehp_loss_on_death:,.0f} / "
                    f"-{vaal_limb_audit.ehp_loss_pct:.1f}%"
                )
                impact_zh += (
                    f"，有效生命 -{vaal_limb_audit.ehp_loss_on_death:,.0f} / "
                    f"-{vaal_limb_audit.ehp_loss_pct:.1f}%"
                )
            impact_en += ")"
            impact_zh += "）"
        risks.append(
            HcRipRisk(
                risk_id="vaal_limbs_lost_on_death",
                severity="medium",
                title=_loc(
                    f"{vaal_limb_audit.limb_count} Vaal Prosthetic Limb(s) Lost on Death"
                    f"{impact_en}",
                    f"{vaal_limb_audit.limb_count} 件瓦尔义肢死亡后将永久损毁{impact_zh}",
                ),
                summary=_loc(
                    f"Equipped Vaal Incursion limbs ({limbs_str}) are permanently destroyed "
                    f"upon death in PoE2{impact_en}.",
                    f"当前装备的瓦尔穿越义肢（{limbs_str}）在 PoE2 中死亡后会永久消失"
                    f"{impact_zh}，请勿将关键阈值完全依赖义肢。",
                ),
                metric_value=float(vaal_limb_audit.limb_count),
                threshold_value=0.0,
                mitigation=_loc(
                    "Do not rely on Vaal limbs for mandatory resist/attribute caps, and keep "
                    "backup Temple limb replacements before Pinnacle attempts.",
                    "避免用瓦尔义肢凑关键抗性或属性门槛，挑战巅峰首领前预留替代方案。",
                ),
            )
        )

    significant_es = sust_stats.energy_shield >= 400.0
    if (
        not has_ci
        and significant_es
        and (
            sust_stats.energy_shield > sust_stats.life_unreserved
            or sust_stats.life_unreserved < 2000.0
        )
    ):
        sev: Literal["critical", "high"] = (
            "critical"
            if (
                sust_stats.life_unreserved < 1600.0
                or sust_stats.energy_shield >= 2.0 * max(sust_stats.life_unreserved, 1.0)
            )
            else "high"
        )
        charm_status = []
        charm_status_zh = []
        if oasis:
            charm_status.append("Oasis disables Charms")
            charm_status_zh.append("绿洲禁用护符")
        elif pragmatism is not None:
            charm_status.append("Pragmatism disables active Charm triggers in 1.0")
            charm_status_zh.append("1.0 实用主义胸甲禁用主动护符触发")
        else:
            if not has_bleed_charm:
                charm_status.append("no Staunching Charm")
                charm_status_zh.append("缺少止血护符")
            if not has_poison_charm:
                charm_status.append("no Antidote Charm")
                charm_status_zh.append("缺少解毒护符")
                if "Amethyst Charm" in charms:
                    charm_status.append(
                        "Amethyst grants Chaos Resistance after a Chaos Hit. "
                        "Antidote grants Poison immunity"
                    )
                    charm_status_zh.append("紫晶护符仅在受到混沌击中后提供混沌抗性，无法免疫中毒")
        charm_note = f" ({', '.join(charm_status)})" if charm_status else " (Belt Charms present)"
        charm_note_zh = (
            f"（{'、'.join(charm_status_zh)}）" if charm_status_zh else "（已装备腰带护符）"
        )
        risks.append(
            HcRipRisk(
                risk_id="bleed_poison_es_bypass",
                severity=sev,
                title=_loc(
                    f"Bleed & Poison Bypass {sust_stats.energy_shield:,.0f} ES -> "
                    f"{sust_stats.life_unreserved:,.0f} Life",
                    f"流血与中毒绕过 {sust_stats.energy_shield:,.0f} 护盾直击 "
                    f"{sust_stats.life_unreserved:,.0f} 生命",
                ),
                summary=_loc(
                    f"In PoE2, BOTH Bleeding AND Poison completely bypass Energy Shield "
                    f"({sust_stats.energy_shield:,.0f} ES) and drain your "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life pool directly without "
                    f"Chaos Inoculation{charm_note}.",
                    "在 PoE2 中，流血与中毒均会完全绕过能量护盾"
                    f"（{sust_stats.energy_shield:,.0f}），直接扣除你的 "
                    f"{sust_stats.life_unreserved:,.0f} 未保留生命{charm_note_zh}。",
                ),
                metric_value=round(sust_stats.life_unreserved, 1),
                threshold_value=2000.0,
                mitigation=_loc(
                    "Allocate Chaos Inoculation (immune to BOTH Chaos Damage AND Bleeding) or "
                    "stack >= 2,200 unreserved Life, 75% Chaos Res and Bleed/Poison immunity.",
                    "点出异灵之体（同时免疫混沌伤害与流血），或堆高未保留生命（>=2,200）、"
                    "75% 混沌抗性并补足流血和中毒免疫。",
                ),
            )
        )

    if not has_ci and "Chaos" not in unknown_resists:
        if significant_es and (
            sust_stats.chaos_resist < 75.0 or sust_stats.chaos_max_hit < 12000.0
        ):
            c_sev: Literal["critical", "high"] = (
                "critical"
                if (sust_stats.chaos_max_hit < 7500.0 or sust_stats.chaos_resist < 30.0)
                else "high"
            )
            risks.append(
                HcRipRisk(
                    risk_id="chaos_2x_es_vulnerability",
                    severity=c_sev,
                    title=_loc(
                        f"Chaos Hits Deal 2x ES Damage (Chaos Max Hit "
                        f"{sust_stats.chaos_max_hit:,.0f} @ {sust_stats.chaos_resist:.0f}% Res)",
                        "混沌击中对护盾造成双倍损耗（混沌最大承伤 "
                        f"{sust_stats.chaos_max_hit:,.0f}，"
                        f"混沌抗性 {sust_stats.chaos_resist:.0f}%）",
                    ),
                    summary=_loc(
                        "In PoE2, Chaos damage removes 2x Energy Shield (200% to ES). "
                        f"At {sust_stats.chaos_resist:.0f}% Chaos Res, Chaos Max Hit is "
                        f"{sust_stats.chaos_max_hit:,.0f} (effective raw pool vs Chaos = "
                        f"{sust_stats.life_unreserved + sust_stats.energy_shield * 0.5:,.0f}).",
                        "在 PoE2 中，混沌伤害对能量护盾造成 200% 双倍扣除。"
                        f"当前混沌抗性 {sust_stats.chaos_resist:.0f}%，单次混沌最大承伤为 "
                        f"{sust_stats.chaos_max_hit:,.0f}（等效混沌血池 "
                        f"{sust_stats.life_unreserved + sust_stats.energy_shield * 0.5:,.0f}）。",
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=12000.0,
                    mitigation=_loc(
                        "Cap Chaos Resistance to 75% (Amethyst Ring / Soul Core of Tacati / "
                        "suffixes) or pivot to Chaos Inoculation.",
                        "通过紫晶戒指、塔卡提灵魂核心或装备后缀补满 75% 混沌抗性，或转异灵之体。",
                    ),
                )
            )
        elif sust_stats.level >= 75 and (
            sust_stats.chaos_resist < 50.0 or sust_stats.chaos_max_hit < 8000.0
        ):
            risks.append(
                HcRipRisk(
                    risk_id="low_chaos_mitigation",
                    severity="high" if sust_stats.chaos_resist < 20.0 else "medium",
                    title=_loc(
                        f"Low Chaos Mitigation (Chaos Max Hit {sust_stats.chaos_max_hit:,.0f}, "
                        f"{sust_stats.chaos_resist:.0f}% Chaos Res)",
                        f"混沌减伤偏低（混沌最大承伤 {sust_stats.chaos_max_hit:,.0f}，"
                        f"混沌抗性 {sust_stats.chaos_resist:.0f}%）",
                    ),
                    summary=_loc(
                        f"Chaos Resistance is {sust_stats.chaos_resist:.0f}% with a "
                        f"{sust_stats.chaos_max_hit:,.0f} Chaos Max Hit vs Xesht/Breach/Ritual.",
                        f"当前混沌抗性 {sust_stats.chaos_resist:.0f}%，单次混沌最大承伤 "
                        f"{sust_stats.chaos_max_hit:,.0f}，裂隙/祭坛/巅峰首领战风险偏高。",
                    ),
                    metric_value=round(sust_stats.chaos_max_hit, 1),
                    threshold_value=10000.0,
                    mitigation=_loc(
                        "Raise Chaos Resistance toward 75% via Amethyst Rings and Runes.",
                        "通过紫晶戒指与灵魂核心将混沌抗性提升至接近 75%。",
                    ),
                )
            )

    if sust_stats.level >= 75 and sust_stats.phys_max_hit < SLAM_MAX_HIT_TARGET:
        p_sev: Literal["critical", "high"] = (
            "critical" if sust_stats.phys_max_hit < 8000.0 else "high"
        )
        risks.append(
            HcRipRisk(
                risk_id="low_pinnacle_phys_max_hit",
                severity=p_sev,
                title=_loc(
                    f"Pinnacle Physical Slam One-Shot Risk "
                    f"(Phys Max Hit {sust_stats.phys_max_hit:,.0f})",
                    f"巅峰首领物理重击猝死风险（物理最大承伤 {sust_stats.phys_max_hit:,.0f}）",
                ),
                summary=_loc(
                    f"Sustainable Physical Max Hit Taken is {sust_stats.phys_max_hit:,.0f} "
                    f"(< 12,000 HC Arbiter/Xesht slam benchmark; Armour={sust_stats.armour:,.0f}, "
                    f"Deflect={sust_stats.deflect_chance:.0f}%, "
                    f"Block={sust_stats.effective_block_chance:.0f}%).",
                    f"可持续物理单次最大承伤为 {sust_stats.phys_max_hit:,.0f}"
                    f"（低于 12,000 巅峰重击安全线；护甲={sust_stats.armour:,.0f}，"
                    f"偏斜={sust_stats.deflect_chance:.0f}%，"
                    f"格挡={sust_stats.effective_block_chance:.0f}%）。",
                ),
                metric_value=round(sust_stats.phys_max_hit, 1),
                threshold_value=SLAM_MAX_HIT_TARGET,
                mitigation=_loc(
                    "Increase Life, ES, Armour or Physical Taken as Elemental. Deflection "
                    "and Block are probabilistic and cannot guarantee a larger Max Hit.",
                    "提高生命、护盾、护甲或物理转元素承受。偏斜与格挡有概率失效，无法保证提高最大承伤。",
                ),
            )
        )

    other_spirit = (
        alternate_stats.spirit_unreserved
        if alternate_stats and alternate_stats.spirit_calculated
        else None
    )
    if (
        sust_stats.spirit_calculated
        and sust_stats.spirit_unreserved < 0
        and (other_spirit is None or other_spirit < 0)
    ):
        risks.append(
            HcRipRisk(
                risk_id="negative_spirit_reservation",
                severity="critical" if other_spirit is not None else "medium",
                title=_loc(
                    f"Over-reserved Spirit on Weapon Set {sust_stats.weapon_set}",
                    f"武器组 {sust_stats.weapon_set} 精魂超额保留",
                ),
                summary=_loc(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), {_spirit_reading(sust_stats)}.",
                    f"技能组 #{sust_stats.calculated_skill_group}（{sust_stats.main_skill}）"
                    f"精魂总量 {sust_stats.spirit_total}，保留 {sust_stats.spirit_reserved}，"
                    f"剩余 {sust_stats.spirit_unreserved:+d}。",
                ),
                metric_value=float(sust_stats.spirit_unreserved),
                threshold_value=0.0,
                mitigation=_loc(
                    "Check the active weapon set and its enabled reservations against the game.",
                    "核对当前武器组实际开启的精魂保留技能，或关闭多余光环/调整武器组分配。",
                ),
            )
        )

    if not sust_stats.attributes_met:
        deficits = []
        deficits_zh = []
        if sust_stats.str_total < sust_stats.req_str:
            deficits.append(f"Str {sust_stats.str_total}/{sust_stats.req_str}")
            deficits_zh.append(f"力量 {sust_stats.str_total}/{sust_stats.req_str}")
        if sust_stats.dex_total < sust_stats.req_dex:
            deficits.append(f"Dex {sust_stats.dex_total}/{sust_stats.req_dex}")
            deficits_zh.append(f"敏捷 {sust_stats.dex_total}/{sust_stats.req_dex}")
        if sust_stats.int_total < sust_stats.req_int:
            deficits.append(f"Int {sust_stats.int_total}/{sust_stats.req_int}")
            deficits_zh.append(f"智慧 {sust_stats.int_total}/{sust_stats.req_int}")
        risks.append(
            HcRipRisk(
                risk_id="unmet_attribute_requirements",
                severity="critical",
                title=_loc(
                    f"Unmet Attribute Requirements ({', '.join(deficits)})",
                    f"属性需求未满足（{'、'.join(deficits_zh)}）",
                ),
                summary=_loc(
                    f"Character attributes ({', '.join(deficits)}) do not meet equipped gear or "
                    "gem requirements (watch Giant's Blood 3x martial weapon requirement!).",
                    f"角色当前属性（{'、'.join(deficits_zh)}）未达到装备或宝石要求，会导致装备或技能失效。",
                ),
                mitigation=_loc(
                    "Switch travel attribute passives (+5 Str/Dex/Int) or add attributes on gear.",
                    "切换天赋过路属性点（+5 力量/敏捷/智慧）或在装备/符文补充属性。",
                ),
            )
        )

    if not sust_stats.mana_payable and sust_stats.mana_cost > 0:
        risks.append(
            HcRipRisk(
                risk_id="unpayable_mana_cost",
                severity="critical",
                title=_loc(
                    f"Main Skill Mana Cost ({sust_stats.mana_cost:.0f}) Exceeds Unreserved Pool "
                    f"({sust_stats.mana_unreserved:.0f})",
                    f"主技能魔力消耗（{sust_stats.mana_cost:.0f}）超过可用魔力"
                    f"（{sust_stats.mana_unreserved:.0f}）",
                ),
                summary=_loc(
                    "Main skill upfront Mana cost exceeds available unreserved Mana.",
                    "主技能单次施放耗蓝高于未保留魔力上限，无法正常释放。",
                ),
                metric_value=round(sust_stats.mana_unreserved, 1),
                threshold_value=round(sust_stats.mana_cost, 1),
                mitigation=_loc(
                    "Increase Maximum Mana, reduce gem level, or socket Inspiration / Cost mods.",
                    "提升最大魔力、降低技能等级或镶嵌启迪/降耗辅助。",
                ),
            )
        )
    elif not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > max(
        sust_stats.mana_regen * 1.35, 25.0
    ):
        risks.append(
            HcRipRisk(
                risk_id="mana_sustain_deficit",
                severity="medium",
                title=_loc(
                    f"Net Mana Deficit ({sust_stats.mana_net_sustain:+.1f} Mana/s: "
                    f"{sust_stats.mana_regen:.1f} regen vs "
                    f"{sust_stats.mana_per_second_cost:.1f}/s)",
                    f"持续回蓝不足（{sust_stats.mana_net_sustain:+.1f} 魔力/秒："
                    f"回复 {sust_stats.mana_regen:.1f} vs 消耗 "
                    f"{sust_stats.mana_per_second_cost:.1f}/秒）",
                ),
                summary=_loc(
                    "Continuous Pinnacle boss casting outpaces passive Mana regeneration, "
                    "requiring Mana Flask charges, Mana Remnants, or Mana Leech.",
                    "持续输出耗蓝快于自然回蓝，需依赖魔力药剂、魔力残片或魔力偷取维持。",
                ),
                metric_value=round(sust_stats.mana_regen, 1),
                threshold_value=round(sust_stats.mana_per_second_cost, 1),
                mitigation=_loc(
                    "Add Mana Regeneration Rate, Mana on Hit/Kill, Inspiration, or Mana Flasks.",
                    "补充魔力回复速度、击中/击杀回蓝、启迪或高回复魔力药剂。",
                ),
            )
        )

    overcap_block = float(raw.get("BlockChanceOverCap") or 0.0)
    if overcap_block >= 5.0 and sust_stats.block_chance_max <= 50.0:
        risks.append(
            HcRipRisk(
                risk_id="passive_block_overcap",
                severity="info",
                title=_loc(
                    f"Passive Block Overcapped Above 50% Base Cap (+{overcap_block:.0f}% wasted)",
                    f"格挡几率超出 50% 基础上限（溢出 +{overcap_block:.0f}%）",
                ),
                summary=_loc(
                    f"PoE2 base maximum Passive Block is 50% (not PoE1's 75%); "
                    f"+{overcap_block:.0f}% Block investment is currently capped out.",
                    "PoE2 基础格挡上限为 50%（非一代 75%），"
                    f"当前多投入的 +{overcap_block:.0f}% 格挡已溢出。",
                ),
                metric_value=round(sust_stats.block_chance + overcap_block, 1),
                threshold_value=sust_stats.block_chance_max,
                mitigation=_loc(
                    "Refund excess Block passives for Life/ES or add +% to maximum Block chance.",
                    "可洗出多余格挡天赋转投生命/护盾，或补充最大格挡上限词缀。",
                ),
            )
        )

    if not has_ci and sust_stats.life_unreserved > 0.0:
        cb_cap = round(max(0.0, sust_stats.life) * 0.50, 1)
        cb_sev: Literal["high", "medium"] = (
            "high"
            if (sust_stats.life_unreserved < 2200.0 and sust_stats.life_regen < 30.0)
            else "medium"
        )
        risks.append(
            HcRipRisk(
                risk_id="corrupted_blood_1_0_burst_doubler",
                severity=cb_sev,
                title=_loc(
                    f"1.0: Corrupted Blood 2x Stored Burst Risk "
                    f"(Cap {cb_cap:,.0f} CB / 50% Max Life)",
                    f"1.0：腐化之血双倍爆发风险"
                    f"（上限 {cb_cap:,.0f} / 50% 最大生命）",
                ),
                summary=_loc(
                    f"In 1.0, Corrupted Blood is reworked from DoT into a flat stored debuff "
                    f"(up to {cb_cap:,.0f} = 50% Max Life): any non-inflicting Life loss "
                    f"(hits or DoT ticks) consumes equal CB to DOUBLE that Life loss "
                    "(excess above stored CB is not doubled; PoB2 does not natively model "
                    "this 2x burst). Overflowing Life Recovery cleanses stored CB. "
                    f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    f"1.0 将腐化之血重做为最高储存 {cb_cap:,.0f}（50% 最大生命）的"
                    "固定储存减益：后续非施加来源的生命损失（击中或持续伤害跳字）会消耗等量"
                    "腐化之血使掉血翻倍（超出储存量部分不翻倍；PoB2 未原生建模）。"
                    f"溢出的生命回复可安全清除腐化之血。{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=round(sust_stats.life_regen, 1),
                threshold_value=30.0,
                mitigation=_loc(
                    "Maintain overflowing Life recovery (Life Regen, Leech, or Life Flask) "
                    "to cleanse stored CB before taking follow-up hits.",
                    "保持溢出生命回复（自然回血/偷取/生命药剂）及时清除层数，并注意躲避后续重击。",
                ),
            )
        )
    has_cowards_legacy = any(
        isinstance(it, Mapping)
        and "coward's legacy"
        in f"{it.get('name') or ''} {it.get('title') or ''} {it.get('baseName') or ''}".lower()
        for it in (items or ())
    )
    has_crit_immune_gear = (
        brass_dome is not None
        or any(
            isinstance(it, Mapping)
            and "take no extra damage from critical" in str(it.get("raw") or "").lower()
            for it in (items or ())
        )
        or float(raw.get("CritExtraDamageTaken") or 0.0) <= -100.0
    )
    if any(ks.strip().lower() == "pain attunement" for ks in sust_stats.keystones) and (
        not has_crit_immune_gear
    ):
        risks.append(
            HcRipRisk(
                risk_id="pain_attunement_1_0_enemy_crit_bonus",
                severity="high",
                title=_loc(
                    "1.0 Pain Attunement: Enemies Deal +50% More Critical Damage Bonus",
                    "1.0 苦痛灵曲高危：敌人对你造成 +50% 总增暴击伤害加成",
                ),
                summary=_loc(
                    "1.0 reworks Pain Attunement to grant '20% more Damage for 8s when Hit "
                    "on Low Life' at the cost of 'Hits against you have 50% more Critical "
                    "Damage Bonus' — severe HC one-shot hazard without Crit immunity. "
                    f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    "1.0 重做苦痛灵曲：濒血受击后 8 秒总增 20% 伤害，代价是敌人对你的击中拥有 "
                    "50% 总增暴击伤害加成——在专家模式若无免疫暴击额外伤害极易暴毙。"
                    f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=50.0,
                threshold_value=0.0,
                mitigation=_loc(
                    "Equip The Brass Dome or stack 'reduced Extra Damage taken from Critical "
                    "Hits', or unallocate Pain Attunement in Hardcore.",
                    "穿戴黄铜穹顶或堆叠降低承受暴击额外伤害，或在专家模式洗掉苦痛灵曲。",
                ),
            )
        )
        if has_cowards_legacy:
            risks.append(
                HcRipRisk(
                    risk_id="cowards_legacy_pain_attunement_crit_rip",
                    severity="critical",
                    title=_loc(
                        "1.0 HC Rip Trap: Coward's Legacy + Pain Attunement Without Crit Immunity",
                        "1.0 专家模式致命陷阱：懦夫之遗 + 苦痛灵曲且缺少暴击免疫",
                    ),
                    summary=_loc(
                        "Coward's Legacy forces permanent Low Life + self-Despair (-Chaos Res) "
                        "while reworked 1.0 Pain Attunement gives enemy hits +50% more Critical "
                        "Damage Bonus — extreme HC one-shot risk without full Crit Immunity. "
                        f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                        "懦夫之遗强制常驻濒血并自挂绝望（扣减混抗），叠加 1.0 苦痛灵曲让敌人对你"
                        "暴击伤害总增 50%——缺少暴击免疫时在专家模式极易被一击秒杀。"
                        f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                    ),
                    metric_value=50.0,
                    threshold_value=0.0,
                    mitigation=_loc(
                        "Add Crit Immunity (The Brass Dome, Gemling Red Gem Studded, or Smith of "
                        "Kitava) before pairing Coward's Legacy with Pain Attunement, or drop one.",
                        "搭配懦夫之遗与苦痛灵曲前必须补齐暴击免疫（黄铜穹顶/古灵红辅/奇塔弗工匠），"
                        "或移除其中之一。",
                    ),
                )
            )
    beidat_alloc = {
        nm.strip().lower()
        for nm in (*sust_stats.ascendancy_notables, *sust_stats.notables)
        if nm.strip().lower() in ("beidat's gaze", "beidat's hand", "beidat's will")
    }
    if len(beidat_alloc) >= 3:
        risks.append(
            HcRipRisk(
                risk_id="infernalist_triple_beidat_99_lethal",
                severity="critical",
                title=_loc(
                    "1.0 Lethal Trap: Infernalist 3x Beidat Reserves 99% of Maximum Life",
                    "1.0 致命陷阱：狱火师三连贝达特保留 99% 最大生命（仅剩 1% 血量）",
                ),
                summary=_loc(
                    "Beidat's Gaze, Hand, and Will each reserve 33% of Maximum Life in 1.0 "
                    "(was 25%), so taking all 3 leaves only 1% unreserved Life — instant death "
                    "to Bleed, Poison, or any ES-bypassing damage. "
                    f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    "1.0 贝达特凝视/之手/意志各保留 33% 最大生命（原 25%），三连合计保留 99% 生命"
                    "仅剩 1% 血量——任意流血、中毒或穿透护盾的伤害均会瞬杀。"
                    f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=99.0,
                threshold_value=66.0,
                mitigation=_loc(
                    "Unallocate 1 Beidat node (2 nodes = 66% reserved -> 34% unreserved Life, "
                    "cleanly enabling permanent Auto-Low-Life <=35%).",
                    "洗掉 1 个贝达特节点（2 节点保留 66% -> 剩余 34% 生命，可安全常驻濒血）。",
                ),
            )
        )
    if pragmatism is not None and not oasis:
        risks.append(
            HcRipRisk(
                risk_id="pragmatism_1_0_passive_charms",
                severity="medium",
                title=_loc(
                    f"1.0 Pragmatism Passive Charms ({len(charms)}/6 — Cannot Trigger)",
                    f"1.0 实用主义胸甲常驻护符模式（已装配 {len(charms)}/6 槽，无法主动触发）",
                ),
                summary=_loc(
                    "1.0 reworks Pragmatism (+17% Chaos Res, +1–3 Charm Slots): equipped "
                    "Charms CANNOT be used/triggered actively and instead grant passive "
                    "Wildwood Empowerment bonuses — do not rely on Staunching/Thawing/Antidote "
                    "Charms for reactive ailment cleansing. "
                    f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    "1.0 重做实用主义胸甲（+17% 混抗、+1–3 护符槽）：装备的护符无法主动触发，"
                    "改为提供常驻林地赋能增益——不可再依赖护符被动解流血/解冻/解毒。"
                    f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=float(len(charms)),
                threshold_value=6.0,
                mitigation=_loc(
                    "Fill all available Charm slots (up to 6) for Wildwood Empowerment value "
                    "and solve Bleed/Freeze/Poison via flasks, tree, or CI.",
                    "尽量填满全部护符槽（上限 6 槽）吃满林地赋能，"
                    "并改用药剂/天赋/CI 解决流血冰冻中毒。",
                ),
            )
        )
    elif not oasis and len(charms) <= 3:
        if not is_pre_1_0_tree:
            overlay_charm_en = ""
            overlay_charm_zh = ""
        elif overlay_active:
            overlay_charm_en = " (Lua patch_1_0_overlay lifts PoB2's Charm cap to 6.)"
            overlay_charm_zh = "（Lua patch_1_0_overlay 已将 PoB2 护符上限提升至 6 槽。）"
        else:
            overlay_charm_en = " (pre-1.0 PoB2 caps at 3 without patch_1_0_overlay.)"
            overlay_charm_zh = "（未启用 patch_1_0_overlay 时旧版 PoB2 仍按 3 槽封顶。）"
        risks.append(
            HcRipRisk(
                risk_id="charm_slots_1_0_capacity",
                severity="info",
                title=_loc(
                    f"1.0: {len(charms)}/6 Charm Slots Equipped "
                    "(Belt +1–2 Implicit / Rune of Liberation)",
                    f"1.0：已装配 {len(charms)}/6 护符槽"
                    "（腰带基底 +1–2 / 解放符文）",
                ),
                summary=_loc(
                    f"1.0 raises max Charm Slots from 3 -> 6{overlay_charm_en} Belt "
                    "implicits drop +1–3 -> +1–2 Charm Slots and Rune of Liberation "
                    "(renamed from Rune of Acrobatics) requires a Weapon socket for +1 Charm "
                    f"Slot. [{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    f"1.0 护符上限由 3 提升至 6 槽{overlay_charm_zh}"
                    "但腰带基底由 +1–3 降至 +1–2 槽，"
                    "解放符文（Rune of Liberation）需占用武器孔提供 +1 护符槽。"
                    f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=float(len(charms)),
                threshold_value=6.0,
                mitigation=_loc(
                    "Budget defensive Charms (Staunching, Antidote, Thawing) across Belt "
                    "affixes, passives, or Weapon Rune of Liberation sockets for 1.0 HC.",
                    "在 1.0 专家模式下综合腰带词缀、天赋与武器解放符文规划止血/解毒/解冻护符。",
                ),
            )
        )
    ward_val = float(raw.get("Ward") or 0.0)
    sorcery_aegis_val = max(
        float(raw.get("sharedElementalAegis") or 0.0),
        float(raw.get("sharedAegis") or 0.0),
    )
    asc_wh_low = str(sust_stats.ascendancy_name or "").strip().lower()
    has_sorcery_ward = (
        any(
            "sorcery ward" in n.lower() or "obsessive rituals" in n.lower()
            for n in sust_stats.ascendancy_notables
        )
        or any("sorcery ward" in s.lower() for s in sust_stats.active_skills)
        or (
            sorcery_aegis_val > 0.0
            and ("witchhunter" in asc_wh_low or "witch hunter" in asc_wh_low)
        )
    )
    has_olroth = any(
        isinstance(it, Mapping)
        and "olroth's resolve" in f"{it.get('name') or ''} {it.get('title') or ''}".lower()
        for it in (items or ())
    )
    if ward_val > 0.0 or has_sorcery_ward or has_olroth:
        sw_note_en = (
            " Separately, Witch Hunter Sorcery Ward is an Elemental Barrier (Aegis, "
            "sharedElementalAegis — distinct from Runic Ward) whose maximum barrier is slashed "
            "from 32,000 -> 5,000 (-84%) in 1.0."
            if has_sorcery_ward
            else ""
        )
        sw_note_zh = (
            " 另外，猎巫人「法术结界」属于元素屏障（Aegis / sharedElementalAegis，不同于符文护卫 "
            "Runic Ward），其最大屏障上限在 1.0 单独由 32,000 砍至 5,000（-84%）。"
            if has_sorcery_ward
            else ""
        )
        risks.append(
            HcRipRisk(
                risk_id="sekhemas_ward_honour_1_0",
                severity="high" if has_sorcery_ward else "medium",
                title=_loc(
                    "1.0 Sekhemas Rule: Damage to Ward (Runic Ward) Causes Honour Loss",
                    "1.0 丝克玛试炼改动：符文护卫（Ward）承伤现会扣除荣誉",
                ),
                summary=_loc(
                    "In 1.0, official patch notes specify that damage dealt to Ward (Runic Ward) "
                    f"now causes Honour loss in Trial of the Sekhemas.{sw_note_en} "
                    f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                    "1.0 官方补丁明确说明，在丝克玛试炼中对护卫（Ward / 符文护卫）造成的伤害"
                    f"现会导致荣誉值损失。{sw_note_zh}{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
                ),
                metric_value=round(
                    sorcery_aegis_val
                    if (has_sorcery_ward and sorcery_aegis_val > 0.0)
                    else ward_val,
                    1,
                ),
                threshold_value=5000.0 if has_sorcery_ward else 0.0,
                mitigation=_loc(
                    "Do not face-tank Zarokh or gauntlet traps with Runic Ward (causes Honour "
                    "loss) or capped 5,000 Sorcery Ward in 1.0 Sekhemas — stack Honour "
                    "Resistance (75%) and dodge hits.",
                    "1.0 丝克玛试炼切勿依赖符文护卫（会扣荣誉）或 5,000 封顶的法术结界"
                    "硬吃陷阱与扎罗克技能，务必堆满 75% 荣誉抗性并主动躲避。",
                ),
            )
        )

    pinnacle_ready = not unknown_resists and not any(
        r.severity in ("critical", "high") for r in risks
    )
    return risks, pinnacle_ready, charms


_MOBILITY_SKILL_TOKENS: tuple[str, ...] = (
    "blink",
    "sand blink",
    "leap slam",
    "shield charge",
    "whirling slash",
    "whirling blades",
    "rending dash",
    "engage",
    "shadow assault",
    "disengage",
    "escape shot",
    "rhoa mount",
    "lightning warp",
    "thunderous leap",
    "stampede",
    "vaulting impact",
    "pounce",
    "flicker strike",
    "shattering palm",
)


def _dedup_preserve(entries: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(e for e in entries if e))


def _has_mobility_skill(sust_stats: BuildStats) -> bool:
    for sk in sust_stats.active_skills:
        low = sk.strip().lower()
        if any(tok in low for tok in _MOBILITY_SKILL_TOKENS):
            return True
    return False


def _has_crit_mitigation(
    sust_stats: BuildStats,
    raw_pob_stats: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]] | None,
) -> bool:
    if _find_brass_dome(items) is not None:
        return True
    crit_red = float(raw_pob_stats.get("CritExtraDamageReduction") or 0.0)
    if crit_red >= 50.0:
        return True
    raw_taken = raw_pob_stats.get("SelfCritExtraDamageTaken")
    if isinstance(raw_taken, (int, float)) and float(raw_taken) <= 50.0:
        return True
    for it in items or ():
        if not isinstance(it, Mapping):
            continue
        raw_txt = str(it.get("raw") or "").lower()
        if "no extra damage from critical" in raw_txt or (
            "reduced extra damage from critical" in raw_txt
        ):
            return True
    for node_nm in (*sust_stats.keystones, *sust_stats.notables, *sust_stats.ascendancy_notables):
        low = node_nm.lower()
        if "no extra damage from critical" in low or "crit immune" in low:
            return True
    return False


def evaluate_trial_readiness(
    sust_stats: BuildStats,
    *,
    raw_pob_stats: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    unknown_resists: Set[str] = frozenset(),
    lang: str | None = None,
) -> TrialReadinessReport:
    """Evaluate build-aware readiness for Trial of the Sekhemas (Zarokh) & Trial of Chaos."""
    raw = raw_pob_stats or {}
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

    has_ci = (
        ("Chaos Inoculation" in sust_stats.keystones)
        or bool(raw.get("ChaosInoculation"))
        or (sust_stats.life == 1.0 and sust_stats.chaos_resist >= 100.0)
    )
    honour_pool_proxy = round(max(0.0, sust_stats.life + sust_stats.energy_shield), 1)
    ms_mod = sust_stats.movement_speed_mod
    movement_speed_pct = round((ms_mod - 1.0) * 100.0, 1) if ms_mod > 0.0 else 0.0
    has_mobility = _has_mobility_skill(sust_stats)
    ele_max_hit = round(
        min(sust_stats.fire_max_hit, sust_stats.cold_max_hit, sust_stats.lightning_max_hit), 1
    )
    phys_max_hit = round(sust_stats.phys_max_hit, 1)
    chaos_max_hit = round(sust_stats.chaos_max_hit, 1)
    has_crit_mit = _has_crit_mitigation(sust_stats, raw, items)

    es_dominant = has_ci or (
        sust_stats.energy_shield >= 1000.0
        and (
            sust_stats.energy_shield > sust_stats.life
            or sust_stats.energy_shield > sust_stats.life_unreserved
        )
    )
    evasion_reliant = (
        sust_stats.evasion >= 3000.0
        or sust_stats.evade_chance >= 25.0
        or sust_stats.deflect_chance >= 30.0
    )
    armour_reliant = (
        sust_stats.armour >= 3000.0 or sust_stats.physical_damage_reduction >= 25.0
    )

    if has_ci:
        primary_defense: Literal[
            "es_ci", "es_hybrid", "evasion", "armour", "life_pool"
        ] = "es_ci"
    elif es_dominant:
        primary_defense = "es_hybrid"
    elif evasion_reliant and sust_stats.evasion >= sust_stats.armour:
        primary_defense = "evasion"
    elif armour_reliant:
        primary_defense = "armour"
    else:
        primary_defense = "life_pool"

    sek_risks: list[HcRipRisk] = []
    sek_baseline_risks: list[HcRipRisk] = []
    sek_avoid: list[str] = []
    sek_boons: list[str] = []

    if es_dominant:
        sek_avoid.append(
            _loc(
                "You have no Energy Shield (INSTANT BRICK for CI/ES builds)",
                "你没有能量护盾（CI/护盾流直接废档）",
            )
        )
        sek_avoid.append(
            _loc(
                "Hungry Fangs (removes 5% Life/Mana/ES on hit)",
                "饥饿尖牙（每次击中移除 5% 生命/魔力/护盾）",
            )
        )
        es_sev: Literal["critical", "high"] = (
            "critical"
            if (has_ci or sust_stats.energy_shield >= 2.0 * max(sust_stats.life_unreserved, 1.0))
            else "high"
        )
        sek_risks.append(
            HcRipRisk(
                risk_id="sekhema_no_es_affliction",
                severity=es_sev,
                title=_loc(
                    "Instant-Brick Affliction: 'You have no Energy Shield' "
                    f"({sust_stats.energy_shield:,.0f} ES vs "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life)",
                    "致命折磨：「你没有能量护盾」"
                    f"（{sust_stats.energy_shield:,.0f} 护盾 vs "
                    f"{sust_stats.life_unreserved:,.0f} 未保留生命）",
                ),
                summary=_loc(
                    "This build relies primarily on Energy Shield "
                    f"({sust_stats.energy_shield:,.0f} ES"
                    f"{', Chaos Inoculation' if has_ci else ''}). Taking the Sekhema "
                    "Affliction 'You have no Energy Shield' (or rolling into it via "
                    "Deceptive Mirror / Unseen Path) removes your entire defense and Honour "
                    "buffer instantly.",
                    f"该构筑核心防御依赖能量护盾（{sust_stats.energy_shield:,.0f} 护盾"
                    f"{'，异灵之体' if has_ci else ''}）。一旦选到「你没有能量护盾」折磨"
                    "（或因欺诈之镜/未知路径随机踩中），护盾与荣誉池会瞬间归零导致直接失败。",
                ),
                metric_value=round(sust_stats.energy_shield, 1),
                threshold_value=round(sust_stats.life_unreserved, 1),
                mitigation=_loc(
                    "NEVER pick 'You have no Energy Shield', 'Deceptive Mirror', or 'Unseen Path'; "
                    "prioritize All-Seeing Eye / Ominous Gift to scout floor paths.",
                    "绝对不要拿「你没有能量护盾」、「欺诈之镜」或「未知路径」；"
                    "优先在商人处购买全视之眼/不祥之礼提前看清路线。",
                ),
            )
        )

    if evasion_reliant:
        sek_avoid.append(
            _loc(
                "You have no Evasion (loss of hit avoidance)",
                "你没有闪避值（无法闪避击中）",
            )
        )
        sek_risks.append(
            HcRipRisk(
                risk_id="sekhema_no_evasion_affliction",
                severity="high",
                title=_loc(
                    "Run-Ending Affliction: 'You have no Evasion' "
                    f"(Evasion {sust_stats.evasion:,.0f}, Evade {sust_stats.evade_chance:.0f}%, "
                    f"Deflect {sust_stats.deflect_chance:.0f}%)",
                    "致命折磨：「你没有闪避值」"
                    f"（闪避 {sust_stats.evasion:,.0f}，闪避率 {sust_stats.evade_chance:.0f}%，"
                    f"偏斜 {sust_stats.deflect_chance:.0f}%）",
                ),
                summary=_loc(
                    "Evasion avoids eligible Hits and Deflection can reduce Hit damage. "
                    "Losing Evasion increases Honour risk. Neither guarantees survival.",
                    "闪避可避开部分击中，偏斜有几率降低击中伤害。失去闪避会增加荣誉损失风险。",
                ),
                metric_value=round(sust_stats.evasion, 1),
                threshold_value=3000.0,
                mitigation=_loc(
                    "Never select 'You have no Evasion' or random-room afflictions; cap 75% "
                    "Honour Resistance on Relics before entering Floor 4.",
                    "严禁选择「你没有闪避值」或随机房间折磨；"
                    "进 4 层前务必用圣物堆满 75% 荣誉抗性。",
                ),
            )
        )

    if armour_reliant:
        sek_avoid.append(
            _loc(
                "You have no Armour (collapses Physical Honour mitigation)",
                "你没有护甲值（摧毁物理荣誉减伤）",
            )
        )
        sek_risks.append(
            HcRipRisk(
                risk_id="sekhema_no_armour_affliction",
                severity="high",
                title=_loc(
                    "Run-Ending Affliction: 'You have no Armour' "
                    f"(Armour {sust_stats.armour:,.0f})",
                    f"致命折磨：「你没有护甲值」（护甲 {sust_stats.armour:,.0f}）",
                ),
                summary=_loc(
                    "Armour is a core Physical mitigation layer for this build. Selecting "
                    "'You have no Armour' sharply amplifies physical Honour loss against Floor 4 "
                    "traps and Zarokh slams.",
                    "护甲是该构筑的核心物理减伤层。拿到「你没有护甲值」会大幅放大 "
                    "4 层陷阱与扎罗克物理重击的荣誉损耗。",
                ),
                metric_value=round(sust_stats.armour, 1),
                threshold_value=3000.0,
                mitigation=_loc(
                    "Never select 'You have no Armour' or Deceptive Mirror; cap 75% Honour "
                    "Resistance on Relics.",
                    "严禁选择「你没有护甲值」或欺诈之镜；圣物补满 75% 荣誉抗性。",
                ),
            )
        )

    if movement_speed_pct < 25.0:
        sek_avoid.insert(
            0,
            _loc(
                "Reduced Movement Speed (lethal during Zarokh Hourglass phase)",
                "降低移动速度（扎罗克沙漏阶段极度危险）",
            ),
        )
        sek_boons.append(
            _loc(
                "Hare Foot (+40% Movement Speed — trivializes Zarokh Hourglass)",
                "野兔之足（+40% 移动速度——轻松过扎罗克沙漏阶段）",
            )
        )
        if movement_speed_pct < 15.0 and not has_mobility:
            ms_sev: Literal["critical", "high", "medium"] = "critical"
        elif not has_mobility:
            ms_sev = "high"
        else:
            ms_sev = "medium"
        ms_mob_en = (
            ", no Blink/mobility skill" if not has_mobility else ", mobility skill present"
        )
        ms_risk = HcRipRisk(
            risk_id="sekhema_low_movement_speed",
            severity=ms_sev,
            title=_loc(
                f"Low Movement Speed for Zarokh Hourglass (+{movement_speed_pct:g}% MS"
                f"{ms_mob_en})",
                f"移速偏低，扎罗克沙漏阶段危险（+{movement_speed_pct:g}% 移速"
                f"{'，缺少闪现/位移技能' if not has_mobility else '，有位移技能'}）",
            ),
            summary=_loc(
                f"Effective Movement Speed is +{movement_speed_pct:g}% (< +25% Zarokh "
                "Time-Trap / Hourglass benchmark). Failing to collect all time-frozen "
                "Hourglass orbs triggers an unavoidable one-shot arena wipe.",
                f"当前有效移速为 +{movement_speed_pct:g}%（低于扎罗克时间陷阱/沙漏阶段建议的 "
                "+25% 移速线）。未能及时吃全沙漏球将触发无法规避的全屏秒杀。",
            ),
            metric_value=movement_speed_pct,
            threshold_value=25.0,
            mitigation=_loc(
                "Equip >= +25–30% Movement Speed boots, socket Blink on Weapon Swap, slot "
                "+Movement Speed Relics, or buy the 'Hare Foot' (+40% MS) Boon.",
                "更换 >= +25–30% 移速鞋、在副手武器组配置闪现（Blink）、使用移速圣物，"
                "或优先购买「野兔之足（+40% 移速）」赐福。",
            ),
        )
        sek_risks.append(ms_risk)
        sek_baseline_risks.append(ms_risk)
    elif not has_mobility and movement_speed_pct < 35.0:
        sek_boons.append(
            _loc(
                "Hare Foot (+40% Movement Speed — trivializes Zarokh Hourglass)",
                "野兔之足（+40% 移动速度——轻松过扎罗克沙漏阶段）",
            )
        )

    if honour_pool_proxy < 3500.0:
        hp_sev: Literal["high", "medium"] = "high" if honour_pool_proxy < 2500.0 else "medium"
        hp_risk = HcRipRisk(
            risk_id="sekhema_low_honour_pool",
            severity=hp_sev,
            title=_loc(
                f"Low Base Honour Pool Proxy ({honour_pool_proxy:,.0f} Life+ES < 3,500 target)",
                f"基础荣誉血池偏低（生命+护盾合计 {honour_pool_proxy:,.0f}，低于 3,500 参考线）",
            ),
            summary=_loc(
                f"Sekhema Maximum Honour scales directly from Life + Energy Shield "
                f"({sust_stats.life:,.0f} + {sust_stats.energy_shield:,.0f} = "
                f"{honour_pool_proxy:,.0f}). Below 3,500 leaves thin margin for Floor 4 "
                "gauntlets and Zarokh chip damage without high +% Maximum Honour Relics.",
                f"丝克玛最大荣誉值直接按生命 + 能量护盾缩放（{sust_stats.life:,.0f} + "
                f"{sust_stats.energy_shield:,.0f} = {honour_pool_proxy:,.0f}）。低于 3,500 "
                "在 4 层机关与扎罗克战中容错极低，必须搭配高额最大荣誉百分比圣物。",
            ),
            metric_value=honour_pool_proxy,
            threshold_value=3500.0,
            mitigation=_loc(
                "Cap 75% Honour Resistance and stack +% Increased Maximum Honour Relics "
                "(use `poe2 wiki relic plan --goal honour_cap`), and prioritize Fountain of Youth.",
                "用圣物堆满 75% 荣誉抗性并叠加最大荣誉百分比（运行 "
                "`poe2 wiki relic plan --goal honour_cap`），优先寻找恢复喷泉与荣誉赐福。",
            ),
        )
        sek_risks.append(hp_risk)
        sek_baseline_risks.append(hp_risk)
        sek_boons.append(
            _loc(
                "Sacred Water / Fountain of Youth (Honour sustain)",
                "圣水 / 青春之泉（荣誉续航）",
            )
        )

    if phys_max_hit < ZAROKH_PHYS_TARGET:
        sp_sev: Literal["critical", "high"] = "critical" if phys_max_hit < 4000.0 else "high"
        sp_risk = HcRipRisk(
            risk_id="sekhema_low_phys_max_hit",
            severity=sp_sev,
            title=_loc(
                f"Low Physical Burst Survival for Floor 4 / Zarokh ({phys_max_hit:,.0f} Max Hit)",
                f"4 层与扎罗克物理爆发承伤不足（物理最大承伤 {phys_max_hit:,.0f}）",
            ),
            summary=_loc(
                f"Physical Max Hit Taken is {phys_max_hit:,.0f} (< 6,000 Floor 4 burst safety "
                "line); unmitigated physical slams or traps can chunk both Honour and Life.",
                f"物理单次最大承伤仅 {phys_max_hit:,.0f}（低于 6,000 4 层安全线），"
                "一旦吃中物理重击或机关会瞬间打空荣誉甚至直接暴毙。",
            ),
            metric_value=phys_max_hit,
            threshold_value=ZAROKH_PHYS_TARGET,
            mitigation=_loc(
                "Raise Life/ES pool, add Physical Taken as Elemental, and cap "
                "75% Honour Resistance on Relics.",
                "提高生命/护盾池、补充物转元素，并用圣物堆满 75% 荣誉抗性。",
            ),
        )
        sek_risks.append(sp_risk)
        sek_baseline_risks.append(sp_risk)

    if ele_max_hit < 12000.0:
        se_sev: Literal["high", "medium"] = "high" if ele_max_hit < 8000.0 else "medium"
        se_risk = HcRipRisk(
            risk_id="sekhema_low_ele_max_hit",
            severity=se_sev,
            title=_loc(
                f"Thin Elemental Burst Survival for Zarokh ({ele_max_hit:,.0f} Ele Max Hit)",
                f"扎罗克元素爆发承伤偏薄（最低元素最大承伤 {ele_max_hit:,.0f}）",
            ),
            summary=_loc(
                f"Lowest Elemental Max Hit is {ele_max_hit:,.0f} (< 12,000 Zarokh elemental "
                "burst guideline).",
                f"三元素最低单次最大承伤为 {ele_max_hit:,.0f}"
                "（低于扎罗克元素爆发 12,000 建议线）。",
            ),
            metric_value=ele_max_hit,
            threshold_value=12000.0,
            mitigation=_loc(
                "Ensure 75% capped elemental resistances and raise raw Life/ES pool before "
                "Floor 4 Zarokh.",
                "确保三元素抗性满 75% 并提升基础生命/护盾总量后再挑战 4 层扎罗克。",
            ),
        )
        sek_risks.append(se_risk)
        sek_baseline_risks.append(se_risk)

    if sust_stats.life_regen < -0.5:
        sd_risk = HcRipRisk(
            risk_id="sekhema_negative_sustain",
            severity="medium",
            title=_loc(
                f"Net Life Degeneration During Gauntlets ({sust_stats.life_regen:+.2f} Life/s)",
                f"机关/长线房间存在持续扣血（{sust_stats.life_regen:+.2f} 生命/秒）",
            ),
            summary=_loc(
                f"Net Life Regeneration is {sust_stats.life_regen:+.2f}/s, draining Life "
                "during non-combat gauntlet traps and Zarokh transition phases.",
                f"当前净生命回复为 {sust_stats.life_regen:+.2f}/秒，"
                "在无怪机关房与扎罗克转阶段会持续失血。",
            ),
            metric_value=round(sust_stats.life_regen, 2),
            threshold_value=0.0,
            mitigation=_loc(
                "Disable/offset self-degen during Sekhema runs or bring high-uptime Life Flask "
                "recovery.",
                "丝克玛试炼期间建议关闭或抵消自伤扣血源，并备足高回复生命药剂。",
            ),
        )
        sek_risks.append(sd_risk)
        sek_baseline_risks.append(sd_risk)

    sek_avoid.extend(
        [
            _loc(
                "Reduced Movement Speed (lethal during Zarokh Hourglass phase)",
                "降低移动速度（扎罗克沙漏阶段极度危险）",
            ),
            _loc("You deal 50% less Damage", "你造成的伤害总降 50%"),
            _loc("Deceptive Mirror (randomizes room selection)", "欺诈之镜（随机化所选房间）"),
            _loc(
                "Unseen Path / Smoke (hides room types or afflictions)",
                "未知路径 / 迷雾（隐藏房间类型或折磨）",
            ),
            _loc("50% less Honour Restored", "荣誉恢复效果总降 50%"),
        ]
    )
    if not has_crit_mit:
        sek_avoid.append(
            _loc(
                "Monsters always deal Critical Hits",
                "怪物必定造成暴击",
            )
        )

    sek_boons.extend(
        [
            _loc(
                "Hare Foot (+40% Movement Speed — trivializes Zarokh Hourglass)",
                "野兔之足（+40% 移动速度——轻松过扎罗克沙漏阶段）",
            ),
            _loc(
                "Silver Tongue (50% reduced Merchant prices)",
                "巧舌如簧（商人价格降低 50%）",
            ),
            _loc(
                "All-Seeing Eye / Ominous Gift (reveals full floor map)",
                "全视之眼 / 不祥之礼（揭示整层地图）",
            ),
            _loc(
                "Moment of Peace (cannot take Damage in next room)",
                "片刻安宁（下个房间免疫伤害）",
            ),
            _loc("Ornate Dagger (+50% Damage)", "华丽匕首（+50% 伤害）"),
            _loc(
                "Sacred Water / Fountain of Youth (Honour sustain)",
                "圣水 / 青春之泉（荣誉续航）",
            ),
        ]
    )

    sek_base_crit = any(r.severity == "critical" for r in sek_baseline_risks)
    sek_base_high = sum(1 for r in sek_baseline_risks if r.severity == "high")
    if sek_base_crit or sek_base_high >= 2:
        sek_verdict: TrialVerdict = "high_risk"
    elif sek_baseline_risks or any(r.severity in ("critical", "high") for r in sek_risks):
        sek_verdict = "caution"
    else:
        sek_verdict = "ready"

    sek_verdict_zh = {"ready": "已就绪", "caution": "谨慎可打", "high_risk": "高风险"}[sek_verdict]
    sek_summary = _loc(
        f"Sekhema/Zarokh verdict: {sek_verdict} "
        f"(Honour proxy={honour_pool_proxy:,.0f}, MS=+{movement_speed_pct:g}%, "
        f"Phys={phys_max_hit:,.0f}, Ele={ele_max_hit:,.0f}, primary={primary_defense}; "
        f"{len(sek_risks)} risk flag(s)).",
        f"丝克玛/扎罗克评估：{sek_verdict_zh}"
        f"（基础荣誉池={honour_pool_proxy:,.0f}，移速=+{movement_speed_pct:g}%，"
        f"物理承伤={phys_max_hit:,.0f}，元素承伤={ele_max_hit:,.0f}，核心防御={primary_defense}；"
        f"共 {len(sek_risks)} 项风险）。",
    )

    sekhema_report = SekhemaZarokhReadiness(
        verdict=sek_verdict,
        primary_defense=primary_defense,
        honour_pool_proxy=honour_pool_proxy,
        movement_speed_pct=movement_speed_pct,
        has_mobility_skill=has_mobility,
        phys_max_hit=phys_max_hit,
        ele_max_hit=ele_max_hit,
        risk_flags=sek_risks,
        avoid_afflictions=_dedup_preserve(sek_avoid),
        recommended_boons=_dedup_preserve(sek_boons),
        summary=sek_summary,
    )

    chaos_risks: list[HcRipRisk] = []
    chaos_avoid: list[str] = []

    uncapped_ele = [
        (nm, val, val + miss)
        for nm, (val, miss) in _elemental_resistances(sust_stats).items()
        if miss > 0 and nm not in unknown_resists
    ]
    if uncapped_ele:
        en_uncap = ", ".join(f"{nm} {val:g}%/{cap:g}%" for nm, val, cap in uncapped_ele)
        zh_uncap = "、".join(
            f"{_ZH_ELEM_NAMES.get(nm, nm)} {val:g}%/{cap:g}%" for nm, val, cap in uncapped_ele
        )
        chaos_avoid.append(
            _loc(
                "Stormcaller Runes / Lightning Runes",
                "唤雷符文 / 闪电符文",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_uncapped_ele_res",
                severity="critical",
                title=_loc(
                    f"Uncapped Elemental Resistance for Trial of Chaos ({en_uncap})",
                    f"混沌试炼元素抗性未满上限（{zh_uncap}）",
                ),
                summary=_loc(
                    f"Elemental resistances are below cap ({en_uncap}); Trial of Chaos has no "
                    "Honour buffer and arena rune/projectile hits deal full elemental damage.",
                    f"当前元素抗性未满（{zh_uncap}），混沌试炼没有荣誉缓冲，场地符文与投射物会直接打出满额元素伤害。",
                ),
                mitigation=_loc(
                    "Cap all Elemental Resistances to 75% before entering a 10-room Ultimatum.",
                    "挑战 10 轮混沌试炼前务必补满三元素 75% 抗性。",
                ),
            )
        )

    if phys_max_hit < SLAM_MAX_HIT_TARGET:
        cp_sev: Literal["critical", "high"] = "critical" if phys_max_hit < 8000.0 else "high"
        chaos_avoid.append(
            _loc(
                "Escalating Damage Taken (+% increased damage taken per room)",
                "递增承伤（每轮叠加额外承受伤害）",
            )
        )
        chaos_avoid.append(
            _loc(
                "Lethal Rare Monsters (extra damage & crit on rares)",
                "致命稀有怪物（稀有怪高额增伤与暴击）",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_low_phys_max_hit",
                severity=cp_sev,
                title=_loc(
                    f"Trialmaster Physical Slam One-Shot Risk ({phys_max_hit:,.0f} < 12,000)",
                    f"试炼大师物理重击秒杀风险（物理最大承伤 {phys_max_hit:,.0f} < 12,000）",
                ),
                summary=_loc(
                    f"Physical Max Hit is {phys_max_hit:,.0f} (< 12,000 Trialmaster / 10-room "
                    "Ultimatum slam benchmark). Room 10 bosses and Trialmaster telegraphed "
                    "physical slams can one-shot through thin physical mitigation.",
                    f"物理最大承伤为 {phys_max_hit:,.0f}（低于 10 轮混沌试炼与试炼大师 12,000 "
                    "重击安全线），第 10 轮首领与试炼大师物理重击极易造成一击必杀。",
                ),
                metric_value=phys_max_hit,
                threshold_value=SLAM_MAX_HIT_TARGET,
                mitigation=_loc(
                    "Raise Life, ES, Armour or Physical Taken as Elemental to reach "
                    ">= 12,000 Phys Max Hit even on an unblocked, undeflected Hit.",
                    "提升生命/护盾池、护甲或物转元素，将物理最大承伤补足至 >= 12,000。",
                ),
            )
        )

    if not has_ci and "Chaos" not in unknown_resists:
        if sust_stats.chaos_resist < 50.0 or chaos_max_hit < 10000.0:
            cc_sev: Literal["critical", "high"] = (
                "critical"
                if (sust_stats.chaos_resist < 30.0 or chaos_max_hit < 6000.0)
                else "high"
            )
            chaos_avoid.append(
                _loc(
                    "Impending Doom (expanding chaos/phys rings)",
                    "末日将至（扩张混沌/物理伤害圈）",
                )
            )
            chaos_avoid.append(
                _loc(
                    "Blood Globules (tracking exploding orbs)",
                    "鲜血之球（追踪爆炸血球）",
                )
            )
            chaos_risks.append(
                HcRipRisk(
                    risk_id="chaos_trial_low_chaos_defense",
                    severity=cc_sev,
                    title=_loc(
                        f"Low Chaos Defense for Trial of Chaos "
                        f"({sust_stats.chaos_resist:.0f}% Res, {chaos_max_hit:,.0f} Chaos Max Hit)",
                        f"混沌试炼混沌防御不足（混沌抗性 {sust_stats.chaos_resist:.0f}%，"
                        f"混沌最大承伤 {chaos_max_hit:,.0f}）",
                    ),
                    summary=_loc(
                        f"Chaos Resistance is {sust_stats.chaos_resist:.0f}% with "
                        f"{chaos_max_hit:,.0f} Chaos Max Hit (< 50–75% Res / 10,000 Chaos Max Hit "
                        "benchmark for 10-room Ultimatum and Trialmaster).",
                        f"当前混沌抗性仅 {sust_stats.chaos_resist:.0f}%，混沌最大承伤 "
                        f"{chaos_max_hit:,.0f}（低于 10 轮试炼与试炼大师 50–75% 混抗 / 10,000 "
                        "承伤安全线）。",
                    ),
                    metric_value=chaos_max_hit,
                    threshold_value=10000.0,
                    mitigation=_loc(
                        "Raise Chaos Resistance toward 75% (Amethyst Ring, Soul Core of Tacati, "
                        "or Chaos Inoculation) before 10-room Ultimatum.",
                        "通过紫晶戒指、塔卡提灵魂核心补足 75% 混沌抗性（或转异灵之体）。",
                    ),
                )
            )
        elif sust_stats.chaos_resist < 75.0:
            chaos_risks.append(
                HcRipRisk(
                    risk_id="chaos_trial_subcap_chaos_res",
                    severity="medium",
                    title=_loc(
                        f"Sub-Cap Chaos Resistance for Trialmaster "
                        f"({sust_stats.chaos_resist:.0f}% / 75%)",
                        f"混沌抗性未满 75%（当前 {sust_stats.chaos_resist:.0f}%）",
                    ),
                    summary=_loc(
                        f"Chaos Resistance ({sust_stats.chaos_resist:.0f}%) is viable for rooms "
                        "1–7 but below the 75% cap recommended for 10-room Ultimatum and "
                        "Trialmaster.",
                        f"当前混沌抗性为 {sust_stats.chaos_resist:.0f}%，"
                        "挑战 10 轮与试炼大师建议补满 75%。",
                    ),
                    metric_value=round(sust_stats.chaos_resist, 1),
                    threshold_value=75.0,
                    mitigation=_loc(
                        "Top up Chaos Resistance to 75% via ring suffixes or Soul Cores.",
                        "通过戒指后缀或灵魂核心将混沌抗性补满至 75%。",
                    ),
                )
            )

    if (
        not has_ci
        and sust_stats.energy_shield > sust_stats.life_unreserved
        and sust_stats.life_unreserved < 1800.0
    ):
        dot_sev: Literal["critical", "high"] = (
            "critical" if sust_stats.life_unreserved < 1000.0 else "high"
        )
        chaos_avoid.append(
            _loc(
                "Blood Globules (tracking exploding orbs)",
                "鲜血之球（追踪爆炸血球）",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_es_dot_bypass",
                severity=dot_sev,
                title=_loc(
                    f"Bleed/Poison Bypass Risk in Trial of Chaos "
                    f"({sust_stats.life_unreserved:,.0f} unreserved Life under "
                    f"{sust_stats.energy_shield:,.0f} ES, no CI)",
                    "混沌试炼流血/中毒绕盾猝死风险"
                    f"（未点 CI，{sust_stats.energy_shield:,.0f} 护盾下"
                    f"仅 {sust_stats.life_unreserved:,.0f} 未保留生命）",
                ),
                summary=_loc(
                    f"Without Chaos Inoculation, Bleeding and Poison bypass "
                    f"{sust_stats.energy_shield:,.0f} ES directly into "
                    f"{sust_stats.life_unreserved:,.0f} unreserved Life during 10-room Ultimatum "
                    "and Trialmaster encounters.",
                    f"未点出异灵之体时，流血与中毒会直接绕过 {sust_stats.energy_shield:,.0f} 护盾"
                    f"直击 {sust_stats.life_unreserved:,.0f} 未保留生命，"
                    "在 10 轮试炼与试炼大师战中极易瞬间暴毙。",
                ),
                metric_value=round(sust_stats.life_unreserved, 1),
                threshold_value=1800.0,
                mitigation=_loc(
                    "Allocate Chaos Inoculation or secure Bleed and Poison immunity and "
                    "unreserve >= 2,000 Life.",
                    "点出异灵之体，或补足流血和中毒免疫并将未保留生命提升至 >= 2,000。",
                ),
            )
        )

    if sust_stats.life_regen < -0.5:
        dr_sev: Literal["high", "medium"] = (
            "high" if abs(sust_stats.life_regen) >= 30.0 else "medium"
        )
        chaos_avoid.append(
            _loc(
                "No Recovery / Less Defences",
                "无法回复 / 防御降低",
            )
        )
        chaos_avoid.append(
            _loc(
                "Blood Globules (tracking exploding orbs)",
                "鲜血之球（追踪爆炸血球）",
            )
        )
        chaos_avoid.append(
            _loc(
                "Impending Doom (expanding chaos/phys rings)",
                "末日将至（扩张混沌/物理伤害圈）",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_negative_recovery",
                severity=dr_sev,
                title=_loc(
                    f"Net Life Degeneration in Survive/Escort & Trialmaster "
                    f"({sust_stats.life_regen:+.2f} Life/s)",
                    f"混沌试炼持续失血风险（{sust_stats.life_regen:+.2f} 生命/秒）",
                ),
                summary=_loc(
                    f"Net Life Regeneration is {sust_stats.life_regen:+.2f}/s; Survive/Escort "
                    "rooms, Blood Globules, Impending Doom, and Trialmaster invulnerability "
                    "windows punish builds without kill-independent recovery.",
                    f"净生命回复为 {sust_stats.life_regen:+.2f}/秒；生存/护送房、鲜血之球、末日将至"
                    "及试炼大师空窗期会持续消耗血量，无法依赖击杀回血硬撑。",
                ),
                metric_value=round(sust_stats.life_regen, 2),
                threshold_value=0.0,
                mitigation=_loc(
                    "Offset net degen with passive Life Regeneration, Life Leech on hit, or "
                    "toggle off self-degen skills before Ultimatum.",
                    "补充自然生命回复或击中偷取，或在打混沌试炼前关闭持续自伤技能。",
                ),
            )
        )
    elif (
        not has_ci
        and sust_stats.life_regen < 20.0
        and sust_stats.es_recharge < 200.0
        and float(raw.get("LifeLeechGainRate") or 0.0) < 50.0
    ):
        chaos_avoid.append(
            _loc(
                "No Recovery / Less Defences",
                "无法回复 / 防御降低",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_thin_recovery",
                severity="medium",
                title=_loc(
                    f"Thin Kill-Independent Recovery ({sust_stats.life_regen:+.1f} Life/s, "
                    f"{sust_stats.es_recharge:.0f} ES/s recharge)",
                    f"脱战/单挑续航偏薄（回血 {sust_stats.life_regen:+.1f}/秒，"
                    f"护盾充能 {sust_stats.es_recharge:.0f}/秒）",
                ),
                summary=_loc(
                    "Low passive Life/ES recovery makes extended Trialmaster phases and "
                    "arena chip damage risky if Life Flask charges run dry.",
                    "自然回血与护盾充能偏低，在试炼大师持久战与场地持续蹭血下容易断药。",
                ),
                metric_value=round(sust_stats.life_regen, 1),
                threshold_value=20.0,
                mitigation=_loc(
                    "Add passive Life Regeneration, ES Recharge/Regen, or Life Flask charge "
                    "generation per second.",
                    "补充自然回血、护盾充能/回复或每秒自动充能生命药剂。",
                ),
            )
        )

    if not has_crit_mit:
        crit_sev: Literal["high", "medium", "info"] = (
            "high"
            if phys_max_hit < SLAM_MAX_HIT_TARGET
            else ("medium" if phys_max_hit < 20000.0 else "info")
        )
        chaos_avoid.append(
            _loc(
                "Lethal Rare Monsters (extra damage & crit on rares)",
                "致命稀有怪物（稀有怪高额增伤与暴击）",
            )
        )
        chaos_risks.append(
            HcRipRisk(
                risk_id="chaos_trial_no_crit_mitigation",
                severity=crit_sev,
                title=_loc(
                    "No Critical Extra-Damage Mitigation vs Trialmaster Slams",
                    "缺少暴击额外伤害减免（试炼大师重击暴击风险）",
                ),
                summary=_loc(
                    "No critical extra-damage reduction detected (e.g., The Brass Dome or "
                    "reduced extra damage from critical hits). Trialmaster crits and "
                    "'Lethal Rare Monsters' can spike past nominal Max Hit.",
                    "未检测到暴击额外伤害减免（如黄铜穹顶或降低承受暴击额外伤害词缀）。"
                    "试炼大师暴击重击与「致命稀有怪物」可能突破常规最大承伤线。",
                ),
                mitigation=_loc(
                    "Avoid 'Lethal Rare Monsters' / crit Ultimatum mods, or add reduced extra "
                    "damage from Critical Hits on gear/tree.",
                    "避开「致命稀有怪物」等暴击词缀，或在装备/天赋补充降低承受暴击额外伤害。",
                ),
            )
        )

    chaos_avoid.extend(
        [
            _loc(
                "Stalking Ruin (7 stacks = instant Trial failure regardless of EHP)",
                "潜行毁灭（叠满 7 层无视坦度直接试炼失败）",
            ),
            _loc(
                "Impending Doom (expanding chaos/phys rings)",
                "末日将至（扩张混沌/物理伤害圈）",
            ),
            _loc(
                "Blood Globules (tracking exploding orbs)",
                "鲜血之球（追踪爆炸血球）",
            ),
            _loc(
                "Volatile Fiends (on-death volatile explosions)",
                "自爆魔物（死亡追踪自爆）",
            ),
            _loc(
                "Petrification Statues (gaze petrifies into follow-up slams)",
                "石化雕像（凝视石化接连招秒杀）",
            ),
            _loc(
                "Stormcaller Runes / Lightning Runes",
                "唤雷符文 / 闪电符文",
            ),
            _loc(
                "Lethal Rare Monsters (extra damage & crit on rares)",
                "致命稀有怪物（稀有怪高额增伤与暴击）",
            ),
            _loc(
                "Escalating Damage Taken (+% increased damage taken per room)",
                "递增承伤（每轮叠加额外承受伤害）",
            ),
            _loc("No Recovery / Less Defences", "无法回复 / 防御降低"),
        ]
    )

    chaos_crit = any(r.severity == "critical" for r in chaos_risks)
    chaos_high = sum(1 for r in chaos_risks if r.severity == "high")
    chaos_med = any(r.severity == "medium" for r in chaos_risks)
    if chaos_crit or chaos_high >= 2:
        chaos_verdict: TrialVerdict = "high_risk"
    elif chaos_high >= 1 or chaos_med:
        chaos_verdict = "caution"
    else:
        chaos_verdict = "ready"

    chaos_verdict_zh = {"ready": "已就绪", "caution": "谨慎可打", "high_risk": "高风险"}[
        chaos_verdict
    ]
    chaos_summary = _loc(
        f"Trial of Chaos / Trialmaster verdict: {chaos_verdict} "
        f"(Phys={phys_max_hit:,.0f}, Chaos={chaos_max_hit:,.0f} @ "
        f"{sust_stats.chaos_resist:.0f}% Res, LifeRegen={sust_stats.life_regen:+.1f}/s, "
        f"CritMit={has_crit_mit}; {len(chaos_risks)} risk flag(s)).",
        f"混沌试炼/试炼大师评估：{chaos_verdict_zh}"
        f"（物理承伤={phys_max_hit:,.0f}，混沌承伤={chaos_max_hit:,.0f} / "
        f"{sust_stats.chaos_resist:.0f}% 混抗，生命回复={sust_stats.life_regen:+.1f}/秒，"
        f"暴击减伤={'有' if has_crit_mit else '无'}；共 {len(chaos_risks)} 项风险）。",
    )

    chaos_report = TrialOfChaosReadiness(
        verdict=chaos_verdict,
        phys_max_hit=phys_max_hit,
        chaos_resist=round(sust_stats.chaos_resist, 1),
        chaos_max_hit=chaos_max_hit,
        life_regen=round(sust_stats.life_regen, 2),
        has_crit_mitigation=has_crit_mit,
        risk_flags=chaos_risks,
        avoid_ultimatum_mods=_dedup_preserve(chaos_avoid),
        summary=chaos_summary,
    )

    return TrialReadinessReport(
        sekhema_zarokh=sekhema_report,
        trial_of_chaos=chaos_report,
    )


def audit_hc_rip_risks(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    top_defensive_nodes: int = 5,
    overcap_target: int = 30,
    lang: str | None = None,
) -> HcRipAuditReport:
    """Run a Hardcore Pinnacle Boss (Arbiter/Xesht) survivability, ES-bypass, Chaos 2x ES,
    Max-Hit, Trial Readiness (Sekhema Zarokh & Trial of Chaos), and Gold-respec defensive audit
    on `slot`.
    """
    if overcap_target != 30 or lang is not None:
        from poe2brain.pob.audit import audit_build as _audit_build_fn

        dewatered = _audit_build_fn(
            service,
            slot=slot,
            apply_dewater=apply_dewater,
            overcap_target=overcap_target,
            lang=lang,
        )
    else:
        dewatered = service.audit_build(slot=slot, apply_dewater=apply_dewater)
    sust = dewatered.sustainable_pinnacle_stats
    insp = service.inspect_build(slot=slot)
    raw_stats = insp.get("raw_pob_stats") or {}
    insp_items = insp.get("items") or []
    insp_tree = insp.get("tree") if isinstance(insp.get("tree"), Mapping) else {}
    insp_tree_ver = str(insp_tree.get("treeVersion") or "").strip() or None
    _, _, charms = _evaluate_hc_rip_risks(
        sust,
        raw_pob_stats=raw_stats,
        items=insp_items,
        overcap_target=overcap_target,
        loaded_tree_version=insp_tree_ver,
        patch_overlay=str(insp.get("patch_overlay") or "1.0"),
        lang=lang,
    )
    trial_readiness = evaluate_trial_readiness(
        sust,
        raw_pob_stats=raw_stats,
        items=insp_items,
        lang=lang,
    )

    has_ci = ("Chaos Inoculation" in sust.keystones) or (
        sust.life == 1.0 and sust.chaos_resist >= 100.0
    )
    respec_unit = estimate_poe2_gold_respec(sust.level).gold_per_passive_point

    if top_defensive_nodes <= 0:
        def_passives_raw: list[Any] = []
    elif apply_dewater:
        def_passives_raw = service.rank_passive_upgrades(
            slot=slot,
            mode="perPoint",
            stat="TotalEHP",
            max_path_dist=6,
            top_n=top_defensive_nodes,
        )
    else:
        with service._scratch_slot(
            slot, prefix="hc_dewater", dewater=True, restore_slot=slot
        ) as def_slot:
            def_passives_raw = service.rank_passive_upgrades(
                slot=def_slot,
                mode="perPoint",
                stat="TotalEHP",
                max_path_dist=6,
                top_n=top_defensive_nodes,
            )
    def_options: list[DefensivePassiveRespecOption] = []
    for p in def_passives_raw:
        dist = p.path_dist or 1
        def_options.append(
            DefensivePassiveRespecOption(
                node_id=p.node_id,
                name=p.name,
                path_dist=dist,
                stats=p.stats,
                ehp_delta=round(p.full_path_delta, 2),
                ehp_pct=round(p.full_path_pct, 2),
                per_point_ehp_delta=round(p.per_point_delta, 2),
                per_point_ehp_pct=round(p.per_point_pct, 2),
                respec_gold_cost=dist * respec_unit,
            )
        )

    chaos_es_pool = (
        sust.energy_shield
        if has_ci
        else round(sust.life_unreserved + sust.energy_shield * 0.5, 1)
    )
    bleed_poison_pool = None if has_ci else round(sust.life_unreserved, 1)

    return HcRipAuditReport(
        slot_name=slot,
        dewatered_audit=dewatered,
        max_hits={
            "physical": round(sust.phys_max_hit, 1),
            "fire": round(sust.fire_max_hit, 1),
            "cold": round(sust.cold_max_hit, 1),
            "lightning": round(sust.lightning_max_hit, 1),
            "chaos": round(sust.chaos_max_hit, 1),
        },
        chaos_es_effective_pool=chaos_es_pool,
        bleed_poison_life_pool=bleed_poison_pool,
        has_chaos_inoculation=has_ci,
        equipped_charms=charms,
        rip_risks=dewatered.hc_rip_risks,
        trial_readiness=trial_readiness,
        top_defensive_passives=def_options,
        respec_gold_per_point=respec_unit,
        pinnacle_ready=dewatered.pinnacle_ready,
    )


_RECAP_SOURCE = re.compile(
    r"^(?:damage source|source|(?:you were )?(?:slain|killed) by)\b\s*[:=-]?\s*(.+)", re.I
)
_RECAP_TYPE = re.compile(
    r"\b(physical|fire|cold|lightning|chaos|bleed(?:ing)?|corrupted blood|poison|ignite)\b",
    re.I,
)
_RECAP_AMOUNT = r"\d+(?:,\d{3})*(?:\.\d+)?"
_RECAP_LETHAL = re.compile(r"\b(?:lethal|fatal|killing|final|last hit)\b", re.I)
_RECAP_EARLIER = re.compile(r"\b(?:previous|earlier|non[- ]?lethal)\b", re.I)
_RECAP_DOT = re.compile(r"\b(?:dot|damage over time|per second)\b|/s\b", re.I)


def parse_death_recap_text(text: str) -> dict[str, Any]:
    """Read typed damage events from a pasted recap, preserving missing amounts."""
    source = None
    events: list[dict[str, Any]] = []
    lines: list[str] = []
    for line in text.splitlines():
        continuation = re.match(r"\s*(?:damage type|amount|damage amount)\s*:\s*", line, re.I)
        if continuation and lines and not _RECAP_SOURCE.match(lines[-1]):
            lines[-1] += " " + line[continuation.end() :]
        else:
            lines.append(line.strip())
    for line in re.split(
        r"(?i)[\n;|]|\s+[–—-]\s+(?=lethal|fatal|hit|dot|damage)", "\n".join(lines)
    ):
        line = line.strip()
        if match := _RECAP_SOURCE.match(line):
            source = match[1].strip()
            continue
        earlier = bool(_RECAP_EARLIER.search(line))
        lethal = bool(_RECAP_LETHAL.search(line)) and not earlier
        for segment in re.split(r"\+|,(?!\d)", line):
            types = list(_RECAP_TYPE.finditer(segment))
            last = 0
            for index, damage in enumerate(types):
                kind = damage[0].lower().replace("bleeding", "bleed")
                end = types[index + 1].start() if index + 1 < len(types) else len(segment)
                before = segment[last : damage.start()]
                after = segment[damage.end() : end]
                amount = re.search(rf"({_RECAP_AMOUNT})(?:\s+damage)?\s*\(?\s*$", before, re.I)
                last = damage.end()
                if not amount:
                    amount = re.match(
                        r"(?:\s+(?:hit|damage(?: over time)?|dot))?"
                        rf"\s*[:=(\-]?\s*({_RECAP_AMOUNT})",
                        after,
                        re.I,
                    )
                    if amount:
                        last += amount.end()
                if kind == "corrupted blood":
                    mode = "stored"
                elif kind in {"bleed", "poison", "ignite"} or _RECAP_DOT.search(segment):
                    mode = "dot"
                else:
                    mode = "hit"
                events.append(
                    {
                        "damage_type": kind,
                        "kind": mode,
                        "amount": float(amount[1].replace(",", "")) if amount else None,
                        "lethal": False if earlier else (True if lethal else None),
                    }
                )
    explicit_lethal = any(event["lethal"] for event in events)
    for event in events:
        if event["lethal"] is None:
            event["lethal"] = not explicit_lethal
    return {
        "source": source,
        "events": events,
        "lethal_types": _dedup_preserve([e["damage_type"] for e in events if e["lethal"]]),
    }


def audit_hc_readiness(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    top_defensive_nodes: int = 5,
    overcap_target: int = 30,
    lang: str | None = None,
    death_recap: str | None = None,
    client_log: str | None = None,
    character_name: str | None = None,
) -> HcRipAuditReport:
    """Combine survival fixes with an optional log excerpt and the latest Death Recap."""
    report = service.audit_hc_rip_risks(
        slot=slot,
        apply_dewater=apply_dewater,
        top_defensive_nodes=top_defensive_nodes,
        overcap_target=overcap_target,
        lang=lang,
    )
    if client_log is not None:
        from poe2brain.pob.client_log import parse_client_log

        report.session_summary = parse_client_log(client_log, character_name=character_name)
    if death_recap is None:
        return report

    recap = parse_death_recap_text(death_recap)
    if report.session_summary and report.session_summary["deaths"]:
        latest = report.session_summary["deaths"][-1]
        latest["killer"] = recap["source"]
        lethal = [event for event in recap["events"] if event["lethal"]]
        if len(lethal) == 1:
            latest["damage_type"] = lethal[0]["damage_type"]
            latest["amount"] = lethal[0]["amount"]
    stats = report.dewatered_audit.sustainable_pinnacle_stats
    zh = is_zh_language(lang)
    fixes: list[tuple[int, str]] = []

    def recommend(priority: int, en: str, cn: str) -> None:
        fixes.append((priority, _to_zh_locale(cn, lang) if zh else en))

    disabled_by = None
    if "Oasis" in stats.keystones:
        disabled_by = "Oasis"
    elif any(risk.risk_id == "pragmatism_1_0_passive_charms" for risk in report.rip_risks):
        disabled_by = "Pragmatism"
    active_charms = set() if disabled_by else set(report.equipped_charms)
    layers = []
    measured = stats.model_dump(exclude_unset=True)
    for event in recap["events"]:
        if not event["lethal"]:
            continue
        damage = event["damage_type"]
        element = {"poison": "chaos", "ignite": "fire", "bleed": "physical"}.get(damage, damage)
        label = element.title()
        max_hit = report.max_hits.get(element) if event["kind"] == "hit" else None
        resist = measured.get(f"{element}_resist")
        regen = measured.get("life_regen")
        cb_cap = stats.life * 0.5 if damage == "corrupted blood" and stats.life > 0 else None
        charm = {"bleed": "Staunching", "poison": "Antidote", "ignite": "Dousing"}.get(damage)
        covered = f"{charm} Charm" in active_charms if charm else None
        layers.append(
            {
                **event,
                "max_hit": max_hit or None,
                "resistance": resist,
                "charm_active": covered,
                "life_regen": regen if event["kind"] != "hit" else None,
                "corrupted_blood_cap": cb_cap,
            }
        )
        if element == "chaos" and (report.has_chaos_inoculation or stats.chaos_immune):
            recommend(
                1, "Verify Chaos Inoculation was active at death.", "请核实死亡时异灵之体是否生效。"
            )
            continue
        if resist is not None:
            missing = measured.get(f"missing_{element}_resist")
            cap = resist + missing if missing is not None else 75
            if resist < cap:
                recommend(
                    1,
                    f"Raise {label} Resistance from {resist:g}% to {cap:g}%.",
                    f"将{_ZH_ELEM_NAMES[label]}抗性从 {resist:g}% 提升至 {cap:g}%。",
                )
        if damage == "corrupted blood":
            recommend(
                1,
                "Clear stored Corrupted Blood with overflowing Life recovery before "
                "the next Life loss. It can double that loss.",
                "以溢出的生命回复清除腐化之血，防止后续生命损失翻倍。",
            )
        if event["kind"] == "hit" and not max_hit:
            recommend(
                2,
                f"Verify the missing {label} Max Hit in PoB2.",
                f"请在 PoB2 中核实缺失的 {label} 最大承伤。",
            )
        if max_hit:
            amount = event["amount"]
            if amount is not None and amount >= max_hit:
                recommend(
                    1,
                    f"Raise {label} Max Hit above {amount:,.0f} "
                    f"(currently {max_hit:,.0f}) with more mitigation or effective Life.",
                    f"增加减伤或有效生命，将{label}最大承伤从 {max_hit:,.0f} "
                    f"提高到 {amount:,.0f} 以上。",
                )
            else:
                recommend(
                    3,
                    f"Check Life and mitigation uptime against the {label} Max Hit "
                    f"of {max_hit:,.0f}.",
                    f"核实生命与减伤能否维持 {label} 最大承伤 {max_hit:,.0f}。",
                )
        if charm and not covered:
            if disabled_by:
                recommend(
                    2,
                    f"{disabled_by} prevents Charm triggers. Use another ailment defence.",
                    f"{disabled_by} 禁用护符触发，请另行补足异常状态防御。",
                )
            else:
                recommend(
                    2,
                    f"Equip a {charm} Charm against {damage}.",
                    f"装备 {charm} 护符应对 {damage}。",
                )
        if event["kind"] == "dot":
            if regen is None:
                recommend(
                    2,
                    f"Check sustained recovery against {damage}.",
                    f"核实应对 {damage} 的持续回复。",
                )
            else:
                recommend(
                    2 if regen <= 0 else 3,
                    f"Improve sustained recovery against {damage} (Life regeneration {regen:g}/s).",
                    f"提高持续回复以应对 {damage}（每秒生命回复 {regen:g}）。",
                )

    recap["layers"] = layers
    recap["prioritized_fixes"] = _dedup_preserve(
        [message for _, message in sorted(fixes, key=lambda pair: pair[0])]
    )
    report.death_recap_analysis = recap
    return report
