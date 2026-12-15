# 流放之路 2 (PoE2) 六大实战工作流手册

本手册整理了 `poe2brain` 最常用的实战命令与 **PoE1 → PoE2 防踩坑铁律**，既可以直接在终端运行，也可以作为你给 AI 助手下达复杂任务时的参考蓝图。

---

## 铁律速查：PoE2 与流放 1 最大的 8 个区别

1. **伤害转化只吃转化后加成：** 两步转化（技能 → 装备/天赋），**没有流放 1 的双重加成**；持续伤害（DoT）不可转化。
2. **装备品质是独立乘区 (`MORE`) 且单件上限 `50%`：** 武器与护甲品质按 `1% MORE` 独立放大局部物理/防御，**1.0 单件物品品质硬上限提高至 `50%`**（古灵使徒等外部赋予的技能品质不受限）。**裂痕戒指防踩坑：** 裂痕戒指自带 40% 品质上限 + 瓦尔催化注能器（+10%）已满 50%，**切勿**对其使用 `裂痕精髓 (Essence of the Breach)`（1.0 变为锁定的**分裂前缀**，浪费 10% 品质并锁死分裂/锻印位）。
3. **格挡基础上限是 `50%`（不是 75%）：** 偏斜（Deflection）独立于闪避，命中后固定减免 `40%` 击中与异常伤害。
4. **能量护盾（ES）机制巨变：** 混沌伤害对 ES 造成 **2 倍伤害**（但不直接穿盾）；**流血和中毒都会直接穿透 ES 扣生命**（低血非 CI 护盾号极易被流血/中毒秒杀）。
5. **辅助宝石机制 (`0.3+` / `1.0`)：** 普通辅助分 `I / II / III` 阶，**多个技能可以重复装同名普通辅助**；只有**血脉辅助（Lineage Support）**与全局光环精魂辅助全角色限装 1 颗；1.0 移除了 50 颗旧辅助（如精确暴击/无情暴击/动荡/净化等）并新增 70+ 辅助与兜帽人宝石重塑。
6. **通货本位是崇高石 (`Exalted = 1.0`) 与 1.0 做装铁律：** 工艺台、改造石、重铸石、链接石、化石均不存在；**已移除的 EA 陷阱**：同质化预兆（0.4）、重组器（0.5）、4 种仪式混沌引路石预兆（1.0）、全 4 阶视觉符文（1.0）、王卫传承（1.0）。**1.0 核心新通货：** 13 种**锻印（Forgemarks，在重铸台/锻造台将指定垃圾词条重铸为**分裂词条**，已分裂装备不可使用；普通≤ilvl 64，高阶 floor 35，完美 floor 50，第 1–2 章升级锻印≤ilvl 35 升一阶）与 4 种**血瓶（Bloodmarks，仅限后缀、floor 65、每件限 1 个，出专属血铸分裂后缀）**；**熔剂（烈火/寒冰/雷电/虚空熔剂）** 同阶互换单一抗性且不会生成重复抗性；**圣化预兆**调整为 `78%–122%` 倍率；**分裂石**严格要求 `≥4` 条**非亵渎**可分裂词条（3 词+1 亵渎垫词已失效）。
7. **词缀阶级 `T1` 是最好 (`display_tier = 1`)：** 自 `0.2.1` 起游戏内展示的 `Tier 1` 即最高阶词缀（内部数据 `internal_rank_asc = 1` 才是最低阶），`poe2brain` 统一展示游戏内口径 `display_tier`。
8. **引路石复活次数：** `0–6` 词条分别对应 `5–0` 次复活（6 词满词条 = `0` 次复活，暴毙即炸图）。

---

## 工作流 1：赛前/开服黑马乘区扫描 → 软核交易天梯 `90+/All` 爬梯比与过渡快照

> **软核交易（Softcore Trade）铁律**：赛前与 Day-0 必须**先跑机制乘区扫描器**（`poe2 wiki sleepers`），再与中文（B 站最新发布机制向 UP / NGA）+ 英文（Mobalytics / Reddit）双技能联动理论三角互证；开服后同时核对 `lv90_to_all_ratio`（`90+/All` 冲级倍增比）过滤“剧情人气陷阱”；遇到 `sheet_dps_unreliable: true` 的复合机制 BD（碎片合并、`more rapidly` 加速持续伤、资源/热量翻倍、地面 150% 武器伤继承），**严禁凭 PoB2 单技能裸面板淘汰**！

