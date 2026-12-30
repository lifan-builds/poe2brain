---
name: poe2brain
description: Companion PoE2 Tool & MCP pack paired with pob4agents — loot filters, poe.ninja meta & builds, live economy/arbitrage/farming, synced gamedata, and combo discovery.
license: MIT
---

# poe2brain (14-Tool Companion MCP Pack for `pob4agents`)

`poe2brain` is the lean companion Tool/MCP pack paired with [`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents). Use `pob4agents` for headless PoB2 Lua build calculations/DPS/EHP simulation, and use `poe2brain` for the 14 companion tools below.

Start with `poe2_status`. Honor `_runtime_notices`. If the realm is unset, ask 国服 (`cn`) or 国际服 (`international`) and run `poe2 init <cn|international>` (or set `POE2_REALM`). Use `names_zh` for `cn` and skip international markets. Keep missing values `null`. Stay out of game — zero `POESESSID`, memory inspection, or input automation.

## Exact 14 MCP Tools

| Category | Tools | Purpose |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate` | Themes, strictness tiers, custom soundpacks, live-price generation, NeverSink restyling & PoE2 grammar validation |
| **poe.ninja Meta & Builds** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | Live SC/HC/SSF snapshots, build discovery with `!` negation/presets, character PoB fetch & time-machine timeline |
| **Economy, Arbitrage & Farming** | `poe2_market_economy`, `poe2_scan_arbitrage`, `poe2_farming_strategy` | Exalted/Divine rates, quotes, 7d history, movers scan, daily replay, boss ticket EV, currency exchange arbitrage/chains/ladders & Atlas farming loops |
| **Knowledge & Discovery** | `poe2_search_knowledge`, `poe2_meta_ladder`, `poe2_discover_combos` | Synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, tree, bosses, patches, wiki), ladder shares & MIG combo/structural discovery |
| **Runtime** | `poe2_status` | Companion readiness, bundled SQLite DB status, active patch/league & observed GGG rate limits |

Run `poe2 --help` for the companion CLI (`wiki`, `econ`, `ninja`, `filter`, `discover`, `sync`, `translate`, `doctor`, `setup-mcp`, `setup-skill`) with `--json`.
