# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Crafting odds and omens. Keep imports stdlib-only for the fast CLI path."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from poe2brain.crafting.planner import CraftingPlanner


def compute_confidence_tries(
    hit_probability: float,
    step_cost_exalted: float | None = None,
) -> dict[str, Any]:
    """Compute Craft-of-Exile exact mean & 63%/80%/90% confidence-interval tries and costs."""
    p = float(hit_probability)
    if p <= 0.0:
        return {
            "tries_mean": None,
            "tries_63": None,
            "tries_80": None,
            "tries_90": None,
            "cost_63_ex": None,
            "cost_80_ex": None,
            "cost_90_ex": None,
        }
    if p >= 1.0:
        t63 = t80 = t90 = 1
        t_mean = 1.0
    else:
        log_q = math.log1p(-p)
        t_mean = round(1.0 / p, 3)
        t63 = max(1, int(math.ceil(math.log(1.0 - 0.63212) / log_q)))
        t80 = max(1, int(math.ceil(math.log(0.20) / log_q)))
        t90 = max(1, int(math.ceil(math.log(0.10) / log_q)))

    return {
        "tries_mean": t_mean,
        "tries_63": t63,
        "tries_80": t80,
        "tries_90": t90,
        "cost_63_ex": round(step_cost_exalted * t63, 3) if step_cost_exalted is not None else None,
        "cost_80_ex": round(step_cost_exalted * t80, 3) if step_cost_exalted is not None else None,
        "cost_90_ex": round(step_cost_exalted * t90, 3) if step_cost_exalted is not None else None,
    }


def simulate_odds_trials(
    hit_probability: float,
    step_cost_exalted: float | None,
    n_trials: int,
    *,
    seed: int = 42,
) -> dict[str, Any]:
    """Seeded deterministic Monte Carlo emulator for single-step hit tries and costs."""
    if n_trials < 1:
        raise ValueError(f"simulate trial count must be >= 1, got {n_trials}")
    p = float(hit_probability)
    if p <= 0.0:
        return {
            "sim_trials": n_trials,
            "sim_mean_tries": None,
            "sim_p50_tries": None,
            "sim_p80_tries": None,
            "sim_p90_tries": None,
            "sim_mean_cost_ex": None,
            "sim_p80_cost_ex": None,
        }
    if p >= 1.0:
        c1 = round(step_cost_exalted, 3) if step_cost_exalted is not None else None
        return {
            "sim_trials": n_trials,
            "sim_mean_tries": 1.0,
            "sim_p50_tries": 1,
            "sim_p80_tries": 1,
            "sim_p90_tries": 1,
            "sim_mean_cost_ex": c1,
            "sim_p80_cost_ex": c1,
        }

    from poe2brain.crafting._linalg import native_simulate_odds_trials

    native_res = native_simulate_odds_trials(p, n_trials, seed)
    if native_res is not None:
        mean_tries_raw, p50, p80, p90 = native_res
        return {
            "sim_trials": n_trials,
            "sim_mean_tries": round(mean_tries_raw, 3),
            "sim_p50_tries": p50,
            "sim_p80_tries": p80,
            "sim_p90_tries": p90,
            "sim_mean_cost_ex": (
                round(step_cost_exalted * mean_tries_raw, 3)
                if step_cost_exalted is not None
                else None
            ),
            "sim_p80_cost_ex": (
                round(step_cost_exalted * p80, 3) if step_cost_exalted is not None else None
            ),
        }

    rng = random.Random(seed)
    log_q = math.log1p(-p)
    samples: list[int] = []
    total_tries = 0
    for _ in range(n_trials):
        u = rng.random()
        if u < 1e-15:
            u = 1e-15
        tries = 1 + int(math.floor(math.log(u) / log_q))
        samples.append(tries)
        total_tries += tries

    samples.sort()

    def _q(prob: float) -> int:
        idx = min(n_trials - 1, max(0, int(math.ceil(prob * n_trials)) - 1))
        return samples[idx]

    mean_tries_raw = total_tries / n_trials
    p50 = _q(0.50)
    p80 = _q(0.80)
    p90 = _q(0.90)
    return {
        "sim_trials": n_trials,
        "sim_mean_tries": round(mean_tries_raw, 3),
        "sim_p50_tries": p50,
        "sim_p80_tries": p80,
        "sim_p90_tries": p90,
        "sim_mean_cost_ex": (
            round(step_cost_exalted * mean_tries_raw, 3)
            if step_cost_exalted is not None
            else None
        ),
        "sim_p80_cost_ex": (
            round(step_cost_exalted * p80, 3) if step_cost_exalted is not None else None
        ),
    }


