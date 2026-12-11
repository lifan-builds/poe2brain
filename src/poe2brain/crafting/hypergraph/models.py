# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Data structures, constants, and target/jackpot parsers for the Hypergraph SSP v2 solver."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from poe2brain.crafting.mdp_solver import MdpAction, PriceBook
from poe2brain.crafting.mechanics import CurrencyRule, fracture_excludes_desecrated
from poe2brain.crafting.pool import (
    BaseItemEntry,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    TargetSpec,
)
from poe2brain.models.items import ItemRarity

if TYPE_CHECKING:
    from poe2brain.crafting.hypergraph import HypergraphSspSolver

# Compressed Hypergraph SSP state tuple:
# (rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt, desec_flag,
#  jackpot_idx, has_fractured, locked_hit_mask, can_whittle_safely)
# where rarity_int in {0: NORMAL, 1: MAGIC, 2: RARE},
# desec_flag in {0: none, 1: desec_junk_p, 2: desec_junk_s, 3 + i: desecrated atom i},
# jackpot_idx in {-1: none, 0..J-1: highest-value active jackpot mod on item}.
HyperState = tuple[int, int, int, int, int, int, int, bool, int, bool]

_DESEC_TARGET = 3


def _fracture_pool(state: HyperState, rule: CurrencyRule) -> tuple[int, int]:
    """Return eligible target bits and the total number of fracture candidates."""
    hits, count, desec = state[1], state[3] + state[4], state[5]
    if desec and fracture_excludes_desecrated(rule):
        count -= 1
        if desec >= _DESEC_TARGET:
            hits &= ~(1 << (desec - _DESEC_TARGET))
    return hits, count


_TERM_ID = 0
_RESTART_ACTION = -1
_UNREACHABLE_ACTION = -2
_SELL_JACKPOT_ACTION = -3
_INF = float("inf")

