<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — Agent-Native Path of Exile 2 Intelligence Engine" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![Benchmark](https://img.shields.io/badge/PoE2Bench-27.3%25%20%E2%86%92%20100%25-22c55e?style=flat-square)](#benchmark-how-accurate-is-poe2brain)
[![Game](https://img.shields.io/badge/Game-Path%20of%20Exile%202-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![65 MCP tools and 150 CLI commands](https://img.shields.io/badge/65%20MCP%20tools-150%20CLI%20commands-38bdf8?style=flat-square)](#11-mcp-tool--cli-command-reference)
[![Platforms](https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-64748b?style=flat-square)](#60-second-quickstart)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab?style=flat-square)](pyproject.toml)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-e11d48?style=flat-square)](LICENSE)

<h3>
  Give Claude Code, Cursor, Antigravity, Codex, or Cherry Studio<br/>
  real Path of Exile 2 (PoE2) math — zero PoE1 hallucinations, zero <code>POESESSID</code>.
</h3>

<p>
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a> ·
  <a href="docs/zh/QUICKSTART_WINDOWS.md">Windows 保姆安装</a> ·
  <a href="docs/zh/AGENT_SETUP.md">AI 助手接入与提示词</a> ·
  <a href="docs/zh/PLAYBOOKS.md">六大实战工作流</a>
</p>

</div>

> **中文玩家请直接点这里：** [**简体中文完整说明 (`README_ZH.md`)**](README_ZH.md) ｜ [**Windows 零编译保姆安装**](docs/zh/QUICKSTART_WINDOWS.md) ｜ [**AI 客户端接入与提示词**](docs/zh/AGENT_SETUP.md)
>
> **不会命令行？** 直接把仓库地址 `https://github.com/lifan-builds/poe2brain` 发给你的 AI 助手（Claude Code / Cursor / Codex / Antigravity），说一句 *「帮我把 poe2brain 克隆下来并按 README_ZH.md 装好依赖、初始化 PoB2 并接入 MCP」* 即可全自动完成！
>
> **Acknowledgments** · [流放降临-某雷](https://space.bilibili.com/2132384) and [Path-of-Agents/pob4agents](https://github.com/Path-of-Agents/pob4agents) inspired this independently developed PoE2 engine. Their project supports PoE1 and now ships `p4a2` for PoE2.

---

## Why `poe2brain`?

General-purpose LLMs constantly hallucinate **Path of Exile 1** mechanics onto **Path of Exile 2** — quoting `75%` Block caps, Scouring Orbs, Crafting Bench mods, removed Homogenising Omens, or fake PoB-warrior DPS inflated by unsustainable flasks and 100% Shock.

**`poe2brain`** replaces guesswork with a single typed Python 3.12+ engine exposing **65 MCP tools** (`poe2brain-mcp`) and **150 CLI commands** (`poe2 ... --json`) backed by live headless **PathOfBuilding-PoE2**, a synced offline PoE2 SQLite + FTS5 database, official `trade2` pricing, exact crafting probability solvers, and a self-validating loot filter studio.

| Problem Players & AI Agents Hit | Generic LLM / Ad-Hoc Scripts | `poe2brain` (PoE2) |
| :--- | :--- | :--- |
| **PoE1 vs PoE2 Mechanics** | Hallucinates 75% Block, Scouring/Alt, Bench, PoE1 bases | **SQLite + FTS5 truth (PoE2 1.0.0 / Conquerors of Wraeclast)**: 921 GGG popups, 158 mechanics cards for 1.0.0.5, 10 classes / 27 Ascendancies, batch grounding (`queries`/`topics`), EN + `zh-CN`/`zh-TW`, plus RU, KO and JA entity names |
| **Fake PoB-Warrior Numbers** | Trusts inflated 100% Shock / flask-up tooltip DPS | **Headless LuaJIT PoB2** (native `1_0` tree, Duelist/Shadow/Abyssal Lich) with **Pinnacle DPS audits**, resist-inversion & ignore-res anti-synergy checks, Oracle `Forced Outcome` 50% Inevitable Crits, and top-5 `bottlenecks` |
| **Finding Hidden Builds** | The same popular builds show up in every guide | **`poe2 discover run --live`** scans the local database for overlooked interactions, checks whether the gear fits together and flags mechanics PoB2 may miss. Use `poe2 ninja anomalies` to find unusual pairings in saved builds. |
| **Shopping for Upgrades** | Two upgrades look good separately but leave you short on Spirit together | **`poe2 trade picks`** ranks listings by value. Use `--verify-pins` to check that each link matches just the intended listing, and `--from-build` with `--joint-cart` to test the whole set and equip order in PoB2. |
| **Buying vs. Crafting** | A half-finished item looks cheap until you price failed attempts | **`poe2 trade picks --include-semi-finished`** compares the expected cost of finishing a base with eligible Instant Buyout offers. Load a build to account for gem requirements, damage conversion and defences. |
| **Loot Filter Clutter & Crashes** | Hand-written `.filter` rules crash PoE2 or miss `ilvl 82` / Exceptional bases | **7-trap PoE2 compiler, NeverSink restyler & Filter Doctor**: live economy tiers, PoB2 + Exceptional (`21%+`/`3-socket`) crafting bases, EN/ZH voice callouts |
| **Account Safety & Windows Setup** | Asks for `POESESSID` cookies or breaks compiling C/Lua on Windows | **Zero `POESESSID`** (Local PoB2 sync + official GGG OAuth 2.1 PKCE); **zero C compiler needed on Windows** |

---

## Benchmark: How Accurate Is `poe2brain`?

To measure accuracy objectively, we built **[`PoE2Bench`](benchmarks/README.md)** — a reproducible **22-question, 75-check** offline benchmark spanning all 6 pillars (PoE2 Mechanics, EN/`zh-CN` Roster & Bases, Exact Conditional Crafting Math, Atlas & Waystone Regex, Headless PoB2 Auditing/Swaps/HC/Runes/What-If, and Loot Filter Validation). Both arms ran the **exact same frontier model (`gpt-6.2-astra`)** with zero web search and identical decoded plain-text `.xml` PoB2, `.filter`, and clipboard fixture files:

| Metric (`gpt-6.2-astra`, same model, 0 web search) | Without `poe2brain` | With `poe2brain` | Improvement |
| :--- | :---: | :---: | :---: |
| **Exact Task Pass Rate** | 6 / 22 (`27.3%`) | **22 / 22 (`100.0%`)** | **+72.7 pp (`3.7×`)** |
| **Sub-Check Factual Accuracy** | 38 / 75 (`50.7%`) | **75 / 75 (`100.0%`)** | **+49.3 pp** |
| **PoE1 / Stale-Patch Hallucinations** | 4 / 22 (`18.2%`) | **0 / 22 (`0.0%`)** | **Zero hallucinations** |

### Sample Benchmark Questions (Without vs. With `poe2brain`)

| # | Real Player Question (PoE2) | Without `poe2brain` | With `poe2brain` |
| :--- | :--- | :--- | :--- |
| **Q02** | Base passive Block cap, `Glancing Blows` keystone effect, and `Deflection` mitigation % & cap? | ❌ Hallucinated PoE1 `75%` Block cap & PoE1 rules | ✅ **`50%` Block cap**, **Evade Unlucky / Deflect Lucky**, **`40%` / `95%` cap** |
| **Q09** | On an `ilvl 82` Rare `Warmonger Bow`, compare `Greater` vs. `Perfect Exalted Orb` odds to hit T1 `% Physical Damage` (weight 25) | ❌ Cannot compute PoE2 affix pool weights (symbolic formula only) | ✅ **Exact pool math:** `40,482` weight (`0.0618%`, `1,619.3` tries) vs. `24,782` weight (`0.1009%`, `991.3` tries — `1.634×`) |
| **Q10** | `0/2/4/6`-mod Waystone revives, Tablet placement, 3 Atlas Masters, and `Sacred Blooms` spawns | ❌ Wrong `6` revives on 0-mod; couldn't name Atlas Masters or Sacred Blooms | ✅ **`5/4/2/0` revives**, Map Device Tablets, **`Jado / Hilda / Doryani`** (1 active), **Viridian Wildwood / Azmeri Wisps** |
| **Q12** | Compile a `<=50`-char PoE2 negated stash regex hiding all 6 CI/ES (`es_ci`) brick Waystone hazards | ❌ Put `!` inside quotes (`"!m player r\|..."`, broken PoE2 syntax) | ✅ **`!"buil\|ever\|of l\|pene\|weak\|player r"`** (**36 chars**, 6/6 hazards, `0` FP/FN) |
| **Q17** | Legal 6-link dewatered support swap (`--best-swap --dewater`) on 5/5-filled Amazon Ice Shot + verify `Elemental Focus` Int req | ❌ Could not find weakest support, legal swap DPS, or recalculated Int requirement | ✅ Auto-replaced weakest #4 **`Stoicism II`** with **`Hit and Run`** (`121,674 → 170,344`, **`+40.0%`**); #2 `Elemental Focus` (`+23.98%`, `attributes_met_after = true`) |
| **Q19** | Balanced Rune & Soul Core optimization (`--offline-prices`) preserving Socket-bound augments + true net PoB2 swap delta | ❌ Used stale `+7%` Tacati value (wasting 7 cores instead of 3); could not compute net DPS/EHP delta | ✅ Preserved locked **`Kolr's Hunt`** (`11/12` sockets), **3 `Soul Core of Tacati`** (`21% → 60%` Chaos), true net **`-43,108 DPS / +2,017 EHP`**, offline cost `null` |
| **Q22** | Exact `what-if` (`multiplierRage=0` only) DPS drop + offline quad-tab triage (`--no-live-trade`) | ❌ Mental math divided by `1.30` (`183,020`, `-23.1%` — off by ~9.5 pp!) | ✅ Exact **`237,993 → 160,418 (-32.6%)`**; offline triage: Normal `ilvl 82` wand `3P/3S` open, ring `salvage_or_vendor` |

> Full 22-question suite, per-pillar breakdown, archived raw transcripts ([`benchmarks/results/codex_ab.json`](benchmarks/results/codex_ab.json)), and reproduction instructions: **[`benchmarks/README.md`](benchmarks/README.md)**. Re-score deterministically in 1 second:
> ```bash
> uv run python benchmarks/run_benchmark.py score benchmarks/results/codex_ab.json
> ```
>
> **Multi-Model Agentic Execution Benchmark (`PoE-Bench`):** Beyond single-turn Q&A, we also publish **[`lifan-builds/poe-bench`](https://github.com/lifan-builds/poe-bench)** ([live leaderboard](https://poe2brain.clifan.com/bench/)) — a standalone, Terminal-Bench-style **22-task offline execution benchmark** (`506` verified trials across **Gemini 4, Claude 5.5, and GPT-6**) with zero CLI spoilers and deterministic engine grading. Without `poe2brain`, all three frontier families score **`0/30 (0.0% Pass@1)`**; with `poe2brain`, top models across every family reach **`100%`** (`+83–100 pp` verified tool lift).

---

## Real Output Showcase

### 1. Find Underrated High-DPS, High-Mobility Builds in 1 Command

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

### 2. Everyday Power Commands (Fewer Flags, Smarter Defaults)

```bash
# Sustainable Pinnacle Boss audit + automatic top-5 bottleneck diagnosis + mobility & CI immunity
uv run poe2 pob audit --slot main

# Zero-install '10D Budget -> Top 3 Upgrades' interactive web studio & shareable HTML/PNG card
uv run poe2 web --port 8765 --open
uv run poe2 audit-card example:amazon --budget 10d --priority balanced --out my_10d_card.html

# Exact PoB2 formula provenance, Tier I-III + Lineage support sweep, and Controlled Metamorphosis rings
uv run poe2 pob calc-breakdown EnergyShield --slot main
uv run poe2 pob supports --slot main --max-tier 2 --no-lineage
uv run poe2 pob radius-jewels --jewel "Controlled Metamorphosis" --slot main

# Scan patch deltas, alt-quality, combos & uniques for Softcore Trade mechanical sleepers
uv run poe2 wiki sleepers --limit 10

# Scan the local database for interactions worth testing
uv run poe2 discover run --live --top-k 25 --json

# Rank three pairs of boots for a level 70 character and verify the buy links
uv run poe2 trade picks --preset ms_boots --stat 'life:65' --weight 'total life:1' --weight 'total res:2' --max-price 200ex --max-req-level 70 --top-k 3 --verify-pins

# Find 30% movement boots and rank under budget by Life plus twice total resistance
uv run poe2 trade search --preset ms_boots --stat 'life:65' --weight 'total life:1' --weight 'total res:2' --max-price 200ex --fetch-sample 3

# Find a Heroic Tragedy with Vorana and seed 1234
uv run poe2 trade link --unique "Heroic Tragedy" --stat "timeless Vorana:1234:1234" --offline

# Prepare shopping links offline and open one tab every three seconds
uv run poe2 trade link -c bow -c boots --max-price 2ex --offline --open

# Sample the strongest affordable listings, then rank by PoB2 gain
# Use --sort price_asc for a price-first sample
uv run poe2 trade upgrades --equip-slot "Weapon 1" --max-exalted 50 --slot main

# Price a currency, unique, or clean crafting base
uv run poe2 econ price 'Crimson Iron'
uv run poe2 econ price 'Blood Price' --category unique
uv run poe2 trade link --base 'Masterwork Trap' --min-ilvl 81 --rarity normal --uncorrupted --fetch-sample 10 --json

# Rank upgrades across equipped slots, then check a copied item against your build
uv run poe2 trade plan --slot main --budget 50ex --budget 1d --json
uv run poe2 trade check --file item.txt --slot main --json
# Copy one or more Trade2 items into offers.txt and keep each price below its item
uv run poe2 trade import-text --file offers.txt --slot main --json

# Compare the cost of crafting with live offers for a finished amulet
uv run poe2 craft plan --base 'Stellar Amulet' --ilvl 80 --target 'T2 life' --target 'T2 fire resistance' --buy-exalted live --json

# Compare a 25 Ex budget with 100 Ex across the same gloves and boots
uv run poe2 trade plan --slot main --equip-slot Gloves --equip-slot Boots --budget 25 --budget 100 --json
# Replay saved offers from either realm
uv run poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --objective defence --json

# Unified capital/Gold arbitrage scan (accepts '500' Exalted or '5d' Divines) & profitable craft scanner
uv run poe2 econ arbitrage --budget 5d --gold 50000
uv run poe2 craft profit --budget mid

# General-purpose PoE2 stash/vendor search regex (10 domains, <=250c / <=50c compact) & PoB2 Waystone hazards
uv run poe2 wiki regex --domain item --must "movement speed >= 30,t1-t2 chaos resistance"
uv run poe2 wiki regex --slot main --domain waystone

# Start with NeverSink's semi-strict PoE2 filter. Use a local .filter path to branch from your own.
uv run poe2 filter restyle semi_strict --base-only --out my_build.filter

# Chinese Very Strict hides currency below 1 Ex and single-unique bases below 3 Ex.
# Shared bases stay visible. The inflation guard suspends price-based hiding.
# Regenerate and reload to refresh international prices.
uv run poe2 filter generate --preset cn-very-strict --output poe2brain_CN_VeryStrict_Live.filter --json

# Highlight your build's bases and valuable drops using live prices
uv run poe2 filter restyle strict --pob build.xml --no-base-only --out upgrades.filter

# Add a look to the working copy
uv run poe2 filter restyle my_build.filter --base-only --look "obsidian gold" --out my_gold.filter
```

---

## Architecture & Six Pillars

```mermaid
flowchart TB
    A["AI Agents & Players<br/>Claude Code · Cursor · Antigravity · Codex · Devin · Terminal"]
    A -->|JSON-first CLI| CLI["poe2 (150 commands)"]
    A -->|stdio MCP| MCP["poe2brain-mcp (6 core / 65 full)"]
    CLI --> CORE["Typed Python 3.12+ Domain Core"]
    MCP --> CORE

    CORE --> P1["1. Knowledge & Meta<br/>SQLite + FTS5 · 27 Ascendancies<br/>Six name locales · 10-Domain Search Regex"]
    CORE --> P2["2. Headless PoB2<br/>LuaJIT RPC · Pinnacle Audit<br/>Supports · Radius Jewels · What-If"]
    CORE --> P3["3. Economy & Trade2<br/>Exalted=1.0 · PoB2 Upgrades<br/>Arbitrage · Quad-Tab Triage"]
    CORE --> P4["4. Crafting Solver<br/>Conditional Pool · MDP + MC<br/>Collateral Rescue · Profit Scan"]
    CORE --> P5["5. poe.ninja Builds<br/>Daily-Synced Build Index · Presets<br/>!Negation · Timeline Stepping Stone"]
    CORE --> P6["6. Loot Filter Studio<br/>7-Trap Validator · NeverSink Restyler<br/>PoB2/ilvl82 Bases · Voice Callouts"]
```

<details>
<summary><strong>Deep Dive: What's Inside Each of the Six Pillars</strong></summary>

1. **Knowledge, Ascendancies & Live Ladder Meta (`poe2brain.knowledge`)** — Read-only SQLite + FTS5 index (`data/poe2.sqlite`, PoE2 client `1.0.0.5`) targeting **PoE2 1.0.0 (`Conquerors of Wraeclast`)** over **921** official GGG `KeywordPopups`, **158 mechanics cards** covering all keystones, Warband choices and Conquerors factions, castles and troops (0 conflicts in verification), **1,352** gems (`1,103` live), **528** uniques (`528` live), **3,822** live PoE2 bases (`5,304` total, catching PoE1 / retired `Expert ` base traps), **318** socketable augments, **318** crafting levers, **16,454** mod tiers, **5,073** passive nodes, **935** spectres, **1,157** granted skills, **40,614** localized names and **15,368** regional Trade2 stat labels, and **882** Verisium/Kalguuran runeforge recipes, with single-call batch grounding (`queries=[...]` / `topics=[...]`), plus `MetaService` (**10 playable classes & 27 Ascendancies** including Duelist, Shadow, and `Abyssal Lich`, choice notables, bilingual `zh-CN`/`zh-TW` aliases, and live SC/HC/SSF/HCSSF ladder shares).
2. **Headless Path of Building 2 (`poe2brain.pob`)** — Persistent native `LuaJIT` + `PathOfBuilding-PoE2` JSON-RPC 2.0 daemon pinned to **PoB2 v0.26.0 (`01b8050f86`)** with Windows desktop revision checks. The database covers all 159 entries in the PoE2 1.0.0c notes and Hotfixes 1–3. The build audit warns that Melting Maelstrom’s Chaos self-damage cannot be blocked. Local patches prevent double counting across six charm slots and apply the 1.0 Umbral Well effects. The `1_0` passive tree supports 10 classes and 27 Ascendancies including Duelist, Shadow and Abyssal Lich. Import legacy `0_5` share codes or offline GGG/PoE2DB tree URLs with preserved `Lessons in War` Warband choices. Other features include multi-slot builds (`main`, `ref`, `candidate`), `eN...` / `poe.ninja` / `poe2db.tw` / `maxroll.gg` / `pobb.in` / `pastebin.com` / XML / GGG `.build` JSON & 5-milestone `ggg_build_pack` leveling exports, **sustainable Pinnacle DPS audits** (resistance-inversion & ignore-res anti-synergies, Oracle `Forced Outcome` 50% Inevitable Crits, 1.0 Duelist/Shadow red-text triage, and automatic upgrade bottlenecks), guide-vs-character `--target-checklist` ROI comparison, `explain_calc` formula provenance, `rank_support_gems`, `rank_radius_jewels`, transactional `what_if` sandboxing, `<10ms` `GetMiscCalculator()` item sweeps, and marginal `trade2` stat weights.
3. **Live Economy, Arbitrage & Official Trade2 (`poe2brain.trade`)** — 3-tier pricing router normalized to **`Exalted Orb = 1.0`** with snapshot freshness metadata (`fetched_at` & `data_age_seconds`), combining `api.poe2scout.com` + `poe.ninja` exchange overviews with unauthenticated `pathofexile.com/api/trade2` (`GGGRateLimiter` + `1.0s` buffer), `ArbitrageScanner` (`--budget`/`--gold`, `profit_ex_per_10k_gold`, compounding ladders, trap filters), `Exiled-Exchange-2`-backed EN/ZH `Ctrl+C` / `Ctrl+Alt+C` item parsing, PoB2-ranked slot upgrade search (auto-simulating `+20%` quality + Greater Runes), and multi-item quad-tab triage.
4. **Exact Crafting Odds, Policy & Profit Scanner (`poe2brain.crafting`)** — Conditional `ModPoolEngine` (`display_tier = 1` best, tiered orb `min_mod_level` floors, family mutual exclusion, dynamic elemental tag-blocking, 3-draw without-replacement Well of Souls unveil, `Omen of Whittling`, cross-pool `Crystallisation`, blocking removed Homogenising Omens & Recombinators) + sunk-cost-disciplined `CraftingPlanner` (synced fracture requirements, `p50`/`p80`/`p95` Monte Carlo, buy-vs-craft) + `CraftProfitScanner` with automatic `competition_level` & `niche_score`. Check the synced rules for Forgemarks, Bloodmarks and Potent Liquid Contempt.
5. **PoE Ninja Builds Discovery & Live Character Import (`poe2brain.ninja`)** — Live `poe.ninja` `build-index-state` & `snapshot-versions` telemetry across SC/HC/SSF/HCSSF, pure-stdlib `SearchResult` protobuf + `NDIC\x02` decoder, `<2ms` `<PathOfBuilding2>` XML inspector, multi-facet search with **5 intent presets**, **`!Term` negation**, and a **runtime SQLite `BuildStore`** (`~/.cache/poe2brain/builds.sqlite`) synced via ETag from the daily GitHub Actions rolling `build-index` release (plus write-through caching on live imports and time-machine budget stepping-stone discovery).
6. **PoB2-Aware Loot Filter, NeverSink Restyler & Voice Callout Studio (`poe2brain.filters`)** — Self-validating PoE2 `.filter` compiler & `FilterValidator` enforcing all 7 client-crash traps, live economy tiering, PoB2 build-priority + Exceptional (`21%+` quality / `3+` sockets) + `ilvl 81/82` jewellery & weapon crafting bases, clean endgame Uncut Gem / Flask / Charm clutter pruning, **8 WCAG-verified visual presets** (plus optional CVD-safe & night-mode modifiers), pure-stdlib `44.1 kHz` `16-bit` stereo `.wav`/`.mp3` synth + bilingual EN/ZH `voice_callout` packs, `NeverSink` auto-healing & restyling, Filter Doctor (`poe2 filter heal`), and interactive HTML drop previews.

</details>

---

## 60-Second Quickstart

**Requirements:** Python `3.12+` and [`uv`](https://docs.astral.sh/uv/getting-started/installation/).

Try poe2brain 0.10.2 without cloning the repository.

```bash
uvx --from poe2brain poe2 doctor
uvx --from poe2brain poe2 wiki search spirit --json
```

For a persistent install, run `uv tool install poe2brain`, then `poe2 bootstrap pob2`.
The [Homebrew formula](Formula/poe2brain.rb) and [Scoop manifest](bucket/poe2brain.json) track the published wheel.
See [installation and swap examples](docs/workflows-and-install.md) for client configuration and the new source workflows.

For **Claude Desktop**, download `poe2brain-<ver>.mcpb` from [Releases](https://github.com/lifan-builds/poe2brain/releases) and double-click it to install.

```bash
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync

# Bootstrap headless PathOfBuilding-PoE2 runtime into ~/.cache/poe2brain/pob2
# • Windows: zero C compiler needed (auto-reuses local PoB2 or pulls MIT x64 lua51.dll)
# • macOS / Linux: compiles LuaJIT 2.1 + luautf8 automatically
uv run poe2 init  # choose 国服 (cn) or 国际服 (international)
uv run poe2 bootstrap pob2

# Verify engine, synced PoE2 SQLite gamedata DB, and PoB2 runtime readiness
uv run poe2 version --json
```

To upgrade a source checkout on Windows, macOS or Linux, run `uv run poe2 update` from the project directory. It pulls the latest code, syncs dependencies and refreshes PoB2.

> **Optional native Rust crafting accelerator (source installs):** PyPI / `uvx` installs ship as a pure-Python `py3-none-any` wheel and need no Rust compiler. If you develop from a source checkout and have Rust installed, run `./scripts/build_craft_core.sh` once to compile `poe2_craft_core` natively (pass `--wasm` to also build the browser WASM kernel); `poe2brain` auto-loads it when present and transparently falls back to pure Python otherwise.

> **Windows 中文用户？** 请直接查看保姆级图文命令指南：[docs/zh/QUICKSTART_WINDOWS.md](docs/zh/QUICKSTART_WINDOWS.md)
>
> Try the [web playground](https://poe2brain.clifan.com/) or its [China mirror](https://cn.poe2brain.clifan.com/). For local setup in China, the Windows installer tries a mirror of the GitHub repository first. See the [Chinese setup guide](docs/zh/CN_FREE_SETUP.md).

### Importing Your Character (Day-1 Friendly, Zero `POESESSID`)

- **Option 1 — Zero-Auth Local PoB2 Sync (Works Immediately):** Auto-discovers builds saved in your desktop Path of Building (PoE2) folder:
  ```bash
  uv run poe2 pob import-local --list
  uv run poe2 pob import-local --slot main
  ```
- **Option 2 — `poe.ninja` Character URL, Offline GGG/PoE2DB Tree URL, or Any PoB2 Share Code (`poe2db` / `maxroll` / `pobb.in` / `pastebin.com` / WeGame / legacy `0_5` migration):**
  ```bash
  uv run poe2 ninja character "<poe.ninja_url>" --load-pob --slot main
  uv run poe2 pob load "<eN..._code_or_share_url_or_passive_tree_url>" --slot main
  ```
- **Option 3 — Official GGG OAuth 2.1 PKCE (Pending GGG Client Approval Until PoE2 1.0):**
  GGG has paused new OAuth client approvals until 1.0, so the default `poe2brain` client ID currently returns `invalid_client`. Use Option 1 or Option 2 unless you supply your own GGG-approved `POE2BRAIN_OAUTH_CLIENT_ID`:
  ```bash
  POE2BRAIN_OAUTH_CLIENT_ID="<your_approved_client_id>" uv run poe2 auth login
  uv run poe2 pob import-character --list
  uv run poe2 pob import-character "<CharacterName>" --slot main
  ```

---

## Connecting to Your AI Assistant

A terminal prompts for the game realm on first use. Switch later with `poe2 init cn` or `poe2 init international`. CLI and MCP share the choice. Noninteractive commands keep the existing international behavior until a realm is selected. [Tencent character imports, filters, and prices](docs/zh/CN_REALM.md)

Run `poe2 setup-mcp` and restart your client. The default **6 core tools** are `poe2_status`, `poe2_search_knowledge`, `poe2_pob_audit`, `poe2_ninja_search`, `poe2_trade_link` and `poe2_module`. Pass a build code or URL as `source` to audit it directly.

For the other 60 tools, send these arguments to `poe2_module`. Use the exact name from the directory and load only the schema you need.

```jsonl
{"action":"list"}
{"action":"describe","module":"knowledge"}
{"action":"call","module":"knowledge","tool":"poe2_inspect_gem","args":{"name":"Spark"}}
```

The [skill](.agents/skills/poe2brain/SKILL.md) links workflows for `knowledge`, `pob`, `trade`, `crafting`, `ninja` and `filter`. To keep all 65 names directly callable, use `poe2 setup-mcp --profile full`. For manual configuration, `poe2brain-mcp --profile core|full` overrides `POE2BRAIN_MCP_PROFILE`. An unconfigured server starts in `core`. Restart the server after switching.

Use `poe2 setup-skill` to install the agent skill across Claude, Codex, Antigravity, OpenCode, and Cursor, or `uv run python scripts/build_mcpb.py` to build a reproducible Claude Desktop `.mcpb` bundle. Run `poe2 doctor` to check the installation, `poe2 update` (`poe2 update --cn` in mainland China) to pull the latest engine, gamedata DB, and pinned PoB2 runtime in one command, or `poe2 uninstall` to remove it. Connected AI agents and CLI runs check `/api/version` every 12h, apply updates in a detached background process for package (`uvx`/`uv tool`/`pipx`/writable `pip`) and archive installs (respecting Global and China mirrors, skipping `git` checkouts and Homebrew), refresh already-installed skill/plugin files on version change, and surface a warning immediately when a new PoE2 game patch goes live. Opt out of background auto-updates via `DISABLE_AUTOUPDATER=1` or `POE2BRAIN_NO_AUTO_UPDATE=1` (or disable checks entirely via `POE2BRAIN_NO_UPDATE_CHECK=1` / `NO_UPDATE_NOTIFIER=1`). After an update completes, restart or toggle the `poe2brain` MCP switch in your AI client so the new version loads.

The repository also ships manifests for these clients:

- **Claude Code / Cursor:** Open this repo directly (uses [.mcp.json](.mcp.json)), install via Claude Code's native plugin marketplace ([.claude-plugin/marketplace.json](.claude-plugin/marketplace.json) & [.claude-plugin/plugin.json](.claude-plugin/plugin.json)), or add globally via the snippet below.
- **Antigravity:** Ready-to-load plugin manifest in [plugin.json](plugin.json), workspace MCP config in [.agents/mcp_config.json](.agents/mcp_config.json), and skill in [.agents/skills/poe2brain/SKILL.md](.agents/skills/poe2brain/SKILL.md).
- **Devin:** Workspace MCP config in [.devin/mcp_config.json](.devin/mcp_config.json).
- **Codex CLI / Shell Agents:** Invoke `uv --directory /path/to/poe2brain run poe2 ... --json` directly.

<details>
<summary><strong>Copy-Paste MCP Config (Claude Desktop / Cursor / Cherry Studio / Generic MCP)</strong></summary>

```json
{
  "mcpServers": {
    "poe2brain": {
      "command": "uv",
      "args": ["--directory", "/ABSOLUTE/PATH/TO/poe2brain", "run", "poe2brain-mcp"]
    }
  }
}
```

Manual stdio launch:

```bash
uv run poe2brain-mcp
```

</details>

### Player notes

`poe2_notes` (module `knowledge`; with the default core profile call it through `poe2_module`) keeps one folder of plain Markdown files that all your AI clients share, so switching between Claude, Codex, Antigravity or Cursor loses nothing. The folder is `PoE2 Notes` in your Documents folder (in your home folder on Linux without `~/Documents`; set `POE2BRAIN_NOTES_DIR` to move it) and is created with empty templates on first use:

| File | What goes in |
|---|---|
| `rules.md` | How you want the AI to work for you, in your own words |
| `notes.md` | Lasting things the AI learned about you and your game |
| `characters/<name>.md` | One file per character. It starts with `Trade account`, `League`, `Stage`, `PoB build`, `Budget` and `Guide` lines, returned as `fields` |

The server instructions ask the AI to read the notes before advice on your build, gear, trading or campaign, to save lasting facts itself and say what it saved, and to ask first when unsure. Writes stay inside the folder and are limited to 64 KB per file; text that is changed or removed is kept in `.backups/` (the last 20 versions per file). poe2brain does not upload the files, but your AI client sees what it reads. You can edit them in any text editor, as can agents that use the CLI. `poe2 notes show` prints them (`--character <name>` for one character's full text) and `poe2 notes path` prints the folder.

---

## Optional workbench assistant

Set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` before running `uv run poe2 web --open`. Open **Build workbench → Build assistant**. Without a key, chat stays disabled. On macOS and Linux you can also put the same settings in a JSON object at `$XDG_CONFIG_HOME/poe2brain/assistant.json` (default `~/.config/poe2brain/assistant.json`, mode `0600`). On Windows, use environment variables. An environment key takes precedence over the file. Anthropic wins if both keys are set in the same source.

- For an OpenAI-compatible Chat Completions endpoint, set `OPENAI_BASE_URL` including the API prefix (e.g. `http://localhost:8000/v1`), the OpenAI key and both model IDs together. Remote endpoints require HTTPS.
- Gem facts, prices and regex use `OPENAI_FAST_MODEL` or `ANTHROPIC_FAST_MODEL`. Planning and comparisons use `OPENAI_MODEL` or `ANTHROPIC_MODEL`. Each answer shows the model. Search **Session tools** to select tools within `POE2BRAIN_MCP_PROFILE` (`full` or `core`). Expand a call for its arguments, result preview and time.
- **Privacy.** The studio listens on localhost. Sending a question shares recent chat, the current slot label, skill, stat summary and tool results with your provider. Provider charges and retention policies apply. Live tools can query game data services. The workbench share code stays local. Keys stay server-side and are excluded from logs, caches and telemetry. Refreshing clears chat and tool selections.

## Entity names and language

Use `poe2 lang ru`, `poe2 lang ko` or `poe2 lang ja` to save Russian, Korean or Japanese for CLI and MCP. You can also set `poe2_init(realm="international", lang="ja")` or override a single call with `poe2_pob_stats(lang="ko")`. These three locales use official GGG names only. Prose and mechanic cards stay in English.

Queries accept exact names in all six languages. When Japanese and Chinese share a label for different entities, select `ja` for the Japanese meaning. Try `poe2 wiki gem Искра --json`, `poe2_inspect_unique(name="별의 보석")` or `poe2_explain_mechanic(topic="カオスイノキュレイション")`. JSON preserves English names and adds `names_locale`, `names_i18n` grouped by entity type, and `language_notice`. For example, in Russian `names_i18n.gem.Spark` is `Искра`. Chinese output continues to use `names_zh`.

## MCP Tool & CLI Command Reference

### Compare a finished item with a base you can craft

```sh
poe2 craft semi-recipes --slot belt --ilvl 80 --json
poe2 trade link -c ring --prefix-count 1..1 --undesecrated --unsanctified --max-price 50ex --offline
poe2 trade picks --slot boots --stat 'fire resistance >= 30' --include-semi-finished --budget 2d --json
poe2 trade upgrades --equip-slot Boots --stat 'fire resistance >= 30' --include-semi-finished --json
```

Use `--stat` to choose the affix to finish. Without a craftable target, `trade picks` returns matching offers and leaves the crafting verdict empty. Without a loaded build, `trade upgrades --include-semi-finished` requires `--stat` and `poe2_find_upgrades` requires `stat_filters`.

`craft_vs_buy` compares the sampled finished floor with (base + materials) / hit probability, assuming each miss costs a new base. Missing quotes stay null. With a loaded build, upgrades ranks successful median rolls and finished offers by PoB2 gain per expected spend.

For base searches use `--empty-prefix`, `--empty-suffix`, `--prefix-count`, `--suffix-count` or `--semi-finished-preset` with `magic_essence`, `exact1_alloy`, `open_desecrate` or `3pref_battle`. Affix counts omit weighted scoring and seller filters. Budgets include equivalent currencies. Use `include_semi_finished=true` on `poe2_trade_link` or `poe2_find_upgrades` for the same comparison.

For a weighted search, add `--adaptive` to `poe2 trade link`. It aims for 10–35 Instant Buyout listings (`status=securable`). Check `convergence.eligible_count` for the number that passed local checks. Separate CLI and MCP processes share two-minute price and character snapshots. Use `--no-cache` or MCP `bypass_cache=true` to refresh.

The **65 MCP tools** and **150 CLI commands** share the same engine. The CLI adds local utilities including `trade picks`, `ninja heatmap`, `filter simulate`, `craft mods`, `pob equip`, `pob slots`, `ninja anomalies` and `translate`. Use `--compact`, `--fields <dot.paths>`, `--json-out <file>`, `--max-bytes <N>` or `--full` with `--json`.

The three optimization previews use a scratch copy of the loaded slot. `max_evals` (`--max-evals`) counts the baseline, candidate builds and verification. A point budget counts refunds plus additions. Attribute requirements always apply. Use `cap_resists` for PoB's elemental caps and `min_life` for a Life floor.

For a loaded Ranger build, run `poe2 pob tree --class-region Ranger --reachable-within 3 --json`. Pass a returned node ID to `--path-to` for its allocation order and point cost. The equivalent MCP parameters are `class_region`, `reachable_within` and `path_to`.

Each `poe2 guide save Spark --slot main --notes "Mapping setup"` adds JSON and standalone HTML under `guides/Spark/<revision>/` in the cache. Add `--craft plan.json` for a craft plan’s `policy_steps` or a practice session’s `steps`. The JSON includes skill links, equipment, passives, the active tree URL, stats and five leveling milestones.

Run `poe2 pob slots sync --to ~/Dropbox/Builds` on one machine and `poe2 pob slots sync --from ~/Dropbox/Builds` on another. The folder can also be a local Git checkout you push yourself. Only slots, checkpoints and guides go under `PATH/poe2brain/`. Each transfer saves slot versions as SHA-256-named XML checkpoints. Last common hashes stay in the user config directory under `poe2brain/slots_sync.json`. Destination-only edits are skipped. Divergent edits keep both versions and report their paths. To resolve a conflict, put the chosen version on both sides and sync again. Sync never propagates deletions or handles credentials.

<details>
<summary><strong>Expand / Collapse Full 65-Tool Reference Table</strong></summary>

| Pillar | MCP Tool (`poe2brain`) | CLI Command (`uv run ...`) | Purpose |
| :--- | :--- | :--- | :--- |
| **Setup** | `poe2_init` | `poe2 init <realm> [--lang <locale>] --json` | Save the realm and optional `lang` for CLI and MCP. |
| **[Build assistant](#optional-workbench-assistant)** | `poe2_inspect_gem(name="Ice Shot")`, `poe2_pob_audit()` | `poe2 web --open` | Ask about a gem or audit the current temporary build. Choose tools and inspect calls and model routing. |
| **Health** | `poe2_status` | `poe2 version --json` or `poe2 plan "Upgrade my boots for 30 ex" --json` | Use `plan_for="Upgrade my boots for 30 ex"` to list ordered calls, arguments and missing inputs without executing them. Verify synced PoE2 `1.0.0` gamedata patch, default league, SQLite DB, native `1_0` tree version, and headless PoB2 readiness. |
| **Notes** | `poe2_notes` | `poe2 notes show [--character <name>] --json`<br>`poe2 notes path` | Read the player's `rules.md`, `notes.md` and character files (labelled lines parsed into `fields`), or write one of them with `action="write"`, `file` (or `character`), `content` and `mode` (`append` default, `replace`). Without `character`, a list of several characters has only names and `fields`. Creates `Documents/PoE2 Notes` with templates on first use. |
| **Health** | `poe2_status(rate_limits=True)` | `poe2 econ rate-limits --json` | Inspect remaining requests and next available UTC time by GGG host and policy, using the latest observed headers. |
| **Knowledge** | `poe2_search_knowledge` | `poe2 wiki search "<query>" [--category <cat>] [--limit 12] --json` or `poe2 wiki community "Spirit" --json` | Use `source="wiki", query="Spirit"` for a community extract, URL and revision timestamp (1h cache). Keep it separate from GGG data. FTS5 + exact localized name search (or MCP batch `queries=[...]` up to 12/call) across 921 GGG `KeywordPopups`, 158 mechanics cards for 1.0.0.5, 1,352 gems (1,103 live), 528 uniques (528 live), 3,822 live bases, 318 augments, 318 levers, and 882 runeforge recipes. |
| **Knowledge** | `poe2_search_knowledge(patch_feed=True, since="2026-12-10")` | `poe2 wiki patches [--since YYYY-MM-DD] [query] --json` | List official patches and hotfixes or search for an entity such as `Freezing Trap`. Matches include dates and GGG links. The start date is inclusive. |
| **Knowledge** | `poe2_explain_mechanic` | `poe2 wiki mechanic "<topic>" --json` | Authoritative `MechanicFact` (`poe1_trap`, `poe2_live_rule`, `formula_expr`) + official GGG keyword popups (supports MCP batch `topics=[...]`). |
| **Knowledge** | `poe2_inspect_gem` | `poe2 wiki gem "<name>" --json` | Active, Spirit, Meta, Tiered Support (`I`/`II`/`III`), and `lineage_support` (`max_copies_per_char=1`) gem inspection. |
| **Knowledge** | `poe2_inspect_base` | `poe2 wiki base "<name>" [--ilvl 82] --json` | Base properties, implicits, `display_tier=1` affixes at `ilvl`, and PoE1 / stale `Expert ` trap warnings. |
| **Knowledge** | `poe2_inspect_unique` | `poe2 wiki unique "<name>" --json` | Unique base type, implicits, explicits, and `is_chanceable` status. |
| **Knowledge** | `poe2_inspect_augment` | `poe2 wiki augment "<query>" --json` | Runes, Soul Cores, Azmeri Idols, Shaman `Bonded:` bonuses, and Verisium / Kalguuran Remnant recipes. |
| **Knowledge** | `poe2_inspect_ascendancy` | `poe2 wiki ascendancy ["<name_or_class>"] [--class <cls>] --json` | List all 27 PoE2 1.0 Ascendancies (10 classes) or inspect notables, choice nodes, and PoE1 traps. |
| **Knowledge** | `poe2_meta_ladder` | `poe2 wiki meta [--league "<league>"] --json` | Live SC/HC/SSF/HCSSF ladder shares, Ascendancy tier rankings, and liquid chase item demand signals. |
| **Knowledge** | `poe2_regex` | `poe2 wiki regex [--from-build --slot main --equip-slot Boots] [--domain item\|vendor\|waystone\|tablet\|relic\|jewel\|flask\|charm\|gem\|stash] [--preset <p>] [--must <csv>] [--any <csv>] [--exclude <csv>] [--item-class <c>] [--min-ilvl <n>] [--test-item "<ctrl_c>"] --json` | General-purpose verified PoE2 search regex compiler (`<=250c`, compact `<=50c`) across all 10 domains (gear, vendors, Waystones, Tablets, Relics, Jewels, Flasks, Charms, Gems, Stash) with SQLite tier/roll bounds. `from_build=True` packs PoB2 needs into 50 characters and explains included and excluded mods. Optional `equip_slot` restricts the item class. |
| **Knowledge** | `poe2_tablet_plan` | `poe2 wiki tablet [--mode plan\|inspect\|regex] [--goal <g>] [--slots 1..3] [--tablet <name>] [--preset <p>] [--item-text "<ctrl_c>"] --json` | Plan 1–3 Map Device Precursor Tablet loadouts, inspect SQLite tablet mod pools/weights or pasted tablets, and compile `<=50`-char tablet regexes. |
| **Atlas** | `poe2_tablet_plan` | `poe2 wiki atlas [--subtree Breach] [--mechanic Breach] [--target "Breeding Program"] [--points 6] --json` | Browse 281 nodes in 7 trees. Repeat `--mechanic` for mechanics or biomes and `--target` for exact names or IDs. `poe2_tablet_plan(mode="atlas", mechanics=["Swamp","bosses"], points=8)` ranks stat matches. Each `targets` path starts at its free root. Shared steps count once toward the total budget. |
| **Campaign** | `poe2_search_knowledge` | `poe2 campaign route [--act 1] --json` | `poe2_search_knowledge(campaign=True, act=1)` lists levels, waypoints, bosses and permanent rewards in progression order. Omit the act for all 113 areas. |
| **Campaign** | `poe2_search_knowledge` | `poe2 campaign status --client-log PATH [--class Ranger] --json` | MCP takes pasted text via `campaign=True, client_log=text, class_name="Ranger"`. Zone entries show progress and possible missed rewards. Quest completion stays unknown. Supplying a class saves first-entry splits from the latest run in `POE2BRAIN_CACHE_DIR/campaign_splits.sqlite`. |
| **Desktop** | CLI only | `poe2 overlay --client-log PATH [--slot main]` | The always-on-top Tk window polls Client.txt read-only for the zone, objectives and rewards. A loaded slot adds milestones from `poe2_pob_export(fmt="ggg_build_pack")`. |
| **Knowledge** | `poe2_relic_plan` | `poe2 wiki relic [--mode plan\|pack\|inspect] [--goal <g>] [--grid 6x3] [--target-honour-res 75] [--relics-json <json>] --json` | Exact non-rotating 2D Trial of the Sekhemas Relic grid packer (`Urn`/`Seal`/`Amphora`/`Tapestry`/`Vase`/`Coffer`/`Incense`) enforcing the 75% Honour Resistance cap + `<=50`-char stash regex. |
| **Knowledge** | `poe2_scan_sleepers` | `poe2 wiki sleepers [--category all\|skills\|combos\|uniques] [--limit 10] --json` | Pre-league & Day-0 Softcore Trade mechanical leverage scanner combining patch deltas (`increased -> more`, `faster -> more rapidly`, resource/heat cuts, added `Overflow`), `skill_mechanics` unmodeled multipliers, gem alt-quality, and accessible enabler uniques. |
| **PoB2** | `poe2_pob_load` | `poe2 pob load <code_url_or_file> [--slot main] --json` | Load `eN...` share code (including legacy `0_5` migration), `poe.ninja` / `poe2db.tw` / `maxroll.gg` / `d2core.com/poe2/planner?bd=…[&var=N]` / `pobb.in` / `pastebin.com` / offline GGG & PoE2DB `passive-skill-tree` URL, PoB XML, or GGG `.build` JSON into a persistent named slot. |
| **PoB2** | `poe2_pob_export` | `poe2 pob export --slot main --format learning_html --out guide.html` | `poe2_pob_export(fmt="learning_html")` returns a self-contained interactive guide to skills, gear, defenses and leveling. Other formats include `code`, `xml`, `ggg_json` and the five-milestone `ggg_build_pack`. |
| **Guides** | `poe2_pob_export(fmt="guide", guide_name="Spark", notes="Mapping")` | `poe2 guide save NAME [--slot main] [--notes TEXT] [--craft FILE]` | Save a new revision. MCP accepts a plan or session object in `craft`. |
| **Guides** | `poe2_pob_export(fmt="guide", guide_name="Spark", revision=1, diff=2)` | `poe2 guide list [NAME]`, `show NAME [--rev A]`, `diff NAME [--rev A --rev B]`, `export NAME [--rev A] --out FILE` | Compare skills, gear, passives and stats. Defaults to the last two revisions. Export to a new .html or .json file. MCP `guide_action` supports `list`, `show`, `diff`, `html` and `save`. |
| **Slot sync** | `poe2_pob_export(sync_to="~/Builds")`, `poe2_pob_import_local(sync_from="~/Builds")` | `poe2 pob slots sync --to PATH` or `--from PATH` | Transfer both realms’ slots, XML/JSON checkpoints and guide revisions to or from a local folder. |
| **PoB2** | `poe2_pob_stats` | `poe2 pob stats [--slot main] --json` | Extract `FullDPS`, `TotalEHP`, `Life`, `ES`, `Mana`, `Spirit`, resists, `chaos_immune`, Max Hits, `movement_speed_mod`, `attack_cast_speed`, crit, `Block`, `Deflection`, `Evasion`, `Armour`. |
| **PoB2** | `poe2_pob_audit` | `poe2 pob audit [<code_url_or_file>] [--slot main] [--full] --json` | Compare raw and sustainable Pinnacle stats and review `bottlenecks`. Use `full=True` or `--full` for `defense_layers`, split into Avoidance, Mitigation and Recovery. |
| **PoB2** | CLI only | `poe2 pob eval-xml <xml_path_or_code> [--audit] --json` | Evaluate a PoB2 XML file or share code in a temporary slot. You can also pass the code with `--code CODE` in place of the positional argument. Returns DPS, EHP, resistances, attributes and Spirit (`null` when unavailable). Add `--audit` for sustainable DPS and warnings about unreliable sheet values. |
| **PoB2** | `poe2_pob_compare` | `poe2 pob diff early.xml latest.xml --json` | Pass `build_a` and `build_b` as XML files, saved names or share codes to compare stats, equipment, passives, gems and combat settings. |
| **PoB2** | CLI | `poe2 pob sync-verify latest --dir Builds --sha256 DIGEST` | Check the exact desktop XML and character metadata. Omit the digest to print it. |
| **PoB2** | `poe2_pob_what_if` | `poe2 pob what-if --candidate '{"set_config":{"conditionSurrounded":true}}' --candidate '{"set_config":{"conditionSurrounded":false}}'` | Compare independent `candidates` on one loaded build. Each accepts `equip_items`, `alloc_node_ids`, `dealloc_node_ids`, `level` and `set_config`. |
| **Trade** | `poe2_trade_link` | `poe2 trade link --category ring --weight life:1 --max-price 1d --adaptive --json` | Use `adaptive=true` for up to three public searches targeting 10–35 instant buyouts. Check `convergence.eligible_count` for locally scored matches. |
| **PoB2** | `poe2_pob_compare` | `poe2 pob compare [--slot-a early] [--slot-b main] [--dewater] [--target-checklist] [--guide-text FILE] --json` | Pass `guide_text="Use Ice Shot"` or a UTF-8 file to check English and Chinese names against `slot_a` (default `main` for prose). Review confidence and `ambiguous_lines`. Compare two PoB2 slots across DPS/EHP, gear/uniques, skills, passives, and Gold respec, or run `target_checklist=True` (`--target-checklist`) for guide-vs-character per-slot stat coverage, config diff, and single-slot ROI. |
| **PoB2** | `poe2_pob_hc_audit` | `poe2 pob hc-audit [<code_url_or_file>] [--slot main] [--top-nodes 5] [--client-log PATH] [--character NAME] [--death-recap TEXT] --json` | Audit Max Hits, ES bypass, charms and defensive respecs. Read-only `Client.txt` analysis reports session duration, zones and deaths. PoE2 1.0 logs your death as `<name> has been slain.`, like a party member's, so pass `--character` (`character_name`) to count it. Pass pasted text to `poe2_pob_hc_audit(client_log=..., character_name=..., death_recap=...)` to add Death Recap details to the latest death. |
| **PoB2** | `poe2_pob_hc_audit(boss="Xesht")` | `poe2 pob boss-check Xesht [--slot main] --json` | Compare named pinnacle or map boss attacks with sustainable max hits. `boss_check` separates HC slam targets and PoB what-if paths ranked by point cost from actual hits. Unverified damage, life, survival and kill time stay null. |
| **PoB2** | `poe2_pob_eval_item` | `poe2 pob eval-item --equip-slot "<slot>" --item-text "<text>" [--slot main] --json` | Preview a swap, including `Charm 6` or `Weapon 1 Set 3`. Item Fit grades it as an upgrade, sidegrade or downgrade (`item_fit.verdict`) alongside DPS, EHP and Spirit deltas. |
| **PoB2** | `poe2_pob_stat_weights` | `poe2 pob weights --equip-slot "<slot>" [--objective balanced\|dps\|ehp] [--slot main] --json` | Compute marginal PoB2 stat weights (`SlotStatWeights`) and unauthenticated-safe `trade2` filter JSON. |
| **PoB2** | `poe2_pob_suggest_nodes` | `poe2 pob nodes [--mode perPoint\|total\|anoint\|megalomaniac] [--slot main] [--top 10] --json` | Rank reachable passive notables (`perPoint`/`total`), Amulet anoints (`anoint`), or `Megalomaniac` 2–3 notable combos + clickable `trade2` URL (`megalomaniac`). |
| **PoB2** | `poe2_pob_optimize_runes` | `poe2 pob runes [--slot main] [--objective balanced\|dps\|ehp\|spirit\|rarity] [--equip-slot <slot>] [--max-budget <ex>] --json` | Solve Armour/Weapon Rune & Soul Core Resist Tetris & socket optimization (whole build or single `--equip-slot`) using synced SQLite slot effects and transactional PoB2 verification. |
| **PoB2** | `poe2_pob_calc_breakdown` | `poe2 pob calc-breakdown "<query>" [--slot main] [--skill-group <idx>] [--max-mods 40] --json` | Inspect exact PoB2 calculation formulas & `BASE`/`INC`/`MORE`/`FLAG` modifier provenance grouped by source (`CalcBreakdownReport`). |
| **PoB2** | `poe2_pob_supports` | `poe2 pob supports [--slot main] [--group <idx>] [--replace-slot <n>] [--replace-gem "<name>"] [--max-tier <1..5>] [--lineage/--no-lineage] [--check-support NAME [--check-only]] [--top 15] --json` | Rank supports by DPS/EHP, Mana, Spirit and Lineage conflicts. Use `poe2_pob_supports(check_support="Rapid Attacks I")` and inspect `support_check.failed_requirement` to explain an incompatibility. |
| **PoB2** | `poe2_pob_radius_jewels` | `poe2 pob radius-jewels [--jewel "<jewel>"] [--slot main] [--stat FullDPS] [--max-dist 10] [--top 10] --json` | Rank Passive Tree Jewel Sockets × radius rings (`Controlled Metamorphosis` / `Against the Darkness`) by per-point gain & travel points saved. |
| **PoB2** | `poe2_pob_what_if` | `poe2 pob what-if [--slot main] [--equip "Slot=TextOrPath"] [--edit-slot "<slot>" --add-mod "<line>" --remove-mod "<sub>" --set-quality 20] [--alloc-node <id>] [--dealloc-node <id>] [--main-skill-group N] [--main-active-skill N] [--gem-edit JSON] [--config k=v] [--borrow-from <ref> --borrow-slot "<slot>"] [--scenario-matrix] [--apply] --json` | Preview combined changes with per-piece attribution and automatic rollback. Use `gem_edits` or repeated `--gem-edit` for support swaps and gem levels or quality. Group and active indices start at 1. Bind a group to set 3 with `--gem-edit '{"skill_group":1,"gem":"Spark","op":"set","set1":false,"set2":false,"set3":true}'`. |
| **PoB2** | `poe2_pob_import_local` | `poe2 pob import-local [name_or_path] [--dir DIR] [--slot main] [--list] [--reload source\|keep] --json` | Track local XML. File-only changes refresh on access and appear in `local_sync`. If both changed, review the slot-to-file stat, skill and gear diff. Use `reload="source"` to replace the slot or `reload="keep"` to retain edits. Neither writes to the file. |
| **PoB2** | `poe2_pob_undo` | `poe2 pob slots checkpoint save NAME\|list\|diff NAME OTHER\|restore NAME [--slot main] --json` | Use `checkpoint="save", name="base"` for named XML and DPS/EHP/life/resists, `"list"` to review, `"diff"` with `name` and `other` to compare, or `"restore"` with `name` to restore. Restore saves a `pre_restore` checkpoint and supports undo/redo. |
| **PoB2** | `poe2_pob_stats` | `poe2 pob slots spec` or `poe2 pob slots itemset` followed by `list\|select TARGET\|copy NAME [--from TARGET] [--slot main] --json` | Set `spec` or `itemset` to `"list"`, `"select"` or `"copy"`. Use an ID or exact title as `target`. Copies use the active entry by default and stay inactive until selected. XML and code exports retain all entries. |
| **PoB2** | `poe2_pob_what_if` | `poe2 pob preset save boss --slot ref`, `list`, `preview boss`, `apply boss` | Save combat settings with `preset_save="boss"`, list with `preset_list=true`, or preview DPS/EHP on the target with `preset_apply="boss"`. Add `apply=true` to persist. |
| **PoB2** | `poe2_pob_export` | `poe2 pob export --format leveling_order --out order.json` | `fmt="leveling_order"` ranks connected paths by PoB DPS per point, then EHP, using target gear and gems. Includes quest area levels, trial rewards and equip requirements. |
| **PoB2** | `poe2_pob_compare` | `poe2 pob compare --peers CODE1 --peers CODE2 --slot-b main` | Supply `peers=[...]` (codes or URLs) or a local `peer_filter={"skill":"Spark"}` (`--peers '{"skill":"Spark"}'`). Test the five most frequent missing supports, uniques, keystones and notables by DPS gain. |
| **PoB2** | `poe2_pob_import_character` | `poe2 pob import-character [<character_name>] [--realm poe2] [--slot main] [--list] --json` | Import a direct WeGame `#/share/…` link, PoE2DB character page, PoB code, or GGG OAuth character. |
| **PoB2** | `poe2_pob_notes` | `poe2 pob notes <d2core_url> [--var N] [--no-comments] --json` | Read d2core.com guide sections, variant notes and pinned/author comments as Markdown without starting PoB2. |
| **PoB2** | `poe2_pob_fix_gaps` | `poe2 pob fix-gaps [--slot main] [--target-ele 75] [--target-chaos 60] [--attr-buffer 0] [--max-points 3] --json` | Solve resistance & attribute deficits via unselected quest rewards, overwriteable runes (PoB2-verified), 20% jewellery catalysts, and lowest-point passives. |
| **PoB2** | `poe2_pob_spirit` | `poe2 pob spirit [--slot main] [--weapon-set 1\|2\|3] [--extra-spirit 0] [--include <csv>] [--exclude <csv>] [--candidates <csv>] [--objective balanced\|dps\|ehp] --json` | Audit Weapon Set 1/2/3 Spirit pools and optimize reservations. Uncalculated pools show `N/A` in text and `null` in JSON. |
| **PoB2** | `poe2_pob_tree` | `poe2 pob tree [--mode rank-wheels\|prune\|weapon-set\|steiner\|search] [--targets <csv>] [--class-region <class>] [--reachable-within <steps>] [--path-to <name-or-id>] [--slot main] [--stat FullDPS\|TotalEHP] [--top 8] --json` | Search Voronoi class regions, find nearby unallocated passives or route to a node by ID or exact name. Rank wheels, prune leaves, solve Steiner routes or audit Weapon Sets 1–3. |
| **PoB2** | `poe2_pob_tree(mode="respec", points=4, cap_resists=True, min_life=1500)` | `poe2 pob respec --points 4 --stat CombinedDPS --cap-resists --min-life 1500 --max-evals 25 --json` | Compare greedy and locally improved connected plans for CombinedDPS or TotalEHP. Check ordered refunds, additions, Gold and unmet constraints. |
| **PoB2** | `poe2_pob_supports(optimize=True, sockets=3)` | `poe2 pob supports --optimize --sockets 3 --max-evals 48 --json` | Search main skill links up to the available support sockets (default 5). Compare DPS, mana cost and requirements. A null best result means no legal set was found. |
| **PoB2** | `poe2_pob_what_if(optimize_goal="dps", points=4)` | `poe2 pob optimize --goal dps --points 4 --max-evals 64 --json` | Alternate passives, links, equipped runes and gem levels for dps or ehp. Review each step and the combined gain under fixed combat settings. |
| **PoB2** | `poe2_pob_ablate` | `poe2 pob ablate [--slot main] [--kind all\|node\|gem\|item\|affix\|config] [--equip-slot <slot>] [--top 12] [--pairs <K>] --json` | Non-destructively ablate support gems, gear, individual item affixes, notables (with orphaned path counts), and config toggles, with optional `--pairs K` pairwise synergy analysis. |
| **PoB2** | `poe2_pob_undo` | `poe2 pob undo [--slot main] --json` | Step backward through the 30-step per-slot PoB2 mutation history (`what-if --apply`, `fix-gaps --apply`, `spirit --apply`, `equip`). |
| **PoB2** | `poe2_pob_redo` | `poe2 pob redo [--slot main] --json` | Replay the most recently undone mutation on a PoB2 slot and return the refreshed build summary. |
| **PoB2** | `poe2_pob_verify` | `poe2 pob verify --expect up\|down\|flat [--metric dps\|ehp] [--slot main] [--fail-on-mismatch] [--equip-slot <slot> --item-file <path>] [--config k=v] [--level N] --json` | Run a non-destructive CoW `what-if` assertion checking whether DPS or EHP moved `up`, `down`, or `flat` (`±0.05%` tolerance) with automatic rollback. |
| **Economy** | `poe2_currency_price` | `poe2 econ price "<query>" [--league "<league>"] --json` | Live `CurrencyQuote` normalized to `{exalted, chaos, divine}` (`Exalted = 1.0`) with 7d trend, volume, and freshness (`fetched_at` & `data_age_seconds`). |
| **Economy** | `poe2_currency_price("Divine Orb", history=True, days=7)` | `poe2 econ history "<item>" [--days 7] [--league "<league>"] --json` | Read hourly poe2scout item or currency prices with source, league and timestamps. Exalted Orb = 1.0. |
| **Economy** | `poe2_market_scan` | `poe2 econ scan [--category <cat>] [--min-volume-divine 5.0] [--league "<league>"] --json`<br>`poe2 econ replay [--since DATE] [item] --json` | High-liquidity exchange movers, numeraire-normalized cross-source spreads, chanceable Uniques, and snapshot `fetched_at` / `data_age_seconds`. Replay compares UTC days in Exalted. Pass `since`, `date` (YYYY-MM-DD) and optional `item` to MCP. Defaults to first and latest archived days. Omit the item to rank absolute percentage moves. Each UTC day covers up to 40 currencies and 40 uniques per league. Missing quotes are null. |
| **Economy** | `poe2_boss_ev` | `poe2 econ bosses [--encounter <id>] [--league "<league>"] --json` | Live Pinnacle Boss & Trial entry costs vs chase unique drops (Arbiter, Xesht, Simulacrum, King in the Mists, Olroth, Sekhema, Trialmaster) with jackpot ratios & variable-roll notes. |
| **Economy** | `poe2_farming_strategy` | `poe2 econ farming [--stage day1\|early\|mid\|endgame] [--budget 100\|5d] [--focus balanced\|steady\|jackpot\|speed] [--slot main] [--atlas-points 8] --json` | Use `poe2_farming_strategy(atlas_points=8)` for a connected passive plan per Atlas strategy. Rank PoE2 league-start & Atlas farming loops (Fortress Rush, Expedition, Ritual+Wildwood, Breach, Sekhema, Chaos, Delirium, Boss Rush, Negative-IIR) with live prices, Atlas Masters (`Jado`/`Hilda`/`Doryani`), Tablets, IIR guidance, and optional PoB2 build-fit scoring. |
| **PoB2** | `poe2_farming_strategy(map_tier=15)` | `poe2 pob map-check --tier 15 [--slot main] --json` | Offline check with tier-specific Waystone rolls and Tablet rules. PoB enemy level supplies reference normal hits to kill and normal/standard boss incoming hits. Destination level, magic/rare scaling and unique life stay null. |
| **Economy** | `poe2_scan_arbitrage` | `poe2 econ arbitrage [--budget 500\|5d] [--gold <g>] [--ladder-target-divine <d>] [--min-volume-divine 2.0] [--live-books/--no-live-books] --json` | Executable PoE2 conversions, Alva spreads, order books, `profit_ex_per_10k_gold`, trap warnings, or multi-rung capital & Gold compounding ladder. |
| **Economy** | `poe2_scan_arbitrage(chain=["ex","div","c","ex"])` | `poe2 econ chain Exalted Divine Chaos Exalted --budget 1d --json` | Quote ordered legs from one snapshot and timestamped Trade2 books. Net Exalted profit uses quoted ratios, with Gold fees shown separately. Defaults to one starting unit. Check stock flags. |
| **Trade** | `poe2_parse_item` | `poe2 trade parse [--file <path> \| --text "<ctrl_c>"] --json` | Parse EN/ZH PoE2 `Ctrl+C` / `Ctrl+Alt+C` text into `ParsedItem` and PoB2 `Item.lua` text. RU, KO and JA item and base names resolve to English. |
| **Trade** | `poe2_parse_item(item_text=..., slot="main")` | `poe2 trade import-text - --slot main --json` | Paste EN/CN items with their rarity headers into stdin. Add an optional line like `Price: 2 divine` per item. Local PoB2 ranks swaps by DPS change and reports EHP changes and errors. Missing prices stay null. No live prices or currency conversions. |
| **Trade** | `poe2_price_check` | `poe2 trade check [--file <path> \| --text "<ctrl_c>"] [--include-whisper] [--league "<league>"] --json` | 3-tier price check using buyout listings by default and exchange quotes with price-fixer outlier warnings. |
| **Trade** | `poe2_triage_dump` | `poe2 trade triage [--file <path> \| --text "<multi_item_dump>"] [--min-exalted 5.0] [--include-whisper] [--live-trade/--no-live-trade] --json`<br>`poe2 trade stash track --file dump.txt`<br>`poe2 trade stash history`<br>`poe2 trade stash diff [--compare-to TIMESTAMP]` | Classify pasted dumps. Enable `track=True` or run `stash track` to save the paste and quotes in `POE2BRAIN_CACHE_DIR/stash.sqlite` by league. Use `compare_to="previous"` or a history timestamp. Added units use current prices, removed units use earlier prices and retained units show price changes. Totals are null for incomplete quotes. |
| **Trade** | `poe2_trade_link` | `poe2 trade link [--preset triple_flat_ring] [--category ring] [--stat ...] [--any-stat ... --min-any 3] [--weight ...] [--exclude ...] [--max-price 5d] [--want/--have ...] [--live/--offline] --json` | Auto-generate verified Trade2 search or bulk exchange URLs for any item/stat/tier/crafting/endgame scenario with composable AND/COUNT/WEIGHT/NOT groups, stat lookup, and presets. |
| **Trade** | `poe2_find_upgrades` | `poe2 trade upgrades --equip-slot "<slot>" [--include-unfinished] [--stat "movement speed >= 25"] [--max-exalted 50] [--min-spirit 0] [--include-whisper] [--normalize-topoff/--no-normalize-topoff] [--slot main] --json` | Query live `trade2` for slot upgrades, evaluate raw & craft-topped-off (`20%` Quality + Greater Runes) stats in PoB2, and rank by true all-in ROI. `include_unfinished=True` compares complete asks with listings missing one targeted affix plus expected Exalted Orb or Essence spend. |
| **Trade** | `poe2_plan_upgrades` | `poe2 trade plan --budget 25 --budget 100 --equip-slot Gloves --equip-slot Boots --slot main [--include-unfinished] --json` | Compare complete gear combinations at each Exalted budget. Supply a JSON offer array in either realm, or sample international buyouts. Live `include_unfinished=True` reports per-slot comparisons separately from plan picks. Expected spend is currency price divided by hit probability. A miss can use up the slot. Replacement bases and recovery are excluded. [Offer format and replay](.agents/skills/poe2brain/references/trade.md#multi-slot-budget-plans) |
| **Trade** | `poe2_plan_upgrades` | `poe2 trade plan --offers owned.json --floor Life=4000 --floor FireResist=75 --json` | Use `slot`, `listing_id` and pasted `item_text` per owned item. Omit price and budget for owned-only plans. `floors={"Life":4000,"FireResist":75}` replaces resistance/EHP non-regression. Check `floor_checks` for violations and the fewest-slot repair. |
| **Crafting** | `poe2_craft_odds` | `poe2 craft odds --base "<base>" --ilvl 82 [--lever "<lever>"] [--target "<mod>"] [--omen "<omen>"] [--item-text "<ctrl_c>"] [--protect-existing/--no-protect-existing] --json` | Exact conditional mod-pool hit odds (`CraftActionEval`) with live currency pricing and mid-craft collateral protection. |
| **Crafting** | `poe2_pob_eval_item(orb="Chaos Orb", equip_slot="Ring 1", item_text=...)` | `poe2 craft orb-value --file ring.txt --equip-slot "Ring 1" --orb "Chaos Orb" [--omen "Omen of Whittling"] --slot main --json` | Compare up to 60 weighted tier midpoints against the pasted item in a loaded build. Expected and P10/P50/P90 DPS/EHP deltas, improvement and new or worse resistance, attribute or Spirit deficits are conditional on measured mass. Check `unmodeled_mass`. |
| **Crafting** | `poe2_craft_plan` | `poe2 craft plan --base "<base>" --ilvl 82 --target "<mod>"... [--flex "<M:mod1\|mod2>"] [--jackpot "<mod:ex>"] [--buy-exalted <p>] [--sims 3000] --json` | Optimal state-conditional MDP / Hypergraph SSP v2 policy + Monte Carlo cost (`expected_cost_exalted`, `p50`/`p80`/`p95`), jackpot credits, and `trade_vs_craft`. |
| **Crafting** | `poe2_scan_craft_profit` | `poe2 craft profit [--budget all\|low\|mid\|high] [--live-trade/--no-live-trade] [--league "<league>"] --json` | Rank profitable PoE2 crafts with sanitized live inputs, `p50`/`p80` drawdowns, live `securable` exits, `competition_level`, and `niche_score`. |
| **Crafting** | `poe2_craft_next` | `poe2 craft next [--file <path> \| --text "<ctrl_c>"] --target "<mod>"... [--max-budget <ex>] [--buy-exalted <p>] --json` | Mid-craft advisor for a live pasted item: identifies open slots, Whittling/Crystallisation/Omen of Light collateral-safe actions, and sunk-cost bailout threshold. |
| **Crafting** | `poe2_craft_next(session="lab", base="Gold Ring", ilvl=82, mods=["+100 to maximum Life"], seed=7)` | `poe2 craft practice start lab --base "Gold Ring" --ilvl 82 --seed 7 --mod "+100 to maximum Life"` | Start or reset a local session. Repeat `--mod` for existing rolls (`mods` in MCP). Defaults to normal without mods and rare with mods. Use `--rarity magic` for magic gear. |
| **Crafting** | `poe2_craft_next(session="lab", apply="Exalted Orb")` | `poe2 craft practice apply lab "Exalted Orb" [--omen NAME]`, `poe2 craft practice undo lab`, `poe2 craft practice show lab --json` | Inspect history and eligible tier weights. Use `undo=True` to restore the item and roll position, or pass only `session` to inspect. |
| **Crafting** | `poe2_craft_sweetspot` | `poe2 craft sweetspot --base "<base>" --target "<mod>"... [--lever "<lever>"] [--min-ilvl 1] [--max-ilvl 84] --json` | Sweep base item levels (`1..84`) under exact PoE2 currency-floor exemption rules to find the peak hit-rate `ilvl` before high-level trash dilutes the pool. |
| **Crafting** | `poe2_craft_semi_plan` | `poe2 craft semi-recipes --slot belt --ilvl 80 --json` | List active recipes. For a specific item, pass MCP `item_text`, `prices_ex` and `target_spec` with a Trade2 `label`, `bounds`, `base_price` and `protected_mod_ids`. |
| **Crafting** | `poe2_craft_omens` | `poe2 craft omens [--offline-prices\|--live-prices] --json` | List every PoE2 crafting Omen with modeled/unmodeled status, reason, compatible operators, and Exalted price with `prices_as_of` age. |
| **Ninja** | `poe2_ninja_snapshots` | `poe2 ninja snapshots [--league "<league>"] --json` | Live `poe.ninja` PoE2 `build-index-state` & `snapshot-versions` across SC/HC/SSF/HCSSF modes and time-machine labels. |
| **Ninja** | `poe2_ninja_search` | `poe2 ninja search [--preset sleeper\|zoom_mapper\|league_start\|boss_killer\|hc_tank] [--ascendancy <csv_or_!neg>] [--skill <sk>] [--unique <u_or_!neg>] [--sort dps\|ehp\|level\|es\|life\|sleeper\|mobility] --json` | Multi-facet PoE2 build search with intent presets, `!Term` negation, pre-audited `dewatered_dps`, `movement_speed_mod`, and `sleeper_score`. |
| **Ninja** | `poe2_ninja_character` | `poe2 ninja character <account_or_url> [--name <char>] [--league "<league>"] [--timemachine <lbl>] [--probe-timeline] [--load-pob] [--slot main] [--audit] --json` | Import live `poe.ninja` character or PoB2 share URL, binary-search time-machine stepping stones (`--probe-timeline`), or load + audit in PoB2. |
| **Filter** | `poe2_filter_presets` | `poe2 filter presets --json` | List all 8 WCAG visual theme presets, 6 strictness tiers, 6 custom soundpack styles + musical keys/scales, and local PoE2 filter dir. |
| **Filter** | `poe2_filter_restyle` | `poe2 filter restyle <source_path_or_neversink_strictness> [--base-only] [--theme <preset>] [--look "<theme/cvd/2am/sound prompt>"] [--pob <code>] [--slot <slot>] [--slots <s1,s2>] [--out <path>] [--preview-html <html_path>] [--install] --json` | Default recommendation for a new filter. Start from the player's file or NeverSink with `--base-only` to keep its priorities. |
| **Filter** | `poe2_filter_generate` | `poe2 filter generate [--strictness semi_strict] [--theme <id>] [--look "<theme/cvd/2am/sound prompt>"] [--pob <code>] [--slot <slot>] [--slots <s1,s2>] [--out <path>] [--preview-html <html_path>] [--install] --json` | Generate a native filter from scratch when requested. Compile a validated PoE2 `.filter` with live economy, solo/co-op `--slots` PoB2 context, inline `--look` theme/CVD/2am/sound intent, `.wav`/`.mp3` soundpack, and HTML preview. |
| **Filter** | `poe2_filter_validate` | `poe2 filter validate <filter_file_or_text> [--sound-dir <dir>] --json` | Validate any `.filter` file or text against synced PoE2 `ItemClasses`, `BaseItemTypes`, grammar bounds, and custom sound files. |
| **Filter** | `poe2_filter_heal` | `poe2 filter heal <filter_file_or_text> [--out <path>] [--sound-dir <dir>] --json` | **Filter Doctor**: auto-heal broken PoE1 / PoE2 `0.1` `.filter` syntax, stale `Expert ` prefixes, singular classes, and dead conditions to `0` errors. |

</details>

<details>
<summary><strong>Additional CLI Utility Subcommands & Developer Commands</strong></summary>

- `poe2 lang [en|zh-CN|zh-TW|ru|ko|ja] --json` — Read or save the language shared by CLI and MCP. `POE2BRAIN_LANG` overrides the saved preference.
- `poe2 doctor [--network] --json` / `poe2 setup-mcp [--client <c>] [--profile full|core]` / `poe2 setup-skill [--host claude|codex|antigravity|opencode|cursor|all] [--global|--project] [--dry-run]` / `poe2 update [--cn]` / `poe2 uninstall` — Installation health check, zero-JSON MCP setup, multi-host agent skill installer, 1-command self-update, and clean removal.
- `uv run python scripts/build_mcpb.py [--out <path.mcpb>]` — Build a deterministic Claude Desktop `.mcpb` (MCP Bundle) archive synced with `pyproject.toml` and `server.json`.
- `poe2 translate Spark --to ru,ko,ja --json` — Look up entity names in all six languages. Modifier, prose and subtitle translation supports `en`, `zh-CN` and `zh-TW`.
- `poe2 craft plan-v2 --base "<base>" --ilvl 82 --want "<mod>"... [--flex ...] [--jackpot ...] --json` — Hypergraph SSP v2 crafting planner comparing `optimal_ev`, `safe_steady`, and `low_click` risk profiles with exact net EV and jackpot credits.
- `poe2 wiki companion [query] [--tameable] [--max-spirit N] [--max-spirit-pct P] --json` — Search Bind Spectre & Tame Beast companions with Spirit costs and filters.
- `poe2 wiki runeforge "<query>" [--limit 12] --json` — Search Verisium Anvil base transforms and Kalguuran Remnant rune recipes directly.
- `poe2 pob day0-probe` — Closed-book Day-0 Ascendancy theorycrafting probe with separate `Power_SC`, `Adoption_SC`, `Adoption_HC`, and `Adoption_HCSSF` views.
- `poe2 pob daemon <status|start|stop> [--idle-timeout 300] --json` — Inspect, pre-warm, or stop the persistent idle-TTL background PoB2 socket daemon auto-spawned by CLI commands.
- `poe2 web [--host 127.0.0.1] [--port 8765] [--live-trade/--offline] [--lang en|zh] [--open]` — Open the bilingual localhost studio. **Upgrade audit** ranks three upgrades and exports PNG/HTML cards.
  - **Build workbench** loads a PoB2 code, supported URL or saved slot into a temporary copy. Check path cost by exact passive name or ID, allocate the path or remove the node, paste an item, swap a main-group support, or edit gem level and quality.
  - PoB2 recalculates main skill DPS, EHP, life, ES, resistances and Spirit after each edit. Undo steps in the current tab and export the modified PoB2 code before refreshing or loading another build. Saved slots stay unchanged.
- `poe2 audit-card [<code_file_or_example>] [--budget 10d] [--priority balanced|dps|ehp] [--live-trade/--offline] [--out <card.html>] [--lang en|zh] --json` — Compute ranked Top 3 DPS/EHP-per-Divine upgrades and emit a self-contained bilingual Shareable HTML Upgrade Card.
- `poe2 pob equip --equip-slot "<slot>" [--item-text "<text>" | --file <path>] [--slot main] --json` — Persistently equip an item into a saved PoB2 slot.
- `poe2 pob slots [--create <slot> --class <cls> --ascendancy <asc>] [--clone-from <a> --clone-to <b>] [--delete <slot>] [--gems "<links>"] [--config key=val] [--custom-mods "<mods>"] --json` — Manage and mutate persisted CLI PoB2 slots (`~/.cache/poe2brain/pob_slots`).
- `poe2 econ rates [--league "<league>"] --json` — Inspect live `Exalted : Chaos : Divine` reference rates and active PoE2 leagues.
- `poe2 sync gamedata [--out <path>] --json` — Deterministically rebuild `data/poe2.sqlite` from MIT upstream sources and bundled weights.
- `poe2 bootstrap pob2 [--force] --json` — Seed or compile the local `LuaJIT` + `PathOfBuilding-PoE2` runtime.

```bash
# Rebuild the synced PoE2 SQLite database and refresh the PoB2 build index
uv run python scripts/sync_gamedata.py
uv run python scripts/sync_build_index.py

# Lint & run offline unit + headless PoB2 integration suites (tested on Windows + macOS CI)
uv run ruff check . scripts
uv run pytest -v

# Opt in to live network tests, including requests against the shared Trade2 IP quota
POE2BRAIN_RUN_LIVE_TESTS=1 POE2_LIVE_TESTS=1 uv run pytest -v
```

</details>

---

## Upstream Attribution & GGG ToS Boundary

- **Clean-Room Upstream Data Attribution**: Bundled lookup data in `data/` derives strictly from permissive MIT-licensed upstream projects (`PathOfBuildingCommunity/PathOfBuilding-PoE2`, `Kvan7/Exiled-Exchange-2` in [data/ee2/LICENSE.Exiled-Exchange-2](data/ee2/LICENSE.Exiled-Exchange-2), `ackness/pobr` test fixture in [tests/fixtures/LICENSE.pobr](tests/fixtures/LICENSE.pobr), `repoe-fork/poe2` & `thmsndk/vscode.poe2-filter` in [data/filter/LICENSE.filter-data](data/filter/LICENSE.filter-data), plus optional MIT `NeverSinkDev/NeverSink-Filter-for-PoE2` base filter healing), with original upstream MIT notices preserved.
- **Strictly Out-of-Game & ToS-Compliant**: `poe2brain` never reads `POESESSID` or auth cookies, never calls Cloudflare-gated `/api/protected/` routes, never inspects game memory or screen frames, never injects inputs into the Path of Exile 2 client, uses official GGG OAuth 2.1 PKCE for private character imports, and paces all public `trade2` requests through `GGGRateLimiter`.

## License

Open source under [GPL-3.0-only](https://github.com/lifan-builds/poe2brain/blob/main/LICENSE), with the Section 7 attribution terms in [ATTRIBUTION.md](https://github.com/lifan-builds/poe2brain/blob/main/ATTRIBUTION.md). Copies, integrations, and modified versions must stay under `GPL-3.0`, keep this credit in their README / credits (and `--version` or About output for standalone forks), mark their changes, and may not use the poe2brain name:

> Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)

Copyright © 2026 [lifan-builds](https://github.com/lifan-builds). Pull requests are welcome under [CONTRIBUTING.md](https://github.com/lifan-builds/poe2brain/blob/main/CONTRIBUTING.md) with a one-time [CLA](https://github.com/lifan-builds/poe2brain/blob/main/CLA.md). For licensing outside GPL, open an issue.

<!-- mcp-name: io.github.lifan-builds/poe2brain -->
