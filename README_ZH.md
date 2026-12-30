<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/wordmark-light.svg" />
  <img alt="poe2brain — 搭配 pob4agents 使用的流放之路 2 15 工具轻量伴侣 MCP 套件" src="docs/assets/wordmark-light.svg" width="476" />
</picture>

<p>
  <a href="https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI&labelColor=1c1917" alt="CI" /></a>
  <a href="#15-个伴侣-mcp-工具一览"><img src="https://img.shields.io/badge/MCP-15%20个伴侣工具-b4832c?style=flat-square&labelColor=1c1917" alt="15 个伴侣 MCP 工具" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0--only-57534e?style=flat-square&labelColor=1c1917" alt="GPL-3.0-only" /></a>
</p>

<p>
  搭配 <a href="https://github.com/Path-of-Agents/pob4agents"><code>Path-of-Agents/pob4agents</code></a> 使用的 15 工具流放之路 2 轻量伴侣 MCP 套件 —— 零内置 PoB2 Lua 引擎、零编译依赖、绝不碰 <code>POESESSID</code>。
</p>

<p>
  <a href="README.md">English</a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a> ·
  <a href="llms.txt">llms.txt</a>
</p>

</div>

[`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents)（`pob2`）负责无头 PoB2 LuaJIT 计算、what-if 对比、做装概率与市集查询。**`poe2brain`** 提供 15 个零冲突伴侣 MCP 工具，把离线模拟连上实时经济与刷图闭环：构筑感知下一里程碑差量过滤器、直接吞入 `shopping-list`/`craft plan-v2` 的实时升级与做装 EV 排序（含 `hours_to_fund` 刷图小时估算）、poe.ninja 天梯与时光机、通货/金币梯套利、异界刷图 Div/hr、离线 PoE2 1.0 SQLite 真值库，以及带可运行 `pob2` 验证片段的机制组合发现。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg" />
  <img alt="poe2brain 与 pob4agents 双栈架构图" src="docs/assets/architecture-light.svg" width="100%" />
</picture>

## 双栈快速上手（`pob4agents` + `poe2brain`）

两套 MCP 并行挂载，零工具重名（`pob4agents` 10 个引擎工具 + `poe2brain` 15 个伴侣工具；需 `pob2 >= 0.3.0` 与 PoE2 `1_0` 天赋树）：

```bash
# 1. 检查 poe2brain 与本地 pob4agents 双栈就绪状态
uvx poe2brain status --json
uv run poe2 doctor --json

# 2. 一键写入双栈 MCP 配置（支持 Cursor / Claude Code / Antigravity / Codex / Trae / Cherry Studio / Generic）
uv run poe2 setup-mcp --with-pob4agents --client cursor --client claude
uv run poe2 setup-mcp --with-pob4agents --client generic --dry-run
# 或对接已运行的 pob2-mcp Streamable HTTP 端点：
uv run poe2 setup-mcp --with-pob4agents --pob4agents-url http://127.0.0.1:38420/mcp --client generic
```

<details>
<summary>本地克隆安装、Cherry Studio 复制与手动 <code>mcp.json</code> 配置</summary>

```bash
git clone https://github.com/lifan-builds/poe2brain.git && cd poe2brain
uv sync
uv run poe2 setup-mcp --with-pob4agents --client cherry --copy
```

```json
{
  "mcpServers": {
    "pob4agents": { "command": "/path/to/pob2", "args": ["mcp"] },
    "poe2brain": { "command": "uvx", "args": ["poe2brain-mcp"] }
  }
}
```

更多中文安装与国服指南见 [docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)、[docs/zh/QUICKSTART_WINDOWS.md](docs/zh/QUICKSTART_WINDOWS.md) 与 [docs/zh/PLAYBOOKS.md](docs/zh/PLAYBOOKS.md)。

</details>

## 经典 5 步双栈 Agent 工作流

1. **天梯拉取与时光机定位（`poe2brain`）**：调用 `poe2_status`（校验 `dual_stack_ready`）→ `poe2_ninja_search` / `poe2_meta_ladder` → `poe2_ninja_character(probe_timeline=true)` 获取可验证的 PoB2 分享码与成长时间线。
2. **无头 PoB2 模拟（`pob4agents`）**：交由 `poe2_import_build`、`poe2_diagnose_build`、`poe2_what_if`、`poe2_craft_and_item`、`pob2 trade shopping-list --json` 与 `pob2 craft plan --json`（`plan-v2`）算出精确 DPS/EHP 增量与做装命中率。
3. **实时市价、做装 EV 与刷图小时（`poe2brain`）**：将 `shopping-list` / `craft plan` JSON 直接送入 `poe2_evaluate_upgrades`，输出实时神圣/崇高价格、**每神圣 DPS / EHP**、**做装均值 / P80 / P90 vs 直买结论**，以及结合实时 `poe2_farming_strategy` 产出的 **`hours_to_fund`**。
4. **机制组合发现与实测验证（`poe2brain` → `pob4agents`）**：运行 `poe2_discover_combos` 并在 `pob4agents` 直接执行生成的 `pob2 ground` / `pob2 what-if` 验证命令，同时通过 `poe2_farming_strategy` 与 `poe2_scan_arbitrage` 筹集升级通货。
5. **下一里程碑差量过滤器（`poe2brain`）**：把当前 `build_profile` 与目标 `milestone_profile`（或 `probe_timeline=true` 报告）传入 `poe2_filter_generate` → `poe2_filter_validate`，只高亮下一档升级底材、追梦暗金、兆示与抗性/属性缺口。

## 15 个伴侣 MCP 工具一览

全部 15 个工具直接暴露在 `poe2brain-mcp`，零二次懒加载、与 `pob4agents` 零命名冲突：

| 模块 | MCP 工具 | 核心能力 |
| :--- | :--- | :--- |
| **过滤器** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate` | 主题/色盲安全/语音包预设、`build_profile` + `milestone_profile` 下一里程碑差量编译、NeverSink 派生与 PoE2 1.0 语法校验 |
| **poe.ninja** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | SC/HC/SSF/HCSSF 实时快照、带 `!` 排除与预设（`sleeper` 等）的构筑搜索、角色 PoB 与时光机时间线 |
| **市场、升级与刷图** | `poe2_market_economy`, `poe2_evaluate_upgrades`, `poe2_scan_arbitrage`, `poe2_farming_strategy` | 汇率/走势/异动/Boss EV、直连 `pob2` `shopping-list` 与 `craft plan-v2` 的升级性价比/做装 EV（`mean`/`P63`/`P80`/`P90`）与 `hours_to_fund`、通货/金币梯套利与异界刷图 Div/hr |
| **知识与发现** | `poe2_search_knowledge`, `poe2_meta_ladder`, `poe2_discover_combos` | 离线 PoE2 1.0 SQLite + FTS5（六语词条）、官方补丁与维基、升华占比与需求信号、MIG M1–M5 组合与可运行 `pob2 ground`/`what-if` 片段 |
| **运行状态** | `poe2_status` | 双栈就绪自检（`pob4agents >= 0.3.0` + `1_0` 天赋树兼容）、离线 SQLite 状态、目标版本、默认赛季与 GGG 限流观测 |

<details>
<summary>常用伴侣 CLI 管道命令（<code>poe2</code> 支持 <code>--json</code>、<code>--compact</code>、<code>--fields</code>）</summary>

```bash
uv run poe2 filter generate --build-profile current.json --milestone-profile next_milestone.json --out next.filter
uv run poe2 ninja search --preset sleeper --limit 5
pob2 trade shopping-list --target main --json | uv run poe2 econ evaluate - --stage mid --json
pob2 craft plan --base "Gemini Bow" --ilvl 82 --want "increased Physical Damage" --buy-price 1000 --json | uv run poe2 econ evaluate - --json
uv run poe2 econ arbitrage --budget 5d --gold 80000 --json
uv run poe2 econ farming --stage mid --json
uv run poe2 discover run --live --top-k 15 --json
```

</details>

## 安全与开源协议

- **严格游戏外边界与 GGG ToS 合规：** 零 `POESESSID`、零读内存、零 OCR、零输入自动化。
- **精简前归档：** 委派 PoB2 Lua 引擎前的完整历史版本永久归档于 Git Tag `archive/pre-route2-full`。
- **协议：** `GPL-3.0-only`（第 7 条署名条款见 [ATTRIBUTION.md](ATTRIBUTION.md)）；内置 Agent 技能包 `.agents/skills/poe2brain/` 采用 MIT 协议。
