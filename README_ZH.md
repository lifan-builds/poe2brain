<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — pob4agents 的流放之路 2 轻量伴侣工具与 MCP 套件" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![游戏支持](https://img.shields.io/badge/游戏-流放之路2%20(PoE2)-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![15 个伴侣 MCP 工具](https://img.shields.io/badge/MCP-15%20个伴侣工具-38bdf8?style=flat-square)](#15-个伴侣-mcp-工具一览)
[![搭配 pob4agents](https://img.shields.io/badge/搭配使用-Path--of--Agents%2Fpob4agents-22c55e?style=flat-square)](https://github.com/Path-of-Agents/pob4agents)
[![免费开源](https://img.shields.io/badge/协议-GPL--3.0--only-e11d48?style=flat-square)](LICENSE)

<h3>
  搭配 <a href="https://github.com/Path-of-Agents/pob4agents"><code>Path-of-Agents/pob4agents</code></a> 使用的 15 工具流放之路 2 轻量伴侣 MCP 套件 ——<br/>
  零内置 PoB2 Lua 引擎、零编译依赖、绝不碰 <code>POESESSID</code>。
</h3>

<p>
  <a href="README.md">English</a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a>
</p>

</div>

## 和 `pob4agents` 的双栈协同（1+1>2）

- **[`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents)（`pob2`）** 负责无头 PoB2 LuaJIT 引擎、DPS/EHP 模拟计算、what-if 对比、做装概率与市集查询。
- **`poe2brain`** 聚焦为轻量 **15 工具零冲突伴侣套件**，把离线算力直接连上实时经济、构筑专属过滤器与刷图闭环：
  - **构筑感知过滤器工坊**（`build_profile` 直连 `pob4agents` / `poe2_ninja_character` JSON，精准高亮底材、追梦暗金/机会石底材、兆示/做装通货与抗性/属性缺口，叠加主题、色盲安全校验、语音包、NeverSink 派生与 1.0 语法校验）
  - **实时市价升级与做装 EV 排序**（`poe2_evaluate_upgrades` 融合 `pob4agents` DPS/EHP 增量与实时神圣/崇高/兆示/精华价格，计算每神圣 DPS/EHP 性价比及做装均值/P80/P90 vs 直买建议）
  - **poe.ninja 天梯与构筑洞察**（SC/HC/SSF 实时快照、带 `!` 排除与黑马预设的构筑搜索、角色时光机时间线）
  - **实时经济、通货套利与刷图策略**（崇高/神圣汇率、7 日价格走势、异动扫描、每日回放、终局 Boss 门票 EV、通货链/金币梯套利与异界刷图排序）
  - **离线 PoE2 1.0 真值库、机制组合发现与双栈检测**（SQLite + FTS5、六语词条解析、补丁日志、社区维基、MIG 组合扫描与 `poe2_status` 实时双栈就绪检测）

## 1 分钟双栈上手（纯 Python，零 C / Lua / Rust 编译）

```bash
uvx poe2brain status --json
# 或本地安装运行：
git clone https://github.com/lifan-builds/poe2brain.git && cd poe2brain
uv sync
uv run poe2 setup-mcp --client cherry --copy
```

典型五步双栈工作流：**天梯搜构筑（`poe2brain`）→ PoB2 无头模拟（`pob4agents`）→ 实时物价与做装 EV 排序（`poe2_evaluate_upgrades`）→ 市集狙击与刷图/套利筹资 → 构筑专属过滤器（`poe2_filter_generate(build_profile=...)`）**。

## 15 个伴侣 MCP 工具一览

| 模块 | MCP 工具 | 用途 |
| :--- | :--- | :--- |
| **过滤器** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate` | 主题/音效/严格度预设、构筑感知（`build_profile`）与实时物价编译、NeverSink 派生与 PoE2 1.0 语法校验 |
| **poe.ninja** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | 实时天梯快照、构筑搜索（支持 `!` 排除与预设）、角色信息与时光机时间线 |
| **市场、升级与刷图** | `poe2_market_economy`, `poe2_evaluate_upgrades`, `poe2_scan_arbitrage`, `poe2_farming_strategy` | 汇率/报价/走势/异动/Boss EV、DPS/EHP 每神圣性价比与兆示做装 EV 对比、通货套利梯与异界刷图策略 |
| **知识与发现** | `poe2_search_knowledge`, `poe2_meta_ladder`, `poe2_discover_combos` | 离线 PoE2 1.0 数据库与补丁/维基搜索、升华占比与需求信号、MIG 机制组合与结构扫描 |
| **运行状态** | `poe2_status` | 双栈就绪状态（自动探测本地 `pob4agents`）、本地 SQLite 数据库状态与 GGG 限流观测 |

## 安全与开源协议

- 严格遵守游戏外边界：零 `POESESSID`、零读内存、零 OCR、零输入自动化。
- 精简前的完整历史版本永久归档于 Git Tag `archive/pre-route2-full`。
- 协议：`GPL-3.0-only`（第 7 条署名条款见 [ATTRIBUTION.md](ATTRIBUTION.md)）；Agent 技能包 `.agents/skills/poe2brain/` 采用 MIT 协议。
