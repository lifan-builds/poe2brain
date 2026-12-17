# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Support and unique changes checked against PoB2 data."""

from __future__ import annotations

from typing import Literal

from poe2brain.knowledge.patch_deltas import PATCH_1_0C_HOTFIX_2_SOURCE_URL

_OFFICIAL_1_0_SOURCE_NOTE_EN = (
    "Official GGG 1.0.0 Patch Notes (https://pathofexile2.com/community/post/683)."
)
_OFFICIAL_1_0_SOURCE_NOTE_ZH = (
    "（依据 GGG 官方 1.0.0 补丁说明：https://pathofexile2.com/community/post/683。）"
)

_POB2_1_0_REMOVED_SUPPORTS: dict[str, str] = {
    "catharsis": "deleted on login in 1.0",
    "volatility": "deleted on login in 1.0 (Volatility buff removed globally)",
    "armour break i": "converted to Break Endurance family in 1.0",
    "armour break ii": "converted to Break Endurance family in 1.0",
    "armour break iii": "converted to Break Endurance family in 1.0",
    "cold penetration": "converted to Elemental Penetration in 1.0",
    "fire penetration": "converted to Elemental Penetration in 1.0",
    "fire penetration i": "converted to Elemental Penetration in 1.0",
    "fire penetration ii": "can no longer be obtained in 1.0",
    "lightning penetration": "converted to Elemental Penetration in 1.0",
    "admixture": "can no longer be obtained in 1.0",
    "alignment i": "can no longer be obtained in 1.0",
    "alignment ii": "can no longer be obtained in 1.0",
    "alignment iii": "can no longer be obtained in 1.0",
    "barbs iii": "can no longer be obtained in 1.0",
    "bleed i": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed ii": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed iii": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed iv": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "blindside": "can no longer be obtained in 1.0",
    "bounty ii": "can no longer be obtained in 1.0",
    "branching fissures i": "can no longer be obtained in 1.0",
    "branching fissures ii": "can no longer be obtained in 1.0",
    "brutus' brain": "can no longer be obtained in 1.0",
    "catha's brilliance": "can no longer be obtained in 1.0",
    "commiserate": "can no longer be obtained in 1.0",
    "crackling barrier": "can no longer be obtained in 1.0",
    "excise": "can no longer be obtained in 1.0",
    "execrate": "can no longer be obtained in 1.0",
    "incision": "can no longer be obtained in 1.0",
    "inexorable critical i": "can no longer be obtained in 1.0",
    "inexorable critical ii": "can no longer be obtained in 1.0",
    "overreach": "can no longer be obtained in 1.0",
    "persistent ground iii": "can no longer be obtained in 1.0",
    "pin ii": "can no longer be obtained in 1.0",
    "pin iii": "can no longer be obtained in 1.0",
    "pinpoint critical": "can no longer be obtained in 1.0",
    "poison i": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "poison ii": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "poison iii": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "practical magic ii": "can no longer be obtained in 1.0",
    "projectile acceleration iii": "can no longer be obtained in 1.0",
    "rapid attacks iii": (
        "flagged unobtainable / renamed Frantic Rapid Attacks in 1.0 PN (verify at launch)"
    ),
    "reinforced totems i": "can no longer be obtained in 1.0",
    "reinforced totems ii": "can no longer be obtained in 1.0",
    "remnant potency iii": "can no longer be obtained in 1.0",
    "rending apex": "can no longer be obtained in 1.0",
    "syzygy": "can no longer be obtained in 1.0",
    "upwelling i": "can no longer be obtained in 1.0",
    "upwelling ii": "can no longer be obtained in 1.0",
    "urgent totems iii": "can no longer be obtained in 1.0",
}

