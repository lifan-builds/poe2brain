# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Live-priced upgrade DPS/EHP-per-Divine ranker and pure-math crafting/omen EV enricher.

Combines `pob4agents` build simulation outputs (DPS/EHP deltas, crafting hit probabilities)
with `poe2brain` multi-source live market pricing — zero PoB2 LuaJIT dependency.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.common import parse_unified_budget

if TYPE_CHECKING:
    from poe2brain.trade.economy import EconomyService
    from poe2brain.trade.economy_sources import _LeagueSnapshot


def compute_confidence_tries(
    hit_probability: float,
    step_cost_exalted: float | None = None,
) -> dict[str, Any]:
    """Compute exact geometric mean & 63%/80%/90% confidence-interval tries and Exalted costs."""
    p = float(hit_probability)
    if not math.isfinite(p) or p < 0.0:
        raise ValueError(f"hit_probability must be finite and >= 0, got {hit_probability!r}.")
    if p <= 0.0:
        return {
            "tries_mean": None,
            "tries_63": None,
            "tries_80": None,
            "tries_90": None,
            "cost_mean_ex": None,
            "cost_63_ex": None,
            "cost_80_ex": None,
            "cost_90_ex": None,
        }
    if p >= 1.0:
        t_mean = 1.0
        t63 = t80 = t90 = 1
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
        "cost_mean_ex": (
            round(step_cost_exalted * t_mean, 3) if step_cost_exalted is not None else None
        ),
        "cost_63_ex": round(step_cost_exalted * t63, 3) if step_cost_exalted is not None else None,
        "cost_80_ex": round(step_cost_exalted * t80, 3) if step_cost_exalted is not None else None,
        "cost_90_ex": round(step_cost_exalted * t90, 3) if step_cost_exalted is not None else None,
    }


def _to_div(exalted: float | None, div_ex: float | None) -> float | None:
    if exalted is None or div_ex is None or div_ex <= 0:
        return None
    return round(exalted / div_ex, 4)


def _quote_item_ex(
    economy: EconomyService,
    query: str,
    *,
    league: str,
    snap: _LeagueSnapshot,
    div_ex: float | None,
    category: str | None = None,
) -> tuple[float | None, str | None, str | None]:
    cleaned = query.strip()
    if not cleaned:
        return None, None, None
    low = cleaned.lower()
    if low in ("exalt", "exalted", "exalted orb"):
        return 1.0, "reference_unit", "Exalted Orb"
    if low in ("div", "divine", "divine orb") and div_ex is not None:
        return float(div_ex), "reference_rate", "Divine Orb"
    quote = economy.get_price(cleaned, league=league, category=category, snap=snap)
    if quote is None:
        return None, None, None
    return float(quote.exalted), quote.source, quote.name


def _resolve_explicit_price_ex(
    *,
    price_ex: float | None,
    price_div: float | None,
    div_ex: float | None,
) -> tuple[float | None, str | None]:
    if price_ex is not None:
        val = float(price_ex)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"price_ex must be non-negative finite, got {price_ex!r}.")
        return val, "explicit_ex"
    if price_div is not None:
        val = float(price_div)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"price_div must be non-negative finite, got {price_div!r}.")
        if div_ex is None or div_ex <= 0:
            raise ValueError("Divine Orb reference rate is unavailable to convert price_div.")
        return val * div_ex, "explicit_div"
    return None, None


def _iter_materials(
    raw_materials: Mapping[str, Any] | Sequence[Mapping[str, Any]],
) -> list[tuple[str, float, float | None, float | None]]:
    items: list[tuple[str, float, float | None, float | None]] = []
    if isinstance(raw_materials, Mapping):
        for name, qty in raw_materials.items():
            q_val = float(qty)
            if not math.isfinite(q_val) or q_val <= 0:
                raise ValueError(f"Material quantity for {name!r} must be positive, got {qty!r}.")
            items.append((str(name).strip(), q_val, None, None))
        return items
    for entry in raw_materials:
        name = str(entry.get("name") or entry.get("item") or "").strip()
        if not name:
            raise ValueError("Each material entry must include a non-empty `name`.")
        q_val = float(entry.get("qty", entry.get("quantity", 1.0)))
        if not math.isfinite(q_val) or q_val <= 0:
            raise ValueError(f"Material quantity for {name!r} must be positive, got {q_val!r}.")
        unit_ex = entry.get("unit_ex")
        unit_div = entry.get("unit_div")
        items.append(
            (
                name,
                q_val,
                float(unit_ex) if unit_ex is not None else None,
                float(unit_div) if unit_div is not None else None,
            )
        )
    return items


