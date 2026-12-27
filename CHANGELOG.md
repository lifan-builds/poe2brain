# Changelog

## [0.10.2](https://github.com/lifan-builds/poe2brain/compare/v0.10.1...v0.10.2) - 2026-12-26

- **Game data (#71)** — Updated the passive tree and Trade2 catalog, with patch notes through PoE2 1.0.1 Hotfix 5. The base data still identifies client 1.0.0.5. Unique item searches exclude obsolete modifiers (#57). Two new support gems are searchable but lack native calculations.
- **Build calculations (#71)** — Updated PoB2 to 0.28.1 for quest rewards, weapon sets and Spirit. Added PoB4Agents parity checks for class variants, multilingual rune imports, item grants and crafting limits.
- **Local workbench (#72)** — Open a sample in one click or import a build without chat. Check realm, data and engine readiness, diagnose failures by weapon set, preview how one or more gear swaps affect DPS and EHP, then undo.
- **Installation** — Updated the Homebrew and Scoop manifests to use the verified PyPI wheel from the previous release.

**中文摘要** — 在 1.0.0.5 客户端数据基础上同步了 PoE2 1.0.1 热修 5 补丁说明、PoB2 0.28.1 和 PoB4Agents 兼容性用例，修复了暗金装备搜索混入旧词缀的问题。本地工作台可一键打开示例、检查环境、按武器组排查构筑失效原因，并可预览和撤销单件或组合换装，比较 DPS 与有效生命值。

## [0.10.1](https://github.com/lifan-builds/poe2brain/compare/v0.10.0...v0.10.1) - 2026-12-22

- **Loot filters (#65)** — Changing price sources or cutoffs preserves strictness and theme. Crafting highlights use game data, build priorities and custom rules. Filters and their alert sounds are saved together after the preview succeeds.
- **Trade2 (#65, #67)** — Searches check the target weapon set and skill requirements. A build’s main damage type guides ranking without ruling out other damage types. In Softcore Trade, repeat `--weight-group` to set independent stat thresholds. Instant Buyout estimates exclude whisper-only offers.
- **Crafting (#65, #67)** — Use `poe2 craft plan --compare-routes routes.json` to compare buying a finished item, finishing a partial craft and starting from a base (run `poe2 craft plan --help` for the JSON route schema). Estimates include expected cost, the 90th percentile and break-even prices. Trade picks estimate finishing costs only for requested affixes. Crafting checks account for unrevealed modifiers and occupied rune sockets.
- **PoB2 (#65, #67)** — Swap comparisons respect shared weapons and the selected skill’s weapon set. They flag gem level or quality losses and curse level limits. Single and batch comparisons apply character levels consistently. Audits flag missing flask conditions.
- **Market data (#65)** — Cached prices keep their original timestamps during outages. Exchange scans and ladders use the same rates for budgets and trade sizes, even after a forced refresh.

**中文摘要** — 切换价格来源或调整价格门槛时，过滤器会保留原有的严格度和主题。Trade2 支持为多组词缀分别设定加权门槛，一口价估算只采纳可直接购买的挂单。做装时可以比较买成品、加工半成品和从底材起做的成本。PoB2 会按技能所用的武器组模拟换装，并提示宝石等级或品质下降。

## [0.10.0](https://github.com/lifan-builds/poe2brain/compare/v0.9.0...v0.10.0) - 2026-12-17

- **Build analysis** — Compare builds with `poe2 pob diff`, verify saved equipment with `poe2 pob sync-verify` and test independent changes or passive removals in one PoB2 session. Audits flag ignored settings, explain zero deltas and check Affinities.
- **Trade and crafting** — Trade2 defaults to Instant Buyout. Adaptive searches aim for 10–35 locally checked offers. Curated results can account for equipment requirements, gem quality costs and damage restrictions. Compare finished gear with the expected cost of a base, materials and retries. Exchange scans check liquidity and rank estimated profit per click.
- **Loot filters** — Group drops by league prices and item base. Price-aware rules can keep ambiguous drops visible when a base has multiple possible uniques.
- **Search and caching** — Offline passive and Trade2 stat searches use indexes. Local CLI and MCP processes can reuse market and character snapshots for two minutes by default.
- **Game data** — Updated to PoE2 1.0.0c and Hotfixes 1–3, refreshed the bundled client data and Trade2 definitions, and pinned PathOfBuilding-PoE2 to `01b8050f86`. Windows refreshes verify the installed desktop revision.

## [0.9.0](https://github.com/lifan-builds/poe2brain/compare/v0.8.0...v0.9.0) - 2026-12-16

- **Trade2 shopping carts and reliable buy links (#33, #26)** — `poe2 trade picks --verify-pins` marks a link verified only when Trade2 returns the intended listing as the sole exact match (`pinned_match_count == 1`). With `--from-build`, `--joint-cart` tests multi-slot upgrades together in PoB2, tries alternatives and warns about unsafe equip orders. Use `--max-req-level` and base or mod exclusions to avoid unusable gear. Rare jewels use whole-word scoring, and `--socket-budget` ranks affordable Runes and Soul Cores for Alva’s exchange. Fixed rare names causing HTTP 400 (“加载搜索失败”), removed the hardcoded `sale_type` that hid Instant Buyout listings and restored affix filters on CN and international upgrade links.
- **Hidden mechanics and bug discovery (#27, #31, #38)** — The Layer 1 Mechanics Interaction Graph (MIG) feeds five generators (M1–M5) and a scanner for effects PoB2 may fail to parse. The 12-case blind benchmark scored 0.854 Recall@20 and 0.000 Noise@20, with 12/12 cases invariant under renaming. `poe2 discover run --live` scanned the full local database in 1.28 s (best of three runs, top 25), checking slot limits, weapon sets and skill requirements.
- **PoE2 1.0 data and upstream sync (#35, #37, #24, #29)** — Restored modifiers for 62 of 68 blank uniques, reducing the blank share from 12.88% to 1.14%, and added 113 Act 5 spectres. Search the passive tree offline, match supports to individual sub-skills with the RPN matcher or reverse the lookup with `--by`. `poe2 ninja anomalies` finds unusual pairings using only local or user-supplied records to respect GGG’s terms of service. The CN ladder hint now explains how to switch to the international realm. Updated PathOfBuilding-PoE2 to `bad4982d1e` and retired the local Fox Idol workaround in favor of [upstream #2827](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/pull/2827).
- **In-game exports, build imports and audits (#28, #36, #25, #23)** — `.build` round trips preserve `VariantOverride` choices and weapon-set labels, and exports warn when skills exceed the nine base slots. Added poe.ninja passive heatmaps, a PoB2 trap detector and nine 1.0 audit checks. `poe2 pob eval-xml` uses `BuildService.ephemeral_slot()` for one-off evaluations. Import d2core.com planner links or read guides with `poe2 pob notes` without starting PoB2. Thanks to @hharkins for opt-in named death tracking with `poe2 pob hc-audit --character`.
- **Faster CI and simpler MCP tooling (#30, #32, #34)** — Added an Ubuntu fast gate, parallelized tests with pytest-xdist and cached PoB2 and Rust builds. Windows CI test time fell from [30m 39s](https://github.com/lifan-builds/poe2brain/actions/runs/49717770375) to [10m 44s](https://github.com/lifan-builds/poe2brain/actions/runs/49716697798), about a 3× speedup. Removed the MCP compatibility proxy, full-catalog size limits and static name scans. Release builds now check source headers.

## [0.8.0](https://github.com/lifan-builds/poe2brain/compare/v0.7.1...v0.8.0) - 2026-12-15

- **Trade2 automated stat-per-price value ranking & Top-K curated buy picks (#22):** Added `poe2 trade picks` and `--curate --top-k` across `poe2 trade search`/`link`/`upgrades` (plus `curate`, `top_k`, and `shopping_list` in `poe2_trade_link` and `poe2_find_upgrades`). Scores all modifier layers (`runeMods`, `enchantMods`, and sockets), runs dual-pass candidate collection under budget, outputs exact 1-item account-pinned `buy_url` links with threshold fallback URLs, and supports multi-slot bundle shopping lists.
- **Softcore Trade mechanical sleeper scanner & PoB2 combo-blind-spot alerts (#21):** Added `poe2 wiki sleepers` / `poe2_scan_sleepers` to rank multiplicative patch deltas, alt-quality scaling, 2-skill ground/ailment combos, and accessible Softcore Trade enabler uniques. Build audits now surface `sheet_dps_unreliable` and `unmodeled_combo_factors` while keeping `EffectiveDPS` faithful to PoB2, `poe2 pob tree --mode weapon-set` compares single-weapon dual Weapon Set I/II configurations, and ascendancy meta rankings expose `lv90_to_all_ratio` (`90+/All` ladder climb ratio) backed by a frozen 1.0 sleeper regression gate.
- **PoE2 1.0 `Client.txt` `[SCENE]` zone tracking (#20):** Parse PoE2 1.0 `[SCENE] Set Source [<zone>]` transitions (ignoring startup `(unknown)`, `(null)`, and `Act N` placeholders) across campaign status, overlay polling, and HC audit session logs. Thanks to `@hharkins`.
- **PoE2 1.0 compatibility & parity fixes (#18):** Support WeGame 1.0 `QuestFlagRewardPassive*` quest hashes without double-deducting fixed rewards, Master at Arms weapon-set passive allocation, PoE2DB Weapon Set 3 export, and multi-desecrated unique modifiers.

## [0.7.1](https://github.com/lifan-builds/poe2brain/compare/v0.7.0...v0.7.1)

- Compare copied CN and international Trade2 offers offline with `poe2 trade import-text` or `poe2_parse_item` with a build slot. See PoB2 DPS and EHP changes alongside the original asking prices.
- Plan Conquerors marks and tier upgrades. Fracture transfers require explicit opt-in.
- Prefilled international weighted Trade2 links explain how to sort by Sum. Explicit price sorting and CN links stay unchanged.

## [0.7.0](https://github.com/lifan-builds/poe2brain/compare/v0.6.1...v0.7.0)

- **Lazy MCP discovery** cuts the default tool list by 83%. Start with six tools and use `poe2_module` to discover the rest.
- **PoE2 1.0** runs on PoB2 v0.26.0 (`3d6df1a`). Passive search, ranking and what-if calculations respect Oracle’s `unlockConstraint` and active variants.
- **Crafting** gains a dynamic programming planner and optional Rust `craft_core` acceleration for source installs.
- **Trade upgrades** prioritize power within budget. Multi-category searches default to offline links and Trade2 requests respect shared cooldowns.
- **CN Trade2** parses Chinese item text and generates pre-filled Tencent search links without querying international prices.
- **Campaign rewards** cover Acts 5 and 6, bringing the total to 28 rewards, 100 Spirit and 24 weapon set passive points.
- **Support checks** use `poe2 pob supports --check-support "Rapid Casting II" --check-only` to skip full rankings, with a sub-50 ms median on a warm local daemon.

## [0.6.1](https://github.com/lifan-builds/poe2brain/compare/v0.6.0...v0.6.1)

- Resolve all 27 ascendancies by their Simplified and Traditional Chinese names in build
  questions. 万兵之主, 萬兵之主 and 武器大师 lead to Master at Arms and its passive nodes.
- Keep the requested Duelist or Shadow ascendancy when selecting a loot filter preset.

## [0.6.0](https://github.com/lifan-builds/poe2brain/compare/v0.5.1...v0.6.0)

- Improve PoB2 imports and correct Ward and Blood Price calculations after checking
  16 live Conquerors of Wraeclast 1.0 characters. Consolidate shared code across
  scripts and source, removing 388 production lines net.
- Check live prices for currencies, uniques by roll and key crafting bases by item level.
  Sync Exiled Exchange 2 to `dc2a099`.
- Generate a custom `.filter` for your build at any of NeverSink 1.0.0a’s seven strictness levels.
- Plan upgrades within a budget, evaluate items copied with Ctrl+C and compare
  expected crafting costs with live 1.0 listings.
- Preserve incomplete WeGame skill links and resolve triggered gems (#305).
  Refresh Chinese Trade2 stat and item names (#302).

## [0.5.1](https://github.com/lifan-builds/poe2brain/compare/v0.5.0...v0.5.1)

- Update PoB2 to [`868135ae`](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/commit/868135ae474ee4014a32e3bd6a4a1d7a6e1ad4e9).
  Fix skill selection, alternate starts, WeGame imports and calculations for bolts, casts and traps.
- Keep the target ascendancy in every leveling plan, including Act 1 with no points spent.
  Clarify which poisons Acidic Concoction refreshes and flag single-stack DPS comparisons.
- Refresh Chinese Trade2 names, Timeless Conqueror searches and weighted trade links.
- Correct mixed crafting weights and add Trap, Quiver and Sceptre recipes.
  Cover Forgemarks, Bloodmarks, Resistance Fluxes and [Hotfix 7](https://pathofexile2.com/community/post/4505).
- Reduce MCP discovery and default JSON sizes, speed up CLI startup and reuse unchanged PoB2 reads.

## [0.5.0](https://github.com/lifan-builds/poe2brain/compare/v0.4.2...v0.5.0)

This release targets Path of Exile 2 **1.0.0, Conquerors of Wraeclast**.
It bundles SQLite data from client 1.0.0.2 and pins Path of Building 2 to
[`3a815eba`](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/commit/3a815eba6c5cf38433e148e19cd2fc90b2a5112b).

### Game data and calculations

- Load the native `1_0` passive tree and preserve the older `0_5` tree for saved builds.
  The updated data includes per-level skill stats, keystone text, uniques, crafting
  currencies and the 1.0 item filter rules.
- Equip Basket, Clay, Clockwork and Masterwork Traps and calculate their damage in PoB2.
  Fix Pain Attunement, Exposure, Sorcery Ward, Instruments of Power, the quality cap,
  Palm of the Dreamer, Original Sin and Radiant Grief calculations.
- Search mechanic text and tags again. The patch history covers the December 11
  addendum and Hotfixes 1–6, including Rupture's rename to Compound Fracture,
  Armour Explosion, Shroud and Igniferis. Build audits flag effects PoB2 still
  cannot model, including Shroud's nonlethal damage rule.
- Attribute hit and damage-over-time modifiers to damage types the skill actually
  deals, including elemental modifiers in DPS breakdowns (#16).

### Build planning and imports

- Import Pastebin links, Warband and WeGame builds. Preserve explicit quest state
  and apply fixed campaign rewards once. Compare three weapon sets, Spirit pools,
  additional charm slots, tree specs and item sets.
- Edit gem levels, quality and supports, find connected respecs, solve for minimum
  rolls and rank uniques. Gear scores show the contribution of individual modifiers.
  Compare combat presets, boss readiness, map clear and defensive layers.
- Inspect incomplete poe.ninja exports and keep utility and zero-damage skill groups
  out of DPS rankings. Compare peer builds and follow leveling and campaign routes,
  plan Atlas passives and review deaths from local logs.
- Save named checkpoints, sync slots through a folder or Git with conflict detection,
  and export versioned guides. The local web workbench supports recalculation, undo,
  export and an optional assistant using your own provider key.

### Trade2, crafting and economy

- Use dedicated equipment, gem, socket, quality and requirement filters in
  `trade search`, `trade link` and MCP. Combine AND, COUNT, NOT and WEIGHT groups.
  Twelve new presets bring the total to 32. Run `poe2 trade link --list-presets`
  to see them all.
- Keep the rolled stat requirements in Sekhema relic links, including reduced
  Merchant Prices.
- Use `--from-build` to measure slot weights in PoB2, account for missing
  resistances and Spirit, and apply character requirements. Explicit weights
  and bounds take priority. The prefilled link keeps the exact weighted query
  when the public API can only sample candidates.
- Compare stat rolls, PoB2 gains and value per Exalted under a price cap.
  Include unfinished items with estimated finishing costs or generate vendor
  search patterns from a build.
- Practice crafts step by step, evaluate orb outcomes in PoB2 and preserve
  Desecrated targets. Track stash changes, replay historical prices, inspect
  rate limits and compare currency exchange chains.

### CLI, MCP and setup

- Add a Claude Desktop `.mcpb` bundle and four MCP prompts for build reviews,
  league starters, gear upgrades and craft plans. Compact tool schemas for
  both the full and core profiles.
- Look up Russian, Korean and Japanese entity names, search official patch notes,
  compare pasted guides and inspect local performance logs with `poe2 perf`.
- Fix the PoB2 pin reported by `poe2 version --json` (#10). Decode Windows
  updater output as UTF-8 when the game realm is unset (#12). Reject missing
  output option values before they can consume `--dry-run`.
- Distinguish unavailable league data from malformed exchange responses in
  upstream health checks (#13).