_FLEX_COUNT_PREFIX_RE = re.compile(r"^\s*(\d+)\s*:\s*(.+)$")
_JACKPOT_PRICE_RE = re.compile(
    r"^(?P<mod>.+?)\s*:\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>ex|exalt|exalted|d|div|divine)?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class FlexGroupSpec:
    required_count: int
    expression: str
    atom_indices: tuple[int, ...]
    atom_mask: int
    alternatives: tuple[TargetSpec, ...]


@dataclass(frozen=True, slots=True)
class JackpotSpec:
    spec: TargetSpec
    resale_ex: float
    pricing_source: Literal["explicit", "auto_estimated"] = "explicit"


@dataclass(slots=True)
class _HyperPoolBucket:
    w_p: int
    w_s: int
    hit_w: tuple[int, ...]
    blk_w: tuple[int, ...]
    jackpot_w: tuple[int, ...]
    junk_p: int
    junk_s: int
    junk_p_lvls: tuple[tuple[int, int], ...]
    junk_s_lvls: tuple[tuple[int, int], ...]
    avg_junk_fam_w_p: float
    avg_junk_fam_w_s: float
    elig_p: tuple[tuple[ModEntry, int], ...]
    elig_s: tuple[tuple[ModEntry, int], ...]

    def low_junk_frac(self, is_prefix: bool, threshold_lvl: int) -> float:
        tot = self.junk_p if is_prefix else self.junk_s
        if tot <= 0:
            return 0.0
        lvls = self.junk_p_lvls if is_prefix else self.junk_s_lvls
        acc = 0
        for req_lvl, w in lvls:
            if req_lvl < threshold_lvl:
                acc += w
            else:
                break
        return acc / tot


@dataclass(slots=True)
class _HyperTransition:
    action_idx: int
    cost_ex: float
    outcomes: tuple[tuple[int, float], ...]
    extra_penalty_ex: float = 0.0
    collateral_brick_prob: float = 0.0
    chaos_floor_idx: int = -1
    chaos_rem_outcomes: tuple[tuple[int, float], ...] = ()


@dataclass(slots=True)
class _PolicyEvalMetrics:
    policy_local: list[int]
    values_net: list[float]
    alphas_gross: list[float]
    alphas_credit: list[float]
    alphas_clicks: list[float]
    betas: list[float]
    gammas: list[list[float]]  # gammas[j][s] = prob of stopping on jackpot j before goal
    restart_net_ex: float
    restart_gross_ex: float
    restart_credit_ex: float
    restart_clicks: float
    restart_restarts: float
    p_goal_normal: float
    p_jackpot_normal: float
    p_jackpot_by_idx: tuple[float, ...]
    credit_by_jackpot_idx: tuple[float, ...]


@dataclass(slots=True)
class HypergraphPlanSolution:
    states: list[HyperState | None]
    state_to_id: dict[HyperState, int]
    actions: list[MdpAction]
    transitions: list[list[_HyperTransition]]
    normal_state_id: int | None
    init_state_id: int
    can_restart: bool
    want_specs: list[TargetSpec]
    flex_groups: list[FlexGroupSpec]
    atom_specs: list[TargetSpec]
    jackpots: list[JackpotSpec]
    solver: HypergraphSspSolver
    optimal_metrics: _PolicyEvalMetrics

    def q_value_for_action(
        self,
        state_id: int,
        lever_name: str,
        omens: Sequence[str],
        metrics: _PolicyEvalMetrics | None = None,
    ) -> tuple[float, float, float, float] | None:
        """Return `(q_net_ex, miss_cost_ex, progress_prob, jackpot_prob)` for an action."""
        met = metrics or self.optimal_metrics
        key_om = tuple(omens)
        for tr in self.transitions[state_id]:
            if tr.action_idx < 0:
                continue
            act = self.actions[tr.action_idx]
            if act.lever.name == lever_name and tuple(o.name for o in act.omens) == key_om:
                self.solver.materialize_transition_outcomes(tr)
                return self._decompose_q(state_id, tr, met)
        return None

    def _decompose_q(
        self,
        state_id: int,
        tr: _HyperTransition,
        met: _PolicyEvalMetrics,
    ) -> tuple[float, float, float, float]:
        cur_st = self.states[state_id]
        cur_prog = self.solver._goal_progress_score(cur_st[1]) if cur_st is not None else 0
        q_net = tr.cost_ex + tr.extra_penalty_ex
        p_prog = 0.0
        p_jp = 0.0
        miss_ev = tr.extra_penalty_ex
        for nid, prob in tr.outcomes:
            vn = met.values_net[nid]
            q_net += prob * vn
            if nid == _TERM_ID:
                p_prog += prob
            else:
                nst = self.states[nid]
                if nst is not None:
                    if nst[6] >= 0 and (cur_st is None or cur_st[6] < 0):
                        p_jp += prob
                    if self.solver._goal_progress_score(nst[1]) > cur_prog:
                        p_prog += prob
                    else:
                        miss_ev += prob * max(0.0, vn)
        return q_net, miss_ev, p_prog, p_jp


def _guard_removed_lever_in_target(engine: ModPoolEngine, text: str) -> None:
    low = text.lower()
    if "homogenis" in low or "homogeniz" in low or "recombinat" in low:
        engine.resolve_lever(text)


def parse_flex_expression(expr: str) -> tuple[int, list[str]]:
    """Parse a disjunctive M-of-N flex target expression.

    Accepted formats:
    - ``"2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"``
    - ``"T1 Fire Resistance|T1 Cold Resistance"`` (defaults to ``M = 1``)
    """
    raw = expr.strip()
    if not raw:
        raise ValueError("Flex target expression cannot be empty.")

    m = _FLEX_COUNT_PREFIX_RE.match(raw)
    if m:
        required_count = int(m.group(1))
        body = m.group(2).strip()
    else:
        required_count = 1
        body = raw

    alts = [part.strip() for part in body.split("|") if part.strip()]
    if not alts:
        raise ValueError(f"Flex target {expr!r} must include at least one modifier alternative.")
    if required_count < 1 or required_count > len(alts):
        raise ValueError(
            f"Flex target {expr!r} requires M={required_count} of N={len(alts)} alternatives "
            f"(must satisfy 1 <= M <= N)."
        )
    return required_count, alts


def parse_jackpot_expression(
    expr: str,
    *,
    divine_rate_ex: float | None = None,
) -> tuple[str, float | None]:
    """Parse jackpot specs like ``'T1 Chaos Resistance:150'`` or ``'T1 Chaos Resistance'``."""
    raw = expr.strip()
    if not raw:
        raise ValueError("Jackpot expression cannot be empty.")
    m = _JACKPOT_PRICE_RE.match(raw)
    if not m:
        return raw, None

    mod_q = m.group("mod").strip()
    num = float(m.group("num"))
    unit = (m.group("unit") or "ex").lower()
    if num <= 0:
        raise ValueError(f"Jackpot resale value must be positive in {expr!r}, got {num}.")
    if unit in ("d", "div", "divine"):
        rate = divine_rate_ex if (divine_rate_ex is not None and divine_rate_ex > 0) else 450.0
        return mod_q, num * rate
    return mod_q, num


def _estimate_jackpot_resale_ex(
    engine: ModPoolEngine,
    base: BaseItemEntry,
    ilvl: int,
    spec: TargetSpec,
    price_book: PriceBook,
    base_cost_ex: float,
) -> float:
    """Conservatively auto-estimate positive resale value for a named jackpot mod."""
    probe = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.RARE)
    elig = engine.eligible_pool(
        probe,
        source_pool="normal",
        target_rarity=ItemRarity.RARE,
        side_constraint=spec.affix_side,
        min_mod_level=1,
    )
    tot_w = sum(w for _, w in elig)
    hit_w = sum(w for m, w in elig if m.mod_id in spec.matching_mod_ids)
    p_hit = (hit_w / tot_w) if (tot_w > 0 and hit_w > 0) else 0.01
    exalt_lv = engine.resolve_lever("Exalted Orb")
    exalt_c = price_book.price_of(exalt_lv) or 1.0
    # Discounted market resale (~30% of single-mod rolling difficulty, clamped to realistic band)
    est = 0.30 * (max(1.0, base_cost_ex) + exalt_c) / max(0.002, p_hit)
    return round(max(10.0, min(600.0, est)), 1)


