# PoE2 Crafting Playbook

Use `poe2 craft` / `poe2_craft_*` / `poe2_scan_craft_profit` (`poe2 craft --help`). Never eyeball weights or apply PoE1 recipes. Always quote `prices_as_of`/`price_age_hours`; flag >24h snapshots and `international_proxy_for_cn` (CN has no public feed).

1. **Pool & Base:** Run `poe2 craft mods`, anchor `buy_price_ex` to `recommended_market_value_exalted`/`securable_median_exalted`, compare pre-Fractured/2-T1 bases before self-fracturing, and run `poe2_craft_sweetspot` against `ilvl` dilution.
2. **Plan & Tiers:** Compare `optimal_ev`, `safe_steady`, `low_click` via `plan-v2`/`plan`; honor Essence-tier warnings when tier is unspecified.
3. **Fracture & Stop-Loss:** Fracture only at `>=4` Fracturable non-Desecrated mods. Use `poe2_craft_next` (`continue_ev_ex` vs `restart_ev_ex`/`sell_jackpot_ev_ex`), preferring 0%-collateral steps (`Crystallisation`, `Whittling` after `required_level` tie checks, `Omen of Light`).
4. **Finishers LAST:** Apply Quality, Catalysts, and overwriteable sockets before irreversible locks (`Sanctification`/Divine or `Corruption`/Vaal). Verify `securable` exit depth before flips.