_POB2_1_0_CHANGED_SUPPORTS: tuple[
    tuple[str, str, Literal["high", "medium", "info"], str, str], ...
] = (
    (
        "rakiata's flow",
        "pob2_1_0_drift_rakiatas_flow",
        "high",
        "Rakiata's Flow now ONLY supports Empowered Spells or Attacks (was any Hit skill); "
        "PoB2 0.5.5 still applies resistance inversion to unempowered hits.",
        "拉基亚塔的流光在 1.0 仅辅助强化法术或攻击（原为任意击中），"
        "PoB2 0.5.5 仍会对非强化技能生效。",
    ),
    (
        "uhtred's constellation",
        "pob2_1_0_drift_uhtreds",
        "high",
        "Uhtred's Constellation can no longer support Triggered Gems and its Cost Multiplier "
        "rises from 100% -> 150%.",
        "乌特雷德的星座在 1.0 无法辅助触发技能，且消耗倍率由 100% 上调至 150%。",
    ),
    (
        "uhtred's rite",
        "pob2_1_0_drift_uhtreds_rite",
        "info",
        "Uhtred's Rite converts from 'During Flask Effect' to a fixed 8-second window after "
        "using a Life or Mana Flask in 1.0.",
        "乌特雷德之仪在 1.0 由「药剂生效期间」改为使用生命或魔力药剂后固定 8 秒。",
    ),
    (
        "brutality",
        "pob2_1_0_drift_brutality",
        "medium",
        "Brutality I/II is inverted from 25/30% more Phys (no Ele/Chaos) to 'Gain 25/30% of "
        "Damage as Extra Physical Damage + 50% less Elemental Damage' "
        "(now Chaos/Poison-compatible); Brutality III renamed Pure Brutality "
        "(lost 20% Phys DR ignore).",
        "残暴 I/II 在 1.0 改为「获得 25/30% 额外物理伤害 + 元素伤害总降 50%」"
        "（不再封锁混沌/中毒）；残暴 III 改名为 Pure Brutality 并移除无视物免几率。",
    ),
    (
        "muster",
        "pob2_1_0_drift_muster",
        "high",
        "Muster (and Archon of Undeath) is restricted to Undead Minions only in 1.0 — "
        "non-Undead Companions/Minions lose Muster scaling modeled by PoB2 0.5.5.",
        "集结（及亡灵执政官）在 1.0 仅对不死召唤物生效，非不死召唤物将失去 PoB2 0.5.5 中的增伤。",
    ),
    (
        "hollow form",
        "pob2_1_0_drift_hollow_form",
        "high",
        "Hollow Form adds 'You cannot gain Power Charges while using this Skill' and narrows "
        "non-hitting attack support eligibility in 1.0.",
        "空明形态在 1.0 新增「使用该技能期间无法获得暴击球」，并收紧非击中攻击辅助标签。",
    ),
    (
        "mana flare",
        "pob2_1_0_drift_mana_flare",
        "high",
        "Mana Flare is self-used Skills only in 1.0 "
        "(breaks Triggered / Cast on Critical Mana Flare).",
        "魔力闪焰在 1.0 改为仅限手施技能（无法再配合暴击施法等触发机制）。",
    ),
    (
        "charge regulation",
        "pob2_1_0_drift_charge_regulation",
        "high",
        "Charge Regulation takes a double nerf in 1.0: Power Charge bonus drops from "
        "24–26% MORE Crit Chance -> 27–30% INCREASED Crit Chance, AND Frenzy Charge Skill "
        "Speed drops from 24–25% -> 18–19% increased Skill Speed.",
        "充能调节在 1.0 遭双重削弱：暴击球由 24–26% 总增暴击率改为 27–30% 提高暴击率，"
        "狂怒球技能速度由 24–25% 降至 18–19%。",
    ),
    (
        "withering touch",
        "pob2_1_0_drift_withering_touch",
        "info",
        "Withering Touch removes its 25% less damage penalty in 1.0 (big buff for Chaos/Poison/"
        "Chaos-hit builds alongside Withered's +50% global DoT taken), BUT still requires dealing "
        "Chaos damage vs enemy Ailment Threshold to roll Withered — pure Ignite/Bleed/Phys DoT "
        "builds dealing 0 Chaos hit damage get 0% Withered and must use Withering Presence "
        "(30 Spirit), Infernalist Covenant of Ghorr, Wither / His Foul Emergence, "
        "or '% Extra Chaos'.",
        "凋零之触在 1.0 移除了 25% 伤害总降惩罚（对混沌/中毒/含混沌击中构筑是重大加强），但仍要求"
        "造成混沌击中伤害对比异常状态阈值才能触发凋零——纯点燃/流血/物理持续伤构筑需改用凋零光环"
        "（30 精魂）、狱术士戈尔盟约（Covenant of Ghorr）、凋零诅咒/污秽涌现或额外混沌击中。",
    ),
    (
        "derange",
        "pob2_1_0_drift_derange",
        "medium",
        "Derange drops its Intelligence scaling in 1.0 for flat 30% more non-Ailment DoT "
        "(and now supports Channelling), BUT supported skills STILL additionally cost Energy "
        "Shield equal to 100% of their Mana Cost (0-ES builds cannot cast it).",
        "精神错乱在 1.0 移除智力缩放，改为固定 30% 总增非异常持续伤害并支持引导技能，"
        "但仍额外消耗等值 100% 魔力消耗的能量护盾（无护盾构筑无法释放）。",
    ),
    (
        "swift affliction",
        "pob2_1_0_drift_swift_affliction",
        "info",
        "Swift Affliction I/II gains +30% more Damaging Ailment Magnitude in 1.0 (PoB2 0.5.5 "
        "understates Poison/Bleed/Ignite DPS on Swift Affliction links); "
        "tier III renamed Acute Affliction.",
        "极速苦痛 I/II 在 1.0 新增 30% 总增伤害型异常状态幅度（PoB2 0.5.5 低估持续异常伤）。",
    ),
    (
        "mysticism",
        "pob2_1_0_drift_mysticism",
        "medium",
        "Mysticism I/II is reworked in 1.0: while on Full ES with supported skill active, gain "
        "Mysticism (+15% more Spell Damage + Mana costs Converted to ES costs; "
        "II adds 35% inc effect).",
        "神秘主义 I/II 在 1.0 重做为满盾触发「15% 总增法术伤害 + 魔力消耗转为护盾消耗」。",
    ),
    (
        "frostfire",
        "pob2_1_0_drift_frostfire",
        "info",
        "Frostfire in 1.0 consumes ALL Freeze consumptions on target for 25% more Ignite Damage "
        "+ 25% more per Freeze consumption consumed (up to +100% more on Uniques with 3 consumes).",
        "霜火在 1.0 消耗目标全部冰冻消耗次数，提供 25% 总增点燃 + 每次消耗额外 25%"
        "（首领 3 次最高 +100%）。",
    ),
    (
        "innervate",
        "pob2_1_0_drift_innervate",
        "info",
        "Innervate now triggers on Shocking or Electrocuting an enemy (was on killing a Shocked "
        "enemy) — +25% Extra Lightning for 5s now works cleanly on Pinnacle Bosses in 1.0!",
        "闪电灌注在 1.0 改为感电或触电敌人时触发（原为击杀感电敌人），"
        "单体首领战已可稳定触发 25% 额外闪电。",
    ),
    (
        "overwhelming presence",
        "pob2_1_0_drift_overwhelming_presence",
        "medium",
        "Overwhelming Presence changes from 'reduced' to '18–24% LESS Elemental Ailment Threshold "
        "/ 19–25% LESS Stun Threshold' in 1.0 (multiplicative instead of additive).",
        "压倒性存在在 1.0 由「降低」改为「18–24% 总降元素异常阈值 / 19–25% 总降晕眩阈值」。",
    ),
    (
        "supercritical",
        "pob2_1_0_drift_supercritical",
        "medium",
        "Supercritical is nerfed from 100% -> 75% increased Critical Damage Bonus in 1.0.",
        "超临界在 1.0 由 100% 暴击伤害加成下调至 75%。",
    ),
    (
        "controlled destruction",
        "pob2_1_0_drift_controlled_destruction",
        "info",
        "Controlled Destruction is buffed from 25% -> 30% more Spell Hit Damage in 1.0.",
        "精准破坏在 1.0 由 25% 上调至 30% 总增法术击中伤害。",
    ),
    (
        "spark",
        "pob2_1_0_drift_spark_hit_cd",
        "medium",
        "Spark same-cast projectile re-hit cooldown increases from 0.66s -> 1.0s in 1.0 "
        "(lowers multi-hit overlap DPS in enclosed arenas).",
        "电球在 1.0 同一施放投射物重复击中冷却由 0.66 秒延长至 1.0 秒（削弱小房间反弹叠伤）。",
    ),
    (
        "twister",
        "pob2_1_0_drift_twister_nerf",
        "high",
        "Twister takes a double nerf in 1.0: damage cut from 80–232% -> 65–171% AND same-cast "
        "hit cooldown increases from 0.66s -> 1.0s.",
        "旋风在 1.0 遭双重削弱：倍率由 80–232% 降至 65–171%，"
        "且同施放击中冷却由 0.66 秒延长至 1.0 秒。",
    ),
    (
        "armour explosion",
        "pob2_1_0_drift_armour_explosion",
        "info",
        "Armour Explosion scales 75–365% Attack Damage (Lv1–20 copying parent gem level, was "
        "flat 30%) and becomes a costless inherent trigger in 1.0.",
        "破甲爆破在 1.0 改为 75–365% 攻击伤害（随主技能等级缩放，原固定 30%）且零消耗触发。",
    ),
    (
        "expanse",
        "pob2_1_0_drift_expanse",
        "medium",
        "Expanse is buffed from 50% -> 100% inc AoE in 1.0 AND joins the Increased AoE Support "
        "Family (cannot stack alongside Magnified Effect / Increased AoE family supports).",
        "广域在 1.0 范围提高由 50% 升至 100%，但并入范围扩大辅助家族（不可与同族辅助叠加）。",
    ),
    (
        "arakaali's lust",
        "pob2_1_0_drift_arakaalis_lust",
        "high",
        "Arakaali's Lust bugfix in 1.0 enforces its intended 40% more damage cap (was bugged "
        "at 40 Poisons = 320% more damage in 0.5.5!).",
        "阿拉卡力之欲在 1.0 修复上限为 40% 总增伤害（0.5.5 曾错误叠加至 40 层中毒 = 320% 总增）。",
    ),
    (
        "refutation",
        "pob2_1_0_drift_refutation_removed",
        "high",
        "Refutation (Kalguuran Active Skill) is REMOVED and can no longer be obtained in 1.0.",
        "卡古兰主动技能「Refutation」在 1.0 已移除且无法获取。",
    ),
    (
        "loyalty",
        "pob2_1_0_drift_loyalty_split",
        "high",
        "Loyalty bugfix in 1.0: multiple instances of 'Damage from Hits is taken from Supported "
        "Companion's Life before you' now SPLIT damage across eligible Companions rather than "
        "stacking additively.",
        "忠诚（Loyalty）在 1.0 修复：多条「击中伤害优先由受辅助伙伴生命承受」改为在符合条件的伙伴间"
        "分摊，不再加算叠加。",
    ),
    (
        "comet",
        "pob2_1_0_drift_comet_cast_time",
        "high",
        "Comet loses '+1s to Total Cast Time' and changes Base Cast Time from 1.0s -> 2.4s in 1.0 "
        "— scales cleanly with Cast Speed when self-cast and lowers Meta-Gem Trigger Energy cost "
        "from 300 (100 base + 200 total) -> 240 (-20%), while Energy generation is nerfed via the "
        "100% Ailment Threshold Energy cap & CoC hidden multiplier removal.",
        "彗星在 1.0 移除「+1 秒总施法时间」并将基础施法时间由 1.0 秒改为 2.4 秒——手施吃施法速度，"
        "元技能触发所需能量反而从 300（100 基础 + 200 总施法）降至 240（-20%），"
        "真正削弱触发频率的是产能量端（异常阈值 100% 上限与暴击施法隐藏倍率移除）。",
    ),
    (
        "lightning conduit",
        "pob2_1_0_drift_lightning_conduit",
        "high",
        "Lightning Conduit loses its Cooldown and '+1s to Total Cast Time', changes Base Cast Time "
        "from 1.0s -> 2.4s (lowering Meta-Gem Trigger Energy cost from 300 -> 240, though Energy "
        "generation is capped at 100% Ailment Threshold), and drops Lv13–20 base damage "
        "from 69–208 / 189–568 -> 49–146 / 133–398 in 1.0.",
        "导雷在 1.0 移除冷却与「+1 秒总施法时间」，基础施法时间由 1.0 秒改为 2.4 秒"
        "（元技能触发能量需求从 300 降至 240，但产能量端受异常阈值 100% 上限限制），"
        "且 13–20 级基础伤害由 69–208/189–568 降至 49–146/133–398。",
    ),
    (
        "skyfall",
        "pob2_1_0_drift_skyfall_cast_time",
        "high",
        "Skyfall loses '+1s to Total Cast Time' and changes Base Cast Time from 1.0s -> 2.4s in "
        "1.0 (scales with Cast Speed when self-cast and lowers Meta-Gem Trigger Energy cost "
        "from 300 -> 240, while Energy generation is nerfed by the 100% Ailment cap / CoC fix).",
        "天坠（Skyfall）在 1.0 移除「+1 秒总施法时间」并将基础施法时间由 1.0 秒改为 2.4 秒"
        "（手施吃施法速度且元技能触发能量需求从 300 降至 240，触发削弱主要在产能量端）。",
    ),
    (
        "grim pillars",
        "pob2_1_0_drift_grim_pillars",
        "high",
        "Grim Pillars is heavily nerfed in 1.0: creates 5 pillars (was 8), Cast Time 0.70s -> "
        "1.00s, Lv20 Eruption 99–149 -> 74–111 & Explosion 159–239 -> 128–191 Cold, AND Spell "
        "Totem Grim Pillars now spawns around the Totem rather than enemies.",
        "冷峻石柱（Grim Pillars）在 1.0 遭重削：数量 8->5、施法时间 0.70s->1.00s、"
        "20 级喷发 99–149->74–111 / 爆炸 159–239->128–191 冰伤，且法术图腾施放改为在图腾周围生成。",
    ),
    (
        "impending doom",
        "pob2_1_0_drift_impending_doom",
        "high",
        "Impending Doom now triggers Doom Blast ONLY when targets Cursed by Supported Skills are "
        "killed (previously when Curses expired) — breaks single-target curse-expiry boss DPS.",
        "末日厄运在 1.0 改为仅在被诅咒目标被击杀时触发厄运爆破（原为诅咒到期时触发），"
        "单体首领到期引爆流失效。",
    ),
    (
        "garukhan's resolve",
        "pob2_1_0_drift_garukhans_resolve",
        "high",
        "Garukhan's Resolve joins the Combo Finisher Family and now requires 12 Combo to use "
        "Supported Skills in 1.0.",
        "加鲁坎的决心在 1.0 并入连击终结家族，并要求 12 层连击方可使用受辅助技能。",
    ),
    (
        "olroth's conviction",
        "pob2_1_0_drift_olroths_conviction",
        "high",
        "Olroth's Conviction changes from '100% of Life and Mana Cost as Extra Runic Ward Cost' "
        "to a flat 'Supported Skills Cost +500 Runic Ward' in 1.0.",
        "奥尔罗斯的信念在 1.0 由「100% 生命与魔力消耗转为额外符文护卫消耗」"
        "改为固定「受辅助技能消耗 +500 符文护卫」。",
    ),
)

