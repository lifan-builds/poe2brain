# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Joint multi-slot full-cart PoB2 evaluation and safe equip-order planning for Trade2 carts."""

from __future__ import annotations

import math
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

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
    evaluations: int
    total_price_ex: float
    dps_gain_pct: float | None = None
    ehp_gain_pct: float | None = None
    resistances: dict[str, float] = Field(default_factory=dict)
    attribute_deficits: dict[str, float] = Field(default_factory=dict)
    spirit_unreserved: float | None = None
    violations: list[str] = Field(default_factory=list)
    swaps: list[str] = Field(default_factory=list)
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
    """Yield a PoB2 cart evaluator bound to an isolated scratch slot that is always deleted."""
    if build_service is None:
        from poe2brain.pob.bridge import Pob2Bridge
        from poe2brain.pob.service import BuildService as _BuildService

        with _BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
            with pob_cart_session(build_service=svc, build_xml=build_xml) as session:
                yield session
        return
    if build_xml is None:
        with build_service._scratch_slot(build_slot, prefix="joint_cart") as scratch:
            yield _PobCartSession(build_service, scratch)
        return
    scratch = f"__joint_cart_{uuid.uuid4().hex[:12]}__"
    try:
        build_service.load_build(build_xml, slot=scratch)
        yield _PobCartSession(build_service, scratch)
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
    max_alternatives: int = 3,
) -> tuple[JointCartReport, list[str], list[CuratedValuePick | None]]:
    """Equip every slot's lead pick together in PoB2 and swap to #2/#3 picks until the joint
    cart caps 75/75/75 elemental resistances, meets attributes, and keeps Spirit unreserved.

    Returns the report, equip-order hazard warnings, and the chosen pick per input slot
    (`None` for slots PoB2 cannot place).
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
            for p in [p for p in cs.picks if p.pob_item_text][:max_alternatives]
            if not evaluate([(cs.equip_slot, p)]).get("rejection")
        ]
        if viable:
            alts.append(viable)
            active.append(idx)
        else:
            skipped.append(f"{cs.slot} ({cs.equip_slot}: no PoB2-equippable pick)")

    def entries(choice: Sequence[int]) -> list[tuple[str, CuratedValuePick]]:
        return [(slots[active[i]].equip_slot, alts[i][c]) for i, c in enumerate(choice)]

    def rank_key(choice: Sequence[int]) -> tuple[float, float, float]:
        res = evaluate(entries(choice))
        dps, ehp = cart_gain(res.get("stats") or {}, base_stats)
        price = sum(alts[i][c].price_ex for i, c in enumerate(choice))
        return sum(cart_deficits(res).values()), -_balanced(dps, ehp), price

    choice: tuple[int, ...] = tuple(0 for _ in alts)
    cur_key = rank_key(choice)
    swaps: list[str] = []
    while cur_key[0] > 0:
        best: tuple[tuple[float, float, float], tuple[int, ...], int] | None = None
        for i, options in enumerate(alts):
            used = {alts[j][choice[j]].listing_id for j in range(len(alts)) if j != i}
            for c, pick in enumerate(options):
                if c == choice[i] or pick.listing_id in used:
                    continue
                cand = (*choice[:i], c, *choice[i + 1 :])
                cand_key = rank_key(cand)
                if best is None or cand_key < best[0]:
                    best = (cand_key, cand, i)
        if best is None or best[0] >= cur_key:
            break
        i = best[2]
        old, new = alts[i][choice[i]], alts[i][best[1][i]]
        swaps.append(
            f"{slots[active[i]].slot}: #{choice[i] + 1} {old.label} "
            f"-> #{best[1][i] + 1} {new.label}"
        )
        cur_key, choice = best[0], best[1]

    chosen = entries(choice)
    final = evaluate(chosen)
    final_stats = final.get("stats") or {}
    deficits = cart_deficits(final)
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
        feasible=not deficits and bool(chosen),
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
        swaps=swaps,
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


def _plan_equip_order(
    chosen: Sequence[tuple[str, str, CuratedValuePick]],
    evaluate: Any,
    *,
    allowed: Mapping[str, float],
) -> tuple[list[str], list[str]]:
    """Greedy safe equip order plus warnings for picks that break requirements in isolation.

    A hazard is any attribute/resistance/Spirit shortfall beyond what both the current build
    and the full cart already carry, e.g. equipping a high-Strength crossbow before the
    Strength ring that supports it.
    """

    def new_issues(idxs: Sequence[int]) -> dict[str, float]:
        res = evaluate([(chosen[i][1], chosen[i][2]) for i in idxs])
        return {
            k: v for k, v in cart_deficits(res).items() if v > allowed.get(k, 0.0) + 1e-6
        }

    order: list[int] = []
    remaining = list(range(len(chosen)))
    while remaining:
        nxt = next((i for i in remaining if not new_issues([*order, i])), remaining[0])
        order.append(nxt)
        remaining.remove(nxt)

    warnings: list[str] = []
    for pos, i in enumerate(order):
        issues = new_issues([i])
        if not issues:
            continue
        slot, _, pick = chosen[i]
        issue_txt = ", ".join(_issue_text(k, v) for k, v in issues.items())
        before = order[:pos]
        providers = [j for j in before if not new_issues([j, i])] or before
        if providers:
            names = ", ".join(f"{chosen[j][2].label} ({chosen[j][0]})" for j in providers)
            warnings.append(
                f"Equip {names} before {pick.label} ({slot}): alone it leaves {issue_txt}."
            )
        else:
            warnings.append(
                f"{pick.label} ({slot}) alone leaves {issue_txt} until the rest of the cart "
                "is equipped."
            )
    return [chosen[i][0] for i in order], warnings


__all__ = [
    "CartEvaluator",
    "CartSlot",
    "CartSlotChoice",
    "JointCartReport",
    "cart_deficits",
    "cart_gain",
    "pob_cart_session",
    "solve_joint_cart",
]