```bash
# 0. 【赛前 / Day-0 必跑】扫描补丁差分 × 解包 skill_mechanics × 异品质 × 瞬回溢出暗金黑马
uv run poe2 wiki sleepers --limit 10 --json

# 1. 搜索软核交易冷门高移速黑马 BD（自动豁免 90+ 级 sheet_dps_unreliable 复合机制 BD 的裸面板门槛）
uv run poe2 ninja search --preset sleeper --limit 5

# 1b. 核对软核交易天梯占比与 90+/All 冲级倍增比（lv90_to_all_ratio，剔除 HC/SSF 权重干扰）
uv run poe2 wiki meta --json

# 2. 自定义反向排除（逗号分隔，前缀 ! 表示排除）
uv run poe2 ninja search \
  --ascendancy "!Gemling Legionnaire,!Deadeye" \
  --unique "!Temporalis,!Mageblood" \
  --sort mobility --limit 10

# 3. 探测目标大佬的时间机器快照，自动定位最省钱的过渡周（stepping_stone_label）
uv run poe2 ninja character "<poe.ninja角色链接>" --probe-timeline

# 4. 把过渡周装进 early、终局装进 main，精准对比装备/天赋差异与金币洗点成本
uv run poe2 ninja character "<poe.ninja角色链接>" --timemachine week-2 --load-pob --slot early
uv run poe2 ninja character "<poe.ninja角色链接>" --load-pob --slot main
uv run poe2 pob compare --slot-a early --slot-b main --dewater
```

---

## 工作流 2：PoB2 真实面板体检（含未建模复合乘区 & 单武器双套装拆树） → 词缀溯源 → 辅助与范围珠宝优化

```bash
# 1. 剥离虚假战神配置，输出完整 JSON 检查 sheet_dps_unreliable / unmodeled_combo_factors（避免仅凭未建模复合机制的裸面板淘汰构筑）与前 5 大瓶颈
uv run poe2 pob audit --slot main --json --full

# 1b. 核对单武器锁双武器套装（Ⅰ 主输出 / Ⅱ 铺垫冷却范围，Weapon 1 Swap 锁同一把武器）的天赋点利用与切套安全性
uv run poe2 pob tree --mode weapon-set --slot main --json

# 2. 硬核 / 巅峰 Boss 生存审计（查一击线、流血中毒穿盾、护符与防御洗点）
uv run poe2 pob hc-audit --slot main --top-nodes 5

# 3. 拆解任意属性（FullDPS / EnergyShield / ManaCost / CritChance）的精确来源
uv run poe2 pob calc-breakdown FullDPS --slot main

# 4. 全量扫描可用辅助宝石（控制未切割阶数 & 过滤血脉冲突）
uv run poe2 pob supports --slot main --max-tier 3 --exclude-conflicts

# 5. 遍历全天赋盘珠宝孔 × 环径，寻找「可控蜕变」或「抗衡黑暗」最佳插孔
uv run poe2 pob radius-jewels --jewel "Controlled Metamorphosis" --slot main

# 6. 无损假设沙盒：借大佬某件装备或改词缀测收益（不加 --apply 自动回滚）
uv run poe2 pob what-if --slot main --borrow-from ref --borrow-slot "Weapon 1" --scenario-matrix
```

---

## 工作流 3：属性性价比精选直买 (Top-K Picks)、预算内 PoB2 找提升 & 四倍仓一键分拣