SideStats = tuple[float, float, float, float]


def single_draw_hit_prob(
    rows: Iterable[tuple[str, int, bool]], *, side_split: bool = False
) -> float:
    """Hit chance of one weighted draw over `(affix_side, weight, is_hit)` rows.

    With `side_split`, the game first picks prefix vs suffix 50/50, then a mod on that side.
    """
    w_all = h_all = w_p = h_p = w_s = h_s = 0
    for side, w, is_hit in rows:
        if w <= 0:
            continue
        w_all += w
        h_all += w if is_hit else 0
        if side == "prefix":
            w_p += w
            h_p += w if is_hit else 0
        elif side == "suffix":
            w_s += w
            h_s += w if is_hit else 0
    if not side_split:
        return h_all / w_all if w_all > 0 else 0.0
    if w_p > 0 and w_s > 0:
        return 0.5 * (h_p / w_p) + 0.5 * (h_s / w_s)
    if w_p > 0:
        return h_p / w_p
    if w_s > 0:
        return h_s / w_s
    return 0.0


def three_choice_unveil_prob(rows: Iterable[tuple[int, bool]]) -> float:
    """Exact chance that >=1 of 3 without-replacement draws over `(weight, is_hit)` rows hits."""
    total_w = 0
    hit_w = 0
    n_miss = 0
    miss_counts: dict[int, int] = {}
    for w, is_hit in rows:
        if w <= 0:
            continue
        total_w += w
        if is_hit:
            hit_w += w
        else:
            n_miss += 1
            miss_counts[w] = miss_counts.get(w, 0) + 1
    if total_w <= 0 or hit_w <= 0:
        return 0.0
    if n_miss < 3:
        return 1.0

    miss_w_sum = total_w - hit_w
    weight_counts = list(miss_counts.items())
    p_all_three_miss = 0.0
    for i, (wi, ci) in enumerate(weight_counts):
        rem1 = total_w - wi
        if rem1 <= 0:
            continue
        p1 = (ci * wi) / total_w
        inner = 0.0
        if ci >= 2:
            rem2 = rem1 - wi
            rem_miss_w = miss_w_sum - 2 * wi
            if rem2 > 0 and rem_miss_w > 0:
                inner += (((ci - 1) * wi) / rem1) * (rem_miss_w / rem2)
        for j, (wj, cj) in enumerate(weight_counts):
            if i == j:
                continue
            rem2 = rem1 - wj
            rem_miss_w = miss_w_sum - wi - wj
            if rem2 > 0 and rem_miss_w > 0:
                inner += ((cj * wj) / rem1) * (rem_miss_w / rem2)
        p_all_three_miss += p1 * inner
    return max(0.0, min(1.0, 1.0 - p_all_three_miss))


