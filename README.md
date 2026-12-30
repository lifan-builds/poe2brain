<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/wordmark-light.svg" />
  <img alt="poe2brain — 15-tool Path of Exile 2 companion MCP pack for pob4agents" src="docs/assets/wordmark-light.svg" width="476" />
</picture>

<p>
  <a href="https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI&labelColor=1c1917" alt="CI" /></a>
  <a href="#the-15-companion-mcp-tools"><img src="https://img.shields.io/badge/MCP-15%20Companion%20Tools-b4832c?style=flat-square&labelColor=1c1917" alt="15 Companion MCP Tools" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0--only-57534e?style=flat-square&labelColor=1c1917" alt="GPL-3.0-only" /></a>
</p>

<p>
  Lean 15-tool Path of Exile 2 companion Tool &amp; MCP pack paired with <a href="https://github.com/Path-of-Agents/pob4agents"><code>Path-of-Agents/pob4agents</code></a> — zero bundled PoB2 Lua engine, zero <code>POESESSID</code>.
</p>

<p>
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README_ZH.md">简体中文</a> ·
  <a href="llms.txt">llms.txt</a>
</p>

</div>

`Path-of-Agents/pob4agents` (`pob2`) runs headless PoB2 LuaJIT calculation, what-if diffs, craft odds, and Trade2 queries. **`poe2brain`** adds the 15 zero-collision companion tools that turn simulation into live-market execution: build-aware milestone diff loot filters, live-priced upgrade & craft EV rankings with farming hours, poe.ninja meta & timelines, currency arbitrage, Atlas farming strategies, synced PoE2 1.0 SQLite gamedata, and grounded mechanic combo discovery.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg" />
  <img alt="poe2brain and pob4agents dual-stack architecture" src="docs/assets/architecture-light.svg" width="100%" />
</picture>

## Dual-Stack Quickstart (`pob4agents` + `poe2brain`)

Install both servers side-by-side (zero MCP tool-name collisions: 10 `pob4agents` tools + 15 `poe2brain` tools; requires `pob2 >= 0.3.0` with PoE2 `1_0` tree):

```bash
# Check poe2brain + local pob4agents dual-stack readiness
uvx poe2brain status --json
uv run poe2 doctor --json

# One-command dual-MCP config (Cursor, Claude Code, Antigravity, Codex, Trae, Cherry Studio, Generic)
uv run poe2 setup-mcp --with-pob4agents --client cursor --client claude
uv run poe2 setup-mcp --with-pob4agents --client generic --dry-run
# Or pair with a running pob2-mcp Streamable HTTP endpoint:
uv run poe2 setup-mcp --with-pob4agents --pob4agents-url http://127.0.0.1:38420/mcp --client generic
```

<details>
<summary>Local checkout install &amp; manual <code>mcp.json</code> config</summary>

```bash
git clone https://github.com/lifan-builds/poe2brain.git && cd poe2brain
uv sync
uv run poe2 status --json
```

```json
{
  "mcpServers": {
    "pob4agents": { "command": "/path/to/pob2", "args": ["mcp"] },
    "poe2brain": { "command": "uvx", "args": ["poe2brain-mcp"] }
  }
}
```

</details>

## 5-Step Dual-Stack Agent Workflow

1. **Meta Ladder & Character Pull (`poe2brain`)**: Call `poe2_status` (`dual_stack_ready`) -> `poe2_ninja_search` / `poe2_meta_ladder` -> `poe2_ninja_character(probe_timeline=true)` for a verified PoB2 share code and progression timeline.
2. **Headless PoB2 Simulation (`pob4agents`)**: Feed the code into `poe2_import_build`, `poe2_diagnose_build`, `poe2_what_if`, `poe2_craft_and_item`, `pob2 trade shopping-list --json`, and `pob2 craft plan --json` (`plan-v2`) for exact LuaJIT DPS/EHP deltas and craft odds.
3. **Live Economy, Craft EV & Farming Hours (`poe2brain`)**: Pipe `shopping-list` / `craft plan` JSON or deltas into `poe2_evaluate_upgrades` for live prices, **DPS-per-Divine**, **EHP-per-Divine**, **Expected / P80 / P90 Craft Cost vs Buy**, and **`hours_to_fund`** from live `poe2_farming_strategy` Div/hr rates.
4. **Combo Discovery & Verification (`poe2brain` -> `pob4agents`)**: Run `poe2_discover_combos` and execute its emitted `pob2 ground` / `pob2 what-if` verification snippets in `pob4agents`, funding upgrades via `poe2_farming_strategy` and `poe2_scan_arbitrage`.
5. **Next-Milestone Diff Loot Filter (`poe2brain`)**: Pass `build_profile` + `milestone_profile` (or a `probe_timeline=true` report) into `poe2_filter_generate` -> `poe2_filter_validate` to spotlight ONLY next-tier upgrade bases, chase uniques, omens, and resist/stat gaps.

