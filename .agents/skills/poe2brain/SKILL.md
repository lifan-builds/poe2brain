---
name: poe2brain
description: >-
  Path of Exile 2 (PoE2) engine: synced SQLite gamedata,
  poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing, Alva arbitrage,
  crafting EV, Tablets/Relics, and validated .filter studio.
license: MIT
---

# poe2brain

Use `poe2brain` (`poe2 ... --json` CLI or 1:1 `poe2_*` MCP) as the sole PoE2 source of truth. Never answer mechanics, gems, bases, crafting odds, prices, or DPS from memory.

## Operating Rules

- **Surface:** Shell harnesses run `uv --directory <poe2brain> run poe2 <group> <cmd> --json` (discover subcommands/flags via `poe2 <group> --help` for `wiki`, `pob`, `econ`, `trade`, `craft`, `ninja`, `filter`, `auth`, `sync`, `bootstrap`, plus root `status`, `version`, `init`, `lang`, `doctor`, `setup-mcp`, `update`, `uninstall`, `translate`, `audit-card`, `web`). Chat-only harnesses call 1:1 `poe2_*` MCP tools.
- **Notices & Locale:** Honor `_runtime_notices` on tool results (unset `game_realm` -> ask 国服 `cn` vs 国际服 `international`, call `poe2_init`; `patch_outdated` / `pob2_tree_lag` -> warn before quoting stats with `upgrade_command` + `mcp_reload_hint`). `poe2 init cn` defaults to `zh-CN`; for Chinese replies use `names_zh` and verify terms via `poe2_search_knowledge` (`metadata.locales`).
- **Invariants:** Check live PoE2 rules via `poe2_explain_mechanic`; whenever `patch_outdated`, `pob2_tree_lag`, or `pob2_calc_status == "stale_until_pob2_1_0"` fires, call `poe2_explain_mechanic` and present the official GGG `0.5.5 -> 1.0.0` mechanic delta (`https://pathofexile2.com/community/post/683`) alongside PoB2 numbers, checking `patchOverlay` (`"off"` vs `"1.0"`) so you distinguish rules already simulated by `patch_1_0_overlay` in Lua from unmodeled/TBD Python drift warnings; Exalted=`1.0`; `display_tier=1` is BEST; strictly out-of-game (zero `POESESSID`, memory inspection, or input automation).

## Playbooks (Load On Demand)

- **PoB2 Audits, Solvers, Tree & Day-0:** [pob2-workflows.md](references/pob2-workflows.md)
- **Trade, Budget Plans, Alva Arb, Tablets & Relics:** [trade-economy.md](references/trade-economy.md)
- **Crafting Playbook, Next-Step & Profit:** [crafting-playbook.md](references/crafting-playbook.md)
- **poe.ninja Search & Loot Filter Studio:** [filters-and-ninja.md](references/filters-and-ninja.md)

_License: This skill directory is MIT-licensed ([LICENSE](LICENSE)); the core `poe2brain` engine remains `GPL-3.0-only`._
