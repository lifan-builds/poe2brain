# Market economy, arbitrage & farming

- Query market prices, rates, 7-day history, movers, daily replay, and pinnacle boss EV with `poe2_market_economy(mode=...)` (`auto`, `rates`, `quote`, `scan`, `boss_ev`, `history`, `replay`). Exalted = 1.0. Keep missing quotes null. Include league, source, `fetched_at`, and `data_age_seconds`. Report Gold separately.
- Check `poe2_status(rate_limits=true)` before large live market batches.
- Use `poe2_evaluate_upgrades(candidates=..., budget=...)` (CLI: `poe2 econ evaluate candidates.json --budget 10d --json`) to fuse `pob4agents` DPS/EHP deltas (`dps_delta`, `dps_delta_pct`, `ehp_delta`, `ehp_delta_pct`) with live market buy prices and/or inline multi-step Omen/Essence `craft_plan` specs (`base_item`, `steps` with `materials` + `hit_probability` + `failure_resets_base`). It computes exact geometric `tries_mean`, `tries_63`/`tries_80`/`tries_90`, live `total_mean_div`/`total_p80_div`/`total_p90_div`, `buy_vs_craft` verdicts, and ranks upgrades by `dps_per_divine` / `ehp_per_divine` / `composite_value_score`. Missing market quotes stay `null` in `missing_prices` (never fake `0.0`).
- Use `poe2_scan_arbitrage` for Ange Currency Exchange spreads, conversion loops, and capital ladders. Check stock on each leg and report `profit_ex_per_10k_gold` alongside trap warnings.
- Use `poe2_farming_strategy` for Atlas/endgame farming strategies, investment tiers, and expected return vs guaranteed proceeds.
- For individual Trade2 item listings, live PoB2 DPS/EHP deltas, or mod-pool craft odds, pair with `Path-of-Agents/pob4agents` (`pob2`).
