# Knowledge, meta & discovery

Check `poe2_status` for bundled SQLite readiness, patch version, realm (`international` / `cn`), and companion status (`Path-of-Agents/pob4agents`). Prefer `names_zh` on `cn` and `names_i18n` for `ru`, `ko`, and `ja`.

- Start with `poe2_search_knowledge(query=..., category=...)` across `gems`, `uniques`, `passives`, `keywords`, `base_items`, `augments`, `mechanics`, `mods`, `runeforges`, or `all`. Batch up to 12 `queries` or pass `source="wiki"` for a community extract (cite URL separately from synced data), or `patch_feed=true` with `since="YYYY-MM-DD"`.
- Use `poe2_meta_ladder` for the requested league and inspect `lv90_to_all_ratio` (`90+/All`) for Softcore Trade endgame climb velocity.
- Use `poe2_discover_combos(mode="combos")` for MIG M1–M5 multi-entity combo discovery or `mode="structural"` for structural SQLite detectors (always offline, deterministic, zero LuaJIT required).
- For regexes, tablets, or relics via CLI, use `poe2 wiki regex`, `poe2 wiki tablet`, and `poe2 wiki relic`.
