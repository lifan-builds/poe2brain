---
name: poe2brain
description: PoE2 engine for synced SQLite gamedata, poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing, Alva arbitrage, crafting EV, Tablets/Relics, and .filter studio.
license: MIT
---

# poe2brain

Use `poe2 <group> <cmd> --json` CLI (`wiki`, `pob`, `econ`, `trade`, `craft`, `ninja`, `filter`, `auth`, `sync`, `bootstrap`; `poe2 --help` for flags) or 1:1 `poe2_*` MCP as the sole PoE2 source of truth. Never answer mechanics, gems, bases, odds, prices, or DPS from memory.

- **Notices & Locale:** Honor `_runtime_notices` (unset `game_realm` -> ask 国服 `cn` vs 国际服 `international`, call `poe2_init`; `patch_outdated`/`pob2_tree_lag` -> warn with `upgrade_command` + `mcp_reload_hint`). `cn` defaults to `zh-CN`; use `names_zh` and `poe2_search_knowledge`.
- **Invariants:** Native PoE2 `1.0.0` (`poe2_explain_mechanic`; surface official `1.0.0` rules alongside PoB2 numbers on `pob2_tree_lag`/`stale_until_pob2_1_0`). Exalted=`1.0`; `display_tier=1` is BEST; out-of-game only (no `POESESSID`, memory inspection, or input automation).

## Playbooks

- [pob2-workflows.md](references/pob2-workflows.md) — PoB2 audits, solvers, tree & Day-0
- [trade-economy.md](references/trade-economy.md) — Trade, budget plans, Alva arb, Tablets & Relics
- [crafting-playbook.md](references/crafting-playbook.md) — Crafting EV, next-step & profit
- [filters-and-ninja.md](references/filters-and-ninja.md) — poe.ninja & Loot Filter Studio

_MIT-licensed skill ([LICENSE](LICENSE)); core `poe2brain` is `GPL-3.0-only`._
