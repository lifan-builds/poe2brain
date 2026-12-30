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
> - **Build-Aware PoE2 Loot Filter Studio & Next-Milestone Diff** (`build_profile` + `milestone_profile` bridge accepting `pob4agents` JSON, `poe2_ninja_character` snapshots, or `probe_timeline=true` reports to spotlight ONLY the next-tier upgrade bases, chase uniques & chancing bases, omens/crafting currency, and resist/stat gaps — plus themes, CVD-safe palettes, custom synthesized soundpacks, NeverSink restyling & PoE2 1.0 grammar validation)
> - **Live-Priced Upgrade, Shopping-List & Craft EV Enricher + Farming Hours** (`poe2_evaluate_upgrades` directly ingests real `pob2 trade shopping-list --json` and `pob2 craft plan --json` / `plan-v2` payloads alongside DPS/EHP deltas, prices every unique/rune/omen/essence live, ranks **DPS-per-Divine**, **EHP-per-Divine**, and **Expected / P80 / P90 Craft Cost vs Buy**, and estimates **`hours_to_fund`** from live `poe2_farming_strategy` Div/hr rates)
> - **poe.ninja Meta & Build Intelligence** (live SC/HC/SSF snapshots, build search with `!` negation/presets, character PoB fetch & time-machine timeline)
> - **Live Economy, Currency Arbitrage & Farming Loops** (Exalted/Divine rates, item quotes, 7d history, movers scan, daily replay, pinnacle boss EV, currency-chain/Gold-ladder arbitrage, and Atlas farming strategies with live Div/hr estimates)
> - **Synced Offline PoE2 1.0 Gamedata, Mechanic Combo Discovery & Dual-Stack Readiness** (SQLite + FTS5 knowledge base, 6-locale entity resolution, official patch feed, community wiki lookup, MIG M1–M5 combo hypotheses with runnable `pob2 ground` / `pob2 what-if` verification snippets, structural detectors, and live `pob4agents >= 0.3.0` + `1_0` tree compatibility checks in `poe2_status` & `poe2 doctor`)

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

### Connect to Claude Code, Cursor, Antigravity, Codex, Trae, Cherry Studio, or Generic `mcp.json`

```bash
# One-command dual-MCP config (poe2brain + auto-detected pob4agents, 0 tool collisions)
uv run poe2 setup-mcp --with-pob4agents --client cursor --client claude
uv run poe2 setup-mcp --with-pob4agents --client generic --dry-run
# Or pair with a running pob2-mcp Streamable HTTP endpoint:
uv run poe2 setup-mcp --with-pob4agents --pob4agents-url http://127.0.0.1:38420/mcp --client generic
```

Or wire both MCP servers together manually in your client config (requires `pob2 >= 0.3.0` with PoE2 `1_0` tree — check via `uv run poe2 doctor --json`):