def family_side_stats(rows: Iterable[tuple[str, int, bool]]) -> SideStats:
    """Aggregate `(family_id, weight, is_hit)` rows into one affix side's draw statistics.

    Returns total weight, miss weight, and the size-biased expected total/miss weight a miss
    removes from the pool (drawing a mod blocks its whole family).
    """
    f_tot: dict[str, int] = {}
    f_hit: dict[str, int] = {}
    for fam, w, is_hit in rows:
        if w <= 0:
            continue
        f_tot[fam] = f_tot.get(fam, 0) + w
        if is_hit:
            f_hit[fam] = f_hit.get(fam, 0) + w
    w_sum = float(sum(f_tot.values()))
    m_sum = float(sum(f_tot[f] - f_hit.get(f, 0) for f in f_tot))
    if m_sum <= 0.0:
        return w_sum, 0.0, 0.0, 0.0
    e_w_rem = sum((f_tot[f] - f_hit.get(f, 0)) * f_tot[f] for f in f_tot) / m_sum
    e_m_rem = sum((f_tot[f] - f_hit.get(f, 0)) ** 2 for f in f_tot) / m_sum
    return w_sum, m_sum, e_w_rem, e_m_rem


def multi_draw_hit_prob(
    prefix: SideStats,
    suffix: SideStats,
    max_p: int,
    max_s: int,
    n_mods: int,
    *,
    side_split: bool = False,
) -> float:
    """Chance that a fresh `n_mods`-mod roll (e.g. Orb of Alchemy) contains >=1 hit.

    Tracks the all-miss probability over (prefixes used, suffixes used), respecting side caps.
    """
    w_p, m_p, ew_p, em_p = prefix
    w_s, m_s, ew_s, em_s = suffix
    dp: dict[tuple[int, int], float] = {(0, 0): 1.0}
    for _ in range(min(n_mods, max_p + max_s)):
        nxt: dict[tuple[int, int], float] = {}
        for (pu, su), p_miss in dp.items():
            if p_miss <= 0.0:
                continue
            rem_wp = max(0.0, w_p - pu * ew_p) if pu < max_p else 0.0
            rem_mp = max(0.0, min(rem_wp, m_p - pu * em_p)) if pu < max_p else 0.0
            rem_ws = max(0.0, w_s - su * ew_s) if su < max_s else 0.0
            rem_ms = max(0.0, min(rem_ws, m_s - su * em_s)) if su < max_s else 0.0
            denom = rem_wp + rem_ws
            if denom <= 0.0:
                nxt[(pu, su)] = nxt.get((pu, su), 0.0) + p_miss
                continue
            if side_split and rem_wp > 0.0 and rem_ws > 0.0:
                p_take_p, p_take_s = 0.5 * rem_mp / rem_wp, 0.5 * rem_ms / rem_ws
            else:
                p_take_p, p_take_s = rem_mp / denom, rem_ms / denom
            if rem_mp > 0.0:
                nxt[(pu + 1, su)] = nxt.get((pu + 1, su), 0.0) + p_miss * p_take_p
            if rem_ms > 0.0:
                nxt[(pu, su + 1)] = nxt.get((pu, su + 1), 0.0) + p_miss * p_take_s
        dp = nxt
    return max(0.0, min(1.0, 1.0 - sum(dp.values())))


