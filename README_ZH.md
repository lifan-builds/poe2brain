<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — 流放之路 2 (PoE2) AI 智能引擎" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![准确率基准](https://img.shields.io/badge/PoE2Bench-27.3%25%20%E2%86%92%20100%25-22c55e?style=flat-square)](#准确率实测接入-poe2brain-前后对比)
[![游戏支持](https://img.shields.io/badge/游戏-流放之路2%20(PoE2)-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![65 个 MCP 工具和 150 个 CLI 命令](https://img.shields.io/badge/65%20个%20MCP%20工具-150%20个%20CLI%20命令-38bdf8?style=flat-square)](#完整工具与命令速查)
[![平台](https://img.shields.io/badge/支持系统-Windows%20%7C%20macOS%20%7C%20Linux-64748b?style=flat-square)](#windows--macos-3-分钟上手)
[![免费开源](https://img.shields.io/badge/协议-GPL--3.0--only%20完全免费开源-e11d48?style=flat-square)](LICENSE)

<h3>
  给 Claude Code、Cursor、Antigravity、Codex、Cherry Studio 装上<br/>
  真正的《流放之路 2》(PoE2) 本地 PoB2 与市集大脑 —— 拒绝 AI 幻觉，绝不碰 <code>POESESSID</code>。
</h3>

<p>
  <a href="README.md">English</a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a> ·
  <a href="docs/zh/CN_FREE_SETUP.md"><strong>国内免代理一键装 &amp; 零 JSON 接入</strong></a> ·
  <a href="https://cn.poe2brain.clifan.com/windows.html"><strong>Windows 中文安装教程（国内站）</strong></a> ·
  <a href="docs/zh/AGENT_SETUP.md"><strong>AI 客户端接入 &amp; 提示词</strong></a> ·
  <a href="docs/zh/PLAYBOOKS.md"><strong>六大实战工作流手册</strong></a>
</p>

</div>

> **灵感致谢** · 感谢 [流放降临-某雷](https://space.bilibili.com/2132384) 和 [Path-of-Agents/pob4agents](https://github.com/Path-of-Agents/pob4agents) 带来的启发。该项目支持流放 1，也已推出面向流放 2 的 `p4a2`。`poe2brain` 是独立开发的流放 2 引擎。

---

## 为什么做 `poe2brain`？（告别 AI 拿流放 1 规则胡说八道）

直接拿通用大模型问《流放之路 2》配装、做装或市集捡漏，90% 会翻车：AI 会用流放 1 的老黄历告诉你「75% 格挡上限」「改造石洗词缀」「用工艺台」「用已删除的同质化预兆」，甚至把 PoB 战神勾选的虚高面板当成真实伤害。

**`poe2brain`** 是一套 **完全免费开源、跨平台（Windows 零编译）** 的 PoE2 专属智能引擎：同一套核心同时提供 **150 个 CLI 命令**（`poe2`）与 **65 个 MCP 工具**（`poe2brain-mcp`），把本地后台真跑的 **Path of Building 2**、离线同步的 PoE2 真值数据库、实时市集按 PoB2 权重找提升、做装期望求解器和防崩过滤器工坊直接交给你的 AI 助手。

| 玩家 / AI 常见痛点 | 直接问普通 AI / 手工查表 | 用 `poe2brain` (PoE2) |
| :--- | :--- | :--- |
| **拿流放 1 规则套流放 2** | 瞎编 75% 格挡、工艺台、已删除通货 | **离线 SQLite + FTS5 真值库（PoE2 `1.0.0.5` 瓦尔克拉斯征服者）**：921 条官方弹窗、158 张机制卡片、1,352 宝石 / 528 暗金 / 3,822 实装底材 / 16,454 词缀阶梯 / 5,073 天赋点、10 职业 / 27 升华、单次批量查证（`queries`/`topics`），**支持中文直接搜** |
| **抄到「PoB 战神」水货 BD** | 只看勾满药剂/满感电的虚假面板 | **本地后台真跑 PoB2（原生 `1_0` 天赋树，含决斗者/暗影刺客/深渊巫妖）**：一键**真实攻坚面板体检 (`pob audit`)**（抗性反转/无视抗性反协同审计、神谕必爆 50% 惩罚、1.0 新升华红字提示）+ 前 5 项配装瓶颈 |
| **想找冷门 BD** | 翻来覆去都是那几套热门玩法 | **`poe2 discover run --live`** 扫描本地数据库，找出值得一试的机制组合，检查装备能否共存，标出 PoB2 可能漏算的效果。用 `poe2 ninja anomalies` 还能从已保存的 BD 里找出少见的搭配。 |
| **市集换装怕翻车** | 两件装备单看都有提升，一起穿却不够精魂 | **`poe2 trade picks`** 按性价比挑装备。加 `--verify-pins` 核对链接是否只命中目标挂单，配合 `--from-build` 和 `--joint-cart` 在 PoB2 里整套试穿，检查换装顺序。 |
| **买成品还是自己做** | 半成品标价便宜，做坏几次就可能比成品还贵 | **`poe2 trade picks --include-semi-finished`** 把底材、材料和失败重做的成本算进去，再和能一口价买到的成品比。载入 BD 后，还会核对宝石等级、伤害转换和防御需求。 |
| **过滤器漏底材或进游戏直接报错** | `MapTier` / `Expert` 基底写错崩溃，或漏掉 82 物等/超凡工艺底材 | **7 类崩溃自校验编译器 + NeverSink 自动修复**：实时物价分层、绑定 PoB2 抓 82 物等/超凡底材、中英文语音播报 |
| **担心封号 / Windows 装不上** | 要抠 `POESESSID` Cookie，或在 Windows 折腾 C 编译器 | **零 `POESESSID`、零读内存、零自动交易**（支持本地 PoB2 导入与官方 GGG OAuth 2.1）；**Windows 零编译开箱即用** |

---

## 准确率实测：接入 `poe2brain` 前后对比

我们构建了开源可复现的 **22 题 / 75 项核验** 离线基准测试 **[`PoE2Bench`](benchmarks/README.md)**，覆盖全部六大模块（PoE2 核心机制、中英文升华与国服剪贴板、做装条件词池精算、异界与 50 字符引路石正则、无头 PoB2 真实面板体检/合法 6 连换辅助/HC 审计/符文配平/假设沙盒、过滤器崩溃校验）。两组测试使用**完全相同的旗舰模型（`gpt-6.2-astra`）**、均关闭联网搜索，并向无工具基线组完整提供解码后的明文 PoB2 `.xml`、`.filter` 与剪贴板样本文件：

| 评测指标（同模型 `gpt-6.2-astra`，零联网搜索） | 未接入 `poe2brain` | 接入 `poe2brain` | 提升幅度 |
| :--- | :---: | :---: | :---: |
| **整题完全通过率（Exact Pass）** | 6 / 22 (`27.3%`) | **22 / 22 (`100.0%`)** | **+72.7 pp（提升 `3.7×`）** |
| **分项事实准确率（Sub-Checks）** | 38 / 75 (`50.7%`) | **75 / 75 (`100.0%`)** | **+49.3 pp** |
| **流放 1 / 旧版本幻觉率** | 4 / 22 (`18.2%`) | **0 / 22 (`0.0%`)** | **幻觉清零** |

### 典型实测题目对比（未接入 vs 接入 `poe2brain`）

| 题号 | 真实玩家问题（PoE2） | 未接入 `poe2brain` | 接入 `poe2brain` |
| :--- | :--- | :--- | :--- |
| **Q02** | 被动格挡基础上限、`Glancing Blows`（扫荡打击）效果，以及敏捷装偏斜（Deflection）减伤比例与上限？ | ❌ 幻觉出流放 1 的 `75%` 格挡上限与旧规则 | ✅ **`50%` 格挡上限**、**闪避不幸 / 偏斜幸运**、偏斜 **`40%` 减伤 / `95%` 上限** |
| **Q09** | `82` 物等稀有 `Warmonger Bow` 裸点高阶崇高 vs 完美崇高出 T1 `% 物理伤害`（权重 25）的精确概率与期望次数？ | ❌ 无法计算 PoE2 词池总权重，只能给符号公式 | ✅ **精确词池精算：**高阶 `40,482`（`0.0618%`，`1,619.3` 次）vs 完美 `24,782`（`0.1009%`，`991.3` 次，`1.634×`） |
| **Q10** | `0/2/4/6` 词缀引路石复活次数、碑牌放哪、三位异界大师叫什么，以及 `Sacred Blooms` 生成什么？ | ❌ 把 0 词缀复活误说成 `6` 次，且答不出三位异界大师与 Sacred Blooms | ✅ **`5/4/2/0` 次复活**、碑牌直插地图仪、**`Jado / Hilda / Doryani`**（同启 1 位）、生成**翠绿荒林 / 灵体** |
| **Q12** | 为 CI 能量护盾 BD 编译一条 `<=50` 字符的 PoE2 仓库排除正则（避开全部 6 条致命词缀） | ❌ 把 `!` 写进引号内（`"!m player r\|..."`），游戏内失效 | ✅ **`!"buil\|ever\|of l\|pene\|weak\|player r"`**（**36 字符**，6/6 致命词缀 `0` 漏报、`0` 误伤） |
| **Q17** | 针对已插满 5/5 辅助的亚马逊冰箭 BD，在**可持续攻坚配置**下找出最弱辅助并给出合法 6 连最优替换 + 验证智力需求 | ❌ 无法算出最弱辅助、合法替换 DPS 或重算后的智力需求 | ✅ 自动替换最弱 #4 **`Stoicism II`** → **`Hit and Run`**（`121,674 → 170,344`，**`+40.0%`**）；#2 `Elemental Focus`（`+23.98%`，满足属性需求） |
| **Q19** | 跑离线符文/魂核配平：保留锁孔镶嵌物（Socket-bound），计算补混沌抗所需魂核数与真实换符文后的净 DPS/EHP 变化 | ❌ 套用过时的 `+7%` 塔卡蒂数值（浪费 7 颗而非 3 颗），算不出真实换装净变化 | ✅ 自动锁住 **`Kolr's Hunt`**（`11/12` 可覆盖孔），**3 颗 `Soul Core of Tacati`**（`21% → 60%` 混抗），实测净变化 **`-43,108 DPS / +2,017 EHP`**，离线成本 `null` |
| **Q22** | `what-if` 仅关掉 `multiplierRage=0` 的精确掉伤比例 + 严格离线四倍仓分拣（`--no-live-trade`） | ❌ 心算硬除 `1.30`（算成 `-23.1%`，因漏算狂战/怒气效果误差近 9.5 个百分点） | ✅ 精确算出 **`237,993 → 160,418 (-32.6%)`**；离线分拣：`82` 级白法杖 `3P/3S` 空词缀，低Roll 戒指归入 `salvage_or_vendor` |

> 完整 22 题明细、分模块通过率、原始对话存档（[`benchmarks/results/codex_ab.json`](benchmarks/results/codex_ab.json)）与一键复现命令详见 **[`benchmarks/README.md`](benchmarks/README.md)**：
> ```bash
> uv run python benchmarks/run_benchmark.py score benchmarks/results/codex_ab.json
> ```
>
> **多模型智能体实战执行基准（`PoE-Bench`）：** 除单轮问答外，我们还开源了独立的 Terminal-Bench 风格多步执行评测 **[`lifan-builds/poe-bench`](https://github.com/lifan-builds/poe-bench)**（[在线排行榜](https://poe2brain.clifan.com/bench/)），包含 **22 个 100% 离线确定性任务**（横跨 **Gemini 4、Claude 5.5、GPT-6** 三大家族、累计 `506` 次实测）。未接入 `poe2brain` 时三大家族旗舰均 **`0/30（0.0%）`**，接入后全部可达成 **`100%`**（实测工具增益 **`+83–100 pp`**）。

---

## 实测效果一览

### 1. 一句话挖出「冷门 + 高真实伤害 + 高移速」黑马 BD

```bash
uv run poe2 ninja search --preset sleeper --limit 5
```

```text
     poe.ninja Builds — Active League (matched 59/345 | preset=sleeper | sort=sleeper)
┏━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━┳━━━━━┳━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━┓
┃ Character        ┃ Ascendancy         ┃  Lv ┃ Main Skill        ┃        DPS ┃    EHP ┃  Move ┃
┡━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━╇━━━━━╇━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━┩
│ popyj            │ Pathfinder         │ 100 │ Ice Shot          │ 15,150,400 │ 29,631 │ 1.99x │
│ 一阿克一         │ Pathfinder         │  99 │ Ice Shot          │ 15,093,062 │ 23,467 │ 2.04x │
│ Noxious_Fu...    │ Acolyte of Chayula │ 100 │ Poisonburst Arrow │  5,652,710 │ 36,369 │ 1.71x │
│ EightChall...    │ Shaman             │ 100 │ Spark             │  7,113,825 │ 24,586 │ 1.98x │
│ 风枪锐眼         │ Pathfinder         │ 100 │ Ice Shot          │  3,979,867 │ 21,084 │ 2.17x │
└──────────────────┴────────────────────┴─────┴───────────────────┴────────────┴────────┴───────┘
```

### 2. 像和老玩家聊天一样直接问 AI（接入 MCP 后直接复制使用）

- **找黑马 BD：** *「帮我找当前赛季冷门、不要永恒时刻（Temporalis）、真实攻坚 DPS 高且移速快的 3 套黑马 BD，并找出它们前期最省钱的时光机过渡快照。」*
- **给自己的号体检：** *「导入我本地 PoB2 里最新保存的 BD，跑一次真实面板体检告诉我最大瓶颈是什么，再在 50 崇高以内按 PoB2 权重搜市集能买到的最大武器提升。」*
- **四倍仓一键分拣：** *「我把刚才刷图打的一堆装备 `Ctrl+C` 贴给你，按 5 崇高为界帮我分成立即秒卖、半成品值得做、赌鉴定揭秘、直接分解四堆。」*
- **做装前先算账：** *「我想做一把 82 级法杖要 T1 法伤 + 法术技能等级，帮我算期望成本和 p80 脸黑成本，对比市集直接买划算还是自己做划算。」*
- **防翻车刷图 + 智能语音过滤器：** *「根据我当前槽位 BD 生成一条 50 字符以内的防翻车异界引路石正则，再从 NeverSink 严格版派生一套暗黑金色、抓 82 物等/超凡底材、带中文大货语音播报的严格过滤器。」*

> 更多中文对话模板请见：[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)

---

## 核心架构（六大模块）

```mermaid
flowchart TB
    A["玩家 & AI 助手<br/>Claude Code · Cursor · Antigravity · Codex · Cherry Studio"]
    A -->|JSON 命令行| CLI["poe2 (150 个命令)"]
    A -->|MCP 协议| MCP["poe2brain-mcp (默认 6 个 / 全量 65 个)"]
    CLI --> CORE["Python 3.12+ 强类型核心引擎"]
    MCP --> CORE

    CORE --> P1["1. PoE2 1.0 真值知识库<br/>六种语言的名称检索 · 10 职业 / 27 升华<br/>10 域通用搜索正则 · 批量查证"]
    CORE --> P2["2. 无头 PoB2 引擎<br/>真实面板体检 · 词缀溯源<br/>辅助扫榜 · 范围珠宝 · 假设沙盒"]
    CORE --> P3["3. 实时经济 & 市集捡漏<br/>崇高本位 · PoB2 算真提升<br/>金币复利套利 · 四倍仓分拣"]
    CORE --> P4["4. 精确做装求解器<br/>条件词池 · 蒙特卡洛成本<br/>防砸词保护 · 赚钱做装榜"]
    CORE --> P5["5. poe.ninja 抄作业<br/>每日滚动实算索引 · 意图预设<br/>!反向排除 · 时光机过渡点"]
    CORE --> P6["6. PoE2 智能过滤器工坊<br/>实时物价 · PoB2/82物等/超凡底材<br/>中英文语音播报 · 7 类报错校验"]
```

---

## Windows / macOS 3 分钟上手

> **国内直连卡顿 / 没有付费 Claude？** 见 **[国内免代理一键装 &amp; Cherry Studio / Trae + DeepSeek 零 JSON 接入指南](docs/zh/CN_FREE_SETUP.md)**：自带阿里云/南京大学镜像脚本 `scripts/install_cn.ps1`、`poe2 setup-mcp --profile core`（精简 6 工具，按需加载模块）、`poe2 doctor` 自检、`poe2 update --cn`（1.0 一键更新）与 `poe2 uninstall` 一键卸载。
>
> **不会命令行？最省心的方法（推荐）：** 直接把下面这句话发给你的 AI 编程/桌面客户端（**Claude Code / Cursor / Codex / Antigravity / Trae**），让 AI 全自动帮你装好：
>
> > *「请帮我克隆 `https://github.com/lifan-builds/poe2brain`，按照里面的 `docs/zh/QUICKSTART_WINDOWS.md` 帮我装好 `uv`、执行 `uv sync`、`uv run poe2 bootstrap pob2`，验证 `uv run poe2 version --json` 通过后帮我接好 MCP。」*
>
> 完整 Windows 保姆级避坑文档（含 **`Failed to spawn: poe2` 排查**、PowerShell 中文乱码、本地 PoB2 自动识别）：[docs/zh/QUICKSTART_WINDOWS.md](docs/zh/QUICKSTART_WINDOWS.md)
>
> **国内直连镜像：**
> - **本地安装：** [Windows 国内安装指南](docs/zh/CN_FREE_SETUP.md)。脚本优先通过 ghfast 镜像下载 GitHub 主仓。
> - **免安装轻量网页版：** [cn.poe2brain.clifan.com](https://cn.poe2brain.clifan.com/)（腾讯云 EdgeOne 节点）｜海外主站 [poe2brain.clifan.com](https://poe2brain.clifan.com/)；完整无头 PoB2、本地存档与 MCP 接入推荐使用下方本地安装。

### 第 1 步：安装 `uv`（极速 Python 环境管理器）

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS / Linux:**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

使用 **Claude Desktop** 的用户可从 [Releases](https://github.com/lifan-builds/poe2brain/releases) 下载 `poe2brain-<ver>.mcpb`，双击即可安装。

### 第 2 步：下载并初始化 `poe2brain`

只想先试用，可以直接运行 poe2brain 0.10.2，无需克隆仓库。

```bash
uvx --from poe2brain poe2 doctor
uvx --from poe2brain poe2 wiki search spirit --json
```

长期使用可运行 `uv tool install poe2brain`，然后用 `poe2 bootstrap pob2 --cn` 下载计算引擎。
[Homebrew 配方](Formula/poe2brain.rb) 和 [Scoop 清单](bucket/poe2brain.json) 指向已发布的安装包。
新版客户端配置、清图与攻坚换辅助、洗点和预兆成本示例见[操作指南](docs/workflows-and-install.md#中文速查)。

已有源码安装的用户可在项目目录运行 `uv run poe2 update`，国内镜像用户运行 `uv run poe2 update --cn`。

```bash
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync

# 初始化无头 PoB2 引擎
# • Windows：无需安装 Visual Studio / C 编译器！自动复用本地 PoB2 或拉取 MIT x64 lua51.dll
# • macOS / Linux：自动编译 LuaJIT 2.1 + luautf8
uv run poe2 init  # 选择 cn（国服）或 international（国际服）
uv run poe2 bootstrap pob2

# 检查一切就绪
uv run poe2 version --json
```

### 第 3 步：导入你的角色（开荒第 1 天即用，绝不碰 `POESESSID`）

- **方式 A：零登录读取本地 PoB2 存档（最推荐，开箱即用）**
  ```bash
  uv run poe2 pob import-local --list
  uv run poe2 pob import-local --slot main
  ```
- **国服角色：** 在 WeGame 一键分享角色后，直接运行 `uv run poe2 pob import-character "https://www.wegame.com.cn/helper/poe2/#/share/…" --slot main` 免中转导入（也兼容 PoE2DB 角色页或 PoB 码）。[国服导入步骤](docs/zh/CN_REALM.md)
  - 手机端或客户端找不到「一键分享」时，用电脑打开 [WeGame 网页助手的角色页](https://www.wegame.com.cn/helper/poe2/#/role)。也可以用 `poe2 pob load` 导入剪贴板里的 PoB 码、PoB2 XML 文件或暗黑核（d2core）链接。
- **方式 B：直接导入 `poe.ninja` / `poe2db` / `maxroll` / `pobb.in` / `pastebin.com` 链接或 `eN...` 分享码**
  ```bash
  uv run poe2 ninja character "https://poe.ninja/poe2/builds/..." --load-pob --slot main
  uv run poe2 pob load "eN..." --slot main
  ```
- **方式 C（国际服，等待 GGG 1.0 审批）：官方 GGG OAuth 2.1 PKCE 登录**
  GGG 目前暂停了新的 OAuth 客户端审批（需等 PoE2 1.0），默认 `client_id` 会被拒（`invalid_client`）。请优先用方式 A / 方式 B / 国服 WeGame 分享链接；如果你已有 GGG 批准的自有 `client_id`，可通过 `POE2BRAIN_OAUTH_CLIENT_ID` 启用：
  ```bash
  POE2BRAIN_OAUTH_CLIENT_ID="你的已获批client_id" uv run poe2 auth login
  uv run poe2 pob import-character --list
  uv run poe2 pob import-character "你的角色名" --slot main
  ```

---

## 接入主流 AI 助手

运行 `poe2 setup-mcp` 后重启客户端。默认 `core` 提供状态、资料搜索、PoB2 体检、构筑搜索、Trade2 链接和 `poe2_module`。其余 60 个工具按需调用。例如向 `poe2_module` 传入 `{"action":"describe","module":"knowledge"}` 查看参数，再传 `{"action":"call","module":"knowledge","tool":"poe2_inspect_gem","args":{"name":"Spark"}}` 查询宝石。用 `{"action":"list"}` 查看所有模块。

旧工作流需要直接调用全部 65 个工具时，运行 `poe2 setup-mcp --profile full`。手动启动时，`poe2brain-mcp --profile core|full` 优先于环境变量 `POE2BRAIN_MCP_PROFILE`。

### 玩家笔记

`poe2_notes`（`knowledge` 模块，默认 core 配置下经 `poe2_module` 调用）在本机保存一个 Markdown 笔记文件夹，所有 AI 客户端读写同一份内容，切换 Claude、Codex、Antigravity 或 Cursor 不会丢失。默认位置为 `文档/PoE2 Notes`（设置 `POE2BRAIN_NOTES_DIR` 可更改），首次使用时自动创建空模板：`rules.md`（你希望 AI 如何为你工作）、`notes.md`（AI 记住的长期信息）、`characters/<角色名>.md`（每个角色一份，开头的 `Trade account`、`League`、`Stage`、`PoB build`、`Budget`、`Guide` 行供工具读取）。服务器指令要求 AI 在给出构筑、装备、交易或剧情建议前先读取笔记，自行保存长期信息并说明保存了什么，不确定时先询问。写入仅限该文件夹，被修改或删除的内容备份到 `.backups/`（每个文件保留最近 20 份），单个文件上限 64 KB。poe2brain 不会上传这些文件，但 AI 客户端会看到它读取的内容。也可用 `poe2 notes show` 和 `poe2 notes path` 查看。

仓库已自带主流 AI 客户端配置，详细图文步骤见 **[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)**：

- **Claude Code / Cursor：** 直接在项目目录打开（自动识别 [.mcp.json](.mcp.json)），或通过 Claude Code 原生插件市场清单 [.claude-plugin/marketplace.json](.claude-plugin/marketplace.json) / [.claude-plugin/plugin.json](.claude-plugin/plugin.json) 安装，也可全局粘贴下方配置。
- **Antigravity：** 内置插件清单 [plugin.json](plugin.json) 与技能说明 [.agents/skills/poe2brain/SKILL.md](.agents/skills/poe2brain/SKILL.md)。
- **后台自动更新（默认开启，零延迟）：** 通过包管理器（`uvx` / `uv tool` / `pipx` / 可写 `pip`）或压缩包安装的用户，CLI 与 MCP 每 12 小时后台静默检测并在独立子进程中自动拉取新版本（国服 `poe2 init cn` 自动走阿里云镜像，开发者的 `git` 仓库与 Homebrew 安装自动跳过），升级后首次启动自动同步已安装的 Skill/插件文件；如需关闭后台自动更新可设置环境变量 `DISABLE_AUTOUPDATER=1` 或 `POE2BRAIN_NO_AUTO_UPDATE=1`（完全关闭检测设 `POE2BRAIN_NO_UPDATE_CHECK=1`）。后台更新完成后重启或重开客户端 MCP 开关即可生效。
- **Cherry Studio / Cline / 通用 MCP 客户端：**

```json
{
  "mcpServers": {
    "poe2brain": {
      "command": "uv",
      "args": ["--directory", "C:/你的路径/poe2brain", "run", "poe2brain-mcp"]
    }
  }
}
```

---

## 常用玩法速查

> 六大模块的深入实战手册见：[docs/zh/PLAYBOOKS.md](docs/zh/PLAYBOOKS.md)

```bash
# 1. 中文查升华 / 机制 / 宝石（彻底告别 PoE1 幻觉）
uv run poe2 wiki ascendancy "风暴编织者"
uv run poe2 wiki mechanic "能量护盾"
uv run poe2 wiki gem "拉基亚塔的流光"

# 2. 扫描补丁差分/异品质/连招乘区黑马，或一键挖冷门高伤高速 BD（支持 ! 排除不想看的升华/传奇）
uv run poe2 wiki sleepers --limit 10
uv run poe2 discover run --live --top-k 25 --json
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 ninja search --ascendancy "!Gemling Legionnaire,!Deadeye" --unique "!Temporalis"

# 3. 真实攻坚面板体检（含瓶颈诊断）+ 10D 预算 Top 3 升级处方网页工坊 / 分享卡
uv run poe2 pob audit --slot main
uv run poe2 web --port 8765 --lang zh --open
uv run poe2 audit-card example:amazon --budget 10d --lang zh --out my_10d_card.html
uv run poe2 pob calc-breakdown EnergyShield --slot main
uv run poe2 pob supports --slot main --max-tier 2 --no-lineage
uv run poe2 pob radius-jewels --jewel "Controlled Metamorphosis" --slot main

# 给 70 级角色挑 3 双高性价比移速鞋，逐条核对购买链接
uv run poe2 trade picks --preset ms_boots --stat 'life:65' --weight 'total life:1' --weight 'total res:2' --max-price 200ex --max-req-level 70 --top-k 3 --verify-pins
uv run poe2 trade search --preset ms_boots --stat 'life:65' --weight 'total life:1' --weight 'total res:2' --max-price 200ex --fetch-sample 3

# 搜索沃拉娜（Vorana）且种子为 1234 的英雄的悲歌
uv run poe2 trade link --unique "Heroic Tragedy" --stat "timeless Vorana:1234:1234" --offline

# 4. 市集 50E 内按 PoB2 权重搜提升（自动模拟补满 20% 品质 + 高级符文再算真伤）
uv run poe2 trade upgrades --equip-slot "Weapon 1" --max-exalted 50 --slot main

# 国际服抽样手套和鞋子的即时买断挂单，在同一批装备里比较 25 和 100 崇高的配装
uv run poe2 trade plan --slot main --equip-slot Gloves --equip-slot Boots --budget 25 --budget 100 --json
# 国服或国际服均可传入自选装备与本服价格
uv run poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --objective defence --json
# 从国服或国际服市集复制一件或多件装备到 offers.txt，保留稀有度，每件末尾可加一行「一口价：15 崇高石」
uv run poe2 trade import-text --file offers.txt --slot main --json

# 5. 藏身处套利扫描（统一 --budget 支持 500 崇高或 5d 神圣）& 赚钱做装榜
uv run poe2 econ arbitrage --budget 5d --gold 50000
uv run poe2 craft profit --budget mid

# 6. 生成 10 域通用搜索正则（装备/商店/引路石/碑牌/圣物等），从 NeverSink 半严格版派生个人过滤器
uv run poe2 wiki regex --domain item --must "movement speed >= 30,t1-t2 chaos resistance"
uv run poe2 wiki regex --slot main --domain waystone
uv run poe2 filter restyle semi_strict --base-only --out my_build.filter
# 已有过滤器可传本地 .filter 路径。以下示例在副本上调整配色
uv run poe2 filter restyle my_build.filter --base-only --look "暗黑金色" --out my_gold.filter
```

**中文极严刷图版**按生成时的国际服物价分级。默认隐藏单价低于 1 崇高的通货，以及低于 3 崇高、底材只对应一件暗金的掉落。若行情波动触发保护，过滤器会暂停按价格隐藏掉落。粉色框表示多个暗金共用底材，按最高报价提示，捡起来鉴定再估价。白底看冰青方块，蓝底看宝蓝菱形，黄底看琥珀六边形。

```sh
uv run poe2 filter generate --preset cn-very-strict --output poe2brain_CN_VeryStrict_Live.filter
```

把文件放进游戏设置里打开的过滤器目录，选中后点「重载」。要更新物价，重新生成并重载。[调整门槛、使用音包和离线快照](docs/zh/CN_REALM.md#中文极严刷图版)

---

## 可选的构筑助手

设置 `ANTHROPIC_API_KEY` 或 `OPENAI_API_KEY` 后运行 `uv run poe2 web --lang zh --open`，进入 **构筑工作台 → 构筑助手**。未配置密钥时聊天停用。macOS 和 Linux 用户也可将同名设置写入 JSON 对象，保存在 `$XDG_CONFIG_HOME/poe2brain/assistant.json`（默认 `~/.config/poe2brain/assistant.json`，权限 `0600`）。Windows 用户请使用环境变量。环境变量中的密钥优先于文件，同一来源同时设置两个密钥时优先用 Anthropic。

- 使用兼容 OpenAI Chat Completions 的服务时，在同一处设置含 API 前缀的 `OPENAI_BASE_URL`（例如 `http://localhost:8000/v1`）、OpenAI 密钥和两个模型 ID。远程服务须使用 HTTPS。
- 宝石资料、价格和正则查询使用 `OPENAI_FAST_MODEL` 或 `ANTHROPIC_FAST_MODEL`，规划和对比使用 `OPENAI_MODEL` 或 `ANTHROPIC_MODEL`。每条回答显示模型。在**本次会话工具**中搜索并勾选 `POE2BRAIN_MCP_PROFILE`（`full` 或 `core`）范围内的工具，展开调用可查看参数、结果摘要和耗时。
- **隐私。** 工作台只监听本机。提问时，服务商会收到近期对话、当前栏位名、技能、属性摘要和工具结果，费用和数据保留规则由服务商决定。实时工具可能访问游戏数据服务。构筑分享码留在本机，密钥仅供本地服务端使用，不写入日志、缓存或遥测。刷新页面会清空对话和工具选择。

## 实体名称与语言

用 `poe2 lang ru`、`poe2 lang ko` 或 `poe2 lang ja` 保存 CLI 与 MCP 共用的俄语、韩语或日语偏好。`POE2BRAIN_LANG` 可覆盖已保存的设置。也可调用 `poe2_init(realm="international", lang="ja")`，或用 `poe2_pob_stats(lang="ko")` 单次指定语言。这三种语言只显示 GGG 官方实体名称，说明文字和机制卡片仍为英文。

中日文同名异义时，选择 `ja` 可按日文名称查找。查询时可直接输入其他语言的完整名称，例如 `poe2 wiki gem Искра --json`、`poe2_inspect_unique(name="별의 보석")` 或 `poe2_explain_mechanic(topic="カオスイノキュレイション")`。JSON 保留英文名称，并返回 `names_locale`、按类型分组的 `names_i18n` 和 `language_notice`。中文输出继续使用 `names_zh`。用 `poe2 translate Spark --to ru,ko,ja --json` 可同时查三种名称，词缀、正文和字幕翻译仍限于中英文。

## 完整工具与命令速查

### 买成品还是买底子自己做

```sh
poe2 craft semi-recipes --slot belt --ilvl 80 --json
poe2 trade link -c ring --prefix-count 1..1 --undesecrated --unsanctified --max-price 50ex --offline
poe2 trade picks --slot boots --stat 'fire resistance >= 30' --include-semi-finished --budget 2d --json
poe2 trade upgrades --equip-slot Boots --stat 'fire resistance >= 30' --include-semi-finished --json
```

用 `--stat` 指定要补的词缀。没有可制作的目标时，`trade picks` 仍会列出符合条件的成品，做装比价结论留空。没有载入构筑时，`trade upgrades --include-semi-finished` 必须传 `--stat`，`poe2_find_upgrades` 必须传 `stat_filters`。

`craft_vs_buy` 把样本里的成品底价和做装期望总价放在一起。假设每次失败都得重新买底子，期望总价为（底价 + 材料费）÷ 成功率。缺报价时保留空值。载入构筑后，`upgrades` 会按成功时的中位数合成装备，和成品一起用 PoB2 算每神圣石的收益。

找底子可用 `--empty-prefix`、`--empty-suffix`、`--prefix-count`、`--suffix-count`，也可用 `--semi-finished-preset` 选择 `magic_essence`、`exact1_alloy`、`open_desecrate` 或 `3pref_battle`。匿名查词缀数量时会去掉加权组和卖家限制，按崇高石等价预算查各币种。MCP 的 `poe2_trade_link` 和 `poe2_find_upgrades` 传 `include_semi_finished=true` 即可比价。

用 `poe2 pob diff early.xml latest.xml` 并排看两套构筑，或用 `poe2 pob sync-verify latest --dir Builds` 核对桌面版文件和 SHA-256。`pob what-if` 可重复传入 `--candidate`，在同一套构筑上分别试算装备、天赋和战斗条件。

`poe2 trade link --category ring --weight life:1 --max-price 1d --adaptive --json` 默认最多搜三次，目标是找出 10–35 条符合条件的一口价挂单（`status=securable`）。看 `convergence.eligible_count` 就知道有多少条通过了本地筛选。CLI 和 MCP 共用两分钟内的物价和角色快照，加 `--no-cache` 可立即刷新。

65 个 MCP 工具与 150 个 CLI 命令共用同一套引擎。CLI 还提供 `trade picks`、`ninja heatmap`、`filter simulate`、`craft mods`、`pob equip`、`pob slots`、`ninja anomalies` 和 `translate` 等本地工具。

三种优化均在已载入存档的临时副本上预览，保留原存档。`max_evals`（`--max-evals`）包含基线、候选方案和复核次数。天赋点数预算按退点和加点之和计算，始终检查属性需求。

- PoB2 固定在 v0.26.0（`01b8050f86`），Windows 更新时会核对桌面版实际安装的版本。已同步 1.0.0c 的 159 条更新和前三次热修。如果带了 Melting Maelstrom，构筑体检会提醒你这瓶药造成的混沌自伤无法格挡。本地补丁避免重复计算六个护符槽的效果，并更新了 Umbral Well 的 1.0 效果。
- 1.0.0.5 的 158 张机制卡片涵盖全部基石天赋、Warband 选项和征服者的阵营、城堡与兵种，校验结果为 0 冲突。导入天赋树链接时会保留 `Lessons in War` 的 Warband 选择。
- 用 `poe2_pob_export(fmt="learning_html")` 或 `poe2 pob export --format learning_html --out guide.html` 导出单文件交互式 BD 学习指南，离线查看技能、装备、防御和练级路线。
- 用 `poe2_pob_audit(full=True)` 或 `poe2 pob audit --full --json` 查看 `defense_layers` 的三层防御分析，包括规避（Avoidance）、减伤（Mitigation）和恢复（Recovery）。
- `poe2 pob hc-audit --client-log PATH --character NAME --death-recap TEXT` 以只读方式分析 `Client.txt` 中的游戏时长、区域和死亡记录。PoE2 1.0 记录自己死亡的格式是 `<角色名> has been slain.`，和队友死亡相同，所以需用 `--character`（MCP 为 `character_name`）指定角色名才会计入。用 MCP 时，将日志和可选的死亡回顾文本传给 `poe2_pob_hc_audit(client_log=..., character_name=..., death_recap=...)`，补充最近一次死亡的细节。
- 用 `poe2_pob_supports(check_support="Rapid Attacks I", check_only=true)` 或 `poe2 pob supports --check-support "Rapid Attacks I" --check-only --json` 检查辅助宝石，从 `support_check.failed_requirement` 查看不兼容的原因。
- 用 `poe2 pob spirit --weapon-set 3` 检查第三套武器的精魂池。未计算的数值在文本中显示为 `N/A`，在 JSON 中为 `null`。`poe2_pob_eval_item` 支持 `Charm 6` 和 `Weapon 1 Set 3`，可从 Item Fit 的 `item_fit.verdict` 查看换装是提升、平替还是降级。
- 载入游侠角色后，运行 `poe2 pob tree --class-region Ranger --reachable-within 3 --json` 查找游侠起点所在 Voronoi 区域内三步可达的未分配天赋。用 `--path-to` 指定节点 ID 或完整名称，查看加点顺序和点数。对应的 `poe2_pob_tree` 参数为 `class_region`、`reachable_within`、`path_to`。
- 通过机制查询和角色体检核对 Stealth、Valour、Stance、Traps、Runic Ward 和 Shadowcloak。做装前可查阅 Forgemarks、Bloodmarks 和 Potent Liquid Contempt 的同步规则。

每次运行 `poe2 guide save Spark --slot main --notes "刷图配置"`，都会在缓存目录的 `guides/Spark/<版本号>/` 下新增 JSON 和独立 HTML，包含技能与辅助、装备、天赋与天赋树链接、属性和五个练级阶段。用 `--craft plan.json` 加入做装计划的 `policy_steps` 或练习记录的 `steps`。

一台电脑运行 `poe2 pob slots sync --to ~/Dropbox/Builds`，另一台运行 `poe2 pob slots sync --from ~/Dropbox/Builds`。也可指定本地 Git 仓库并自行推送。仅同步存档、检查点和指南到 `PATH/poe2brain/`，存档版本按 SHA-256 保存为 XML 检查点。上次同步的共同哈希保存在用户配置目录下的 `poe2brain/slots_sync.json`。仅目标端有改动时跳过，两端改动冲突时保留两份并报告路径。选好版本后让两端内容一致再同步。同步不会传播删除操作，也不处理凭据。

<details>
<summary><strong>点击展开：全部 65 个 MCP 工具与 CLI 命令一览</strong></summary>

| 模块 | 代表 MCP 工具 | 对应 CLI 命令 | 核心用途 |
| :--- | :--- | :--- | :--- |
| **选择区服与语言** | `poe2_init` | `poe2 init cn\|international [--lang <locale>]`、`poe2 lang en\|zh-CN\|zh-TW\|ru\|ko\|ja` | 保存 CLI 与 MCP 共用的区服与语言偏好 |
| **[构筑助手](#可选的构筑助手)** | `poe2_inspect_gem(name="Ice Shot")`、`poe2_pob_audit()` | `poe2 web --lang zh --open` | 查询宝石或分析临时构筑，可选工具并查看调用记录与回答模型。 |
| **本地构筑工作台** | `poe2_pob_tree(path_to=...)`、`poe2_pob_what_if(gem_edits=...)` | `poe2 web --lang zh --open` | 仅限本机。用 PoB2 分享码、支持的网址或已保存的栏位加载临时副本。按天赋全名或 ID 查看点数、分配路径或移除节点，粘贴装备换装，替换主技能组辅助宝石或调整宝石等级与品质。PoB2 逐步重算主技能 DPS、有效生命、生命、能量护盾、抗性和精魂并显示变化。可在当前标签页逐步撤销，刷新或加载其他构筑前请导出分享码，原存档不变。 |
| **状态** | `poe2_status` | `poe2 version --json`、`poe2 plan "怎么开荒" --json` | `plan_for="怎么开荒"` 按顺序列出工具、参数及缺失输入，不执行调用。检查已同步游戏补丁、数据库、无头 PoB2 就绪度与版本更新提醒（升级执行 `uv run poe2 update --cn`，完成后在客户端重开一次 MCP 开关） |
| **玩家笔记** | `poe2_notes` | `poe2 notes show [--character <名>] --json`、`poe2 notes path` | 读取玩家的 `rules.md`、`notes.md` 和角色文件（标记行解析为 `fields`），或用 `action="write"`、`file`（或 `character`）、`content`、`mode`（默认 `append`，可选 `replace`）写入其中一个。首次使用时创建 `文档/PoE2 Notes` 与模板。 |
| **知识库 (12)** | `poe2_search_knowledge`, `poe2_explain_mechanic`, `poe2_inspect_gem/base/unique/augment/ascendancy`, `poe2_meta_ladder`, `poe2_regex`, `poe2_tablet_plan`, `poe2_relic_plan`, `poe2_scan_sleepers` | `poe2 wiki search/community/mechanic/companion/gem/base/unique/augment/ascendancy/meta/regex/tablet/relic/sleepers` | `poe2 wiki sleepers`（`poe2_scan_sleepers`）离线扫描补丁差分 × 解包 `skill_mechanics` × 异品质 × 瞬回溢出暗金乘区黑马；`poe2 wiki community "Spirit"` 或 `source="wiki", query="Spirit"` 返回社区百科摘要、网址和修订时间，缓存一小时，与 GGG 数据分开引用。六种语言的实体名称与批量检索（`queries`/`topics`）、10 职业 / 27 升华、全服 Meta、通用 10 域搜索正则（≤250 字符）、`poe2 wiki regex --from-build --slot main --equip-slot Boots`（`from_build=True`）按 PoB2 需求及权重打包 50 字符内的商店正则，解释词缀取舍，装备部位可选、丝克玛圣物 2D 精确拼盘 |
| **异界天赋** | `poe2_tablet_plan` | `poe2 wiki atlas [--subtree Breach] [--mechanic Breach] [--target "Breeding Program"] [--points 6] --json` | 浏览 7 棵子树的 281 个节点。可重复指定机制或地形关键词、目标名称或 ID。`poe2_tablet_plan(mode="atlas", mechanics=["Swamp","bosses"], points=8)` 按词条匹配排序。各目标从对应起点走最短路径，起点免费，共用节点只计一次。 |
| **剧情路线** | `poe2_search_knowledge` | `poe2 campaign route [--act 1] --json` | `poe2_search_knowledge(campaign=True, act=1)` 按进度列出等级、传送点、首领和永久奖励。省略章节可查看全部 113 个区域。 |
| **剧情进度** | `poe2_search_knowledge` | `poe2 campaign status --client-log PATH [--class Ranger] --json` | MCP 使用 `campaign=True, client_log=text, class_name="Ranger"`，传入日志文本。按进入区域记录提示可能遗漏的奖励，任务完成情况未知。指定职业后，最近一次开荒的首次进区分段用时保存在 `POE2BRAIN_CACHE_DIR/campaign_splits.sqlite`。 |
| **桌面悬浮窗** | 仅 CLI | `poe2 overlay --client-log PATH [--slot main]` | Tk 置顶窗口只读轮询 Client.txt，显示当前区域、后续目标和奖励。指定已加载的槽位即可显示 `poe2_pob_export(fmt="ggg_build_pack")` 的练级里程碑。 |
| **请求限额** | `poe2_status(rate_limits=True)` | `poe2 econ rate-limits --json` | 按 GGG 主机和限流策略查看最近响应头中的剩余请求数及下次可用时间（UTC） |
| **补丁记录** | `poe2_search_knowledge(patch_feed=True, since="2026-12-10")` | `poe2 wiki patches [--since YYYY-MM-DD] [关键词] --json` | 列出官方补丁和热修，或按实体名（如「急冻陷阱」）检索改动，返回日期及 GGG 原帖链接，含起始日 |
| **主技能预览** | `poe2_pob_what_if` | `poe2 pob what-if --main-skill-group 1 --main-active-skill 1 --gem-edit '{"skill_group":1,"gem":"Spark","op":"set","set1":false,"set2":false,"set3":true}' --json` | 组号和组内主动技能序号从 1 开始。示例将电火花组绑定到第三套武器，加 `--apply` 保存。 |
| **无头 PoB2 (24)** | `poe2_pob_load/export/stats/audit/ablate/compare/hc_audit/eval_item/stat_weights/suggest_nodes/optimize_runes/calc_breakdown/supports/radius_jewels/what_if/verify/import_local/import_character/notes/fix_gaps/spirit/tree/undo/redo` | `poe2 pob load/export/stats/audit/ablate/compare/hc-audit/eval-item/weights/nodes/runes/calc-breakdown/supports/radius-jewels/what-if/verify/import-local/import-character/notes/fix-gaps/spirit/tree/undo/redo/daemon` | `poe2 pob compare --guide-text FILE`（UTF-8）或 `guide_text="使用冰霜射击"` 将中英文攻略与 `slot_a`（默认 `main`）核对，显示置信度并单列歧义行。原生 `1_0` 天赋树、离线 GGG/PoE2DB 天赋链接与旧 `0_5` 存档迁移、真实攻坚体检（抗性反转/无视抗性反协同、神谕必爆 50%）、`--target-checklist` 攻略对照 ROI、`--format ggg_build_pack` 剧情到终局 5 阶段开荒包、全量消融/验证与零成本配平 |
| **临时评估** | 仅 CLI | `poe2 pob eval-xml <XML 文件路径或分享码> [--audit] --json` | 在临时槽位中评估 PoB2 存档，也可用 `--code CODE` 传入分享码。返回 DPS、EHP、抗性、属性和精魂（未计算时为 `null`）。加上 `--audit` 可查看持续 DPS 和面板失真提醒。 |
| **版本指南** | `poe2_pob_export(fmt="guide", guide_name="Spark", notes="刷图")` | `poe2 guide save NAME [--slot main] [--notes TEXT] [--craft FILE]` | 保存新版本。MCP 用 `craft` 传入做装计划或练习记录对象。 |
| **指南对比与分享** | `poe2_pob_export(fmt="guide", guide_name="Spark", revision=1, diff=2)` | `poe2 guide list [NAME]`、`show NAME [--rev A]`、`diff NAME [--rev A --rev B]`、`export NAME [--rev A] --out FILE` | 默认对比最近两版的技能、装备、天赋和属性。导出为新的 .html 或 .json 文件。MCP 的 `guide_action` 支持 `list`、`show`、`diff`、`html` 和 `save`。 |
| **存档同步** | `poe2_pob_export(sync_to="~/Builds")`、`poe2_pob_import_local(sync_from="~/Builds")` | `poe2 pob slots sync --to PATH` 或 `--from PATH` | 与本地目录同步国服及国际服存档、XML/JSON 检查点和各版指南。 |
| **本地存档** | `poe2_pob_import_local` | `poe2 pob import-local [路径或名称] [--slot main] [--reload source\|keep] --json` | 仅文件变更时，下次访问自动刷新并返回 `local_sync`。两边都改过时，先查看从槽位到文件的属性、技能和装备差异。用 `reload="source"` 重新载入，或用 `reload="keep"` 保留槽位修改。两种选择都不会改写原文件。 |
| **槽位检查点** | `poe2_pob_undo` | `poe2 pob slots checkpoint save NAME\|list\|diff NAME OTHER\|restore NAME [--slot main] --json` | 用 `checkpoint="save", name="base"` 保存 XML 和 DPS、EHP、生命、抗性。用 `"list"` 查看，`"diff"` 配合 `name` 和 `other` 比较，`"restore"` 配合 `name` 恢复。恢复前自动保存 `pre_restore` 检查点，支持撤销和重做。 |
| **天赋与装备方案** | `poe2_pob_stats` | `poe2 pob slots spec` 或 `poe2 pob slots itemset` 后接 `list\|select TARGET\|copy NAME [--from TARGET] [--slot main] --json` | 将 `spec` 或 `itemset` 设为 `"list"`、`"select"` 或 `"copy"`。用编号或完整名称指定 `target`。默认复制当前方案，副本需手动选中。导出 XML 和分享码时保留全部方案。 |
| **首领承伤** | `poe2_pob_hc_audit(boss="Xesht")` | `poe2 pob boss-check Xesht [--slot main] --json` | `boss_check` 对比巅峰或地图首领招式与可持续单次最大承伤。单列硬核重击安全线及按点数选取的 PoB 天赋模拟。未核实的伤害、生命、生存结论和击杀时间均为 null。 |
| **清图模拟** | `poe2_farming_strategy(map_tier=15)` | `poe2 pob map-check --tier 15 [--slot main] --json` | 离线查询对应阶级的引路石词缀范围和碑牌规则。按 PoB 敌人等级估算普通怪击杀次数及普通怪、标准首领的单次承伤。地图实际等级、魔法与稀有怪倍率、传奇怪生命均为 null。 |
| **天赋重配** | `poe2_pob_tree(mode="respec", points=4, cap_resists=True, min_life=1500)` | `poe2 pob respec --points 4 --stat CombinedDPS --cap-resists --min-life 1500 --max-evals 25 --json` | 在元素抗性封顶和生命下限约束下优化 CombinedDPS 或 TotalEHP。比较贪心方案和局部改进方案的连通路径、退加点顺序、金币消耗及未满足条件。 |
| **辅助组合** | `poe2_pob_supports(optimize=True, sockets=3)` | `poe2 pob supports --optimize --sockets 3 --max-evals 48 --json` | 按可用辅助孔数（默认 5）搜索主技能连法，对比 DPS、魔力消耗和属性需求。未找到合法组合时 best 为 null。 |
| **联合优化** | `poe2_pob_what_if(optimize_goal="dps", points=4)` | `poe2 pob optimize --goal dps --points 4 --max-evals 64 --json` | 固定战斗配置，交替优化天赋、辅助组合、装备符文和宝石等级，查看每步及整体 dps 或 ehp 收益。 |
| **战斗预设** | `poe2_pob_what_if` | `poe2 pob preset save boss --slot ref`、`list`、`preview boss`、`apply boss` | 用 `preset_save="boss"` 保存，`preset_list=true` 列表，`preset_apply="boss"` 预览目标槽 DPS/EHP 变化，加 `apply=true` 写入。 |
| **升级顺序** | `poe2_pob_export` | `poe2 pob export --format leveling_order --out order.json` | `fmt="leveling_order"` 使用目标装备和宝石，按 PoB 每点 DPS、EHP 增益排列连通天赋路径，标注任务区域等级、试炼奖励和装备、宝石等级要求。 |
| **同类角色对比** | `poe2_pob_compare` | `poe2 pob compare --peers CODE1 --peers CODE2 --slot-b main` | 传入 `peers=[...]`（代码或网址）或本地筛选 `peer_filter={"skill":"Spark"}`（`--peers '{"skill":"Spark"}'`），实测缺少的辅助宝石、暗金、核心及大点中最常见的五项，按 DPS 增益排序。 |
| **离线比装** | `poe2_parse_item(item_text=..., slot="main")` | `poe2 trade import-text - --slot main --json` | 从标准输入读取市集装备文本，用本地 PoB2 按 DPS 变化排名，逐件显示 EHP 变化和失败原因。保留原币种，缺价为 null，不联网查价或换算。 |
| **自有装备** | `poe2_plan_upgrades` | `poe2 trade plan --offers owned.json --floor Life=4000 --floor FireResist=75 --json` | 自有装备填 `slot`、`listing_id`、`item_text`，省略价格及预算。`floors={"Life":4000,"FireResist":75}` 替代默认抗性和 EHP 不降低限制。`floor_checks` 列出未达标属性和最少换装方案。 |
| **经济搬砖 (5)** | `poe2_currency_price`, `poe2_market_scan`, `poe2_boss_ev`, `poe2_farming_strategy`, `poe2_scan_arbitrage` | `poe2 econ price/scan/bosses/farming/arbitrage`<br>`poe2 econ replay [--since DATE] [item]` | 赛季回放用 `since`、`date`（UTC，YYYY-MM-DD）和可选 `item` 比较崇高价格，默认从首个存档日到最新日。每个赛季每日最多收录 40 种通货和 40 件暗金，缺价为 null，省略物品按涨跌幅绝对值排名。 崇高本位实时物价（含 `fetched_at` / `data_age_seconds` 时效戳）、赛季初/终局异界搬砖与大师策略（`poe2 econ farming --atlas-points 8` 或 `poe2_farming_strategy(atlas_points=8)` 为每种异界策略规划天赋）、门票收益比、精确金币税感知套利与复利阶梯 |
| **兑换链** | `poe2_scan_arbitrage(chain=["ex","div","c","ex"])` | `poe2 econ chain Exalted Divine Chaos Exalted --budget 1d --json` | 用同一行情快照及逐笔带时间戳的 Trade2 报价计算崇高净收益，金币税单列。默认投入一个起始通货，注意库存提示。 |
| **市集估价 (6)** | `poe2_parse_item`, `poe2_price_check`, `poe2_triage_dump`, `poe2_trade_link`, `poe2_find_upgrades`, `poe2_plan_upgrades` | `poe2 trade parse/import-text/check/triage/link/search/upgrades/plan`<br>`poe2 trade stash track --file dump.txt`<br>`poe2 trade stash history`<br>`poe2 trade stash diff [--compare-to TIMESTAMP]` | 仅 `track=True` 或 `stash track` 将粘贴原文和报价按赛季存入本地 `POE2BRAIN_CACHE_DIR/stash.sqlite`。用 `compare_to="previous"` 或历史时间戳对比，新增按现价、移出按原价、保留部分计算价差，缺价时总值为 null。 中英文 `Ctrl+C` 解析（支持俄、韩、日文物品名和基底名）、实时估价与异常压价检测、四倍仓分拣、全场景市集链接自动生成（支持 AND/COUNT/WEIGHT/NOT 与三点伤等预设）、PoB2 真实提升捡漏、多档预算整套配装。国际服实时 `upgrades` 和 `plan` 加 `--include-unfinished`（`include_unfinished=True`），比较成品价与缺一条词缀的底价加崇高石或精髓期望花费（单价除以命中率）。失败可能占用空位，不计换底和补救费用。各部位估价单列，不计入配装方案。[自选报价文件示例](.agents/skills/poe2brain/references/trade.md#multi-slot-budget-plans) |
| **历史价格** | `poe2_currency_price("Divine Orb", history=True, days=7)` | `poe2 econ history "<物品>" [--days 7] [--league "<赛季>"] --json` | 查看 poe2scout 物品或通货小时价格、来源、赛季和时间戳，崇高石 = 1.0 |
| **半成品做装** | `poe2_craft_semi_plan` | `poe2 craft semi-recipes --slot belt --ilvl 80 --json` | 列出当前可用的做装方案。传入 `item_text`、`prices_ex` 和 `target_spec` 可按实际装备计算。 |
| **做装求解 (6)** | `poe2_craft_odds`, `poe2_craft_plan`, `poe2_craft_omens`, `poe2_scan_craft_profit`, `poe2_craft_next`, `poe2_craft_sweetspot` | `poe2 craft odds/plan/plan-v2/omens/profit/next/sweetspot` | 精确 MDP / Hypergraph SSP v2 做装求解（支持 `--auto-target-slot`、`--flex`、`--jackpot`）、预兆覆盖表、半成品下一步与止损、最佳物等甜点、高利润榜 |
| **通货收益** | `poe2_pob_eval_item(orb="Chaos Orb", equip_slot="Ring 1", item_text=...)` | `poe2 craft orb-value --file ring.txt --equip-slot "Ring 1" --orb "Chaos Orb" [--omen "Omen of Whittling"] --slot main --json` | 以已加载角色穿上粘贴装备为基准，按权重评估最多 60 种词缀档位中值。DPS/EHP 变化期望与 P10/P50/P90、提升概率及抗性、属性或精魂缺口恶化风险均按已测概率计算，未覆盖部分见 `unmodeled_mass`。 |
| **做装练习** | `poe2_craft_next(session="lab", base="Gold Ring", ilvl=82, mods=["+100 to maximum Life"], seed=7)` | `poe2 craft practice start lab --base "Gold Ring" --ilvl 82 --seed 7 --mod "+100 to maximum Life"` | 新建或重置本地练习。可重复传入已有词缀 `--mod`（MCP 用 `mods`）。无词缀默认普通，有词缀默认稀有，魔法装备指定 `--rarity magic`。 |
| **练习步骤** | `poe2_craft_next(session="lab", apply="Exalted Orb")` | `poe2 craft practice apply lab "Exalted Orb" [--omen NAME]`、`poe2 craft practice undo lab`、`poe2 craft practice show lab --json` | 查看历史和可选词缀权重。用 `undo=True` 还原装备与随机进度，仅传 `session` 查看。 |
| **poe.ninja (3)** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | `poe2 ninja snapshots/search/character` | 全服快照、`--preset` 黑马/开荒/速刷检索、`!反向过滤`、时光机低预算过渡点探测 |
| **过滤器工坊 (5)** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate`, `poe2_filter_heal` | `poe2 filter presets/restyle/generate/validate/heal` | 实时物价分层、PoB2/82物等/超凡底材、中英文语音播报、NeverSink 自动修复、7 类报错校验（含可选色盲/夜间模式） |

</details>

---

## 国服（腾讯服）vs 国际服 & 1.0 更新计划

[国服角色导入与过滤器使用指南](docs/zh/CN_REALM.md)涵盖 WeGame 一键分享转 PoB Code、在国服客户端加载过滤器副本，以及国服物价的数据来源。

| 功能模块 | 国际服 | 国服（腾讯服） | 说明 |
| :--- | :---: | :---: | :--- |
| **本地 PoB2 算伤 / 攻坚面板体检 / 切武器检查 / 符文选配** | ✅ | ✅ | 纯本地离线计算，直接读电脑里的 PoB2 存档 |
| **PoE2 中英文机制真值库 & 10 域通用搜索正则** | ✅ | ✅ | 内置中文检索，≤250 字符（≤50 紧凑模式）搜索正则直接粘进仓库/商店 |
| **国服中文剪贴板解析（含带空格 `稀 有 度:`）** | ✅ | ✅ | 支持直接 `Ctrl+C` 复制国服装备做解析与词缀评估 |
| **PoE2 物品过滤器** | ✅ | 本地文件 | 以现用过滤器或 NeverSink 为底稿，另存并校验；在国服客户端的过滤器目录选择副本，检查加载结果与音效 |
| **精确做装词池概率 & 防砸词规划 (`craft odds/plan`)** | ✅ | ✅ | 离线计算概率与步骤。国服成本显示版本参考价，实际价格由玩家在国服市集核对 |
| **实时市集按 PoB2 搜提升 & `poe.ninja` 榜单** | ✅ | ⏳ 评估中 | 目前接入国际服公开只读接口；国服实时物价后续视零 Cookie 合规接口可行性持续跟进 |

- **PoE2 1.0.0（瓦尔克拉斯征服者）原生支持：** 已完整集成官方 1.0 天赋树（10 职业 / 27 升华，含决斗者、暗影刺客与深渊巫妖）、158 张 1.0 机制卡片、Lua 1.0 叠加层、一键多客户端技能安装（`poe2 setup-skill`）与 Claude Desktop `.mcpb` 打包（`scripts/build_mcpb.py`），并兼容旧 `0_5` PoB2 分享码只读迁移审计。
- **近期路线图：** 按赛季实时物价自动刷新过滤器分级、持续深化国服只读数据生态适配。

---

## 合规边界与开源声明

- **严格遵守 GGG 服务条款（绝不触碰封号红线）：** 本项目仅作为**局外离线计算、剪贴板解析与公开 API 顾问**运行。绝不读取或存储 `POESESSID` / 登录 Cookie，绝不读取游戏内存或截屏 OCR，绝不向游戏客户端注入任何键鼠点击或自动密语交易，所有公开市集请求均经过动态限流器 (`GGGRateLimiter`)。
- **完全免费开源 (`GPL-3.0-only` + 第 7 条署名条款)：** 代码依据 [LICENSE](LICENSE) 与 [ATTRIBUTION.md](ATTRIBUTION.md) 开源；欢迎与其他 `GPL-3.0` 开源项目复用或集成，衍生版本须保持 `GPL-3.0` 开源、不得使用 `poe2brain` 名称，并在 README / 致谢文档（独立分支还需在 `--version` / 关于输出）中保留署名：
  > Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)
- **合规上游致谢：** `data/` 离线查表数据与无头计算内核均源自宽松 MIT 开源项目（`PathOfBuildingCommunity/PathOfBuilding-PoE2`、`Exiled-Exchange-2`、`ackness/pobr`、`repoe-fork/poe2`、`NeverSink-Filter-for-PoE2`），并完整保留原 MIT 许可声明。
- 欢迎通过 [CONTRIBUTING.md](CONTRIBUTING.md) 提交 PR（首次提交签署一次性 [CLA](CLA.md)）；商业/非 GPL 授权请联系 `lifan-builds` 开 Issue 咨询。