> **铁律（严禁甩原始列表 / 单看最低价 / 泛泛链接）：** 国际服购买装备、暗金（如兽腹 / 火花之花）、珠宝、首饰、技能与辅助宝石时，**必须精选最多 Top 2–3 件属性性价比最高的挂单**（若符合条件的挂单不足 2 件，即仅返回 0 或 1 件，则如实汇报实际命中的挂单并说明数量不足，绝不编造挂单），并严格遵守两条市集铁律（国服因市集需登录会返回 `top_picks=[]` 与 `fallback_search_url`，请改为复制装备文本走离线 `poe2 trade import-text` / `poe2_plan_upgrades` 排序并明确提示缺少直达购买链接）：
> 1. **卖家锁定缩小搜索链接 (`buy_url`)：** 每条精选必须展示 `item_name`、卖家账号 `seller_account`、精确词缀与分位、统一崇高/神圣价格、同档中位价折扣（及 PoB2 每崇高提升率），且 `buy_url` 锁定 `trade_filters.filters.account.input = seller_account`（配合精确名称/基底、挂单状态、一口价、`ilvl`、孔数及至多两条关键词缀下限），另附 1 条更宽的阈值兜底搜索链接 `fallback_search_url` 防售罄。由于 Trade2 URL 不包含挂单 ID，同一卖家的多件同价相似装备仍可能同时命中，购买前请务必核对具体挂单与词缀数值。
> 2. **双路采集 (`price: asc` + `price.max` 内属性降序) 与全词缀层评分：** 绝不只看 `price: asc` 首页的 2C 零孔白板垃圾！在 `price.max` 预算上限内尝试同时合并「最低价」与「高词缀 / 加权和 / 带孔降序」两路候选并去重（若第二路请求报错或触发限流，工具会输出告警及 `retry_after_seconds` 并仅返回第一路结果，此时高数值挂单可能未被采样），且完整解析评分 PoE2 **全部词缀层**——包括已镶嵌符文/魂核 `runeMods`（如兽腹自带双孔 `+111 最大生命` 或奥尔杜尔遗产符文）、项链预涂油 `enchantMods`、瓦尔腐化词缀、`implicitMods`、`desecratedMods`（亵渎）、`fracturedMods`（分裂）、孔数 `sockets` 与品质 `quality`。

```bash
# 0. 属性性价比精选直买（默认 --top-k 3，自动去重同卖家刷屏、识别暗金 SQLite 词缀区间与同档中位价折扣）
uv run poe2 trade picks --unique "Belly of the Beast" --max-price 50ex --top-k 3
uv run poe2 trade picks -c ring -s "life >= 70" -w "total res:2" -w "life:1" --max-price 30ex
uv run poe2 trade picks --shopping-list shopping.json --top-k 3

# 1. 自动按 PoB2 真实边际权重搜市集，自动给未腐化装备补满 20% 品质 + 孔位 + 高级符文
#    加 --curate 直接输出 Top 3 最高性价比直买推荐
uv run poe2 trade upgrades \
  --equip-slot "Weapon 1" \
  --max-exalted 50 \
  --slot main \
  --curate --top-k 3

# 2. 单件装备 Ctrl+C 实时估价（结合全服行情并标记压价异常号）
uv run poe2 trade check --file item.txt

# 3. 四倍仓批量分拣（把多件 Ctrl+C 粘进 dump.txt）
uv run poe2 trade triage --file dump.txt --min-exalted 5
```

---

## 工作流 4：1.0 精确做装决策（锻印 / 熔剂 / 买 vs 做 + 九大槽位实战蓝图）

```bash
# 1. 查看低/中/高本金最赚钱的 PoE2 1.0 做装项目（含陷阱武器/箭袋/权杖/法杖/鞋子等）
uv run poe2 craft profit --budget mid

# 2. 半成品抢救与 1.0 锻印/熔剂概率核算（默认开启 --protect-existing 防砸毁）
uv run poe2 craft odds --base "Masterwork Trap" --ilvl 82 --lever "Sovereign Iron" --target "+2 to Trap Limit"
uv run poe2 craft odds --base "Prismatic Ring" --ilvl 80 --lever "Blazing Flux" --item-text "$(cat ring.txt)"

# 3. 规划完整做装策略（Hypergraph SSP v2 支持 --flex / --jackpot），对比市集买价给 Buy/Craft 结论
uv run poe2 craft plan-v2 \
  --base "Galvanic Wand" --ilvl 81 \
  --want "+4 to Level of all Lightning Spell Skills" --want "Cast Speed" \
  --buy-exalted 1200 --sims 3000

# 4. 探测最佳物品等级甜点（防高 ilvl 词池稀释，例如 +3 技能项链卡 ilvl 75）
uv run poe2 craft sweetspot --base "Solar Amulet" --target "+3 to Level of all Spell Skills"
```

### 1.0 买 vs 做决策准则与九大热门槽位做装蓝图

- **直接买成品：** 市集可买价 ≤ `1.05 × expected_cost_exalted` 时直接买，规避 `p80` 脸黑风险；稀有前置底材（命中率 <1%）优先买市集现成分裂底再自己收尾。
- **收尾顺序铁律：** 品质（最高 50%）→ 催化剂 → 可覆盖符文/魂核 → **最后**再做不可逆锁定（圣化 `78%–122%` 或瓦尔腐化）；**绑定镶嵌（Socket-Bound）** 的奥尔杜尔遗产符文与阿斯垂德的创造不可覆盖、不可打进武圣符文经脉。

