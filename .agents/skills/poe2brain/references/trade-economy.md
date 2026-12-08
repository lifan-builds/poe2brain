# PoE2 Trade, Economy, Tablets & Relics

- **Currency & Buyout:** **Exalted Orb = `1.0`** (never Chaos). Pull live rates via `poe2_currency_price`; never hardcode ratios or default missing quotes to `0`. With whisper listings included, anchor quotes and `buy_price_ex` to `recommended_market_value_exalted` / `securable_median_exalted` (never raw `min_exalted` when `fixer_warnings` fire) and surface Gold buyout `fee` alongside Exalted cost.
- **Triage & Parsing:** Use `poe2_parse_item` / `poe2 trade parse` (auto-enriches standard `Ctrl+C` items from SQLite `mod_tiers` with `display_tier`, `affix_side`, `roll_min`/`roll_max`/`roll_percentile`, `prefix_count`/`suffix_count`/`open_prefixes`/`open_suffixes`, `divine_reroll_upside`, `craft_verdict`, `stale_base_warnings`, and `unrecognized_mods`), `poe2_price_check` / `poe2 trade check` (anchors rare weapons on `equipment_filters` DPS before relaxing local damage mods), and `poe2_triage_dump` for multi-item quad-tab dumps. Use universal `--compact` and `--fields <dot.paths>` on any CLI `--json` call to keep payloads lean.

## Multi-Slot Budget Plans

Use `poe2_plan_upgrades` to compare budgets against one offer set. Reuse the same `listing_id` for a ring usable in either ring slot, explain excluded combos via `constraints` and `rejection_counts`, and refresh winning asks before buying.

For CN realm or custom shortlists, pass an `offers.json` array (English PoB2 base/mod lines; optional `label`, `trade_url`, `required_level`, `price_amount`, `price_currency`, `gold_fee`):

```json
[
  {
    "slot": "Boots", "listing_id": "my-boots-1", "price_exalted": 12,
    "item_text": "Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"
  }
]
```

## Search Regex, Trade Links, Arbitrage, Tablets & Relics

- **Trade2 Link Builder (`poe2_trade_link` / `poe2 trade link`):** Build GGG-verified Trade2 search (`AND`/`COUNT`/`WEIGHT`/`NOT`, `--want` stat shorthand aliases like `fire res`, `ms`, `pdps`, domain prefixes, SQLite tier floors, presets) or bulk `/trade2/exchange` URLs (`live=True` default; `live=False` offline `?q=`; `search_stats` / `list_presets` for discovery; returns CN filter guide on CN realm). Launch-weekend `1.0.0` starter presets (work offline without PoB2): `duelist_sword_starter`, `targe_parry_starter`, `shadow_dagger_trap`, `caster_prefix_staff_1_0`, `gloves_crit_chance_1_0`, and `charm_belt_6slot`.
- **General Search Regex (`poe2_regex` / `poe2 wiki regex`):** Compiles verified PoE2 stash/vendor regexes across all 11 domains (`item|vendor|waystone|tablet|relic|expedition|jewel|flask|charm|gem|stash`) up to `250` chars (`max_chars=50` compact) with SQLite tier/numeric ceilings, `unresolved_terms` flagging, presets, and `test_items` checks. Day-0 `1.0.0` `<=50`-char presets: `campaign_duelist_sword`, `campaign_shadow_dagger_trap`, `craft_caster_prefix_1_0`, `craft_martial_crit_1_0`, `craft_gloves_crit_1_0`, `waystone_1_0_failable_safe`, and `relic_sekhema_1_0_honour`. Waystone hazard avoidance (`archetypes` / `avoid_hazards=True`) is strictly opt-in.
- **Alva Arbitrage & Boss EV (`poe2_scan_arbitrage`, `poe2 econ bosses`):** Post asynchronous Alva limit orders instead of crossing public exchange spreads, and quote bulk legs in Divine/Chaos to control received-item Gold fees (`profit_ex_per_10k_gold`). `poe2 econ bosses` reports live entry costs (including Zarokh `Djinn Barya` & Trialmaster Fates) and drop-weighted `expected_drop_ev_ex` / `net_ev_ex`.
- **Precursor Tablets (`poe2_tablet_plan`):** Up to 3 Map Device slots (`plan`, `inspect`, `regex`) in `1.0.0` (`Conquerors of Wraeclast`). Tablet `increased Waystones found in Area` mods do not scale Crisis/Origin Boss Fragments (Waystone mods only), Core Atlas takes `75` points, League Pinnacles grant `3` Atlas points (Expedition unchanged), `6` endgame maps fail permanently on death, Ritual Chaotic Omens are removed, `Amanamu's Void` Omens are chance-based, Simulacrum Splinters drop live during Delirium, and 3-to-1 upgrades use the `Forgemaster's Bench`.
- **Sekhema Relics (`poe2_relic_plan` / `poe2 wiki relic`):** Real `18-slot 5x4` non-rotating altar (`--altar full` with blocked corners `(0,0),(4,0)` and custom `--blocked-cells "x,y;..."`), strict `75%` Honour Resistance cap, and clickable `securable` Trade2 buy URLs per placed relic (`plan`, `pack`, `inspect`). Damage dealt to Ward (Sorcery Ward / Runic Ward) causes Honour loss in Trial of the Sekhemas.
- **Knowledge Lookups & Verification (`poe2 wiki`):** Deterministic SQLite lookups for `wiki anoint [notable] [--emotions "E1,E2,E3"]` (forward + order-sensitive reverse Instill + live Ex/Div cost), `wiki boss [name]` (full pinnacle drop tables), `wiki catalysts [query]` (all 26 active catalysts), `wiki quests [--act N] [--kind ...]` (Acts 1–6 permanent campaign rewards), `wiki milestones [--stage ...]` (Acts 1–6 -> early-maps -> T15 -> pinnacle checkpoints), `wiki gem` (`uncut_gem_tier`, `required_level`, `req_str/dex/int`, Lv 1–25 scaling), `wiki unique` (`drop_source`, `is_chanceable`), `wiki mechanic [topic] --verify` (full `1.0.0` mechanics from `https://pathofexile2.com/community/post/683` plus Sekhema & Ultimatum/Trial of Chaos hazards), `wiki ascendancy` (10 classes / 27 Ascendancies including Duelist & Shadow), and `wiki companion [query] [--tameable] [--max-spirit N] [--max-spirit-pct P]`.
