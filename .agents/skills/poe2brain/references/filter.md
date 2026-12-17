# Loot filters

For Chinese endgame maps, call `poe2_filter_generate(preset="cn-very-strict", out_path="poe2brain_CN_VeryStrict_Live.filter")` or run `poe2 filter generate --preset cn-very-strict --output poe2brain_CN_VeryStrict_Live.filter --json`. Check `price_source`, `prices_as_of`, `price_summary` and `validation`. Label prices as international. Regenerate and reload to update. Defaults hide currency below 1 Ex per unit and confirmed single-unique bases below 3 Ex. Pink means a shared base priced by its highest quote, for identification. Use `offline_snapshot` for a league market slice and `sound_mode="neversink-custom"` only with the player's own NeverSink clips in the output directory.

Use `poe2_filter_presets` to choose a starting point. Prefer `poe2_filter_restyle` for existing filters. Write to a separate output path and preserve the original. Use `poe2_filter_generate` to start from scratch and `poe2_filter_heal` for legacy syntax.

For live tiers try `poe2_filter_restyle(source="strict", pob="archetype:poison_pathfinder", base_only=false, out_path="upgrades.filter")`. Check `validation`, `price_source` and `base_samples`. Unique highlights identify possible drops by base.

Validate external files with `poe2_filter_validate`. Use `poe2 filter simulate` to check rule order. Install only on explicit request. On cn ask for the in-game filter folder and avoid `WeGameFilters`.
