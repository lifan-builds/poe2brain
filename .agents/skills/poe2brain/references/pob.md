# Headless PoB2

Check `poe2 version --json` for PoB2 v0.26.0 (`3d6df1a6`) with additional base attack time for Bloodied Blade and Sand Scour. Local patches apply Umbral Well’s 1.0 effects and preserve all six charms through GGG export and reimport.

## Load and compare

1. Use direct `poe2_pob_audit(source=..., full=true)` for a code or URL. Use `poe2_pob_load` for explicit slot setup or a level override. Keep the player in `main`, the guide in `ref` and experiments in `candidate`. Confirm the damage skill from `skill_groups` and pass `skill_group`.
   Planner URLs from `d2core.com/poe2/planner?bd=<id>[&var=N]` (暗黑核) load like Maxroll planners. Read their guide sections and pinned/author comments with `poe2_pob_notes(url=...)` before loading; it never starts PoB2.
2. For off-ladder characters use `poe2_pob_import_local` or `poe2_pob_import_character`. On browser verification show `browser_url` and wait for pasted output. Resolve local conflicts with `poe2 pob import-local --reload source` or `--reload keep`. Check Warband choices after importing a passive URL.
3. Compare slots or pasted guide text with `poe2_pob_compare`. For two slots read `swap_safety.refund_now` for current-level gold and check target Spirit and missing attributes. Check ambiguous matches and `target_checklist`. Keep adoption by league separate from measured gains.

## Audit before optimizing

- Compare raw and sustainable Pinnacle stats. Report stripped flags. Read `defense_layers` for avoidance, mitigation and recovery. Always inspect `sheet_dps_unreliable` and `unmodeled_combo_factors`: PoB2 leaves merged-fragment shotgunning (`Merging`), `more rapidly` DoT acceleration, resource/heat-consumed `more` scaling, and ground weapon-damage inheritance unmodeled, so real combo DPS can differ substantially from reported sheet DPS. Keep `EffectiveDPS` faithful to upstream PoB2, never discard or rank a `sheet_dps_unreliable` build by single-skill `FullDPS` alone, inspect existing Weapon Set capacity with `poe2_pob_tree(mode="weapon-set")`, and compare proposed single-weapon locked dual Set I / II passive splits via `poe2_pob_tree(mode="weapon-set", targets=["ws1:<ids>", "ws2:<ids>", "sg1:1", "sg2:2"])` (mirrors `Weapon 1` onto `<Slot name="Weapon 1 Swap" itemId="1"/>`) for 2-skill main + ground/setup rotations. At level 60+ check 75% elemental resists, Spirit and life/ES before damage. Inspect each weapon set separately, including Set 3. Missing pools stay null.
- Also read the 1.0 blindspot codes in `unmodeled_mechanics`: `unmodeled_missing_1_0_unique_mods` (a 0-mod unique sets `sheet_dps_unreliable`), `pob2_self_blind_effect_unmodeled`, `unmodeled_shotgun_multi_hit`, the named-combo codes, and `CRITICAL` `gem_studded_weapon_swap_imbalance`. For a one-off check that leaves every saved slot untouched, run `poe2 pob eval-xml <xml_path_or_code> --audit --json`.
- Pass pasted logs to `poe2_pob_hc_audit(client_log=..., death_recap=...)`. Add `character_name` when the user gives their character name: PoE2 1.0 logs their own death as `<name> has been slain.`, which otherwise stays uncounted because party members log the same line. Use `poe2_pob_calc_breakdown` to trace a stat. For boss or map checks use `poe2 pob boss-check` or `poe2 pob map-check` and retain unknowns.
- Try `poe2_pob_fix_gaps`, `poe2_pob_optimize_runes` and `poe2_pob_spirit` before shopping. Test compatibility with `poe2_pob_supports(check_support="Rapid Attacks I", check_only=true)`. Use `swaps=["Pierce I=Rapid Casting II"]` for one or two clear and Pinnacle trials. Single-target DPS does not measure clear speed. Set realistic stack counts before comparing support DPS.
- For paths use `poe2_pob_tree(class_region="Ranger", reachable_within=3)` and pass a returned ID or exact name to `path_to`. Read `path_node_ids` and `point_cost`. Check `poe2_pob_suggest_nodes` and `poe2_pob_radius_jewels` for alternatives.
- Preview with `poe2_pob_what_if(apply=false)` or `poe2_pob_eval_item`. Report Item Fit, DPS, EHP and Spirit changes. Use `poe2_pob_stat_weights` to inform the search. Verify gains with `poe2_pob_verify` or isolate contributions with `poe2_pob_ablate`.

## Save and teach

Use `poe2_pob_stats` to inspect specs and item sets, `poe2_pob_undo` for checkpoints and `poe2_pob_redo` for history. Export with `poe2_pob_export` using `fmt="leveling_order"` for paths, `ggg_build_pack` for milestones or `learning_html` for an interactive guide.
