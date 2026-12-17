# Trade and economy

For offline swaps, use `poe2_parse_item(item_text=..., slot="main")` in the trade module or
`poe2 trade import-text --file offers.txt --slot main --json` with a loaded local build.
Keep each Copy Item rarity header and append its optional price (`~price 2 divine` or
`一口价：15 崇高石`). Report DPS rank, EHP change and warnings. A null price is unknown.

- Parse clipboard text with `poe2_parse_item`. Use `poe2_price_check` for roll-sensitive items or `poe2_triage_dump` for batches. With a build pass the slot for measured deltas. Prefer `recommended_market_value_exalted` or `securable_median_exalted` when fixer warnings appear.
- Quote via `poe2_currency_price`. Exalted = 1.0. Keep missing quotes null. Include league, source, `fetched_at` and `data_age_seconds`. Report Gold separately. Use `history=true` for a time series and `poe2_market_scan` for movers or replay. Check `poe2_status(rate_limits=true)` before large batches.
- Use `poe2_farming_strategy`, `poe2_boss_ev` and `poe2_scan_arbitrage` for farming, entry costs and exchange spreads. Check stock on each leg and report Gold efficiency. Distinguish expected returns from guaranteed proceeds.

## Curated Top-K Value Picks (Mandatory Buying Rule)

Default every Trade2 shopping search and `?q=` link to Instant Buyout Only (`"status":{"option":"securable"}`). Keep that status through retries, clean-gem price checks, and fallback links. If no offers qualify, report the shortfall. Only include whisper trades when the user explicitly opts in, for example with `--include-whisper` on `trade picks` or `status="available"` on `poe2_trade_link`.

Whenever recommending items to buy on international Trade2 (uniques, weapons, armour, jewels, rings, belts, amulets, or skill/support gems), **never dump raw listing tables, `price: asc`-only floor junk, or generic multi-item search URLs**. Always curate and present ONLY the **Top 2–3 best stat-per-price concrete listings** — or, if the search returns fewer than two eligible picks (0 or 1), report only the available pick(s) and explicitly state the shortfall without inventing listings (for `cn`, live curation returns `top_picks=[]` because CN market requires login — use the offline copied-item ranking workflow via `poe2_parse_item` / `poe2 trade import-text` / `poe2_plan_upgrades` and report missing purchase links):
- Use `poe2_trade_link(..., curate=true, top_k=3)` (or `shopping_list=[...]` for multi-slot shopping lists) or `poe2_find_upgrades(..., curate=true, top_k=3)` / CLI `poe2 trade picks`.
- **Dual-pass discovery & ALL mod layers:** `curate=true` / `poe2 trade picks` attempts a deduplicated union of `price: asc` AND stat/weight/sockets-descending candidates **within `price.max`** (reducing the chance that 3C–5C high-roll or pre-socketed bargains stay buried behind 2C floor junk) and scores **all PoE2 item mod layers** — `runeMods` (pre-socketed runes/soul cores), `enchantMods` (pre-anoints), `corruptedMods`, `implicitMods`, `desecratedMods`, `fracturedMods`, `craftedMods`, `sockets`, and `quality`. If Pass 2 fails with an HTTP error or hits a Trade2 rate limit, curation surfaces a warning (and `retry_after_seconds` when rate-limited) and returns Pass-1 (`price: asc`) candidates only, in which case higher-roll listings may remain outside the sample.
- **Account-pinned narrowed seller search `buy_url`:** For every curated pick (`top_picks`), present `item_name`, `seller_account`, exact standout rolls & `roll_percentile`, unified price (`price_ex` / `price_div`), PoB2 `pob_gain_pct` & `gain_per_ex` (when a build is loaded), `why_best_value` (`discount_vs_median_pct`), and its account-pinned narrowed seller search `buy_url` (`trade_filters.filters.account.input = seller_account` + base type, plus the exact name only for uniques — rare names are never sent, listing `status`, price, `ilvl`, sockets, and up to two stat minimums), plus one broader threshold `fallback_search_url` in case the listing sells out. Because Trade2 URLs carry no listing ID (and rare names are not part of the query), multiple similar items from the same seller can still match `buy_url` — always verify the exact listing and rolls before buying.
- **Midgame cart guards (CLI `poe2 trade picks` / Python API):** per-slot filters (also accepted as shopping-list entry keys: `max_level`/`max_req_level`, `exclude_mods`, `exclude_bases`, `require_any_stat`, `zero_dead_mods`) — `--max-req-level N` drops items above the character level; caps hold on the live Exalted equivalent (2 Chaos at 6.35 Ex fails a 10 Ex cap); `--exclude-mods Thorns`, `--exclude-bases`, `--require-any-stat "Adds # to # Fire damage to Attacks"` are whole-word terms; `--zero-dead-mods` drops rare jewels with off-archetype lines (otherwise picks list `dead_mods`). Whole-cart options (call-level only, never per entry): `--verify-pins` tightens each `buy_url` until Trade2 returns exactly one exact match (`pin_verified`; it can stop with `pin_verified=false` or, on a rate limit, unverified with `retry_after_seconds`); with `--from-build`, `--joint-cart` equips all leads together in a scratch PoB2 slot and swaps to alternatives until 75/75/75 res, attributes and Spirit hold — read `joint_cart.status` (`feasible`, proven `infeasible`, search-limited `not_found`, `no_distinct_cart`, `unmeasured`) and `skipped_slots` (rings/jewels need an explicit `Ring 1`/`Ring 2`/`Jewel <id>` slot) plus `equip_order_warnings`; `--socket-budget 10` ranks Runes / Soul Cores (≤ 10 Ex per unit) for open sockets by PoB2 DPS/EHP delta.