_MELTING_MAELSTROM_RULE: tuple[str, str, Literal["high"], str, str] = (
    "melting maelstrom",
    "pob2_1_0_drift_melting_maelstrom",
    "high",
    "Melting Maelstrom is limited to 1 active Flask Effect in 1.0. "
    "Since 1.0.0c Hotfix 2, its Chaos self-damage can no longer be blocked when the effect ends. "
    "Plan for Chaos Resistance and recovery between uses, or take Chaos Inoculation (CI). "
    f"({PATCH_1_0C_HOTFIX_2_SOURCE_URL})",
    "1.0 起，融解漩涡同时只能有 1 层药剂效果。自 1.0.0c Hotfix 2 起，"
    "药效结束时对自身造成的混沌伤害无法格挡。请提高混沌抗性并补足回复，"
    f"或点出异灵之体（CI）免疫混沌伤害。（{PATCH_1_0C_HOTFIX_2_SOURCE_URL}）",
)

_POB2_1_0_CHANGED_UNIQUES: tuple[
    tuple[str, str, Literal["high", "medium", "info"], str, str], ...
] = (
    _MELTING_MAELSTROM_RULE,
    (
        "the taming",
        "pob2_1_0_drift_the_taming",
        "high",
        "The Taming changes Wind Skills from guaranteed all 3 Elemental Grounds to 25–50% "
        "chance each (paired with Twister damage nerf).",
        "驯服在 1.0 将风系技能必出三元素地面改为各 25–50% 几率（且旋风同步削弱）。",
    ),
    (
        "rathpith globe",
        "pob2_1_0_drift_rathpith_globe",
        "high",
        "Rathpith Globe Spell Crit Chance per 100 Max Life is slashed 3x from 3% -> 1% in 1.0 "
        "(Spell Damage 6% -> 7% per 100 Max Life, Non-Channelling Spell Life Cost 6% -> 7% of "
        "Max Life) — PoB2 0.5.5 severely overstates Rathpith Crit and understates Life Cost!",
        "拉斯皮斯球体每 100 最大生命提供的法术暴击率在 1.0 由 3% 砍至 1%（法伤 6%->7%，"
        "非引导法术额外生命消耗 6%->7%），PoB2 0.5.5 严重高估暴击率且低估生命消耗！",
    ),
    (
        "the brass dome",
        "pob2_1_0_drift_brass_dome",
        "high",
        "The Brass Dome max Elemental Resistance penalty worsens from -5% to -1% -> -10% to -5% "
        "in 1.0 (divinable) — PoB2 0.5.5 overstates Elemental Max Hit.",
        "黄铜穹顶在 1.0 的全最大元素抗性惩罚由 -5%~-1% 恶化至 -10%~-5%（可神圣洗），"
        "PoB2 0.5.5 会高估元素最大承伤。",
    ),
    (
        "blood price",
        "pob2_1_0_drift_blood_price",
        "high",
        "Blood Price is completely reworked in 1.0: grants Blood Magic, enemies in Presence have "
        ">=10% Life Reserved, and Attacks gain Added Physical Damage equal to 15–20% of Life Cost.",
        "血价在 1.0 全面重做：提供祭血术、周围敌人至少保留 10% 生命，"
        "攻击获得等同生命消耗 15–20% 的附加物伤。",
    ),
    (
        "tangletongue",
        "pob2_1_0_drift_tangletongue",
        "medium",
        "Tangletongue flat base crit is reduced from +5–8% to +4–6% in 1.0.",
        "缠舌在 1.0 的基础暴击率由 +5–8% 下调至 +4–6%。",
    ),
    (
        "the ordained",
        "pob2_1_0_drift_the_ordained",
        "medium",
        "The Ordained base crit drops +5–8% -> +3–7%, Phys 150–250% -> 100–150%, and Righteous "
        "Descent becomes 2.5s Added Attack Time (was 2s Total) in 1.0.",
        "The Ordained 基础暴击率由 +5–8% 降至 +3–7%，物理伤害由 150–250% 降至 100–150%。",
    ),
    (
        "seed of cataclysm",
        "pob2_1_0_drift_seed_of_cataclysm",
        "medium",
        "Seed of Cataclysm Spell Crit Chance drops from 30–50% -> 25–40% in 1.0.",
        "灾变之种在 1.0 的法术暴击率由 30–50% 下调至 25–40%。",
    ),
    (
        "hinekora's sight",
        "pob2_1_0_drift_hinekoras_sight",
        "medium",
        "Hinekora's Sight loses Future-Past and now grants Inevitable Attack Critical Hits + "
        "+500–1000 Accuracy/Evasion in 1.0.",
        "希涅科拉之眼在 1.0 移除未来过往，改为提供「必然攻击暴击」与 +500–1000 命中/闪避。",
    ),
    (
        "nebuloch",
        "pob2_1_0_drift_nebuloch",
        "high",
        "Nebuloch no longer consumes an Endurance Charge to guarantee Critical Hits in 1.0 — "
        "now grants 150% of Damage as Extra Chaos + 40–75% inc Crit Chance instead.",
        "星云在 1.0 不再消耗耐力球必暴，改为获得 150% 额外混沌伤与 40–75% 提高暴击率。",
    ),
    (
        "cadiro's gambit",
        "pob2_1_0_drift_cadiros_gambit",
        "high",
        "Cadiro's Gambit Diamond Arrows drop from guaranteed Crit to Lucky Crit (and Crescendo "
        "loses 60% inc Damage per chain) in 1.0.",
        "卡迪罗的豪赌在 1.0 将钻石箭必暴削弱为幸运暴击（并移除连锁增伤）。",
    ),
    (
        "trampletoe",
        "pob2_1_0_drift_trampletoe",
        "high",
        "Trampletoe 30% overkill splash no longer double-scales with damage modifiers in 1.0 "
        "(affects existing items; MS buffed 15% -> 20%).",
        "践踏之趾在 1.0 的 30% 溢出伤害不再二次吃伤害词缀缩放（追溯影响旧装备；移速 15%->20%）。",
    ),
    (
        "the adorned",
        "pob2_1_0_drift_the_adorned",
        "medium",
        "The Adorned rolls change to 13–127% for Magic Corrupted Jewels (was 0–150%) and "
        "3–29% for Rare Corrupted Jewels (was 0–75%, divinable) in 1.0.",
        "缀饰在 1.0 的数值改为魔法腐化珠宝 13–127%（原 0–150%）、稀有腐化珠宝 3–29%（原 0–75%）。",
    ),
    (
        "palm of the dreamer",
        "pob2_1_0_drift_palm_of_the_dreamer",
        "high",
        "Palm of the Dreamer now has '100% reduced Spirit' in 1.0 — reduces ONLY the Shrine "
        "Sceptre's local 100 base Spirit to 0 (-100 Spirit; Campaign +100 and other gear Spirit "
        "remain intact; PoB2 0.5.5 overstates local Sceptre Spirit by +100).",
        "梦境者之掌在 1.0 新增「精魂降低 100%」——仅削减圣坛短杖自身 100 局部基础精魂至 0"
        "（-100 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "sacred flame",
        "pob2_1_0_drift_sacred_flame_spirit",
        "high",
        "Sacred Flame now has '50% reduced Spirit' in 1.0 — reduces ONLY the Shrine Sceptre's "
        "local 100 base Spirit to 50 (-50 Spirit; Campaign +100 and other gear Spirit remain "
        "intact; PoB2 0.5.5 overstates local Sceptre Spirit by +50).",
        "圣焰在 1.0 新增「精魂降低 50%」——仅将圣坛短杖自身 100 局部基础精魂降至 50"
        "（-50 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "guiding palm of the",
        "pob2_1_0_drift_guiding_palm_spirit",
        "high",
        "Guiding Palm of the Eye/Heart/Mind now has '50% reduced Spirit' in 1.0 — reduces ONLY "
        "the Shrine Sceptre's local 100 base Spirit to 50 (-50 Spirit; Campaign +100 and other "
        "gear Spirit remain intact).",
        "指引之掌（眼/心/智）在 1.0 新增「精魂降低 50%」——仅将圣坛短杖自身 100 局部基础精魂"
        "降至 50（-50 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "alpha's howl",
        "pob2_1_0_drift_alphas_howl",
        "medium",
        "Alpha's Howl Spirit is nerfed from +100 -> +60 (divinable) and grants Werewolf Pack / "
        "Packleader in 1.0.",
        "狼头（Alpha's Howl）精魂在 1.0 由 +100 下调至 +60（可神圣洗）。",
    ),
    (
        "pragmatism",
        "pob2_1_0_drift_pragmatism",
        "high",
        "Pragmatism is reworked in 1.0: Maji Platemail with +17% Chaos Res (was -17%), +1–3 "
        "Charm Slots, and 'Charms cannot be used' — instead grants passive Wildwood Empowerment "
        "bonuses per equipped Charm.",
        "实用主义胸甲在 1.0 重做：+17% 混抗、+1–3 护符槽、护符无法主动触发，"
        "改为按装备护符提供常驻林地增益。",
    ),
    (
        "doedre's tenure",
        "pob2_1_0_drift_doedres_tenure",
        "medium",
        "Doedre's Tenure changes 15–25% reduced Cast Speed into +0.1s added to total Spell "
        "Cast Time in 1.0.",
        "德瑞的精神在 1.0 将 15–25% 降低施法速度改为基础施法时间 +0.1 秒。",
    ),
    (
        "coward's legacy",
        "pob2_1_0_drift_cowards_legacy",
        "high",
        "Coward's Legacy is rewritten in 1.0 to 'always considered on Low Life' + 5% Movement "
        "Speed, BUT curses you with Despair (Chaos Res penalty; Chaos deals 2x ES damage in PoE2 "
        "— solve via CI, curse immunity, or Chaos Res overcap). Note: 1.0 completely reworked "
        "Pain Attunement (removed the old 0.5.5 Full-Life penalty; now +20% more Damage for 8s "
        "when Hit on Low Life + 50% more enemy Critical Damage Bonus).",
        "懦夫之遗在 1.0 改为常驻濒血 + 5% 移速，但会让你持续受到绝望诅咒（扣减混沌抗性，PoE2 混沌对"
        "护盾双倍扣盾，需 CI/免疫诅咒/溢出混抗解决）。注：1.0 苦痛灵曲已全面重做并移除旧版满血惩罚"
        "（改为濒血受击后 8 秒总增 20% 伤害 + 敌人对你暴击伤害加成总增 50%）。",
    ),
    (
        "atziri's rule",
        "pob2_1_0_drift_atziris_rule",
        "high",
        "Atziri's Rule Mirror of Refraction can no longer create additional Projectiles from "
        "shattering Mirrors in 1.0.",
        "阿兹里之律的折射魔镜在 1.0 不再从破碎魔镜产生额外投射物。",
    ),
    (
        "olroth's resolve",
        "pob2_1_0_drift_olroths_resolve",
        "high",
        "Olroth's Resolve loses 2.5–5%/s Runic Ward regen during effect and full-Ward Guard in "
        "1.0 — now loses 50% of Current Runic Ward when effect ends to gain 200% of that amount "
        "as Guard for 10s.",
        "奥尔罗斯的决心在 1.0 移除生效期间每秒 2.5–5% 符文护卫回复与全额护卫转换，"
        "改为效果结束时失去 50% 当前符文护卫并获得该值 200% 的 10 秒护卫。",
    ),
    (
        "reverie",
        "pob2_1_0_drift_reverie",
        "medium",
        "Reverie Life Flask Recovery penalty worsens from 40–60% -> 60–70% less Life Flask "
        "Recovery in 1.0 (divinable).",
        "幻梦（Reverie）在 1.0 的生命药剂回复惩罚由总降 40–60% 恶化至 60–70%（可神圣洗）。",
    ),
    (
        "immaculate adherence",
        "pob2_1_0_drift_immaculate_adherence",
        "high",
        "Immaculate Adherence Divinity Regeneration drops 25% -> 8% of Base Divinity and maximum "
        "Divinity penalty worsens 20% -> 50% reduced per Corrupted Item Equipped in 1.0.",
        "无瑕恪守（Immaculate Adherence）在 1.0 神性回复率由 25% 降至 8%，"
        "且每件已装备腐化装备降低最大神性由 20% 恶化至 50%。",
    ),
    (
        "runeseeker's call",
        "pob2_1_0_drift_runeseekers_call",
        "high",
        "Runeseeker's Call Socketed Rune effect is halved from 200% -> 100% increased in 1.0 "
        "(and The Stars Answer Large Stars Lv20 damage drops 601–902 -> 394–592 Phys/Cold).",
        "符文追寻者召唤在 1.0 的镶嵌符文效果由 200% 砍半至 100%"
        "（且群星回应大星 20 级伤害由 601–902 降至 394–592）。",
    ),
    (
        "doryani's prototype",
        "pob2_1_0_drift_doryanis_prototype",
        "high",
        "Doryani's Prototype now imposes -20% to -40% Lightning Resistance in 1.0 and can no "
        "longer gain the cultivated Lightning Resistance modifier.",
        "多里亚尼之型在 1.0 新增 -20% 至 -40% 闪电抗性，且无法再获得培植闪电抗性词缀。",
    ),
)
