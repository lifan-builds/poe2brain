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


def _to_hours(divines: float | None, div_per_hour: float | None) -> float | None:
    if divines is None or div_per_hour is None or div_per_hour <= 0:
        return None
    return round(divines / div_per_hour, 2)


def is_pob2_craft_plan(payload: Mapping[str, Any]) -> bool:
    """Return True if `payload` matches `pob2 craft plan --json` or `craft plan-v2 --json`."""
    if not isinstance(payload, Mapping):
        return False
    if isinstance(payload.get("policySteps"), Sequence) and not isinstance(
        payload.get("policySteps"), (str, bytes)
    ):
        return True
    if payload.get("engine") == "ssp_v2" and isinstance(payload.get("routes"), Sequence):
        return True
    return False


def is_pob2_shopping_list(payload: Mapping[str, Any]) -> bool:
    """Return True if `payload` matches `pob2 trade shopping-list --json`."""
    if not isinstance(payload, Mapping):
        return False
    items = payload.get("items")
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return False
    if payload.get("tier") == "L0" or isinstance(payload.get("consumables"), Sequence):
        return True
    return any(isinstance(entry, Mapping) and "queryKind" in entry for entry in items)


def _resolve_farming_benchmark(
    economy: EconomyService,
    *,
    league: str,
    div_ex: float | None,
    farming_stage: Literal["day1", "early", "mid", "endgame"] = "mid",
    farming_div_per_hour: float | None = None,
) -> dict[str, Any] | None:
    if farming_div_per_hour is not None:
        rate = float(farming_div_per_hour)
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(
                "farming_div_per_hour must be a positive finite number, "
                f"got {farming_div_per_hour!r}."
            )
        return {
            "stage": farming_stage,
            "strategy_id": "custom",
            "strategy_name": "Custom farming rate",
            "estimated_div_per_hour": round(rate, 2),
            "estimated_ex_per_hour": round(rate * div_ex, 1) if div_ex else None,
            "source": "explicit_override",
        }

    from poe2brain.trade.farming import recommend_farming_strategies

    norm_stage = farming_stage.strip().lower()
    if norm_stage not in ("day1", "early", "mid", "endgame"):
        raise ValueError(
            f"Unsupported farming_stage {farming_stage!r}; expected day1|early|mid|endgame."
        )
    farm_report = recommend_farming_strategies(
        economy,
        league=league,
        stage=norm_stage,  # type: ignore[arg-type]
        force_refresh=False,
    )
    strategies = farm_report.get("strategies") or []
    if not strategies:
        return None
    top = strategies[0]
    return {
        "stage": norm_stage,
        "strategy_id": top["id"],
        "strategy_name": top["name"],
        "estimated_div_per_hour": top["estimated_div_per_hour"],
        "estimated_ex_per_hour": top["estimated_ex_per_hour"],
        "source": "poe2_farming_strategy",
    }


