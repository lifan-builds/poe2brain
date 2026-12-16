# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Joint multi-slot full-cart PoB2 evaluation and safe equip-order planning for Trade2 carts."""

from __future__ import annotations

import itertools
import math
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import Field

from poe2brain.models.common import Poe2Model

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService
    from poe2brain.trade.value_picks import CuratedValuePick

RES_CAP = 75.0
EHP_WEIGHT = 0.6
_ELEMENTS = ("Fire", "Cold", "Lightning")
_ATTRS = (("Str", "Strength"), ("Dex", "Dexterity"), ("Int", "Intelligence"))
_DPS_KEYS = ("EffectiveDPS", "FullDPS", "TotalDPS")
_REJECTION = "PoB2 rejection"
_REQUIRED_STATS = (
    *(f"{e}Resist" for e in _ELEMENTS),
    *(k for key, _ in _ATTRS for k in (key, f"Req{key}")),
    "SpiritUnreserved",
)

CartStatus = Literal[
    "feasible", "infeasible", "not_found", "no_distinct_cart", "unmeasured", "empty"
]


class CartEvaluator(Protocol):
    """PoB2 cart evaluation backend (`measure_budget_combination` + `diff_items_batch`)."""

    def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]: ...

    def diff_batch(
        self, items: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Mapping[str, Any]]: ...


class CartSlotChoice(Poe2Model):
    slot: str
    equip_slot: str
    listing_id: str
    label: str
    price_ex: float
    pick_rank: int


class JointCartReport(Poe2Model):
    feasible: bool
    status: CartStatus
    evaluations: int
    total_price_ex: float
    dps_gain_pct: float | None = None
    ehp_gain_pct: float | None = None
    resistances: dict[str, float] = Field(default_factory=dict)
    attribute_deficits: dict[str, float] = Field(default_factory=dict)
    spirit_unreserved: float | None = None
    violations: list[str] = Field(default_factory=list)
    swaps: list[str] = Field(default_factory=list)
    unmeasured: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    choices: list[CartSlotChoice] = Field(default_factory=list)
    equip_order: list[str] = Field(default_factory=list)
    skipped_slots: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CartSlot:
    slot: str
    equip_slot: str
    picks: Sequence[CuratedValuePick]


