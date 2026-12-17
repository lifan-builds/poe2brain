---
name: poe2brain
description: Ground PoE2 mechanics, PoB2 builds, trade, crafting, poe.ninja and loot filters in tool results.
license: MIT
---

# poe2brain

Trade2 defaults to Instant Buyout Only (`status="securable"`) unless the user opts out.

Start with `poe2_status`. Honor `_runtime_notices` and relay upgrade and reload hints. If the realm is unset, ask 国服 or 国际服, then call `knowledge` → `poe2_init` with `realm` set to `cn` or `international`. Use `names_zh` for cn and skip international markets.

Search data, wiki or campaign with `poe2_search_knowledge`. Default to **Softcore Trade** unless HC/SSF is requested. For Day-0/pre-league starters, scan sleepers via `knowledge` → `poe2_scan_sleepers` (`poe2 wiki sleepers --json`). Audit builds with `poe2_pob_audit(source=...)` (never rank `sheet_dps_unreliable: true` by raw DPS alone), find builds with `poe2_ninja_search`, and curate Top 2–3 buys via `poe2_trade_link(curate=true, top_k=3)` (or `shopping_list=[...]`). For international buys, show Top 2–3 value picks (`item_name`, `seller_account`, all mod layers incl. `runeMods`/`enchantMods`/sockets/quality, price, rationale, account-pinned `buy_url` + `fallback_search_url`, verify before buying) via dual-pass (relay pass-2 warnings; never dump raw lists or invent picks when 0–1 match). For `cn` with `top_picks=[]`, rank copied items offline (`poe2_parse_item` / `poe2 trade import-text` / `poe2_plan_upgrades`) and note missing links. Keep missing values null. Stay out of game. No POESESSID, memory inspection or input automation.

Use `poe2_module(action="list")`, then `action="describe", module="pob"`. Try `poe2_module(action="call", module="pob", tool="poe2_pob_stats", args={"slot":"main"})`. In `full`, use MCP `tools/list` and call tools directly. Read only the matching workflow.

| Module | When to read |
|---|---|
| [knowledge](references/knowledge.md) | Rules, gems, items, ladder, regex, tablets and relics |
| [pob](references/pob.md) | Imports, defenses, tree, supports, comparisons and exports |
| [trade](references/trade.md) | Pricing, farming, arbitrage and upgrades |
| [crafting](references/crafting.md) | Odds, costs and next steps |
| [ninja](references/ninja.md) | Snapshots and character imports |
| [filter](references/filter.md) | Generate, restyle, validate or repair loot filters |

Run `poe2 --help`. Use `--json` with wiki, campaign, pob, econ, trade, craft, ninja, filter, auth, sync and bootstrap.
