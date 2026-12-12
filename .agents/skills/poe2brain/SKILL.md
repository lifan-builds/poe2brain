---
name: poe2brain
description: PoE2 SQLite knowledge, headless PoB2 audits and solvers, trade2, crafting EV, Alva arbitrage, poe.ninja and loot filters.
license: MIT
---

# poe2brain

Ground PoE2 1.0.0.2 answers in **61 MCP tools** (`poe2_*`) or **96 CLI commands** (`poe2 --help`). Use `--json` with wiki, pob, econ, trade, craft, ninja, filter, auth, sync and bootstrap. Never guess mechanics, odds, prices or DPS.

- Read `_runtime_notices`. If realm is unset, ask 国服 (`cn`) or 国际服 (`international`) and call `poe2_init`. Use `names_zh` for cn. For `patch_outdated` or `pob2_tree_lag`, relay `upgrade_command` and `mcp_reload_hint`.
- PoB2 `c5f803d8` covers Guard, Flask Guard, 1.0 Decay and Prospero's Blade. Local patches fix the Bone Shrapnel/Frozen Spite crash and apply 1.0 rules for six charm slots and Umbral Well.
- Check `poe2_explain_mechanic` (100 cards, 0 conflicts) for all keystones, Warband choices and Conquerors factions, castles and troops. Verify Forgemarks, Bloodmarks and Potent Liquid Contempt against synced text.
- Read `defense_layers` from `poe2_pob_audit(full=True)` for Avoidance, Mitigation and Recovery. Pass pasted `Client.txt` and Death Recap text to `poe2_pob_hc_audit(client_log=..., death_recap=...)` for read-only session and death analysis.
- Diagnose incompatible gems with `poe2_pob_supports(check_support="Rapid Attacks I")`. Export a self-contained interactive guide with `poe2_pob_export(fmt="learning_html")`.
- Use `poe2_pob_tree` with Voronoi `class_region`, `reachable_within` and `path_to` (ID or exact name). Check Item Fit in `poe2_pob_eval_item` and Weapon Set 3 Spirit separately. Passive URLs retain `Lessons in War` choices. Keep missing values null.
- Batch `poe2_search_knowledge(queries=[...])` or mechanic topics up to 12. Report `fetched_at` and `data_age_seconds`. Exalted=1.0, best `display_tier=1`. Stay out of game. No POESESSID, memory inspection or input automation.

## Playbooks

- [pob2-workflows.md](references/pob2-workflows.md) — Audits, tree, solvers and leveling
- [trade-economy.md](references/trade-economy.md) — Trade, Alva, Tablets and Relics
- [crafting-playbook.md](references/crafting-playbook.md) — Crafting EV and profit
- [filters-and-ninja.md](references/filters-and-ninja.md) — poe.ninja and filters

Install with `poe2 setup-skill`. [MIT skill](LICENSE), GPL-3.0-only core.