| 槽位 | 推荐 1.0 底材与 `ilvl` | 核心目标词条 | 1.0 实战路径与防踩坑要点 |
|---|---|---|---|
| **物理/投射弓** | 双子弓 (`Gemini Bow`, +50% 额外箭)、狂热/守护者弓 (`ilvl 82`) | T1 物理% (`170–179%`)、额外箭 (`175–200%`)、局部暴击率% (`57–66%`)、`+2 攻击技能` | 魔法洗出额外箭或 T1 物理% → 凑满 **4 条非亵渎**词条分裂（25%）→ 左旋结晶+完美战斗精髓 (`+2 攻击`) + 完美闪电/烈焰精髓 (`15–20% 额外`) + 库尔加颌骨（30–40% 箭袋加成）。1.0 武器暴击改为**局部 `% increased`**，星界合金改为暴击率（不再给攻速）。 |
| **箭袋** | 脏腑箭袋 (`Visceral`, 暴击)、精制箭袋 (`Primed`, 攻速) (`ilvl 81–82`) | `+1 投射物技能`（后缀 req 5）、额外箭 (`ilvl 80`)、弓伤 (`41–45%`, `ilvl 81`)、投射速度 (`36–40%`, `ilvl 82`) | `+1 投射物技能` 仅需 `req 5`，**必须用普通蜕变/增幅**（高阶/完美 floor 55/70 命中率为 0%！）→ 左旋结晶+神秘合金（25–35% 连锁）+ 歇斯底里精髓（36–40% 弓伤）→ 乌拉曼左旋亵渎（投射速度套用弓伤 100%）。1.0 已移除箭袋顶阶 `ilvl 75` 附加元素点伤（仅留 ≤ilvl 65 阶与 `Flaring` 物理）。 |
| **闪盾胸/头** | 朴素战衣 (`Austere Garb`) / 驯鹰者夹克 (`5% 移速`) / 羽织长袍；狞笑面具 (`Grinning Mask`, `ilvl 80–82`) | T1 闪盾%、精魂 (`+47–61`)、胸甲生命 (`+225–250`)、库尔加蓝承伤后缀 (`10–20% MoM`) | 完美蜕变/增幅洗精魂或 T1 闪盾 → 高阶强化精髓上防御% → 左旋完美崇高补第 3 前缀 → 库尔加右旋肋骨出 MoM；未分裂的 3 好词装可用**不死皮革（Undying Hide）**锻印定向替换垃圾词条。狐狸神像插胸甲不再给自己 `+5%` 技能品质。 |
| **+精魂项链** | 烈阳护身符 (`Solar Amulet`)、星辰护身符 (`ilvl 75` 卡级!) | `+(47–50)` 精魂前缀 + `+3 全法术/投射/近战/召唤技能`（`ilvl 75`）、全局防御 (`20–30%`)、胸甲 ES% | **洗 `+3 技能` 必须卡 `ilvl 75` 底材**（阻断 8,850 权重的高级稀释词条）→ 左旋富豪 + 左旋结晶+完美强化精髓（全局防御）→ 库尔加左旋锁骨（胸甲 ES%）→ 歪抗性直接用**烈火/寒冰/雷电/虚空熔剂**同阶转换。 |
| **移速鞋** | 丝克玛凉鞋 (`Sekhema Sandals`)、匕足鞋 (`Daggerfoot Shoes`, `ilvl 82` / 双孔 `ilvl 80`) | `35% 移速` (`ilvl 82`) 或 100% 稳定 `30% 移速 + 60% 镶嵌物效果`（双孔底） | 冲 `35% 移速` 用完美蜕变/增幅（`floor=70` 剔除低阶词池，前缀命中率约 16.7%）→ 高阶强化精髓；双孔低中成本用高阶抗性精髓 + 垫 2 前缀 → 左旋结晶+恐惧精髓（60% 镶嵌效果）+ 歇斯底里精髓（30% 移速），0 赌脸。 |
| **戒指** | 棱光戒指、生稳戒指 (`+1% 最大抗`)、裂痕戒指 (`ilvl 75–80`) | 1.0 加强 T1 元素/混沌伤 (`35–40%`, `ilvl 75`)、施法速度 (`19–20%`)、混沌抗、`+20% 品质上限` | 非裂痕戒指冲 50% 品质：高阶毁灭精髓（混沌抗）→ 垫 2 前缀 → 左旋结晶+迅捷合金（7–9% 攻速）+ 裂痕精髓（`+20% 品质上限`，**分裂锁定** + 瓦尔催化 +10% = 50%）→ 库尔加锁骨。**切勿对裂痕戒指打裂痕精髓！** |
| **陷阱武器 (1.0 双手)** | 杰作陷阱 (`Masterwork Trap`, +1 上限)、机械陷阱 (`Mechanised Trap`, +1 冷却次数) (`ilvl 81–82`) | `+2 陷阱上限`（后缀 `ilvl 70`）、陷阱冷却恢复 (`32–38%`, `ilvl 80`)、`+5 陷阱技能`（后缀 `ilvl 81`）、双手 `+3 攻击` & `25–33% 额外` | 完美蜕变/增幅（`floor=70`）洗 `+2 陷阱上限` → 左旋富豪+垫 2 前缀 → 左旋结晶+双手**完美战斗精髓 (`+3 攻击技能`)** + 双手**完美闪电/烈焰/寒冰/磨损精髓 (`25–33% 额外`)**。**铁律：** 陷阱吃武器锻印（君王铁锭）与科马凯血瓶，但**不吃任何维里西姆合金、深渊精髓或完美迅捷精髓**。 |
| **法杖 / 法器** | 电弧/虹吸等标签过滤法杖、符文大师符文叉 (`+2 法术投射`)、塔萨利亚法器 (`ilvl 80–81`) | **1.0 前缀** `+4` 单系/`+3` 全法术（法杖）、`+1` 法术（法器 `req 33`）、**`% More` 法伤**（法杖纯 52–57%+复合 25–28% 最高 2.01x） | 标签过滤法杖完美蜕变洗 `+4` 单系法术**前缀** → 右旋富豪+垫 2 后缀 → **跨侧右旋结晶**+星界合金（`+1 全法术+蓝` 前缀）+ 超凡合金（`26–31% 施法+额外冰` 后缀）→ 阿曼纳姆左旋颌骨（74–89% 元素伤）。法器 `+1 法术` 为 `req 33`，**禁用高阶/完美蜕变**。 |
| **召唤权杖** | 圣洁权杖 (`Hallowed Sceptre`, `ilvl 78–82`) | **1.0 前缀** `+4 全召唤技能` (`ilvl 78`)、精魂% (`61–65%`, `ilvl 82`)、光环效果 (`15–20%`)、木偶大师层数 (`+3–4`) | 完美蜕变洗 `+4 召唤技能` 前缀 → 右旋富豪+垫 2 后缀 → 右旋结晶+完美统御精髓（15–20% 光环幅度）+ 符文缚者合金（`+3–4` 木偶大师上限）或君主合金（20–30% 镶嵌效果）。 |

