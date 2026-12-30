# poe.ninja builds

Check `poe2_ninja_snapshots` for freshness in the requested league. Default to **Softcore Trade** (`sc_trade`) and keep HC and SSF strictly separate (do not apply SSF unique-count penalties to SC Trade `league_start` unless `ssf_viable_first=true`). Use `poe2_ninja_search` with the matching preset: Lv 90+ builds flagged `sheet_dps_unreliable` are exempted from naive sheet-DPS drops so unmodeled multi-skill combos are preserved. Check `lv90_to_all_ratio` (`90+/All` ladder climb ratio) alongside overall share to surface late-blooming endgame climbers over campaign-only popularity traps.

Fetch a candidate with `poe2_ninja_character(account_or_url=...)`. Use `probe_timeline=true` for progression milestones. Hand the resulting PoB2 code to `Path-of-Agents/pob4agents` for full LuaJIT DPS/EHP calculation, tree/gear audits, or what-if diffs.
