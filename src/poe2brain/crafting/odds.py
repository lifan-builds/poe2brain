# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Stdlib-only geometric try/cost statistics shared by the crafting engine and fast CLI path."""

from __future__ import annotations

import math
import random
from typing import Any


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
