# PoE2 Trade, Economy, Tablets & Relics

- **Currency:** Exalted=`1.0` (never Chaos); fetch via `poe2_currency_price` (never hardcode or default missing quotes to `0`) and surface snapshot freshness (`fetched_at` & `data_age_seconds`). Anchor quotes/`buy_price_ex` to `recommended_market_value_exalted`/`securable_median_exalted` (never `min_exalted` when `fixer_warnings` fire) and show Gold `fee`. Use `poe2_parse_item`/`price_check`/`triage_dump` (`poe2 trade/econ/wiki --help`).

## Multi-Slot Budget Plans

Use `poe2_plan_upgrades` to compare budgets against one offer set (reuse `listing_id` for dual-slot rings, report `constraints`/`rejection_counts`, refresh winning asks before buying). For CN/custom shortlists, pass `offers.json` (EN PoB2 text; optional `label`, `trade_url`, `required_level`, `price_amount`, `price_currency`, `gold_fee`):

```json
[{"slot":"Boots","listing_id":"my-boots-1","price_exalted":12,"item_text":"Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"}]
```

## Links, Regex, Arbitrage, Tablets & Relics

- `poe2_trade_link` (`list_presets`/`search_stats`; CN filter guide on CN) and `poe2_regex` (waystone hazard avoidance is opt-in).
- **Alva & Boss EV:** Post async limit orders; size bulk legs in Divine/Chaos for Gold efficiency (`profit_ex_per_10k_gold`). Use `poe2 econ bosses` for entry cost vs `expected_drop_ev_ex`.
- **Tablets & Relics:** `poe2_tablet_plan` (3 Map Device slots; live `1.0.0` rules via `poe2_explain_mechanic`), `poe2_relic_plan` (75% Honour Res cap; Ward damage drains Honour in Sekhemas).
