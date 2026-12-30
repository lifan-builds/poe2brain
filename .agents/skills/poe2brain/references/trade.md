# Market economy, arbitrage & farming

- Query market prices, rates, 7-day history, movers, daily replay, and pinnacle boss EV with `poe2_market_economy(mode=...)` (`auto`, `rates`, `quote`, `scan`, `boss_ev`, `history`, `replay`). Exalted = 1.0. Keep missing quotes null. Include league, source, `fetched_at`, and `data_age_seconds`. Report Gold separately.
- Check `poe2_status(rate_limits=true)` before large live market batches.
- Use `poe2_scan_arbitrage` for Ange Currency Exchange spreads, conversion loops, and capital ladders. Check stock on each leg and report `profit_ex_per_10k_gold` alongside trap warnings.
- Use `poe2_farming_strategy` for Atlas/endgame farming strategies, investment tiers, and expected return vs guaranteed proceeds.
- For individual Trade2 item listings, build-aware gear upgrades, or crafting simulation, pair with `Path-of-Agents/pob4agents`.
