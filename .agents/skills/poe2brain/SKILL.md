---
name: poe2brain
description: Companion PoE2 Tool & MCP pack paired with pob4agents — build-aware loot filters, poe.ninja meta & builds, live economy/upgrade & craft EV/arbitrage/farming, synced gamedata, and combo discovery.
license: MIT
---

# poe2brain (15-Tool Companion MCP Pack for `pob4agents`)

`poe2brain` is the lean 15-tool companion Tool/MCP pack paired with [`Path-of-Agents/pob4agents`](https://github.com/Path-of-Agents/pob4agents) (`pob2`). Use `pob4agents` for headless PoB2 LuaJIT build calculations, DPS/EHP simulation, craft odds, and Trade2 queries, and use `poe2brain` for the 15 zero-collision companion tools below.

Start with `poe2_status` (or `poe2 doctor --json`) to check `dual_stack_ready` (bundled SQLite + live `pob4agents >= 0.3.0` + PoE2 `1_0` tree compatibility) and honor `_runtime_notices`. For one-command dual-MCP setup across Claude Code / Cursor / generic `mcp.json`, run `poe2 setup-mcp --with-pob4agents`. If the realm is unset, ask 国服 (`cn`) or 国际服 (`international`) and run `poe2 init <cn|international>` (or set `POE2_REALM`). Use `names_zh` for `cn` and skip international markets. Keep missing values `null`. Stay out of game — zero `POESESSID`, memory inspection, or input automation.

## Canonical 5-Step Dual-Stack Workflow

1. **Meta Ladder (`poe2brain`)**: `poe2_ninja_search` / `poe2_meta_ladder` -> `poe2_ninja_character(probe_timeline=true)` for verified PoB2 share codes & progression milestones.
2. **Headless Sim (`pob4agents`)**: `poe2_import_build` / `poe2_diagnose_build` / `poe2_what_if` / `poe2_craft_and_item` (or `pob2 trade shopping-list --json` / `pob2 craft plan --json`) for exact LuaJIT DPS/EHP deltas, shopping lists, and craft odds.
3. **Live Economy, Craft EV & Farming Hours (`poe2brain`)**: Pass `shopping_list`, `craft_plans`, or DPS/EHP `candidates` directly into `poe2_evaluate_upgrades` (or pipe via `poe2 econ evaluate - --json`) for live unique/rune/omen/essence pricing, **DPS-per-Divine**, **Craft EV / P80 / P90 vs Buy**, and **`hours_to_fund`** from live `poe2_farming_strategy` Div/hr rates.
4. **Trade2 Snipe, Combos & Funding (`pob4agents` + `poe2brain`)**: Run `poe2_discover_combos` and execute its `pob2_verify` (`pob2 ground` / `pob2 what-if`) snippets in `pob4agents`, snipe via `poe2_trade_and_regex`, and fund via `poe2_farming_strategy` / `poe2_scan_arbitrage`.
5. **Next-Milestone Diff Filter (`poe2brain`)**: `poe2_filter_generate(build_profile=<current>, milestone_profile=<next tier or timeline report>)` -> `poe2_filter_validate` to spotlight ONLY the next-tier upgrade bases, chase uniques, omens, and resist/stat gap drops.

## Exact 15 MCP Tools

| Category | Tools | Purpose |
| :--- | :--- | :--- |
| **Loot Filters** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate` | Themes, strictness tiers, custom soundpacks, `build_profile` & `milestone_profile` diff tailoring, live-price generation, NeverSink restyling & PoE2 1.0 grammar validation |
| **poe.ninja Meta & Builds** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | Live SC/HC/SSF snapshots, build discovery with `!` negation/presets, character PoB fetch & time-machine timeline |
| **Economy, Upgrades & Farming** | `poe2_market_economy`, `poe2_evaluate_upgrades`, `poe2_scan_arbitrage`, `poe2_farming_strategy` | Exalted/Divine rates, quotes, 7d history, movers scan, daily replay, boss ticket EV, direct `pob2` `shopping-list` & `craft plan` EV + `hours_to_fund`, currency arbitrage & Atlas farming loops (with Div/hr) |
| **Knowledge & Discovery** | `poe2_search_knowledge`, `poe2_meta_ladder`, `poe2_discover_combos` | Synced PoE2 1.0 SQLite gamedata (mechanics, gems, bases, uniques, tree, bosses, patches, wiki), ladder shares & MIG combo/structural discovery with `pob2` verification snippets |
| **Runtime** | `poe2_status` | Live dual-stack readiness (`pob4agents >= 0.3.0` & `1_0` tree compatibility + bundled SQLite), active patch/league & observed GGG rate limits |

Run `poe2 --help` for the companion CLI (`wiki`, `econ`, `ninja`, `filter`, `discover`, `sync`, `translate`, `doctor`, `setup-mcp`, `setup-skill`) with `--json`.