def _normalize_pob2_craft_plan(
    plan: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Translate `pob2 craft plan --json` (v1 or ssp_v2) into `evaluate_craft_plan` format."""
    is_v2 = plan.get("engine") == "ssp_v2" and isinstance(plan.get("routes"), Sequence)
    selected_route: Mapping[str, Any] = plan
    route_profile_id: str | None = None
    if is_v2:
        routes = [r for r in (plan.get("routes") or ()) if isinstance(r, Mapping)]
        if not routes:
            raise ValueError("pob2 craft plan-v2 payload contains no craft routes.")
        rec_profile = str(plan.get("recommendedProfile") or "").strip()
        selected_route = next(
            (r for r in routes if str(r.get("profileId") or "") == rec_profile),
            routes[0],
        )
        route_profile_id = str(selected_route.get("profileId") or "") or None

    base_type = str(plan.get("baseType") or "").strip() or None
    ilvl = plan.get("ilvl")
    raw_targets = plan.get("targets") or plan.get("mustHaveTargets") or []
    targets = [str(t).strip() for t in raw_targets if str(t).strip()]
    plan_title = (
        f"{base_type} (ilvl {ilvl})"
        if (base_type and ilvl is not None)
        else (base_type or "pob2 Craft Plan")
    )
    if targets:
        plan_title = f"{plan_title}: {targets[0]}"

    raw_policy = selected_route.get("policySteps")
    if (
        not isinstance(raw_policy, Sequence)
        or isinstance(raw_policy, (str, bytes))
        or not raw_policy
    ):
        raise ValueError("pob2 craft plan payload contains no `policySteps`.")

    base_cost_ex: float | None = None
    buy_price_ex: float | None = (
        float(plan["buyPriceEx"])
        if isinstance(plan.get("buyPriceEx"), (int, float))
        and not isinstance(plan.get("buyPriceEx"), bool)
        else None
    )
    raw_bvc = plan.get("buyVsCraft")
    if isinstance(raw_bvc, Mapping):
        for opt in raw_bvc.get("options") or ():
            if not isinstance(opt, Mapping):
                continue
            strat = str(opt.get("strategy") or "")
            if strat == "craft_from_normal" and isinstance(opt.get("baseCostEx"), (int, float)):
                base_cost_ex = float(opt["baseCostEx"])
            elif (
                strat == "buy_finished"
                and buy_price_ex is None
                and isinstance(opt.get("totalExpectedEx"), (int, float))
            ):
                buy_price_ex = float(opt["totalExpectedEx"])

    norm_steps: list[dict[str, Any]] = []
    for idx, step in enumerate(raw_policy, start=1):
        if not isinstance(step, Mapping):
            continue
        action = str(step.get("action") or "").strip()
        omens = [str(o).strip() for o in (step.get("omens") or ()) if str(o).strip()]
        materials: list[dict[str, Any]] = []
        seen_mats: set[str] = set()
        for part in ([p.strip() for p in action.split("+") if p.strip()] if action else []):
            if part.lower() not in seen_mats:
                seen_mats.add(part.lower())
                materials.append({"name": part, "qty": 1.0})
        for omen in omens:
            if omen.lower() not in seen_mats:
                seen_mats.add(omen.lower())
                materials.append({"name": omen, "qty": 1.0})
        if not materials:
            materials.append({"name": f"Step {idx}", "qty": 1.0})

        on_miss = str(step.get("onMiss") or "")
        resets_base = ("重开" in on_miss) or ("restart" in on_miss.lower())
        raw_step_cost = step.get("stepCostEx")
        fallback_cost = (
            float(raw_step_cost)
            if isinstance(raw_step_cost, (int, float))
            and not isinstance(raw_step_cost, bool)
            and math.isfinite(float(raw_step_cost))
            and float(raw_step_cost) >= 0
            else None
        )
        raw_hit = step.get("hitProbability")
        hit_prob = (
            float(raw_hit)
            if isinstance(raw_hit, (int, float)) and not isinstance(raw_hit, bool)
            else 1.0
        )
        stage = str(step.get("stage") or "").strip()
        step_label = f"{stage}: {action}" if (stage and action) else (action or f"Step {idx}")
        norm_steps.append(
            {
                "name": step_label,
                "materials": materials,
                "hit_probability": hit_prob,
                "failure_resets_base": resets_base,
                "_pob2_step_cost_ex": fallback_cost,
                "_pob2_stage": stage or None,
                "_pob2_goal": str(step.get("goal") or "").strip() or None,
                "_pob2_on_miss": on_miss or None,
            }
        )

    normalized: dict[str, Any] = {
        "name": plan_title,
        "base_item": base_type,
        "base_cost_ex": base_cost_ex if base_cost_ex is not None else 0.0,
        "buy_price_ex": buy_price_ex,
        "steps": norm_steps,
    }
    mdp_ref: dict[str, Any] = {
        "source_schema": "pob2_craft_plan_v2" if is_v2 else "pob2_craft_plan_v1",
        "patch": plan.get("patch"),
        "base_type": base_type,
        "ilvl": ilvl,
        "targets": targets,
        "profile_id": route_profile_id,
        "recommendation": plan.get("verdict") if is_v2 else plan.get("recommendation"),
        "weight_confidence": selected_route.get("weightConfidence") or plan.get("weightConfidence"),
        "cx_source": plan.get("cxSource"),
        "expected_cost_ex": selected_route.get("expectedCostEx"),
        "expected_cost_div": selected_route.get("expectedCostDiv"),
        "p50_cost_ex": selected_route.get("p50CostEx"),
        "p80_cost_ex": selected_route.get("p80CostEx"),
        "p95_cost_ex": selected_route.get("p95CostEx"),
        "restart_rate": selected_route.get("restartRate"),
    }
    return normalized, mdp_ref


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
    farming_div_per_hour: float | None = None,
) -> dict[str, Any]:
    """Price a multi-step PoE2 crafting / omen plan (native or `pob2 craft plan --json`)."""
    active_snap = snap or economy._ensure_snapshot(league, force_refresh=force_refresh)
    div_ex = active_snap.rates.divine_exalted
    missing_prices: list[str] = []
    pob2_mdp_reference: dict[str, Any] | None = None

    effective_plan: Mapping[str, Any] = plan
    if is_pob2_craft_plan(plan):
        effective_plan, pob2_mdp_reference = _normalize_pob2_craft_plan(plan)

    base_item = str(effective_plan.get("base_item") or "").strip() or None
    base_cost_ex, base_price_source = _resolve_explicit_price_ex(
        price_ex=effective_plan.get("base_cost_ex"),
        price_div=effective_plan.get("base_cost_div"),
        div_ex=div_ex,
    )
    if pob2_mdp_reference is not None and base_cost_ex is not None:
        base_price_source = "pob2_craft_plan"
    if base_cost_ex is None and base_item is not None:
        base_cost_ex, base_price_source, _ = _quote_item_ex(
            economy, base_item, league=league, snap=active_snap, div_ex=div_ex
        )
        if base_cost_ex is None:
            missing_prices.append(base_item)

    raw_steps = effective_plan.get("steps")
    if raw_steps is None and effective_plan.get("materials") is not None:
        raw_steps = [
            {
                "name": str(effective_plan.get("name") or "Craft step"),
                "materials": effective_plan["materials"],
                "hit_probability": effective_plan.get("hit_probability", 1.0),
                "expected_tries": effective_plan.get("expected_tries"),
                "failure_resets_base": bool(effective_plan.get("failure_resets_base", False)),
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

        pob2_step_cost_ex = step.get("_pob2_step_cost_ex")
        step_materials: list[dict[str, Any]] = []
        mat_cost_ex = 0.0
        step_missing = False
        unquoted_mats: list[str] = []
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
                unquoted_mats.append(mat_name)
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

        attempt_cost_source = "poe2brain_live"
        if step_missing and pob2_step_cost_ex is not None:
            mat_cost_ex = float(pob2_step_cost_ex)
            step_missing = False
            attempt_cost_source = "pob2_step_cost_fallback"
        elif step_missing:
            any_missing = True
            for mat_name in unquoted_mats:
                if mat_name not in missing_prices:
                    missing_prices.append(mat_name)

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

        step_row: dict[str, Any] = {
            "name": step_name,
            "hit_probability": round(eff_prob, 6),
            "failure_resets_base": resets_base,
            "materials": step_materials,
            "attempt_cost_ex": attempt_cost_ex,
            "attempt_cost_div": _to_div(attempt_cost_ex, div_ex),
            "attempt_cost_source": attempt_cost_source,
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
        if step.get("_pob2_goal"):
            step_row["goal"] = step["_pob2_goal"]
        if step.get("_pob2_on_miss"):
            step_row["on_miss"] = step["_pob2_on_miss"]
        evaluated_steps.append(step_row)

    final_mean_ex = None if any_missing else round(total_mean_ex, 3)
    final_p63_ex = None if any_missing else round(total_p63_ex, 3)
    final_p80_ex = None if any_missing else round(total_p80_ex, 3)
    final_p90_ex = None if any_missing else round(total_p90_ex, 3)

    buy_ex, buy_source = _resolve_explicit_price_ex(
        price_ex=effective_plan.get("buy_price_ex"),
        price_div=effective_plan.get("buy_price_div"),
        div_ex=div_ex,
    )
    buy_query = str(effective_plan.get("buy_item_query") or "").strip() or None
    if buy_ex is None and buy_query is not None:
        buy_ex, buy_source, _ = _quote_item_ex(
            economy, buy_query, league=league, snap=active_snap, div_ex=div_ex
        )
        if buy_ex is None and buy_query not in missing_prices:
            missing_prices.append(buy_query)

    buy_vs_craft: dict[str, Any] | None = None
    if buy_ex is not None or buy_query is not None:
        buy_div = _to_div(buy_ex, div_ex)
        if buy_ex is None or final_mean_ex is None:
            buy_vs_craft = {
                "verdict": "unpriced",
                "buy_price_ex": round(buy_ex, 3) if buy_ex is not None else None,
                "buy_price_div": buy_div,
                "buy_price_source": buy_source,
                "savings_ex": None,
                "savings_div": None,
                "savings_pct": None,
                "p80_beats_buy": None,
                "hours_to_fund_buy": _to_hours(buy_div, farming_div_per_hour),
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
                "buy_price_div": buy_div,
                "buy_price_source": buy_source,
                "savings_ex": savings_ex,
                "savings_div": _to_div(savings_ex, div_ex),
                "savings_pct": savings_pct,
                "p80_beats_buy": p80_beats_buy,
                "hours_to_fund_buy": _to_hours(buy_div, farming_div_per_hour),
            }

    total_mean_div = _to_div(final_mean_ex, div_ex)
    total_p63_div = _to_div(final_p63_ex, div_ex)
    total_p80_div = _to_div(final_p80_ex, div_ex)
    total_p90_div = _to_div(final_p90_ex, div_ex)

    out: dict[str, Any] = {
        "name": str(effective_plan.get("name") or base_item or "Craft Plan"),
        "base_item": base_item,
        "base_cost_ex": round(base_cost_ex, 3) if base_cost_ex is not None else None,
        "base_cost_div": _to_div(base_cost_ex, div_ex),
        "base_price_source": base_price_source,
        "steps": evaluated_steps,
        "total_mean_ex": final_mean_ex,
        "total_mean_div": total_mean_div,
        "total_p63_ex": final_p63_ex,
        "total_p63_div": total_p63_div,
        "total_p80_ex": final_p80_ex,
        "total_p80_div": total_p80_div,
        "total_p90_ex": final_p90_ex,
        "total_p90_div": total_p90_div,
        "hours_to_fund_mean": _to_hours(total_mean_div, farming_div_per_hour),
        "hours_to_fund_p80": _to_hours(total_p80_div, farming_div_per_hour),
        "hours_to_fund_p90": _to_hours(total_p90_div, farming_div_per_hour),
        "missing_prices": missing_prices,
        "buy_vs_craft": buy_vs_craft,
    }
    if pob2_mdp_reference is not None:
        out["pob2_mdp_reference"] = pob2_mdp_reference
    return out


def ingest_pob2_shopping_list(
    economy: EconomyService,
    shopping_list: Mapping[str, Any],
    *,
    league: str,
    snap: _LeagueSnapshot,
    div_ex: float | None,
    farming_div_per_hour: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Enrich `pob2 trade shopping-list --json` items & consumables with live prices and hours."""
    raw_items = shopping_list.get("items") or ()
    raw_consumables = shopping_list.get("consumables") or ()

    item_candidates: list[dict[str, Any]] = []
    uniques_total_ex = 0.0
    priced_uniques = 0
    unpriced_uniques: list[str] = []
    rare_slots = 0

    for entry in raw_items:
        if not isinstance(entry, Mapping):
            continue
        slot = str(entry.get("slot") or "").strip() or None
        name = str(entry.get("name") or entry.get("baseType") or slot or "Item").strip()
        base_type = str(entry.get("baseType") or "").strip() or None
        rarity = str(entry.get("rarity") or "").strip() or None
        query_kind = str(entry.get("queryKind") or "").strip() or None
        trade_url = str(entry.get("tradeUrl") or "").strip() or None
        is_unique = query_kind == "unique_exact" or (rarity or "").lower() == "unique"

        cand: dict[str, Any] = {
            "name": name,
            "slot": slot,
            "base_type": base_type,
            "rarity": rarity,
            "query_kind": query_kind,
            "trade_url": trade_url,
            "load_bearing_tags": list(entry.get("loadBearingTags") or ()),
            "stripped_runes": list(entry.get("strippedRunes") or ()),
            "stripped_anoint_notable": entry.get("strippedAnointNotable"),
        }
        if is_unique:
            clean_name = name.split(",", 1)[0].strip()
            price_ex, price_src, _ = _quote_item_ex(
                economy, clean_name, league=league, snap=snap, div_ex=div_ex
            )
            if price_ex is not None:
                cand["price_ex"] = price_ex
                cand["_resolved_price_source"] = price_src
                uniques_total_ex += price_ex
                priced_uniques += 1
            else:
                unpriced_uniques.append(clean_name)
        else:
            rare_slots += 1
        item_candidates.append(cand)

    consumables_rows: list[dict[str, Any]] = []
    consumables_total_ex = 0.0
    consumables_priced = 0
    consumables_unpriced: list[str] = []

    for cons in raw_consumables:
        if not isinstance(cons, Mapping):
            continue
        c_name = str(cons.get("name") or "").strip()
        if not c_name:
            continue
        qty = float(cons.get("quantity") or 1.0)
        kind = str(cons.get("kind") or "currency").strip()
        live_unit_ex, live_src, quoted_name = _quote_item_ex(
            economy, c_name, league=league, snap=snap, div_ex=div_ex
        )
        pob2_unit_raw = cons.get("unitPriceEx")
        pob2_unit_ex = (
            float(pob2_unit_raw)
            if isinstance(pob2_unit_raw, (int, float))
            and not isinstance(pob2_unit_raw, bool)
            and math.isfinite(float(pob2_unit_raw))
            else None
        )
        if live_unit_ex is not None:
            unit_ex = live_unit_ex
            src = live_src
        elif pob2_unit_ex is not None:
            unit_ex = pob2_unit_ex
            src = "pob2_shopping_list"
        else:
            unit_ex = None
            src = None

        total_ex = round(unit_ex * qty, 3) if unit_ex is not None else None
        total_div = _to_div(total_ex, div_ex)
        if total_ex is not None:
            consumables_total_ex += total_ex
            consumables_priced += 1
        else:
            consumables_unpriced.append(c_name)

        consumables_rows.append(
            {
                "kind": kind,
                "name": quoted_name or c_name,
                "quantity": qty,
                "unit_ex": round(unit_ex, 3) if unit_ex is not None else None,
                "total_ex": total_ex,
                "total_div": total_div,
                "hours_to_fund": _to_hours(total_div, farming_div_per_hour),
                "source": src,
                "pob2_unit_ex": round(pob2_unit_ex, 3) if pob2_unit_ex is not None else None,
                "trade_url": str(cons.get("tradeUrl") or "").strip() or None,
            }
        )

    uniques_total_div = _to_div(uniques_total_ex, div_ex) if priced_uniques > 0 else 0.0
    consumables_total_div = _to_div(consumables_total_ex, div_ex) if consumables_priced > 0 else 0.0
    known_total_ex = round(uniques_total_ex + consumables_total_ex, 3)
    known_total_div = _to_div(known_total_ex, div_ex)

    summary: dict[str, Any] = {
        "source_schema": "pob2_trade_shopping_list",
        "realm": shopping_list.get("realm"),
        "league": shopping_list.get("league") or league,
        "pob2_economy_basis": shopping_list.get("economyBasis"),
        "total_items": len(item_candidates),
        "priced_uniques": priced_uniques,
        "unpriced_uniques": unpriced_uniques,
        "rare_slots_count": rare_slots,
        "uniques_total_ex": round(uniques_total_ex, 3),
        "uniques_total_div": uniques_total_div,
        "uniques_hours_to_fund": _to_hours(uniques_total_div, farming_div_per_hour),
        "consumables_count": len(consumables_rows),
        "consumables_priced_count": consumables_priced,
        "consumables_unpriced": consumables_unpriced,
        "consumables_total_ex": round(consumables_total_ex, 3),
        "consumables_total_div": consumables_total_div,
        "consumables_hours_to_fund": _to_hours(consumables_total_div, farming_div_per_hour),
        "known_total_ex": known_total_ex,
        "known_total_div": known_total_div,
        "known_total_hours_to_fund": _to_hours(known_total_div, farming_div_per_hour),
        "consumables": consumables_rows,
        "gem_level_alerts": list(shopping_list.get("gemLevelAlerts") or ()),
        "warnings": list(shopping_list.get("warnings") or ()),
    }
    return item_candidates, summary


def evaluate_upgrades(
    economy: EconomyService,
    *,
    candidates: Sequence[Mapping[str, Any]] | None = None,
    craft_plan: Mapping[str, Any] | None = None,
    shopping_list: Mapping[str, Any] | None = None,
    budget: str | float | int | None = None,
    dps_weight: float = 1.0,
    ehp_weight: float = 0.5,
    sort_by: Literal["composite", "dps_per_divine", "ehp_per_divine", "cost"] = "composite",
    farming_stage: Literal["day1", "early", "mid", "endgame"] = "mid",
    farming_div_per_hour: float | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Rank upgrades, ingest `pob2` shopping-list/craft plan JSON, and estimate farming hours."""
    if not candidates and craft_plan is None and shopping_list is None:
        raise ValueError("Provide `candidates`, `craft_plan`, and/or `shopping_list` to evaluate.")

    snap = economy._ensure_snapshot(league, force_refresh=force_refresh)
    rates = snap.rates
    div_ex = rates.divine_exalted
    freshness = economy.get_snapshot_freshness(league, snap=snap)

    farming_benchmark = _resolve_farming_benchmark(
        economy,
        league=league,
        div_ex=div_ex,
        farming_stage=farming_stage,
        farming_div_per_hour=farming_div_per_hour,
    )
    eff_div_per_hr = (
        float(farming_benchmark["estimated_div_per_hour"])
        if farming_benchmark is not None
        else None
    )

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
        evaluate_craft_plan(
            economy,
            craft_plan,
            league=league,
            snap=snap,
            farming_div_per_hour=eff_div_per_hr,
        )
        if craft_plan is not None
        else None
    )

    merged_candidates: list[Mapping[str, Any]] = list(candidates or ())
    shopping_summary: dict[str, Any] | None = None
    if shopping_list is not None:
        sl_candidates, shopping_summary = ingest_pob2_shopping_list(
            economy,
            shopping_list,
            league=league,
            snap=snap,
            div_ex=div_ex,
            farming_div_per_hour=eff_div_per_hr,
        )
        merged_candidates.extend(sl_candidates)

    evaluated_candidates: list[dict[str, Any]] = []
    for idx, cand in enumerate(merged_candidates, start=1):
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
        if cand.get("_resolved_price_source"):
            buy_source = str(cand["_resolved_price_source"])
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
            evaluate_craft_plan(
                economy,
                cand["craft_plan"],
                league=league,
                snap=snap,
                farming_div_per_hour=eff_div_per_hr,
            )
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

        row: dict[str, Any] = {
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
            "hours_to_fund": _to_hours(eff_div, eff_div_per_hr),
            "dps_per_divine": dps_per_div,
            "dps_pct_per_divine": dps_pct_per_div,
            "ehp_per_divine": ehp_per_div,
            "ehp_pct_per_divine": ehp_pct_per_div,
            "composite_value_score": score,
            "within_budget": within_budget,
        }
        for passthrough_key in (
            "base_type",
            "rarity",
            "query_kind",
            "trade_url",
            "load_bearing_tags",
            "stripped_runes",
            "stripped_anoint_notable",
        ):
            if cand.get(passthrough_key) is not None:
                row[passthrough_key] = cand[passthrough_key]
        evaluated_candidates.append(row)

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
        if val is not None:
            return (0, -float(val))
        eff_ex_val = row["effective_cost_ex"]
        if eff_ex_val is not None:
            return (1, -float(eff_ex_val))
        return (2, float("inf"))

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
        "farming_benchmark": farming_benchmark,
        "budget_ex": round(budget_ex, 3) if budget_ex is not None else None,
        "budget_div": budget_div,
        "candidate_count": len(evaluated_candidates),
        "candidates": evaluated_candidates,
        "craft_plan": evaluated_craft,
    }
    if shopping_summary is not None:
        result["shopping_list_summary"] = shopping_summary
    result.update(freshness)
    return result
