# Headless PoB2 workflows

Use `poe2_pob_*` or `poe2 pob` for DPS, EHP, Spirit, resistances, passive paths and swap results. Keep uncalculated values null.

## Load a build

Keep the player in `main`, the guide in `ref` and experiments in `candidate`. Use `poe2_pob_what_if` for previews and `poe2_pob_undo` or `poe2_pob_redo` for per-slot history.

- Check `poe2 version --json` for PoB2 `c5f803d8` with Guard, Flask Guard, 1.0 Decay and Prospero's Blade. Local patches fix the Bone Shrapnel/Frozen Spite crash, apply Umbral Well's 1.0 effects and preserve all six charms through GGG export and reimport.
- Load share codes, XML, GGG builds and supported guide URLs with `poe2 pob load`. Offline GGG/PoE2DB passive tree URL imports preserve Warband choices for `Lessons in War`. Legacy `0_5` share codes support read-only migration.
- For off-ladder 404s use `import_local` or `import_character`. On `BrowserVerificationRequired`, show `browser_url` and wait for pasted output. Request a full export if `unresolved_equipment_slots` is non-empty.

## Audit before changing gear

1. Use `poe2_pob_audit(full=True)` or `poe2 pob audit --full --json`. Pass `skill_group` when known. Compare `raw_stats` and `sustainable_pinnacle_stats`. Report major `stripped_flags`, `patchOverlay`, `unmodeled_mechanics`, `import_warnings`, unselected quest rewards, Vaal limb risks and negative Life Regen.
2. Read `defense_layers` to separate Avoidance (evade and block), Mitigation (resistances and Max Hits) and Recovery (regen, ES recharge and active charms). Look for resistance inversion combined with ignored resistances, Oracle `Forced Outcome` and Duelist or Shadow red text. Check Stealth, Valour, Stance, Traps, Runic Ward and Shadowcloak against `poe2_explain_mechanic` and the audit.
3. For Hardcore, pass pasted `Client.txt` text to `poe2_pob_hc_audit(client_log=..., death_recap=...)` or run `poe2 pob hc-audit --client-log PATH --death-recap TEXT --json`. The CLI reads the file once. Check `session_summary` for elapsed time, zones and deaths. Optional Death Recap text adds details to the latest death and recommendations in `death_recap_analysis`.
4. Review `spirit_reservations` and each weapon set pool. Run `poe2 pob spirit --weapon-set 3 --json` for Weapon Set 3. A null budget or `N/A` means PoB2 did not calculate that pool.

## Find passives and plan upgrades

- Use `poe2_explain_mechanic` for PoE2 1.0.0.2 (97+ cards, 0 conflicts). Coverage includes all keystones, Warband choices and Conquerors factions, castles and troops.
- Check a support by exact name or ID with `poe2_pob_supports(check_support="Rapid Attacks I")` or `poe2 pob supports --check-support "Rapid Attacks I" --json`. Read `support_check.status` and `failed_requirement` for incompatibilities.
- Call `poe2_pob_tree(class_region="Ranger", reachable_within=3)` or `poe2 pob tree --class-region Ranger --reachable-within 3 --json`. This lists unallocated passives in the Ranger Voronoi region within three steps of the active allocation. Use `top_n` or `--top` to control the list size.
- Supply a returned ID or exact name as `path_to` or `--path-to`. Use IDs for duplicate names. Read `path_node_ids` in allocation order and `point_cost` for the cost. Without a distance filter, an owned node returns an empty path and zero cost, and an unreachable node returns null for both. Use `--mode steiner --targets` for multiple targets.
- Try `fix_gaps`, `optimize_runes`, `spirit` and `tree` before `stat_weights`, `find_upgrades` or `plan_upgrades`. Check synced rules for Forgemarks, Bloodmarks and Potent Liquid Contempt before pricing a craft.
- Preview EN or zh-CN item text with `poe2_pob_eval_item` or `poe2 pob eval-item`. Slots include `Charm 4` through `Charm 6` and `Weapon 1 Set 3`. Report Item Fit (`item_fit.verdict`, `primary_driver`, mod tiers and roll ranges) alongside DPS, EHP and Spirit changes.
- Compare guide coverage with `poe2_pob_compare(target_checklist=True)` (`--target-checklist`). Check changes with `verify` or `ablate`. For Day 0 (`blind=True`), keep `Power_SC`, `Adoption_SC`, `Adoption_HC` and `Adoption_HCSSF` separate.
- Export five leveling milestones with `poe2_pob_export(fmt="ggg_build_pack")` (`--format ggg_build_pack`). Use `poe2_pob_export(fmt="learning_html")` or `poe2 pob export --format learning_html --out guide.html` for a self-contained interactive guide to skills, gear, defenses and leveling.
