<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — Companion PoE2 Tool & MCP Pack for pob4agents" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![Game](https://img.shields.io/badge/Game-Path%20of%20Exile%202-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![15 Companion MCP Tools](https://img.shields.io/badge/MCP-15%20Companion%20Tools-38bdf8?style=flat-square)](#the-15-companion-mcp-tools)
[![Paired with pob4agents](https://img.shields.io/badge/Companion%20of-Path--of--Agents%2Fpob4agents-22c55e?style=flat-square)](https://github.com/Path-of-Agents/pob4agents)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab?style=flat-square)](pyproject.toml)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-e11d48?style=flat-square)](LICENSE)

<h3>
  The lean 15-tool Path of Exile 2 companion Tool &amp; MCP pack paired with<br/>
  <a href="https://github.com/Path-of-Agents/pob4agents"><code>Path-of-Agents/pob4agents</code></a> — zero bundled PoB2 Lua engine, zero <code>POESESSID</code>.
</h3>

<p>
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a>
</p>

</div>

> **Unified Dual Stack (`pob4agents` + `poe2brain`):**
> Use [`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents) (`pob2`) for headless Path of Building 2 LuaJIT build calculation, DPS/EHP simulation, what-if diffs, craft odds, and Trade2 queries.
> Pair **`poe2brain`** alongside it for the 15 zero-collision companion tools that turn raw simulation into end-to-end live-market execution:
>
> - **Build-Aware PoE2 Loot Filter Studio** (`build_profile` bridge accepting `pob4agents` or `poe2_ninja_character` JSON to highlight exact upgrade bases, chase uniques & chancing bases, omens/crafting currency, and resist/stat gaps — plus themes, CVD-safe palettes, custom synthesized soundpacks, NeverSink restyling & PoE2 1.0 grammar validation)
> - **Live-Priced Upgrade & Craft EV Enricher** (`poe2_evaluate_upgrades` fuses `pob4agents` DPS/EHP deltas with live Divine/Exalt/Omen/Essence/Base prices for real **DPS-per-Divine**, **EHP-per-Divine**, and **Expected / P80 / P90 Craft Cost vs Buy** rankings)
> - **poe.ninja Meta & Build Intelligence** (live SC/HC/SSF snapshots, build search with `!` negation/presets, character PoB fetch & time-machine timeline)
> - **Live Economy, Currency Arbitrage & Farming Loops** (Exalted/Divine rates, item quotes, 7d history, movers scan, daily replay, pinnacle boss EV, currency-chain/Gold-ladder arbitrage, and Atlas farming strategies)
> - **Synced Offline PoE2 1.0 Gamedata, Mechanic Combo Discovery & Dual-Stack Readiness** (SQLite + FTS5 knowledge base, 6-locale entity resolution, official patch feed, community wiki lookup, MIG M1–M5 combo hypotheses, structural detectors, and live `pob4agents` detection in `poe2_status`)

---

## Dual-Stack Quickstart (`pob4agents` + `poe2brain`)

Install both servers side-by-side — zero MCP tool-name collisions (`pob4agents` exposes 10 PoB2/Trade2 tools; `poe2brain` exposes 15 companion tools):

```bash
# 1. Verify poe2brain + local pob4agents dual-stack readiness
uvx poe2brain status --json

# 2. Or clone and run locally (pure Python — zero C/Lua/Rust compilers)
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync
uv run poe2 status --json
```

### Connect to Claude Code, Cursor, Antigravity, Codex, Trae, or Cherry Studio

```bash
# Auto-configure your MCP client(s) for poe2brain
uv run poe2 setup-mcp --client cursor --client claude
uv run poe2 setup-mcp --client cherry --copy
```

Or wire both MCP servers together in your client config:

```json
{
  "mcpServers": {
    "pob4agents": {
      "command": "pob2",
      "args": ["mcp"]
    },
    "poe2brain": {
      "command": "uvx",
      "args": ["poe2brain-mcp"]
    }
  }
}
```

### Canonical 5-Step Dual-Stack Agent Workflow

1. **Meta Ladder & Character Pull (`poe2brain`)**: Call `poe2_status` (`dual_stack_ready`) -> `poe2_ninja_search` / `poe2_meta_ladder` -> `poe2_ninja_character` to pull a verified PoB2 share code and progression timeline.
2. **Headless PoB2 Simulation (`pob4agents`)**: Feed the code into `pob4agents` (`poe2_import_build`, `poe2_diagnose_build`, `poe2_what_if`, `poe2_craft_and_item`) to measure exact LuaJIT DPS/EHP deltas, resist/attribute deficits, and craft hit probabilities.
3. **Live Economy & Craft EV Ranking (`poe2brain`)**: Pass those upgrade/craft candidates into `poe2_evaluate_upgrades` (backed by live `poe2_market_economy` Divine/Exalt/Omen/Essence prices) to rank **DPS-per-Divine**, **EHP-per-Divine**, and **Craft EV / P80 / P90 vs Buy**.
4. **Trade2 Snipe & Funding Loop (`pob4agents` + `poe2brain`)**: Execute targeted Trade2 item searches via `pob4agents` (`poe2_trade_and_regex`) and fund the upgrades via `poe2_farming_strategy` / `poe2_scan_arbitrage`.
5. **Build-Aware Loot Filter (`poe2brain`)**: Pass the `pob4agents` summary/items JSON (or `poe2_ninja_character` payload) directly into `poe2_filter_generate(build_profile=...)` -> `poe2_filter_validate` to highlight exact upgrade bases, chase uniques, omens, and resist/stat gap gear for that build.

---

## The 15 Companion MCP Tools

All 15 tools are exposed directly on `poe2brain-mcp` (zero lazy-loader indirection, zero name overlap with `pob4agents`):

| Pillar | MCP Tool | Description |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets` | List visual themes, strictness tiers, soundpack styles, and detected PoE2 filter folder |
| **Loot Filters** | `poe2_filter_generate` | Compile a validated PoE2 `.filter` from live or offline prices, theme, soundpack, optional PoB XML/archetype, and `build_profile` JSON (`pob4agents` / `poe2_ninja_character`) |
| **Loot Filters** | `poe2_filter_restyle` | Branch from NeverSink or a local `.filter` with safe non-overwrite, theme restyling, `build_profile` tailoring, and base healing |
| **Loot Filters** | `poe2_filter_validate` | Validate any `.filter` file or text against live PoE2 1.0 BaseTypes, Classes, and filter grammar |
| **poe.ninja** | `poe2_ninja_snapshots` | Inspect live poe.ninja SC/HC/SSF/HCSSF snapshot health and time-machine labels |
| **poe.ninja** | `poe2_ninja_search` | Search builds by preset (`sleeper`, `zoom_mapper`, `league_start`, `boss_killer`, `hc_tank`), class, skill, unique, keystone, with `!` negation |
| **poe.ninja** | `poe2_ninja_character` | Fetch a character PoB/URL summary or binary-search its weekly time-machine timeline |
| **Economy** | `poe2_market_economy` | Look up live Exalted/Divine rates, item quotes, 7d history, movers/spreads scan, daily replay, or pinnacle boss ticket EV |
| **Economy** | `poe2_evaluate_upgrades` | Fuse `pob4agents` DPS/EHP deltas with live market prices & Omen/Essence craft EV math (`mean`/`P63`/`P80`/`P90`) for DPS-per-Divine and buy-vs-craft rankings |
| **Economy** | `poe2_scan_arbitrage` | Scan currency exchange spreads, conversion recipes, multi-hop currency chains, or Gold-disciplined compounding ladders |
| **Economy** | `poe2_farming_strategy` | Rank league-start and endgame Atlas farming strategies with live economy prices and optional Atlas passive plans |
| **Knowledge** | `poe2_search_knowledge` | Search synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, passive tree, bosses, companions), patch feed, or community wiki |
| **Knowledge** | `poe2_meta_ladder` | Aggregate ladder ascendancy shares and live economy demand signals |
| **Discovery** | `poe2_discover_combos` | Run MIG M1–M5 mechanic combo discovery or structural SQLite detectors (`quality_breakpoints`, `percent_max_life_debuff`, `curse_count_scaler`, `unmodeled_spread_projectiles`) |
| **Runtime** | `poe2_status` | Report dual-stack readiness (live `pob4agents` binary/version/engine detection), bundled SQLite DB status, target PoE2 patch, default league, and observed GGG rate limits |

---

## Companion CLI (`poe2`)

Every domain also ships a fast CLI with `--json` and universal token-governance flags (`--compact`, `--fields`, `--json-out`, `--max-bytes`, `--full`):

```bash
uv run poe2 status --json
uv run poe2 doctor --json
uv run poe2 filter presets --json
uv run poe2 filter generate --build-profile build_summary.json --theme forbidden_abyss --out my.filter
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 econ rates --json
uv run poe2 econ evaluate candidates.json --budget 10d --json
uv run poe2 econ arbitrage --budget 5d --gold 80000 --json
uv run poe2 econ farming --stage mid --json
uv run poe2 wiki search "Divine Orb" --json
uv run poe2 discover run --live --top-k 15 --json
```

---

## Safety, Privacy & License

- **Strictly out-of-game & GGG ToS compliant:** Zero `POESESSID` cookies, zero memory reading, zero OCR, zero input automation.
- **Pre-Route-2 archive:** The historical full pre-slim codebase (prior to delegating PoB2 Lua simulation to `Path-of-Agents/pob4agents`) is preserved at git tag `archive/pre-route2-full`.
- **License:** `GPL-3.0-only` with Section 7 attribution terms in [ATTRIBUTION.md](ATTRIBUTION.md). The bundled agent skill in `.agents/skills/poe2brain/` is MIT-licensed.

<!-- mcp-name: io.github.lifan-builds/poe2brain -->
