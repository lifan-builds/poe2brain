# Loot filters

For Chinese endgame maps, call `poe2_filter_generate(preset="cn-very-strict", out_path="poe2brain_CN_VeryStrict_Live.filter")` or run `poe2 filter generate --preset cn-very-strict --output poe2brain_CN_VeryStrict_Live.filter --json`. Check `price_source`, `prices_as_of`, `price_summary` and `validation`. Label prices as international. Regenerate and reload to update. Defaults hide currency below 1 Ex per unit and confirmed single-unique bases below 3 Ex. Pink means a shared base priced by its highest quote, for identification. Use `offline_snapshot` for a league market slice and `sound_mode="neversink-custom"` only with the player's own NeverSink clips in the output directory.

Use `poe2_filter_presets` to choose a starting point. Prefer `poe2_filter_restyle` for existing filters (it also heals legacy PoE2 syntax). Write to a separate output path and preserve the original. Use `poe2_filter_generate` to start from scratch.

For live tiers try `poe2_filter_restyle(source="strict", base_only=false, out_path="upgrades.filter")`. Check `validation`, `price_source` and `base_samples`. Unique highlights identify possible drops by base.

For build-aware filters paired with `pob4agents` or `poe2_ninja_character`, pass the structured JSON directly to `poe2_filter_generate(build_profile=...)` or `poe2_filter_restyle(source=..., build_profile=...)` (CLI: `--build-profile path.json`). Supported fields include `class_name`/`ascendancy_name`, `weapon_bases`, `armour_bases`, `target_bases`, `target_uniques` (auto-resolved to live PoE2 BaseTypes via SQLite for drop & chancing highlights), `target_omens`/`crafting_currencies`, `resist_gaps`, `stat_gaps`/`attrDeficits`, `budget_tier` (`league_start|mid|endgame|mirror` auto-selects strictness & `min_ilvl`), or raw `pob2 summary/items/diagnose --json` payloads. Inspect `build_tailoring` and `validation` in the response.

Validate external files with `poe2_filter_validate`. Use `poe2 filter simulate` to check rule order. Install only on explicit request. On cn ask for the in-game filter folder and avoid `WeGameFilters`.
