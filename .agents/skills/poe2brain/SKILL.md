---
name: poe2brain
description: Ground PoE2 mechanics, PoB2 builds, trade, crafting, poe.ninja and loot filters in tool results.
license: MIT
---

# poe2brain

Start with `poe2_status`. Honor `_runtime_notices` and relay upgrade and reload hints. If the realm is unset, ask 国服 or 国际服, then call `knowledge` → `poe2_init` with `realm` set to `cn` or `international`. Use `names_zh` for cn and skip international markets.

Search data, wiki or campaign with `poe2_search_knowledge`. Default to **Softcore Trade** unless HC or SSF is explicitly requested. Before pre-league or Day-0 starter verdicts, scan mechanical leverage & 2-skill combo sleepers via `knowledge` → `poe2_scan_sleepers` (`poe2 wiki sleepers --json`). Audit a build with `poe2_pob_audit(source=...)` (when `sheet_dps_unreliable` is `true`, never discard or rank by raw `EffectiveDPS`/`FullDPS` alone), find builds with `poe2_ninja_search`, and create links with `poe2_trade_link`. Keep missing values null. Stay out of game. No POESESSID, memory inspection or input automation.

For other tools use `poe2_module(action="list")`, then `action="describe", module="pob"` for parameters. Try `poe2_module(action="call", module="pob", tool="poe2_pob_stats", args={"slot":"main"})`. In `full`, discover tools with MCP `tools/list` and call them directly. Read only the matching workflow.

| Module | When to read |
|---|---|
| [knowledge](references/knowledge.md) | Rules, gems, items, ladder, regex, tablets and relics |
| [pob](references/pob.md) | Imports, defenses, tree, supports, comparisons and exports |
| [trade](references/trade.md) | Pricing, farming, arbitrage and upgrades |
| [crafting](references/crafting.md) | Odds, costs and next steps |
| [ninja](references/ninja.md) | Snapshots and character imports |
| [filter](references/filter.md) | Generate, restyle, validate or repair loot filters |

Discover CLI commands via `poe2 --help`. Use `--json` with wiki, campaign, pob, econ, trade, craft, ninja, filter, auth, sync and bootstrap.