def evaluate_craft_plan(
    economy: EconomyService,
    plan: Mapping[str, Any],
    *,
    league: str = DEFAULT_LEAGUE,
    snap: _LeagueSnapshot | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Price a multi-step PoE2 crafting / omen plan with live economy quotes and exact EV/CI."""
    active_snap = snap or economy._ensure_snapshot(league, force_refresh=force_refresh)
    div_ex = active_snap.rates.divine_exalted
    missing_prices: list[str] = []

    base_item = str(plan.get("base_item") or "").strip() or None
    base_cost_ex, base_price_source = _resolve_explicit_price_ex(
        price_ex=plan.get("base_cost_ex"),
        price_div=plan.get("base_cost_div"),
        div_ex=div_ex,
    )
    if base_cost_ex is None and base_item is not None:
        base_cost_ex, base_price_source, _ = _quote_item_ex(
            economy, base_item, league=league, snap=active_snap, div_ex=div_ex
        )
        if base_cost_ex is None:
            missing_prices.append(base_item)

    raw_steps = plan.get("steps")
    if raw_steps is None and plan.get("materials") is not None:
        raw_steps = [
            {
                "name": str(plan.get("name") or "Craft step"),
                "materials": plan["materials"],
                "hit_probability": plan.get("hit_probability", 1.0),
                "expected_tries": plan.get("expected_tries"),
                "failure_resets_base": bool(plan.get("failure_resets_base", False)),
            }
        ]
    if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, (str, bytes)) or not raw_steps:
        raise ValueError("craft_plan must provide non-empty `steps` or `materials`.")

    evaluated_steps: list[dict[str, Any]] = []
    any_missing = base_item is not None and base_cost_ex is None
    total_mean_ex = float(base_cost_ex or 0.0)
    total_p63_ex = float(base_cost_ex or 0.0)
    total_p80_ex = float(base_cost_ex or 0.0)
    total_p90_ex = float(base_cost_ex or 0.0)

    for idx, step in enumerate(raw_steps, start=1):
        if not isinstance(step, Mapping):
            raise ValueError(f"craft_plan step #{idx} must be an object.")
        step_name = str(step.get("name") or f"Step {idx}").strip()
        raw_mats = step.get("materials")
        if not raw_mats:
            raise ValueError(f"craft_plan step {step_name!r} must include `materials`.")

        step_materials: list[dict[str, Any]] = []
        mat_cost_ex = 0.0
        step_missing = False
        for mat_name, qty, explicit_ex, explicit_div in _iter_materials(raw_mats):
            unit_ex, src = _resolve_explicit_price_ex(
                price_ex=explicit_ex, price_div=explicit_div, div_ex=div_ex
            )
            resolved_name = mat_name
            if unit_ex is None:
                unit_ex, src, quoted_name = _quote_item_ex(
                    economy, mat_name, league=league, snap=active_snap, div_ex=div_ex
                )
                if quoted_name:
                    resolved_name = quoted_name
            if unit_ex is None:
                step_missing = True
                any_missing = True
                if mat_name not in missing_prices:
                    missing_prices.append(mat_name)
                line_ex = None
            else:
                line_ex = round(unit_ex * qty, 3)
                mat_cost_ex += unit_ex * qty
            step_materials.append(
                {
                    "name": resolved_name,
                    "qty": qty,
                    "unit_ex": round(unit_ex, 3) if unit_ex is not None else None,
                    "unit_div": _to_div(unit_ex, div_ex),
                    "total_ex": line_ex,
                    "total_div": _to_div(line_ex, div_ex),
                    "source": src,
                }
            )

        resets_base = bool(step.get("failure_resets_base", False))
        extra_base_per_retry = float(base_cost_ex or 0.0) if resets_base else 0.0
        if resets_base and base_item is not None and base_cost_ex is None:
            step_missing = True
            any_missing = True

        attempt_cost_ex = None if step_missing else round(mat_cost_ex + extra_base_per_retry, 3)
        expected_tries_override = step.get("expected_tries")
        raw_prob = step.get("hit_probability")
        if expected_tries_override is not None:
            et = float(expected_tries_override)
            if not math.isfinite(et) or et <= 0:
                raise ValueError(f"expected_tries must be positive finite, got {et!r}.")
            eff_prob = min(1.0, 1.0 / et) if raw_prob is None else float(raw_prob)
            ci = compute_confidence_tries(eff_prob, attempt_cost_ex)
            ci["tries_mean"] = round(et, 3)
            ci["cost_mean_ex"] = (
                round(attempt_cost_ex * et, 3) if attempt_cost_ex is not None else None
            )
        else:
            eff_prob = 1.0 if raw_prob is None else float(raw_prob)
            ci = compute_confidence_tries(eff_prob, attempt_cost_ex)

        # Avoid double-counting the initial base when resets_base includes base_cost per attempt.
        base_credit = float(base_cost_ex or 0.0) if resets_base else 0.0
        step_mean_ex = (
            max(0.0, ci["cost_mean_ex"] - base_credit) if ci["cost_mean_ex"] is not None else None
        )
        step_p63_ex = (
            max(0.0, ci["cost_63_ex"] - base_credit) if ci["cost_63_ex"] is not None else None
        )
        step_p80_ex = (
            max(0.0, ci["cost_80_ex"] - base_credit) if ci["cost_80_ex"] is not None else None
        )
        step_p90_ex = (
            max(0.0, ci["cost_90_ex"] - base_credit) if ci["cost_90_ex"] is not None else None
        )

        if (
            step_mean_ex is None
            or step_p63_ex is None
            or step_p80_ex is None
            or step_p90_ex is None
        ):
            any_missing = True
        else:
            total_mean_ex += step_mean_ex
            total_p63_ex += step_p63_ex
            total_p80_ex += step_p80_ex
            total_p90_ex += step_p90_ex

        evaluated_steps.append(
            {
                "name": step_name,
                "hit_probability": round(eff_prob, 6),
                "failure_resets_base": resets_base,
                "materials": step_materials,
                "attempt_cost_ex": attempt_cost_ex,
                "attempt_cost_div": _to_div(attempt_cost_ex, div_ex),
                "tries_mean": ci["tries_mean"],
                "tries_63": ci["tries_63"],
                "tries_80": ci["tries_80"],
                "tries_90": ci["tries_90"],
                "expected_cost_ex": round(step_mean_ex, 3) if step_mean_ex is not None else None,
                "expected_cost_div": _to_div(step_mean_ex, div_ex),
                "cost_63_div": _to_div(step_p63_ex, div_ex),
                "cost_80_div": _to_div(step_p80_ex, div_ex),
                "cost_90_div": _to_div(step_p90_ex, div_ex),
            }
        )

    final_mean_ex = None if any_missing else round(total_mean_ex, 3)
    final_p63_ex = None if any_missing else round(total_p63_ex, 3)
    final_p80_ex = None if any_missing else round(total_p80_ex, 3)
    final_p90_ex = None if any_missing else round(total_p90_ex, 3)

    buy_ex, buy_source = _resolve_explicit_price_ex(
        price_ex=plan.get("buy_price_ex"),
        price_div=plan.get("buy_price_div"),
        div_ex=div_ex,
    )
    buy_query = str(plan.get("buy_item_query") or "").strip() or None
    if buy_ex is None and buy_query is not None:
        buy_ex, buy_source, _ = _quote_item_ex(
            economy, buy_query, league=league, snap=active_snap, div_ex=div_ex
        )
        if buy_ex is None and buy_query not in missing_prices:
            missing_prices.append(buy_query)

    buy_vs_craft: dict[str, Any] | None = None
    if buy_ex is not None or buy_query is not None:
        if buy_ex is None or final_mean_ex is None:
            buy_vs_craft = {
                "verdict": "unpriced",
                "buy_price_ex": round(buy_ex, 3) if buy_ex is not None else None,
                "buy_price_div": _to_div(buy_ex, div_ex),
                "buy_price_source": buy_source,
                "savings_ex": None,
                "savings_div": None,
                "savings_pct": None,
                "p80_beats_buy": None,
            }
        else:
            savings_ex = round(buy_ex - final_mean_ex, 3)
            savings_pct = round((savings_ex / buy_ex) * 100.0, 2) if buy_ex > 0 else None
            p80_beats_buy = final_p80_ex is not None and final_p80_ex <= buy_ex
            if savings_pct is not None and abs(savings_pct) <= 5.0:
                verdict = "tossup"
            elif savings_ex > 0:
                verdict = "craft_expected_cheaper"
            else:
                verdict = "buy_safer_or_cheaper"
            buy_vs_craft = {
                "verdict": verdict,
                "buy_price_ex": round(buy_ex, 3),
                "buy_price_div": _to_div(buy_ex, div_ex),
                "buy_price_source": buy_source,
                "savings_ex": savings_ex,
                "savings_div": _to_div(savings_ex, div_ex),
                "savings_pct": savings_pct,
                "p80_beats_buy": p80_beats_buy,
            }

    return {
        "name": str(plan.get("name") or base_item or "Craft Plan"),
        "base_item": base_item,
        "base_cost_ex": round(base_cost_ex, 3) if base_cost_ex is not None else None,
        "base_cost_div": _to_div(base_cost_ex, div_ex),
        "base_price_source": base_price_source,
        "steps": evaluated_steps,
        "total_mean_ex": final_mean_ex,
        "total_mean_div": _to_div(final_mean_ex, div_ex),
        "total_p63_ex": final_p63_ex,
        "total_p63_div": _to_div(final_p63_ex, div_ex),
        "total_p80_ex": final_p80_ex,
        "total_p80_div": _to_div(final_p80_ex, div_ex),
        "total_p90_ex": final_p90_ex,
        "total_p90_div": _to_div(final_p90_ex, div_ex),
        "missing_prices": missing_prices,
        "buy_vs_craft": buy_vs_craft,
    }


def evaluate_upgrades(
    economy: EconomyService,
    *,
    candidates: Sequence[Mapping[str, Any]] | None = None,
    craft_plan: Mapping[str, Any] | None = None,
    budget: str | float | int | None = None,
    dps_weight: float = 1.0,
    ehp_weight: float = 0.5,
    sort_by: Literal["composite", "dps_per_divine", "ehp_per_divine", "cost"] = "composite",
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Rank `pob4agents` upgrade candidates by live DPS/EHP-per-Divine and evaluate craft EV."""
    if not candidates and craft_plan is None:
        raise ValueError("Provide `candidates` and/or `craft_plan` to evaluate.")

    snap = economy._ensure_snapshot(league, force_refresh=force_refresh)
    rates = snap.rates
    div_ex = rates.divine_exalted
    freshness = economy.get_snapshot_freshness(league, snap=snap)

    budget_ex: float | None = None
    budget_div: float | None = None
    if budget is not None:
        parsed_budget = parse_unified_budget(budget)
        if parsed_budget is not None:
            amt, unit = parsed_budget
            if unit == "div":
                if div_ex is None or div_ex <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                budget_div = amt
                budget_ex = amt * float(div_ex)
            else:
                budget_ex = amt
                budget_div = _to_div(amt, div_ex)

    evaluated_craft = (
        evaluate_craft_plan(economy, craft_plan, league=league, snap=snap)
        if craft_plan is not None
        else None
    )

    evaluated_candidates: list[dict[str, Any]] = []
    for idx, cand in enumerate(candidates or (), start=1):
        if not isinstance(cand, Mapping):
            raise ValueError(f"Candidate #{idx} must be an object.")
        name = str(cand.get("name") or cand.get("item_query") or f"Upgrade {idx}").strip()
        slot = str(cand.get("slot")).strip() if cand.get("slot") else None

        dps_delta = float(cand["dps_delta"]) if cand.get("dps_delta") is not None else None
        dps_pct = float(cand["dps_delta_pct"]) if cand.get("dps_delta_pct") is not None else None
        ehp_delta = float(cand["ehp_delta"]) if cand.get("ehp_delta") is not None else None
        ehp_pct = float(cand["ehp_delta_pct"]) if cand.get("ehp_delta_pct") is not None else None

        buy_ex, buy_source = _resolve_explicit_price_ex(
            price_ex=cand.get("price_ex"),
            price_div=cand.get("price_div"),
            div_ex=div_ex,
        )
        item_query = str(cand.get("item_query") or "").strip() or None
        if buy_ex is None and item_query is not None:
            buy_ex, buy_source, _ = _quote_item_ex(
                economy,
                item_query,
                league=league,
                snap=snap,
                div_ex=div_ex,
                category=str(cand["category"]) if cand.get("category") else None,
            )

        inline_craft = (
            evaluate_craft_plan(economy, cand["craft_plan"], league=league, snap=snap)
            if isinstance(cand.get("craft_plan"), Mapping)
            else None
        )
        craft_mean_ex = inline_craft["total_mean_ex"] if inline_craft else None

        if buy_ex is not None and craft_mean_ex is not None:
            if craft_mean_ex < buy_ex:
                recommended = "craft"
                eff_ex = craft_mean_ex
            else:
                recommended = "buy"
                eff_ex = buy_ex
        elif buy_ex is not None:
            recommended = "buy_only"
            eff_ex = buy_ex
        elif craft_mean_ex is not None:
            recommended = "craft_only"
            eff_ex = craft_mean_ex
        else:
            recommended = "unpriced"
            eff_ex = None

        eff_div = _to_div(eff_ex, div_ex)
        denom_div = eff_div if (eff_div is not None and eff_div > 0) else None

        dps_per_div = (
            round(dps_delta / denom_div, 2)
            if (dps_delta is not None and denom_div is not None)
            else None
        )
        dps_pct_per_div = (
            round(dps_pct / denom_div, 3)
            if (dps_pct is not None and denom_div is not None)
            else None
        )
        ehp_per_div = (
            round(ehp_delta / denom_div, 2)
            if (ehp_delta is not None and denom_div is not None)
            else None
        )
        ehp_pct_per_div = (
            round(ehp_pct / denom_div, 3)
            if (ehp_pct is not None and denom_div is not None)
            else None
        )

        # Prefer % gains when supplied (scale-invariant across builds), else raw deltas / 1000.
        score: float | None = None
        if denom_div is not None:
            if dps_pct_per_div is not None or ehp_pct_per_div is not None:
                score = round(
                    dps_weight * (dps_pct_per_div or 0.0)
                    + ehp_weight * (ehp_pct_per_div or 0.0),
                    4,
                )
            elif dps_per_div is not None or ehp_per_div is not None:
                score = round(
                    dps_weight * ((dps_per_div or 0.0) / 1000.0)
                    + ehp_weight * ((ehp_per_div or 0.0) / 1000.0),
                    4,
                )

        within_budget = (
            (eff_ex <= budget_ex) if (budget_ex is not None and eff_ex is not None) else None
        )

        evaluated_candidates.append(
            {
                "name": name,
                "slot": slot,
                "dps_delta": dps_delta,
                "dps_delta_pct": dps_pct,
                "ehp_delta": ehp_delta,
                "ehp_delta_pct": ehp_pct,
                "buy_cost_ex": round(buy_ex, 3) if buy_ex is not None else None,
                "buy_cost_div": _to_div(buy_ex, div_ex),
                "buy_price_source": buy_source,
                "craft_ev_mean_ex": craft_mean_ex,
                "craft_ev_mean_div": inline_craft["total_mean_div"] if inline_craft else None,
                "craft_ev_p80_div": inline_craft["total_p80_div"] if inline_craft else None,
                "craft_ev_p90_div": inline_craft["total_p90_div"] if inline_craft else None,
                "craft_missing_prices": inline_craft["missing_prices"] if inline_craft else [],
                "recommended_acquisition": recommended,
                "effective_cost_ex": round(eff_ex, 3) if eff_ex is not None else None,
                "effective_cost_div": eff_div,
                "dps_per_divine": dps_per_div,
                "dps_pct_per_divine": dps_pct_per_div,
                "ehp_per_divine": ehp_per_div,
                "ehp_pct_per_divine": ehp_pct_per_div,
                "composite_value_score": score,
                "within_budget": within_budget,
            }
        )

    def _sort_key(row: dict[str, Any]) -> tuple[int, float]:
        if sort_by == "cost":
            val = row["effective_cost_ex"]
            return (0, float(val)) if val is not None else (1, float("inf"))
        if sort_by == "dps_per_divine":
            val = row["dps_per_divine"]
            if val is None:
                val = row["dps_pct_per_divine"]
            return (0, -float(val)) if val is not None else (1, float("inf"))
        if sort_by == "ehp_per_divine":
            val = row["ehp_per_divine"]
            if val is None:
                val = row["ehp_pct_per_divine"]
            return (0, -float(val)) if val is not None else (1, float("inf"))
        val = row["composite_value_score"]
        return (0, -float(val)) if val is not None else (1, float("inf"))

    evaluated_candidates.sort(key=_sort_key)
    for rank, row in enumerate(evaluated_candidates, start=1):
        row["rank"] = rank

    result: dict[str, Any] = {
        "league": league,
        "sort_by": sort_by,
        "reference_rates": {
            "exalted": 1.0,
            "chaos_exalted": rates.chaos_exalted,
            "divine_exalted": rates.divine_exalted,
        },
        "budget_ex": round(budget_ex, 3) if budget_ex is not None else None,
        "budget_div": budget_div,
        "candidate_count": len(evaluated_candidates),
        "candidates": evaluated_candidates,
        "craft_plan": evaluated_craft,
    }
    result.update(freshness)
    return result
