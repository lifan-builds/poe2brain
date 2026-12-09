# `poe.ninja` & Loot Filter Studio

- **`poe.ninja` (`poe2_ninja_*`):** Strictly respects HC/SSF (never falls back to SC Trade). Keep `audit=False` in bulk; set `audit=True` only for full Pinnacle audits, `probe_timeline=True` for budget stepping stones, and `load_into_pob=True` to persist into a PoB2 slot.
- **Loot Filters (`poe2_filter_*`, `poe2 filter --help`):** Default to `poe2_filter_restyle` writing to a separate output path (never overwrite the source). Use `generate` only from scratch, `heal` for legacy filters, `validate` for external files, and `simulate` to check rule cascades.
- **Install:** Write to the live filter folder only on explicit user request; on CN realm ask for the in-game filter folder, never `WeGameFilters`.