## The 15 Companion MCP Tools

Exposed directly on `poe2brain-mcp` with zero lazy-loader indirection and zero overlap with `pob4agents`:

| Pillar | Tools | Scope |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate` | `build_profile` + `milestone_profile` diff filters, themes, CVD-safe palettes, soundpacks, NeverSink restyling & PoE2 1.0 grammar validation |
| **poe.ninja** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | Live SC/HC/SSF/HCSSF snapshots, `!` negation & presets (`sleeper`, `zoom_mapper`, `league_start`, `boss_killer`, `hc_tank`), PoB fetch & weekly timelines |
| **Economy & EV** | `poe2_market_economy`, `poe2_evaluate_upgrades`, `poe2_scan_arbitrage`, `poe2_farming_strategy` | Live rates/history/movers/Boss EV, `pob2` shopping-list & craft `plan-v2` EV (`mean`/`P63`/`P80`/`P90`) + `hours_to_fund`, currency/Gold arbitrage & Atlas Div/hr |
| **Knowledge & Discovery** | `poe2_search_knowledge`, `poe2_meta_ladder`, `poe2_discover_combos` | Synced PoE2 1.0 SQLite + FTS5 (6-locale), patch feed, wiki, ascendancy demand & MIG M1–M5 combos with runnable `pob2 ground`/`what-if` snippets |
| **Runtime** | `poe2_status` | Dual-stack readiness (`pob4agents >= 0.3.0` + `1_0` tree), bundled SQLite status, target patch, default league & observed GGG rate limits |

<details>
<summary>Full 15-tool reference &amp; CLI recipes (<code>poe2</code> with <code>--json</code>, <code>--compact</code>, <code>--fields</code>, <code>--json-out</code>, <code>--max-bytes</code>, <code>--full</code>)</summary>

| MCP Tool | Description |
| :--- | :--- |
| `poe2_filter_presets` | List visual themes, strictness tiers, soundpack styles, and detected PoE2 filter folder |
| `poe2_filter_generate` | Compile a validated PoE2 `.filter` from live/offline prices, theme, soundpack, PoB XML/archetype, `build_profile`, or `milestone_profile` diff |
| `poe2_filter_restyle` | Branch from NeverSink or a local `.filter` with safe non-overwrite, theme restyling, `build_profile`/`milestone_profile` tailoring & base healing |
| `poe2_filter_validate` | Validate any `.filter` file or text against live PoE2 1.0 BaseTypes, Classes, and filter grammar |
| `poe2_ninja_snapshots` | Inspect live poe.ninja SC/HC/SSF/HCSSF snapshot health and time-machine labels |
| `poe2_ninja_search` | Search builds by preset, class, skill, unique, or keystone with `!` negation |
| `poe2_ninja_character` | Fetch a character PoB/URL summary or binary-search its weekly time-machine timeline (`probe_timeline=true`) |
| `poe2_market_economy` | Look up live Exalted/Divine rates, item quotes, 7d history, movers/spreads scan, daily replay, or pinnacle boss ticket EV |
| `poe2_evaluate_upgrades` | Directly ingest `pob2 trade shopping-list --json`, `pob2 craft plan --json` (`plan-v2`), or DPS/EHP deltas for live pricing, craft EV, buy-vs-craft verdicts & `hours_to_fund` |
| `poe2_scan_arbitrage` | Scan currency exchange spreads, conversion recipes, multi-hop currency chains, or Gold-disciplined compounding ladders |
| `poe2_farming_strategy` | Rank league-start and endgame Atlas farming strategies with live Div/hr estimates and optional Atlas passive plans |
| `poe2_search_knowledge` | Search synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, passive tree, bosses, companions), patch feed, or wiki |
| `poe2_meta_ladder` | Aggregate ladder ascendancy shares and live economy demand signals |
| `poe2_discover_combos` | Run MIG M1–M5 mechanic combo discovery or structural SQLite detectors with runnable `pob2 ground` / `pob2 what-if` verification snippets |
| `poe2_status` | Report dual-stack readiness (`pob4agents >= 0.3.0` + `1_0` tree), bundled SQLite DB status, patch, league & GGG rate limits |

```bash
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

</details>

## Safety, Privacy & License

- **Strictly out-of-game & GGG ToS compliant:** Zero `POESESSID` cookies, zero memory reading, zero OCR, zero input automation.
- **Pre-Route-2 archive:** Full pre-slim codebase preserved at git tag `archive/pre-route2-full`.
- **License:** `GPL-3.0-only` with Section 7 attribution terms in [ATTRIBUTION.md](ATTRIBUTION.md). The bundled agent skill in `.agents/skills/poe2brain/` is MIT-licensed.

<!-- mcp-name: io.github.lifan-builds/poe2brain -->
