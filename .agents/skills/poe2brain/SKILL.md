---
name: poe2brain
description: PoE2 engine for synced SQLite gamedata, poe.ninja builds, headless PoB2 audits/solvers, trade2 pricing, Alva arbitrage, crafting EV, Tablets/Relics, and .filter studio.
license: MIT
---

# poe2brain

Use `poe2 <group> <cmd> --json` CLI (`wiki`, `pob`, `econ`, `trade`, `craft`, `ninja`, `filter`, `auth`, `sync`, `bootstrap`; `poe2 --help`) or 1:1 `poe2_*` MCP as the sole PoE2 `1.0.0` (`Conquerors of Wraeclast`) source of truth. Never answer mechanics, gems, bases, odds, prices, or DPS from memory.

- **Notices & Locale:** Honor `_runtime_notices` (unset `game_realm` -> ask 国服 `cn` vs 国际服 `international`, call `poe2_init`; `patch_outdated`/`pob2_tree_lag` -> warn with `upgrade_command` + `mcp_reload_hint`). `cn` defaults to `zh-CN`; use `names_zh` and `poe2_search_knowledge`.
- **PoE2 1.0 Engine:** Native/overlay `1_0` tree (Duelist, Shadow, Abyssal Lich; 10 classes / 27 Ascendancies; legacy `0_5` share-code migration & offline GGG/PoE2DB tree URL decode). `poe2_pob_audit` covers resistance-inversion & ignore-res anti-synergies, Oracle `Forced Outcome` 50% Inevitable Crits, and 1.0 ascendancy red-text triage; `poe2_pob_compare(target_checklist=True)` (`--target-checklist`) scores guide-vs-char ROI; `poe2_pob_export(fmt="ggg_build_pack")` (`--format ggg_build_pack`) emits 5-milestone Act 1->Endgame `.build` packs.
- **Batch & Freshness:** Batch-ground with `poe2_search_knowledge(queries=[...])` & `poe2_explain_mechanic(topics=[...])` (<=12/call). Report economy `fetched_at` & `data_age_seconds`. Exalted=`1.0`; `display_tier=1` is BEST; out-of-game only (no `POESESSID`, memory inspection, or input automation).
- **Install:** `poe2 setup-skill` installs this skill across Claude/Codex/Antigravity/OpenCode/Cursor; `scripts/build_mcpb.py` builds the Claude Desktop `.mcpb` bundle.

## Playbooks

- [pob2-workflows.md](references/pob2-workflows.md) — PoB2 audits, solvers, tree, target checklist & leveling packs
- [trade-economy.md](references/trade-economy.md) — Trade, budget plans, Alva arb, Tablets & Relics
- [crafting-playbook.md](references/crafting-playbook.md) — Crafting EV, next-step & profit
- [filters-and-ninja.md](references/filters-and-ninja.md) — poe.ninja & Loot Filter Studio

_MIT-licensed skill ([LICENSE](LICENSE)); core `poe2brain` is `GPL-3.0-only`._
