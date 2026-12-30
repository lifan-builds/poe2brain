<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — Companion PoE2 Tool & MCP Pack for pob4agents" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![Game](https://img.shields.io/badge/Game-Path%20of%20Exile%202-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![14 Companion MCP Tools](https://img.shields.io/badge/MCP-14%20Companion%20Tools-38bdf8?style=flat-square)](#the-14-companion-mcp-tools)
[![Paired with pob4agents](https://img.shields.io/badge/Companion%20of-Path--of--Agents%2Fpob4agents-22c55e?style=flat-square)](https://github.com/Path-of-Agents/pob4agents)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab?style=flat-square)](pyproject.toml)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-e11d48?style=flat-square)](LICENSE)

<h3>
  The lean 14-tool Path of Exile 2 companion Tool &amp; MCP pack paired with<br/>
  <a href="https://github.com/Path-of-Agents/pob4agents"><code>Path-of-Agents/pob4agents</code></a> — zero bundled PoB2 Lua engine, zero <code>POESESSID</code>.
</h3>

<p>
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a>
</p>

</div>

> **Paired with [`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents):**
> Use `pob4agents` (`p4a2`) for headless Path of Building 2 Lua build calculation, DPS/EHP simulation, and tree optimization.
> Use **`poe2brain`** alongside it for the 14 high-signal companion tools `pob4agents` does not bundle:
>
> - **Validated PoE2 Loot Filter Studio** (themes, CVD-safe palettes, custom synthesized soundpacks, NeverSink restyling & PoE2 grammar validation)
> - **poe.ninja Meta & Build Intelligence** (live SC/HC/SSF snapshots, build search with `!` negation/presets, character PoB fetch & time-machine timeline)
> - **Live Economy, Currency Arbitrage & Farming Loops** (Exalted/Divine rates, item quotes, 7d history, movers scan, daily replay, pinnacle boss EV, currency-chain/Gold-ladder arbitrage, and Atlas farming strategies)
> - **Synced Offline PoE2 1.0 Gamedata & Mechanic Combo Discovery** (SQLite + FTS5 knowledge base, 6-locale entity resolution, official patch feed, community wiki lookup, MIG M1–M5 combo hypotheses, and structural detectors)

---

## Quickstart (60 Seconds, Pure Python — Zero C/Lua/Rust Compilers)

```bash
# 1. Install or run directly with uvx
uvx poe2brain status --json

# 2. Or clone and run locally
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync
uv run poe2 status --json
```

### Connect to Claude Code, Cursor, Antigravity, Codex, Trae, or Cherry Studio

```bash
# Auto-configure your MCP client(s)
uv run poe2 setup-mcp --client cursor --client claude
uv run poe2 setup-mcp --client cherry --copy
```

Or add the stdio MCP server directly alongside `pob4agents`:

```json
{
  "mcpServers": {
    "poe2brain": {
      "command": "uvx",
      "args": ["poe2brain-mcp"]
    }
  }
}
```

---

## The 14 Companion MCP Tools

All 14 tools are exposed directly on `poe2brain-mcp` (zero lazy-loader indirection):

| Pillar | MCP Tool | Description |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets` | List visual themes, strictness tiers, soundpack styles, and detected PoE2 filter folder |
| **Loot Filters** | `poe2_filter_generate` | Compile a validated PoE2 `.filter` from live or offline prices, theme, soundpack, and optional PoB XML/archetype |
| **Loot Filters** | `poe2_filter_restyle` | Branch from NeverSink or a local `.filter` with safe non-overwrite, theme restyling, and base healing |
| **Loot Filters** | `poe2_filter_validate` | Validate any `.filter` file or text against live PoE2 1.0 BaseTypes, Classes, and filter grammar |
| **poe.ninja** | `poe2_ninja_snapshots` | Inspect live poe.ninja SC/HC/SSF/HCSSF snapshot health and time-machine labels |
| **poe.ninja** | `poe2_ninja_search` | Search builds by preset (`sleeper`, `zoom_mapper`, `league_start`, `boss_killer`, `hc_tank`), class, skill, unique, keystone, with `!` negation |
| **poe.ninja** | `poe2_ninja_character` | Fetch a character PoB/URL summary or binary-search its weekly time-machine timeline |
| **Economy** | `poe2_market_economy` | Look up live Exalted/Divine rates, item quotes, 7d history, movers/spreads scan, daily replay, or pinnacle boss ticket EV |
| **Economy** | `poe2_scan_arbitrage` | Scan currency exchange spreads, conversion recipes, multi-hop currency chains, or Gold-disciplined compounding ladders |
| **Economy** | `poe2_farming_strategy` | Rank league-start and endgame Atlas farming strategies with live economy prices and optional Atlas passive plans |
| **Knowledge** | `poe2_search_knowledge` | Search synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, passive tree, bosses, companions), patch feed, or community wiki |
| **Knowledge** | `poe2_meta_ladder` | Aggregate ladder ascendancy shares and live economy demand signals |
| **Discovery** | `poe2_discover_combos` | Run MIG M1–M5 mechanic combo discovery or structural SQLite detectors (`quality_breakpoints`, `percent_max_life_debuff`, `curse_count_scaler`, `unmodeled_spread_projectiles`) |
| **Runtime** | `poe2_status` | Report companion readiness, bundled SQLite DB status, target PoE2 patch, default league, and observed GGG rate limits |

---

## Companion CLI (`poe2`)

Every domain also ships a fast CLI with `--json` and universal token-governance flags (`--compact`, `--fields`, `--json-out`, `--max-bytes`, `--full`):

```bash
uv run poe2 status --json
uv run poe2 doctor --json
uv run poe2 filter presets --json
uv run poe2 filter generate --strictness strict --theme forbidden_abyss --offline --out my.filter
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 econ rates --json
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