```json
{
  "mcpServers": {
    "pob4agents": {
      "command": "/path/to/pob2",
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

1. **Meta Ladder & Character Pull (`poe2brain`)**: Call `poe2_status` (`dual_stack_ready`) -> `poe2_ninja_search` / `poe2_meta_ladder` -> `poe2_ninja_character(probe_timeline=true)` to pull a verified PoB2 share code and progression timeline.
2. **Headless PoB2 Simulation (`pob4agents`)**: Feed the code into `pob4agents` (`poe2_import_build`, `poe2_diagnose_build`, `poe2_what_if`, `poe2_craft_and_item`, `pob2 trade shopping-list --json`, `pob2 craft plan --json`) to measure exact LuaJIT DPS/EHP deltas, shopping lists, and craft odds.
3. **Live Economy, Craft EV & Farming Hours (`poe2brain`)**: Pipe `shopping-list` / `craft plan` JSON or upgrade candidates directly into `poe2_evaluate_upgrades` (or `pob2 trade shopping-list --json | uv run poe2 econ evaluate - --json`) to get live prices, **DPS-per-Divine**, **Craft EV / P80 / P90 vs Buy**, and **`hours_to_fund`** from live `poe2_farming_strategy` Div/hr rates.
4. **Combo Discovery & Verification (`poe2brain` -> `pob4agents`)**: Run `poe2_discover_combos` and execute its emitted `pob2 ground` / `pob2 what-if` snippets directly in `pob4agents`, while funding upgrades via `poe2_farming_strategy` / `poe2_scan_arbitrage`.
5. **Next-Milestone Diff Loot Filter (`poe2brain`)**: Pass current `build_profile` + higher-tier `milestone_profile` (or a `probe_timeline=true` report) into `poe2_filter_generate(build_profile=..., milestone_profile=...)` -> `poe2_filter_validate` to spotlight ONLY the upgrade bases, chase uniques, omens, and resist/stat gaps needed for the next milestone.

---

## The 15 Companion MCP Tools

All 15 tools are exposed directly on `poe2brain-mcp` (zero lazy-loader indirection, zero name overlap with `pob4agents`):

| Pillar | MCP Tool | Description |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets` | List visual themes, strictness tiers, soundpack styles, and detected PoE2 filter folder |
| **Loot Filters** | `poe2_filter_generate` | Compile a validated PoE2 `.filter` from live or offline prices, theme, soundpack, PoB XML/archetype, `build_profile` JSON, or `milestone_profile` Next-Milestone diff |
| **Loot Filters** | `poe2_filter_restyle` | Branch from NeverSink or a local `.filter` with safe non-overwrite, theme restyling, `build_profile`/`milestone_profile` tailoring, and base healing |
| **Loot Filters** | `poe2_filter_validate` | Validate any `.filter` file or text against live PoE2 1.0 BaseTypes, Classes, and filter grammar |
| **poe.ninja** | `poe2_ninja_snapshots` | Inspect live poe.ninja SC/HC/SSF/HCSSF snapshot health and time-machine labels |
| **poe.ninja** | `poe2_ninja_search` | Search builds by preset (`sleeper`, `zoom_mapper`, `league_start`, `boss_killer`, `hc_tank`), class, skill, unique, keystone, with `!` negation |
| **poe.ninja** | `poe2_ninja_character` | Fetch a character PoB/URL summary or binary-search its weekly time-machine timeline |
| **Economy** | `poe2_market_economy` | Look up live Exalted/Divine rates, item quotes, 7d history, movers/spreads scan, daily replay, or pinnacle boss ticket EV |
| **Economy** | `poe2_evaluate_upgrades` | Directly ingest `pob2 trade shopping-list --json`, `pob2 craft plan --json` (`plan-v2`), or DPS/EHP deltas with live market prices, Omen/Essence craft EV (`mean`/`P63`/`P80`/`P90`), buy-vs-craft verdicts, and `hours_to_fund` from live farming Div/hr |
| **Economy** | `poe2_scan_arbitrage` | Scan currency exchange spreads, conversion recipes, multi-hop currency chains, or Gold-disciplined compounding ladders |
| **Economy** | `poe2_farming_strategy` | Rank league-start and endgame Atlas farming strategies with live economy prices, estimated Div/hr rates, and optional Atlas passive plans |
| **Knowledge** | `poe2_search_knowledge` | Search synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, passive tree, bosses, companions), patch feed, or community wiki |
| **Knowledge** | `poe2_meta_ladder` | Aggregate ladder ascendancy shares and live economy demand signals |
| **Discovery** | `poe2_discover_combos` | Run MIG M1–M5 mechanic combo discovery or structural SQLite detectors with ready-to-run `pob2 ground` / `pob2 what-if` verification snippets |
| **Runtime** | `poe2_status` | Report dual-stack readiness (`pob4agents >= 0.3.0` + `1_0` tree compatibility checks), bundled SQLite DB status, target PoE2 patch, default league, and observed GGG rate limits |

---

## Companion CLI (`poe2`)

Every domain also ships a fast CLI with `--json` and universal token-governance flags (`--compact`, `--fields`, `--json-out`, `--max-bytes`, `--full`):

```bash
uv run poe2 status --json
uv run poe2 doctor --json
uv run poe2 setup-mcp --with-pob4agents --client generic --dry-run
uv run poe2 filter presets --json
uv run poe2 filter generate --build-profile current.json --milestone-profile next_milestone.json --out next.filter
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 econ rates --json
pob2 trade shopping-list --target main --json | uv run poe2 econ evaluate - --stage mid --json
pob2 craft plan --base "Gemini Bow" --ilvl 82 --want "increased Physical Damage" --buy-price 1000 --json | uv run poe2 econ evaluate - --json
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