class _PobCartSession:
    def __init__(self, service: BuildService, slot: str) -> None:
        self._service = service
        self._slot = slot

    def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        return self._service.measure_item_combination(items, slot=self._slot)

    def diff_batch(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
        raw = self._service.bridge.call(
            "diff_items_batch", {"slot": self._slot, "items": list(items)}
        )
        return {
            str(row["id"]): row
            for row in raw.get("results") or ()
            if isinstance(row, Mapping) and row.get("ok") and row.get("id")
        }


@contextmanager
def pob_cart_session(
    *,
    build_service: BuildService | None = None,
    build_xml: str | None = None,
    build_slot: str = "main",
) -> Iterator[CartEvaluator]:
    """Yield a PoB2 cart evaluator bound to an isolated scratch slot that is always deleted.

    On a shared service the previously active slot is re-selected afterwards, even on errors.
    """
    if build_service is None:
        from poe2brain.pob.bridge import Pob2Bridge
        from poe2brain.pob.service import BuildService as _BuildService

        with _BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
            with pob_cart_session(build_service=svc, build_xml=build_xml) as session:
                yield session
        return
    prev_active = build_service.list_slots().get("activeSlot")
    if build_xml is None:
        with build_service._scratch_slot(
            build_slot, prefix="joint_cart", restore_slot=prev_active
        ) as scratch:
            yield _PobCartSession(build_service, scratch)
        return
    scratch = f"__joint_cart_{uuid.uuid4().hex[:12]}__"
    try:
        build_service.load_build(build_xml, slot=scratch)
        yield _PobCartSession(build_service, scratch)
    finally:
        try:
            if prev_active:
                build_service.bridge.call(
                    "switch_slot", {"slot": prev_active, "createIfMissing": False}
                )
        finally:
            with suppress(OSError, RuntimeError, ValueError):
                build_service.delete_slot(scratch)


def _num(mapping: Mapping[str, Any], key: str) -> float | None:
    val = mapping.get(key)
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def cart_deficits(result: Mapping[str, Any]) -> dict[str, float]:
    """Constraint shortfalls: uncapped elemental res, unmet attributes, over-reserved Spirit."""
    if result.get("rejection"):
        return {_REJECTION: math.inf}
    stats = result.get("stats") or {}
    out: dict[str, float] = {}
    for elem in _ELEMENTS:
        res = _num(stats, f"{elem}Resist")
        if res is not None and res < RES_CAP:
            out[f"{elem} Resistance"] = RES_CAP - res
    for key, label in _ATTRS:
        req, have = _num(stats, f"Req{key}"), _num(stats, key)
        if req is not None and have is not None and req > have:
            out[label] = req - have
    spirit = _num(stats, "SpiritUnreserved")
    if spirit is not None and spirit < 0:
        out["Spirit"] = -spirit
    return out


def cart_unmeasured(result: Mapping[str, Any]) -> list[str]:
    """Required constraint stats PoB2 did not report (unknown is never treated as met)."""
    if result.get("rejection"):
        return []
    stats = result.get("stats") or {}
    return [key for key in _REQUIRED_STATS if _num(stats, key) is None]


def _issue_text(name: str, amount: float) -> str:
    if name == _REJECTION:
        return "a PoB2 rejection"
    if name.endswith("Resistance"):
        return f"{name} {amount:.0f}% under cap"
    if name == "Spirit":
        return f"Spirit over-reserved by {amount:.0f}"
    return f"{name} requirement short by {amount:.0f}"


def _gain_pct(
    after: Mapping[str, Any], before: Mapping[str, Any], keys: Sequence[str]
) -> float | None:
    for key in keys:
        a, b = _num(after, key), _num(before, key)
        if a is not None and b is not None and b > 0:
            return round((a - b) / b * 100.0, 2)
    return None


def cart_gain(
    after: Mapping[str, Any], before: Mapping[str, Any]
) -> tuple[float | None, float | None]:
    """Return `(dps_gain_pct, ehp_gain_pct)` between two PoB2 stat tables."""
    return _gain_pct(after, before, _DPS_KEYS), _gain_pct(after, before, ("TotalEHP",))


def _balanced(dps: float | None, ehp: float | None) -> float:
    return (dps or 0.0) + EHP_WEIGHT * (ehp or 0.0)


def solve_joint_cart(
    slots: Sequence[CartSlot],
    evaluator: CartEvaluator,
    *,
    max_evaluations: int = 120,
) -> tuple[JointCartReport, list[str], list[CuratedValuePick | None]]:
    """Equip one pick per slot together in PoB2 so the joint cart caps 75/75/75 elemental
    resistances, meets attributes, and keeps Spirit unreserved, using distinct listings only.

    Small carts are searched exhaustively (so `infeasible` is proven); larger carts use a
    bounded single- then pair-swap local search and report `not_found` when it stalls or the
    evaluation budget runs out. Returns the report, equip-order warnings, and the chosen pick
    per input slot (`None` for slots PoB2 cannot place).
    """
    memo: dict[tuple[str, ...], Mapping[str, Any]] = {}

    def evaluate(entries: Sequence[tuple[str, CuratedValuePick]]) -> Mapping[str, Any]:
        key = tuple(sorted(f"{eq}={p.listing_id}" for eq, p in entries))
        if key not in memo:
            memo[key] = evaluator.measure(
                [{"slot": eq, "itemText": p.pob_item_text} for eq, p in entries]
            )
        return memo[key]

    baseline = evaluate([])
    base_stats = baseline.get("stats") or {}

    alts: list[list[CuratedValuePick]] = []
    active: list[int] = []
    skipped: list[str] = []
    for idx, cs in enumerate(slots):
        viable = [
            p
            for p in cs.picks
            if p.pob_item_text and not evaluate([(cs.equip_slot, p)]).get("rejection")
        ]
        if viable:
            alts.append(viable)
            active.append(idx)
        else:
            skipped.append(f"{cs.slot} ({cs.equip_slot}: no PoB2-equippable pick)")

    def entries(choice: Sequence[int]) -> list[tuple[str, CuratedValuePick]]:
        return [(slots[active[i]].equip_slot, alts[i][c]) for i, c in enumerate(choice)]

    def distinct(choice: Sequence[int]) -> bool:
        ids = [alts[i][c].listing_id for i, c in enumerate(choice)]
        return len(set(ids)) == len(ids)

    def rank_key(choice: Sequence[int]) -> tuple[float, float, float]:
        res = evaluate(entries(choice))
        dps, ehp = cart_gain(res.get("stats") or {}, base_stats)
        price = sum(alts[i][c].price_ex for i, c in enumerate(choice))
        return sum(cart_deficits(res).values()), -_balanced(dps, ehp), price

    choice = _first_distinct(alts)
    exhaustive = False
    if choice is None:
        return (
            JointCartReport(
                feasible=False,
                status="no_distinct_cart",
                evaluations=len(memo),
                total_price_ex=0.0,
                violations=["No purchasable cart: slots share the same only listing(s)."],
                skipped_slots=skipped,
            ),
            [],
            [None] * len(slots),
        )
    cur_key = rank_key(choice)
    if cur_key[0] > 0 and math.prod(len(a) for a in alts) <= max_evaluations:
        exhaustive = True
        choice = min(
            (
                c
                for c in itertools.product(*(range(len(a)) for a in alts))
                if distinct(c)
            ),
            key=rank_key,
        )
    else:
        while cur_key[0] > 0 and len(memo) < max_evaluations:
            moved = False
            for moves in (_single_moves, _pair_moves):
                best: tuple[tuple[float, float, float], tuple[int, ...]] | None = None
                for cand in moves(choice, alts):
                    if len(memo) >= max_evaluations:
                        break
                    if not distinct(cand):
                        continue
                    cand_key = rank_key(cand)
                    if best is None or cand_key < best[0]:
                        best = (cand_key, cand)
                if best is not None and best[0] < cur_key:
                    cur_key, choice = best
                    moved = True
                    break
            if not moved:
                break

    chosen = entries(choice)
    final = evaluate(chosen)
    final_stats = final.get("stats") or {}
    deficits = cart_deficits(final)
    unmeasured = cart_unmeasured(final)
    status: CartStatus
    if not chosen:
        status = "empty"
    elif not deficits and not unmeasured:
        status = "feasible"
    elif not deficits:
        status = "unmeasured"
    else:
        status = "infeasible" if exhaustive else "not_found"
    base_deficits = cart_deficits(baseline)
    order, equip_warnings = _plan_equip_order(
        [(slots[active[i]].slot, eq, p) for i, (eq, p) in enumerate(chosen)],
        evaluate,
        allowed={
            k: max(base_deficits.get(k, 0.0), deficits.get(k, 0.0))
            for k in {*base_deficits, *deficits}
        },
    )
    dps, ehp = cart_gain(final_stats, base_stats)
    report = JointCartReport(
        feasible=status == "feasible",
        status=status,
        evaluations=len(memo),
        total_price_ex=round(sum(p.price_ex for _, p in chosen), 4),
        dps_gain_pct=dps,
        ehp_gain_pct=ehp,
        resistances={
            e.lower(): v for e in _ELEMENTS if (v := _num(final_stats, f"{e}Resist")) is not None
        },
        attribute_deficits={
            label: deficits[label] for _, label in _ATTRS if label in deficits
        },
        spirit_unreserved=_num(final_stats, "SpiritUnreserved"),
        violations=[_issue_text(k, v) for k, v in deficits.items()],
        unmeasured=unmeasured,
        swaps=[
            f"{slots[active[i]].slot}: #1 {alts[i][0].label} -> #{c + 1} {alts[i][c].label}"
            for i, c in enumerate(choice)
            if c != 0
        ],
        choices=[
            CartSlotChoice(
                slot=slots[active[i]].slot,
                equip_slot=eq,
                listing_id=p.listing_id,
                label=p.label,
                price_ex=p.price_ex,
                pick_rank=choice[i] + 1,
            )
            for i, (eq, p) in enumerate(chosen)
        ],
        equip_order=order,
        skipped_slots=skipped,
    )
    picks_out: list[CuratedValuePick | None] = [None] * len(slots)
    for i, (_, p) in enumerate(chosen):
        picks_out[active[i]] = p
    return report, equip_warnings, picks_out


def _first_distinct(alts: Sequence[Sequence[CuratedValuePick]]) -> tuple[int, ...] | None:
    """Lexicographically first assignment (leads first) that uses each listing at most once."""

    def walk(i: int, used: frozenset[str]) -> tuple[int, ...] | None:
        if i == len(alts):
            return ()
        for c, pick in enumerate(alts[i]):
            if pick.listing_id not in used:
                rest = walk(i + 1, used | {pick.listing_id})
                if rest is not None:
                    return (c, *rest)
        return None

    return walk(0, frozenset())


def _single_moves(
    choice: tuple[int, ...], alts: Sequence[Sequence[CuratedValuePick]]
) -> Iterator[tuple[int, ...]]:
    for i, options in enumerate(alts):
        for c in range(len(options)):
            if c != choice[i]:
                yield (*choice[:i], c, *choice[i + 1 :])


def _pair_moves(
    choice: tuple[int, ...], alts: Sequence[Sequence[CuratedValuePick]]
) -> Iterator[tuple[int, ...]]:
    for i, j in itertools.combinations(range(len(alts)), 2):
        for ci in range(len(alts[i])):
            for cj in range(len(alts[j])):
                if ci != choice[i] and cj != choice[j]:
                    cand = list(choice)
                    cand[i], cand[j] = ci, cj
                    yield tuple(cand)


def _plan_equip_order(
    chosen: Sequence[tuple[str, str, CuratedValuePick]],
    evaluate: Callable[[Sequence[tuple[str, CuratedValuePick]]], Mapping[str, Any]],
    *,
    allowed: Mapping[str, float],
) -> tuple[list[str], list[str]]:
    """Safe equip order (every prefix checked in PoB2) plus hazard warnings.

    A hazard is any attribute/resistance/Spirit shortfall beyond what both the current build
    and the full cart already carry, e.g. equipping a high-Strength crossbow before the
    Strength ring that supports it. When no order keeps every step safe, the order is omitted
    and the last safe prefix is reported instead.
    """

    def new_issues(idxs: Sequence[int]) -> dict[str, float]:
        res = evaluate([(chosen[i][1], chosen[i][2]) for i in idxs])
        return {
            k: v for k, v in cart_deficits(res).items() if v > allowed.get(k, 0.0) + 1e-6
        }

    def name(i: int) -> str:
        return f"{chosen[i][2].label} ({chosen[i][0]})"

    order: list[int] = []
    remaining = list(range(len(chosen)))
    while remaining:
        nxt = next((i for i in remaining if not new_issues([*order, i])), None)
        if nxt is None:
            break
        order.append(nxt)
        remaining.remove(nxt)

    warnings: list[str] = []
    for pos, i in enumerate(order):
        issues = new_issues([i])
        if not issues:
            continue
        issue_txt = ", ".join(_issue_text(k, v) for k, v in issues.items())
        providers = [j for j in order[:pos] if not new_issues([j, i])] or order[:pos]
        warnings.append(
            f"Equip {', '.join(name(j) for j in providers)} before {name(i)}: "
            f"alone it leaves {issue_txt}."
        )
    if not remaining:
        return [chosen[i][0] for i in order], warnings

    blocked = "; ".join(
        f"{name(i)} leaves "
        + ", ".join(_issue_text(k, v) for k, v in new_issues([*order, i]).items())
        for i in remaining
    )
    prefix = ", ".join(name(i) for i in order) or "nothing"
    warnings.append(
        f"No fully safe equip order: after {prefix}, every next pick breaks a requirement "
        f"({blocked}); equip the remaining picks back-to-back."
    )
    return [], warnings


__all__ = [
    "CartEvaluator",
    "CartSlot",
    "CartSlotChoice",
    "JointCartReport",
    "cart_deficits",
    "cart_gain",
    "cart_unmeasured",
    "pob_cart_session",
    "solve_joint_cart",
]