---

## 工作流 5：藏身处金币复利套利 & 全场景仓库/商店正则

```bash
# 1. 统一 --budget（支持崇高 500 或神圣 5d）与 --gold 扫描当前套利机会
uv run poe2 econ arbitrage --budget 5d --gold 50000

# 2. 本金滚雪球复利阶梯（例如 500 崇高 + 8 万金币冲击 40 神圣）
uv run poe2 econ arbitrage --budget 500 --gold 80000 --ladder-target-divine 40

# 3. 通用 PoE2 仓库/商店搜索正则（10 大域，支持 ≤250 字符或 ≤50 紧凑模式、词缀阶数与数值阈值）
uv run poe2 wiki regex --domain item --must "movement speed >= 30,t1-t2 chaos resistance"
uv run poe2 wiki regex --slot main --domain waystone
```

---

## 工作流 6　从现有过滤器创建自己的版本

优先选自己已经在用的 PoE2 过滤器。第一次使用可以从 NeverSink 的半严格版开始。`--base-only` 沿用底版的显示优先级。省略样式参数会保留原有配色和声音。这条路径无需查询市集价格。

```bash
# 1. 从 NeverSink 建立副本；已有底版可把 semi_strict 换成本地 .filter 路径
uv run poe2 filter restyle semi_strict --base-only --out my_build.filter

# 2. 在副本上修改配色与声音，并预览
uv run poe2 filter restyle my_build.filter --base-only --look "暗黑金色 中文语音播报" \
  --out my_voice.filter --preview-html preview.html

# 3. 国际服示例：从 NeverSink 添加双人构筑规则及国际服物价规则
uv run poe2 filter restyle semi_strict --slots p1,p2 --out duo.filter

# 4. 单独修复旧版过滤器
uv run poe2 filter heal old_broken.filter --out healed_poe2.filter
```