## Shopping links and shared IP limits

Prepare links offline when the player just needs searches. For several slots use
`poe2 trade link -c bow -c boots --max-price 2ex --offline --open` or
`poe2_trade_link(category=["bow","boots"], max_price="2ex", live=false, open_browser=true)`.
Omit opening unless requested. Multi-slot searches default to offline unless sampling
or live verification is requested. The browser still spends quota. Use the built-in
opener to space distinct tabs three seconds apart, including when opening different
filters via `poe2brain.trade.link_builder.open_trade_links(urls)`. Never burst parallel tabs.

For prices or measured gains, reuse one live sample. Check `poe2_status(rate_limits=true)`
before another search. On a rate limit, wait the reported interval before opening links
or retrying. Preparing a `?q=` link needs no server request. It confirms no price or stock.

## Shopping under a cap

Use direct `poe2_trade_link` with `list_presets` or `search_stats` first. A cap such as `50ex` includes equivalent currencies. Use `2d` to restrict asks to Divine. Pass mandatory floors in `stats`, alternatives in `any_stats` with `min_any_match`, and preferences in `weighted_stats`. Use `corrupted="any"` for both states. Check augment sockets separately from rune sockets.

For capped upgrades, sample bow pDPS, other attack DPS or the leading PoB stat before measuring gains. Override with `--sort ev_desc` for evasion, or `--sort price_asc` for cheapest-first. Open `prefilled_url` for the exact weighted search. Public results may be sampled by a leading stat. Report sample size and distinct sellers. Compare `pareto_optimal` and `best_value` within the sample. Use `poe2_find_upgrades` for measured PoB2 gain and effective cost, including expected finishing costs when requested.

## Multi-Slot Budget Plans

Use `poe2_plan_upgrades` to compare `budgets` against one offer set. Reuse the same `listing_id` for dual-slot rings. For cn, ask for prices and pass player-supplied offers such as

```json
[{"slot":"Boots","listing_id":"my-boots-1","price_exalted":12,"item_text":"Rarity: RARE\nWind Stride\nStraw Sandals\nImplicits: 0\n25% increased Movement Speed\n+35% to Fire Resistance"}]
```

For owned items omit `price_exalted`. Custom `floors` replace resistance and EHP non-regression. Report `floor_checks`, rejection counts and defensive losses. Refresh the winning asks before buying.