def execute_craft_odds(
    *,
    get_planner: Callable[[], CraftingPlanner],
    base: str,
    league: str,
    ilvl: int = 82,
    lever: str | None = None,
    target: list[str] | str | None = None,
    omen: list[str] | str | None = None,
    block: list[str] | str | None = None,
    side_split: bool = False,
    simulate: int | None = None,
    sim_seed: int = 42,
    item_text: str | None = None,
    protect_existing_targets: bool = True,
    offline_prices: bool = False,
) -> dict[str, Any]:
    from poe2brain.cli._fast_common import _build_block_summary
    from poe2brain.config import GameRealm, get_game_realm
    from poe2brain.crafting.mechanics import OperatorKind
    from poe2brain.models.common import coerce_str_list
    from poe2brain.trade.price_snapshot import resolve_crafting_prices

    if simulate is not None and simulate < 1:
        raise ValueError(f"--simulate must be >= 1, got {simulate}")

    planner = get_planner()
    engine = planner.engine
    omens = coerce_str_list(omen)
    targets = coerce_str_list(target)
    blocks = coerce_str_list(block)

    # Validate lever & omens upfront so RemovedLeverError surfaces immediately
    lv_entry = engine.resolve_lever(lever) if lever else None
    omen_entries = [engine.resolve_lever(om) for om in omens]
    base_entry = engine.resolve_base(base)

    prices, pricing = resolve_crafting_prices(league, offline_only=offline_prices)
    quote_league = None if get_game_realm() == GameRealm.CN else league

    if item_text:
        from poe2brain.trade.item_parser import parse_clipboard_item

        parsed_item = parse_clipboard_item(item_text)
        state = engine.parse_state_from_item(parsed_item)
    else:
        state = engine.synthetic_start_state(base_entry, ilvl, lv_entry, omen_entries, targets)

    blocked_groups: list[str] = []
    blocked_fams: frozenset[str] = frozenset()
    if blocks:
        blocked_groups, blocked_fams = engine.resolve_blocked_families(
            base_entry.poe2db_slug, blocks, state.ilvl
        )
    eval_state = state.clone()
    if blocked_fams:
        eval_state.extra_blocked_families = eval_state.extra_blocked_families | blocked_fams

    if not targets:
        if lv_entry is not None and lv_entry.forced_mods:
            forced = engine._lookup_forced_mod_entry(base_entry, lv_entry)
            if forced is not None:
                targets = [forced.mod_id]
        if not targets:
            pool_name = (
                "desecrated"
                if lv_entry is not None and (
                    lv_entry.category == "bone"
                    or any(
                        b in lv_entry.name for b in ("Jawbone", "Rib", "Collarbone", "Cranium")
                    )
                )
                else "normal"
            )
            t1_mods = [
                m
                for m in engine.get_mod_tiers(base_entry.poe2db_slug, pool_name)
                if m.display_tier == 1 and m.required_level <= ilvl and m.weight > 0
            ][:6]
            if t1_mods:
                evals = []
                unblocked_evals = []
                for m in t1_mods:
                    step_evals = planner.evaluate_step(
                        base_entry.name,
                        ilvl,
                        [m.mod_id],
                        starting_state=eval_state,
                        lever=lever,
                        omens=omens or None,
                        currency_prices_ex=prices,
                        use_fallback_prices=True,
                        protect_existing_targets=protect_existing_targets,
                        side_split=side_split,
                        simulate=simulate,
                        sim_seed=sim_seed,
                    )
                    if step_evals:
                        raw_note = step_evals[0].notes or ""
                        note_str = (
                            f"{m.stat_text} (T1, ilvl {m.required_level}); {raw_note}"
                        ).strip("; ")
                        ev = step_evals[0].model_copy(update={"notes": note_str})
                        evals.append(ev)
                    if blocked_fams and not unblocked_evals:
                        unb = planner.evaluate_step(
                            base_entry.name,
                            ilvl,
                            [m.mod_id],
                            starting_state=state,
                            lever=lever,
                            omens=omens or None,
                            currency_prices_ex=prices,
                            use_fallback_prices=True,
                            protect_existing_targets=protect_existing_targets,
                            side_split=side_split,
                        )
                        if unb:
                            unblocked_evals.append(unb[0].model_dump(mode="json"))
                eval_dicts = [e.model_dump(mode="json") for e in evals]
                primary = eval_dicts[0] if eval_dicts else {}
                block_meta = _build_block_summary(
                    blocked_groups=blocked_groups,
                    eval_dicts=eval_dicts,
                    unblocked_eval_dicts=unblocked_evals or None,
                )
                return {
                    **primary,
                    "base_type": base_entry.name,
                    "ilvl": ilvl,
                    "league": quote_league,
                    **pricing,
                    "assumed_rarity": state.rarity.value,
                    "side_split": side_split,
                    **block_meta,
                    "evaluations": eval_dicts,
                }

    if (
        lv_entry is not None
        and (spec := engine.kernel.operator_for(lv_entry)) is not None
        and spec.kind == OperatorKind.FRACTURE
        and targets
        and not item_text
        and len(state.mods) >= spec.rule.min_mods
    ):
        sp0 = engine.resolve_target(base_entry.poe2db_slug, targets[0], ilvl)
        res_f = engine.evaluate_action(
            eval_state, set(sp0.matching_mod_ids), lv_entry.name, omens or None
        )
        from poe2brain.crafting.planner import PriceBook
        from poe2brain.models.crafting import CraftActionEval

        pb = PriceBook.build(prices, use_fallback_prices=True)
        cost_f = pb.action_cost(res_f.lever, res_f.omens)
        exp_att = (1.0 / res_f.hit_probability) if res_f.hit_probability > 0 else None
        ci_f = compute_confidence_tries(res_f.hit_probability, cost_f)
        sim_f = (
            simulate_odds_trials(res_f.hit_probability, cost_f, simulate, seed=sim_seed)
            if simulate is not None
            else {}
        )
        ev_obj = CraftActionEval(
            lever_id=res_f.lever.lever_id,
            action_label=res_f.lever.name,
            step_cost_exalted=round(cost_f, 4) if cost_f is not None else None,
            hit_probability=round(res_f.hit_probability, 6),
            expected_attempts_to_hit=round(exp_att, 3) if exp_att else None,
            expected_cost_to_hit_exalted=(
                round(cost_f * exp_att, 3) if (cost_f is not None and exp_att) else None
            ),
            **ci_f,
            **sim_f,
            eligible_pool_weight=res_f.eligible_pool_weight,
            target_weight=res_f.target_weight,
            notes=res_f.notes,
        )
        dumped = ev_obj.model_dump(mode="json")
        block_meta = _build_block_summary(
            blocked_groups=blocked_groups,
            eval_dicts=[dumped],
            unblocked_eval_dicts=[dumped] if blocked_fams else None,
        )
        return {
            **dumped,
            "base_type": base_entry.name,
            "ilvl": ilvl,
            "league": quote_league,
            **pricing,
            "assumed_rarity": state.rarity.value,
            "side_split": side_split,
            **block_meta,
            "evaluations": [dumped],
        }

    unblocked_eval_dicts: list[dict[str, Any]] | None = None
    if blocked_fams:
        unb_evals = planner.evaluate_step(
            base_entry.name,
            ilvl,
            targets,
            starting_state=state,
            lever=lever,
            omens=omens or None,
            currency_prices_ex=prices,
            use_fallback_prices=True,
            protect_existing_targets=protect_existing_targets,
            side_split=side_split,
        )
        unblocked_eval_dicts = [e.model_dump(mode="json") for e in unb_evals]

    evals = planner.evaluate_step(
        base_entry.name,
        ilvl,
        targets,
        starting_state=eval_state,
        lever=lever,
        omens=omens or None,
        currency_prices_ex=prices,
        use_fallback_prices=True,
        protect_existing_targets=protect_existing_targets,
        side_split=side_split,
        simulate=simulate,
        sim_seed=sim_seed,
    )
    eval_dicts = [e.model_dump(mode="json") for e in evals]
    primary = eval_dicts[0] if eval_dicts else {}
    block_meta = _build_block_summary(
        blocked_groups=blocked_groups,
        eval_dicts=eval_dicts,
        unblocked_eval_dicts=unblocked_eval_dicts,
    )
    return {
        **primary,
        "base_type": base_entry.name,
        "ilvl": ilvl,
        "league": quote_league,
        **pricing,
        "assumed_rarity": state.rarity.value,
        "protect_existing_targets": protect_existing_targets,
        "side_split": side_split,
        **block_meta,
        "targets": targets,
        "evaluations": eval_dicts,
    }


def execute_craft_omens(
    *,
    league: str,
    offline_prices: bool = False,
    include_legacy: bool = True,
) -> dict[str, Any]:
    from poe2brain.config import GameRealm, get_game_realm
    from poe2brain.crafting.auto_target import list_crafting_omens

    report = list_crafting_omens(
        league=league,
        offline_prices=offline_prices,
        include_legacy=include_legacy,
    )
    out = report.model_dump(mode="json")
    if get_game_realm() == GameRealm.CN:
        out["league"] = None
    return out
