---
name: poe2brain
description: PoE2 SQLite knowledge, headless PoB2 audits and solvers, trade2, crafting EV, Alva arbitrage, poe.ninja and loot filters.
license: MIT
---

# poe2brain

Ground PoE2 1.0.0 answers in **61 MCP tools** (`poe2_*`) or **96 CLI commands** (`poe2 --help`). Use `--json` with wiki, pob, econ, trade, craft, ninja, filter, auth, sync and bootstrap. CLI utilities include `filter simulate`, `craft mods`, `pob equip`, `pob slots` and `translate`. Never guess mechanics, odds, prices or DPS.

- Read `_runtime_notices`. If realm is unset, ask 国服 (`cn`) or 国际服 (`international`) and call `poe2_init`. Use `names_zh` for cn. For `patch_outdated` or `pob2_tree_lag`, relay `upgrade_command` and `mcp_reload_hint`.
- Native PoB2 1.0 (`#2725 1.0 Export`) includes six-charm and Umbral Well patches. Passive URL imports preserve Warband `Lessons in War` choices. Check Weapon Set 3 Spirit pools separately. Keep unavailable values null.
- Use `poe2_pob_tree` with Voronoi `class_region`, `reachable_within` and `path_to` (ID or exact name). Check Item Fit grading in `poe2_pob_eval_item` and pass 1.0 Death Recap text to `poe2_pob_hc_audit(death_recap=...)`.
- Check Stealth, Valour, Stance, Traps, Runic Ward and Shadowcloak with `poe2_explain_mechanic` and `poe2_pob_audit`. Verify Forgemarks, Bloodmarks and Potent Liquid Contempt against synced text.
- Batch `poe2_search_knowledge(queries=[...])` or mechanic topics up to 12. Report `fetched_at` and `data_age_seconds`. Exalted=1.0, best `display_tier=1`. Stay out of game. No POESESSID, memory inspection or input automation.

## Playbooks

- [pob2-workflows.md](references/pob2-workflows.md) — Audits, tree, solvers and leveling
- [trade-economy.md](references/trade-economy.md) — Trade, Alva, Tablets and Relics
- [crafting-playbook.md](references/crafting-playbook.md) — Crafting EV and profit
- [filters-and-ninja.md](references/filters-and-ninja.md) — poe.ninja and filters

Install with `poe2 setup-skill`. [MIT skill](LICENSE), GPL-3.0-only core.
