# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cache, lru_cache
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE, get_cache_dir
from poe2brain.crafting import mechanics
from poe2brain.crafting._linalg import solve_multi_rhs_linear, tarjan_sccs_active
from poe2brain.crafting.mechanics import (
    CurrencyRule,
    OmenEffect,
    OmenFlags,
    OmenRule,
    forced_mod_is_fractured,
    fracture_excludes_desecrated,
    omen_variants,
)
from poe2brain.crafting.pool import (
    MARK_OF_ABYSS_MOD_ID,
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    LeverEntry,
    ModEntry,
    ModPoolEngine,
    OperatorKind,
    OperatorSpec,
    PoolCatalog,
    TargetSpec,
    _norm_key,
    exact_three_choice_unveil_prob,
)
from poe2brain.models.crafting import TransferBranch, TransferPreview
from poe2brain.models.items import ItemRarity
from poe2brain.trade.price_snapshot import PriceSnapshot, load_offline_price_snapshot

# Concrete minima carry every tie as (required level, role, target index or side).
# Aggregated draw states only know whether a roll fell below the protected level.
Whittle = bool | tuple[tuple[int, str, int], ...]


def _whittle_minimum(
    state: CraftingState,
    specs: Sequence[TargetSpec],
    blocked_mask: int,
    protected: frozenset[str],
    jackpot_ids: frozenset[str] = frozenset(),
) -> Whittle:
    if state.rarity != ItemRarity.RARE:
        return False
    removable = [m for m in state.mods if not m.fractured]
    level = min((m.required_level for m in removable), default=None)
    ties = []
    for m in removable:
        if m.required_level != level:
            continue
        side = 1 if m.affix_side == AffixSide.PREFIX else 2
        hit = next((i for i, sp in enumerate(specs) if m.mod_id in sp.matching_mod_ids), None)
        block = next(
            (
                i
                for i, sp in enumerate(specs)
                if blocked_mask & (1 << i) and sp.family_id in m.families
            ),
            None,
        )
        if hit is not None:
            ties.append((level, "hit", hit))
        elif block is not None:
            ties.append((level, "block", block))
        elif m.mod_id in protected:
            ties.append((level, "protected", side))
        elif m.mod_id in jackpot_ids:
            ties.append((level, "jackpot", side))
        else:
            ties.append((level, "desecrated" if m.is_desecrated else "junk", side))
    # A minimum consisting solely of hits is already encoded by the hit and lock masks.
    return tuple(sorted(ties)) if any(t[1] != "hit" for t in ties) else False


@lru_cache(maxsize=4096)
def _minimum_shares(
    distributions: tuple[tuple[tuple[int, int], ...], ...],
    threshold: int,
) -> tuple[float, ...]:
    """Integrate tied minima for pooled rolls, conditional on a level below threshold."""
    weights = [dict(d) for d in distributions]
    above = [sum(d.values()) for d in weights]
    shares = [0.0] * len(weights)
    for level in sorted({lvl for d in weights for lvl in d if lvl < threshold}):
        equal = [d.get(level, 0) for d in weights]
        for i, w in enumerate(equal):
            above[i] -= w
        for i, w in enumerate(equal):
            if not w:
                continue
            # Coefficient k counts outcomes with k other mods tied at this minimum.
            counts = [w]
            for j, other in enumerate(equal):
                if i == j:
                    continue
                counts.append(0)
                for k in range(len(counts) - 1, 0, -1):
                    counts[k] = counts[k] * above[j] + counts[k - 1] * other
                counts[0] *= above[j]
            shares[i] += sum(c / k for k, c in enumerate(counts, 1))
    total = sum(shares)
    return tuple(p / total for p in shares) if total else ()


def _pooled_whittle(
    bucket: Any,
    blocks: Sequence[int],
    prefixes: int,
    suffixes: int,
    threshold: int,
) -> tuple[dict[int, float], float, float]:
    levels = (
        tuple(bucket.blk_lvls[i] for i in blocks)
        + (bucket.junk_p_lvls,) * prefixes
        + (bucket.junk_s_lvls,) * suffixes
    )
    shares = _minimum_shares(levels, threshold)
    end = len(blocks) + prefixes
    return (
        dict(zip(blocks, shares, strict=False)),
        sum(shares[len(blocks) : end]),
        sum(shares[end:]),
    )


@dataclass(frozen=True, slots=True)
class ForgeLocks:
    """Non-target locked slots in addition to the locked target mask."""

    prefixes: int
    suffixes: int


@dataclass(frozen=True, slots=True)
class PendingTransfer:
    """The next action depends on where the orb landed, before the bench reveal."""

    remaining_marks: int

    @property
    def direct(self) -> bool:
        return self.remaining_marks == 0


FractureState = bool | ForgeLocks | PendingTransfer

# Abstract MDP state tuple:
# (rarity_int, hit_mask, blocked_mask, P, S, has_desecrated, has_fractured,
#  locked_hit_mask, whittle_minimum, no_tags)
# where rarity_int in {0: NORMAL, 1: MAGIC, 2: RARE}, and has_desecrated in
# {0: none, 1: desecrated_junk_prefix, 2: desecrated_junk_suffix, 3 + i: desecrated target i}.
MdpState = tuple[int, int, int, int, int, int, FractureState, int, Whittle, tuple[str, ...]]

_RARITY_TO_INT: dict[ItemRarity, int] = {
    ItemRarity.NORMAL: 0,
    ItemRarity.MAGIC: 1,
    ItemRarity.RARE: 2,
}
_INT_TO_RARITY: tuple[ItemRarity, ...] = (
    ItemRarity.NORMAL,
    ItemRarity.MAGIC,
    ItemRarity.RARE,
)

_DESEC_TARGET = 3


def _fracture_pool(state: tuple[int, ...] | MdpState, rule: CurrencyRule) -> tuple[int, int]:
    """Return eligible target bits and the total number of fracture candidates."""
    hits, count, desec = state[1], state[3] + state[4], state[5]
    if desec and fracture_excludes_desecrated(rule):
        count -= 1
        if desec >= _DESEC_TARGET:
            hits &= ~(1 << (desec - _DESEC_TARGET))
    return hits, count


_TERM_ID = 0
_RESTART_ACTION = -1
_INF = float("inf")


@dataclass(slots=True)
class PriceBook:
    prices_by_key: dict[str, float]
    divine_rate_ex: float | None
    snapshot: PriceSnapshot | None = None
    used_fallback: bool = False

    @classmethod
    def build(
        cls,
        currency_prices_ex: dict[str, float] | None = None,
        *,
        use_fallback_prices: bool = True,
        league: str = DEFAULT_LEAGUE,
    ) -> PriceBook:
        """Caller prices first; gaps filled from the pinned or last cached market snapshot."""
        table: dict[str, float] = {}
        snapshot: PriceSnapshot | None = None
        if use_fallback_prices:
            snapshot = load_offline_price_snapshot(league, get_cache_dir())
            if snapshot is not None:
                table.update(
                    (_norm_key(k), float(v)) for k, v in snapshot.prices_ex.items() if v > 0
                )
        if currency_prices_ex:
            for k, v in currency_prices_ex.items():
                if v is not None and float(v) > 0:
                    table[_norm_key(k)] = float(v)

        table.setdefault("exalted_orb", 1.0)
        table.setdefault("exalted", 1.0)
        div_rate = table.get("divine_orb") or table.get("divine")
        return cls(
            prices_by_key=table,
            divine_rate_ex=div_rate if (div_rate and div_rate > 0) else None,
            snapshot=snapshot,
            used_fallback=snapshot is not None
            and (currency_prices_ex is None or len(currency_prices_ex) < 10),
        )

    def fallback_note(self) -> str | None:
        if not self.used_fallback or self.snapshot is None:
            return None
        age = self.snapshot.age_hours()
        age_txt = f", {age:.1f} h old" if age is not None else ""
        return (
            f"Unpriced items used {self.snapshot.source} prices "
            f"(as of {self.snapshot.as_of}{age_txt}); pass live prices for current quotes."
        )

    def price_of(self, lever: LeverEntry) -> float | None:
        direct = self.prices_by_key.get(lever.lever_id) or self.prices_by_key.get(
            _norm_key(lever.name)
        )
        return direct if direct is not None and direct > 0 else None

    def action_cost(
        self, lever: LeverEntry, omens: list[LeverEntry] | tuple[LeverEntry, ...]
    ) -> float | None:
        total = self.price_of(lever)
        if total is None:
            return None
        for om in omens:
            op = self.price_of(om)
            if op is None:
                return None
            total += op
        return total


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


@cache
def _shared_catalog() -> PoolCatalog:
    return PoolCatalog()


def _bone_family_for_base(base: BaseItemEntry) -> str | None:
    """Return SQLite-backed Desecration Bone family for `base` (kept for cross-module imports)."""
    return _shared_catalog().bone_family_for_base(base)


@dataclass(frozen=True, slots=True)
class MdpAction:
    action_idx: int
    lever: LeverEntry
    omens: tuple[LeverEntry, ...]
    kind: OperatorKind
    cost_ex: float
    floor: int
    side_con: AffixSide | None
    boss_con: str | None
    has_whittling: bool
    has_light: bool
    has_echoes: bool
    has_catalysing: bool
    has_greater_exalt: bool
    forced_mod: ModEntry | None
    forced_target_idx: int | None
    label: str
    lever_ids: tuple[str, ...]
    is_recovery: bool = False
    clicks: int = 1
    remaining_marks: int = 0
    transfer_cleanup: bool = False
    transfer_branches: tuple[TransferBranch, ...] = ()


_SOLVER_KIND_ORDER: tuple[OperatorKind, ...] = (
    OperatorKind.TRANSMUTE,
    OperatorKind.AUGMENT,
    OperatorKind.ALCHEMY,
    OperatorKind.REGAL,
    OperatorKind.EXALT,
    OperatorKind.CHAOS,
    OperatorKind.ANNUL,
)


def compile_solver_actions(
    solver: Any, specs: Sequence[TargetSpec], *, required_hits: int, has_jackpots: bool = False
) -> list[MdpAction]:
    """Compile priced solver actions from parsed currency/Omen rules.

    Shared by `CraftingMdpSolver` and `HypergraphSspSolver`; `solver` provides `engine`,
    `price_book`, `use_fallback_prices`, `use_catalyst`, `base`, `ilvl`, and implicit
    protection counts. Omens are kept only when the solver models their effect and they
    can beat the cheaper alternative (e.g. Greater Exaltation vs two Exalted Orbs).
    """
    engine: ModPoolEngine = solver.engine
    kernel = engine.kernel
    price_book = solver.price_book
    compiled: list[MdpAction] = []

    def _price(lever: LeverEntry) -> float | None:
        return price_book.price_of(lever)

    def _try_add(
        lever: LeverEntry,
        omen_rules: tuple[OmenRule, ...],
        kind: OperatorKind,
        *,
        forced_mod: ModEntry | None = None,
        forced_target_idx: int | None = None,
    ) -> None:
        omen_entries = tuple(engine.resolve_lever(r.lever_id) for r in omen_rules)
        cost = price_book.action_cost(lever, omen_entries)
        if cost is None or cost <= 0.0:
            return
        flags = OmenFlags.from_rules(omen_rules)
        label = " + ".join((lever.name, *(o.name for o in omen_entries)))
        compiled.append(
            MdpAction(
                action_idx=len(compiled),
                lever=lever,
                omens=omen_entries,
                kind=kind,
                cost_ex=cost,
                floor=lever.min_mod_level_floor or 1,
                side_con=flags.side_con,
                boss_con=flags.boss_con,
                has_whittling=flags.has_whittling,
                has_light=flags.has_light,
                has_echoes=flags.has_echoes,
                has_catalysing=flags.has_catalysing,
                has_greater_exalt=flags.has_greater_exalt,
                forced_mod=forced_mod,
                forced_target_idx=forced_target_idx,
                label=label,
                lever_ids=(lever.lever_id, *(o.lever_id for o in omen_entries)),
                is_recovery=kind == OperatorKind.ANNUL,
            )
        )

    desec_mod_ids = {m.mod_id for m in engine.get_mod_tiers(solver.base.poe2db_slug, "desecrated")}
    has_desec_target = any(bool(sp.matching_mod_ids & desec_mod_ids) for sp in specs)
    target_boss_tags = {
        e.boss_tag
        for sp in specs
        for e in sp.matching_entries
        if e.source_pool == "desecrated" and e.boss_tag is not None
    }

    def _models(op: OperatorSpec, rule: OmenRule) -> bool:
        effects = rule.effects
        if OmenEffect.SAME_TYPE in effects:
            return False
        if OmenEffect.DOUBLE in effects:
            if rule.target != OperatorKind.EXALT:
                return False
            omen_price, op_price = _price(engine.resolve_lever(rule.lever_id)), _price(op.lever)
            return omen_price is not None and op_price is not None and omen_price < op_price
        if OmenEffect.CONSUME_CATALYST in effects:
            return bool(solver.use_catalyst)
        if effects & {OmenEffect.REROLL_REVEAL, OmenEffect.GUARANTEE_BOSS}:
            return has_desec_target and (rule.boss is None or rule.boss in target_boss_tags)
        return True

    def _add_variants(op: OperatorSpec, **forced: Any) -> None:
        for omens in omen_variants(op.omen_rules, lambda r: _models(op, r)):
            _try_add(op.lever, omens, op.kind, **forced)

    for kind in _SOLVER_KIND_ORDER:
        for op in kernel.operators_of_kind(kind):
            _add_variants(op)

    for kind in (OperatorKind.REGULAR_ESSENCE, OperatorKind.PERFECT_ESSENCE_OR_ALLOY):
        cheapest: dict[int, tuple[float, OperatorSpec, ModEntry]] = {}
        for op in kernel.operators_of_kind(kind):
            forced = engine._lookup_forced_mod_entry(solver.base, op.lever)
            if forced is None or forced.mod_id == MARK_OF_ABYSS_MOD_ID:
                continue
            cost = _price(op.lever)
            if cost is None or cost <= 0:
                continue
            for ti, tsp in enumerate(specs):
                if forced.mod_id in tsp.matching_mod_ids:
                    prev = cheapest.get(ti)
                    if prev is None or cost < prev[0]:
                        cheapest[ti] = (cost, op, forced)
        for ti, (_, op, fmod) in cheapest.items():
            _add_variants(op, forced_mod=fmod, forced_target_idx=ti)

    if required_hits >= 2 or (solver.imp_prot_p + solver.imp_prot_s) > 0:
        for op in kernel.operators_of_kind(OperatorKind.FRACTURE):
            _try_add(op.lever, (), OperatorKind.FRACTURE)

    for op in kernel.operators_of_kind(OperatorKind.DESECRATION_BONE):
        if op.rule.unmodeled_outcomes or not engine.lever_matches_base_class(solver.base, op.lever):
            continue
        if op.max_item_level is not None and solver.ilvl > op.max_item_level:
            continue
        _add_variants(op)

    # Only the concrete input has exact tier identities. A guaranteed conversion can
    # terminate here, but must never leak into a later state with the same hit mask.
    initial = solver.init_state
    if any(m.pending_mark or m.mod_id.startswith("Unknown_") for m in initial.mods):
        return compiled
    missing = [sp for sp in specs if not sp.is_satisfied_by(initial)]
    if (
        initial.rarity == ItemRarity.RARE
        and len(missing) == 1
        and len(specs) == required_hits
        and not solver.imp_prot_p
        and not solver.imp_prot_s
    ):
        protected = {mid for sp in specs if sp not in missing for mid in sp.matching_mod_ids}
        for kind in (OperatorKind.RESIST_FLUX, OperatorKind.UPGRADING_FORGEMARK):
            for op in kernel.operators_of_kind(kind):
                if (
                    _price(op.lever) is None
                    or not engine.lever_matches_base_class(solver.base, op.lever)
                    or (op.max_item_level and solver.ilvl > op.max_item_level)
                ):
                    continue
                result = engine.evaluate_action(
                    initial,
                    set(missing[0].matching_mod_ids),
                    op.lever.name,
                    protected_mod_ids=protected,
                )
                if result.hit_probability != 1 or result.collateral_remove_probability:
                    continue
                _try_add(op.lever, (), kind)
                if kind == OperatorKind.UPGRADING_FORGEMARK:
                    compiled[-1] = replace(
                        compiled[-1],
                        clicks=2,
                        label=f"{op.lever.name} on {missing[0].family_id} → reforge",
                    )

    if any(
        sp.matching_entries
        and all(m.required_level > initial.ilvl for m in sp.matching_entries)
        and any(
            (nxt := kernel.upgrade_tier(initial, mod)) and nxt.mod_id in sp.matching_mod_ids
            for mod in initial.mods
        )
        for sp in missing
    ) and not any(a.kind == OperatorKind.UPGRADING_FORGEMARK for a in compiled):
        raise ValueError(
            "This tier is above the natural item level. Finish other targets first and "
            "supply a price for an eligible Upgrading Forgemark."
        )

    marks = [
        op
        for op in kernel.operators_of_kind(OperatorKind.FORGEMARK)
        if engine.lever_matches_base_class(solver.base, op.lever)
        and solver.ilvl >= op.min_mod_level
        and (op.max_item_level is None or solver.ilvl <= op.max_item_level)
        and _price(op.lever) is not None
    ]
    for op in marks:
        # A failed one-shot finish consumes the base. Only offer it if restart is legal.
        if solver.can_restart:
            for side in (AffixSide.PREFIX, AffixSide.SUFFIX):
                _try_add(op.lever, (), op.kind)
                compiled[-1] = replace(
                    compiled[-1],
                    side_con=side,
                    floor=op.min_mod_level,
                    label=f"{op.lever.name} on unwanted {side.value} → reforge",
                    clicks=2,
                )

    if (
        solver.exploit_mode
        and mechanics.FRACTURE_TRANSFER_AVAILABLE
        and marks
        and required_hits >= 2
        and len(set(solver.spec_is_prefix)) == 1
        and not (solver.imp_prot_p or solver.imp_prot_s or has_jackpots)
    ):
        side = AffixSide.SUFFIX if solver.spec_is_prefix[0] else AffixSide.PREFIX
        _compile_transfer_actions(compiled, engine, initial, price_book, side)
        if (
            initial.rarity == ItemRarity.MAGIC
            and initial.prefix_count == initial.suffix_count == 1
            and not initial.has_fractured
            and not initial.has_desecrated
            and len(missing) == len(specs) - 1
            and any(a.transfer_branches for a in compiled)
        ):
            _compile_mark_preparation(compiled, engine, initial, price_book, side)
    return compiled


def _compile_mark_preparation(
    compiled: list[MdpAction],
    engine: ModPoolEngine,
    state: CraftingState,
    prices: PriceBook,
    side: AffixSide,
) -> None:
    """On a concrete magic base, force two expendable lines opposite the keeper."""
    candidates = []
    for op in engine.kernel.operators_of_kind(OperatorKind.REGULAR_ESSENCE):
        price = prices.price_of(op.lever)
        if price is None or (op.max_item_level and state.ilvl > op.max_item_level):
            continue
        forced = engine._lookup_forced_mod_entry(state.base, op.lever)
        if not forced or forced.affix_side != side or forced.mod_id == MARK_OF_ABYSS_MOD_ID:
            continue
        if not engine.kernel.can_apply_forced_mod(state, forced, ItemRarity.RARE):
            continue
        rare = state.clone()
        rare.rarity = ItemRarity.RARE
        rare.mods.append(CraftingMod.from_entry(forced))
        for exalt in compiled:
            if exalt.kind != OperatorKind.EXALT or exalt.side_con != side or len(exalt.omens) != 1:
                continue
            if engine.eligible_pool(rare, side_constraint=side, min_mod_level=exalt.floor):
                candidates.append((price + exalt.cost_ex, op.lever, exalt))
    if candidates:
        cost, essence, exalt = min(candidates, key=lambda c: c[0])
        compiled.append(
            replace(
                exalt,
                action_idx=len(compiled),
                kind=OperatorKind.MARK_PREPARATION,
                lever_ids=(essence.lever_id, *exalt.lever_ids),
                cost_ex=cost,
                clicks=2,
                label=f"{essence.name} → {exalt.label} (fill {side.value} slots)",
            )
        )


def _transfer_materials(
    engine: ModPoolEngine, state: CraftingState, prices: PriceBook, sides: list[AffixSide]
) -> list[LeverEntry]:
    """Fill each chosen slot with the cheapest legal mark. A blood vial may replace one suffix."""

    def priced(kind: OperatorKind) -> list[OperatorSpec]:
        return [
            op
            for op in engine.kernel.operators_of_kind(kind)
            if engine.lever_matches_base_class(state.base, op.lever)
            and state.ilvl >= op.min_mod_level
            and (op.max_item_level is None or state.ilvl <= op.max_item_level)
            and prices.price_of(op.lever) is not None
        ]

    candidates = priced(OperatorKind.FORGEMARK)
    if not candidates:
        return []
    mark = min(candidates, key=lambda op: prices.price_of(op.lever)).lever
    materials = [mark] * len(sides)
    blood = [op for op in priced(OperatorKind.BLOODMARK) if op.rule.side in sides]
    if blood:
        vial = min(blood, key=lambda op: prices.price_of(op.lever))
        if prices.price_of(vial.lever) < prices.price_of(mark):
            materials[sides.index(vial.rule.side)] = vial.lever
    return materials


def transfer_preview(
    engine: ModPoolEngine,
    state: CraftingState,
    specs: Sequence[TargetSpec],
    prices: PriceBook,
    exploit_mode: bool,
) -> TransferPreview | None:
    """Quote just the target lock, even when the starting item already satisfies that goal."""
    if not (exploit_mode and mechanics.FRACTURE_TRANSFER_AVAILABLE):
        return None
    if (
        state.rarity != ItemRarity.RARE
        or state.has_fractured
        or state.has_desecrated
        or any(m.pending_mark or m.mod_id.startswith("Unknown_") for m in state.mods)
    ):
        return None
    fracture = next(iter(engine.kernel.operators_of_kind(OperatorKind.FRACTURE)), None)
    if not fracture or len(state.mods) != fracture.rule.min_mods:
        return None
    keep = [
        i for i, m in enumerate(state.mods) if any(m.mod_id in sp.matching_mod_ids for sp in specs)
    ]
    if len(keep) != 1:
        return None
    slots = [i for i in range(len(state.mods)) if i != keep[0]]
    sides = [state.mods[i].affix_side for i in slots]
    materials = _transfer_materials(engine, state, prices, sides)
    orb = prices.price_of(fracture.lever)
    cost = (orb + sum(prices.price_of(m) for m in materials)) if orb and materials else None
    p = 1 / len(state.mods)
    return {
        "exploit_mode": True,
        "warning": mechanics.TRANSFER_WARNING,
        "keep_mod_index": keep[0] + 1,
        "mark_mod_indices": [i + 1 for i in slots],
        "marks": [m.name for m in materials] or None,
        "then": f"{fracture.lever.name} before reveal. Add no other affix.",
        "direct_probability": p,
        "transfer_probability": 1 - p,
        "target_lock_probability_if_unpatched": 1.0,
        "setup_cost_exalted": cost,
        "on_direct": "Annul unlocked marks only after confirming the target is locked.",
        "on_mark": "Reforge all remaining marks. Every revealed roll locks too.",
        "can_prune_safely": len(set(sides)) == 1 and sides[0] != state.mods[keep[0]].affix_side,
    }


def _compile_transfer_actions(
    compiled: list[MdpAction],
    engine: ModPoolEngine,
    state: CraftingState,
    prices: PriceBook,
    side: AffixSide,
) -> None:
    """Opposite-side extra locks cannot block the requested families in this subgraph."""
    kernel = engine.kernel
    fracture = next((a for a in compiled if a.kind == OperatorKind.FRACTURE), None)
    annul = next((a for a in compiled if a.kind == OperatorKind.ANNUL and not a.omens), None)
    selective = next(
        (
            a
            for a in compiled
            if a.kind == OperatorKind.ANNUL and a.side_con == side and len(a.omens) == 1
        ),
        None,
    )
    if fracture and annul:
        count = kernel.operator_for(fracture.lever).rule.min_mods - 1
        materials = _transfer_materials(engine, state, prices, [side] * count)
        label = " + ".join(m.name for m in materials)
        # Direct hit: remove all the unlocked marks. On a miss compare keeping the
        # whole batch vs pruning first. Each branch gets its own continuation state.
        cleanups = {}
        for keep in range(count + 1):
            n = count - keep
            removal = annul if keep == 0 else selective
            if n and not removal:
                continue
            cost = n * removal.cost_ex if n else 0.0
            desc = f"{n} × ({removal.label})" if n else ""
            if keep:
                desc += (" → " if n else "") + f"Reforge {keep} mark(s)"
            cleanups[keep] = replace(
                removal or fracture,
                action_idx=len(compiled),
                kind=OperatorKind.FRACTURE_TRANSFER,
                transfer_cleanup=True,
                remaining_marks=keep,
                side_con=side,
                clicks=n + int(keep > 0),
                cost_ex=cost,
                lever_ids=removal.lever_ids * n if n else (),
                label=desc,
                is_recovery=False,
            )
            compiled.append(cleanups[keep])
        for keep in cleanups:
            if not keep:
                continue
            branches: tuple[TransferBranch, ...] = tuple(
                {
                    "orb_lands_on": "pending_mark" if n else "target",
                    "probability": (count if n else 1) / (count + 1),
                    "then": cleanups[n].label,
                    "cleanup_cost_exalted": cleanups[n].cost_ex,
                    "final_locks": 1 + n,
                }
                for n in (0, keep)
            )
            compiled.append(
                replace(
                    fracture,
                    action_idx=len(compiled),
                    kind=OperatorKind.FRACTURE_TRANSFER,
                    remaining_marks=keep,
                    transfer_branches=branches,
                    side_con=side,
                    clicks=count + 1,
                    lever_ids=(*(m.lever_id for m in materials), *fracture.lever_ids),
                    cost_ex=fracture.cost_ex + sum(prices.price_of(m) for m in materials),
                    label=f"{mechanics.TRANSFER_WARNING} | Mark all {side.value} slots ({label}), "
                    f"then {fracture.label} BEFORE reveal",
                )
            )


@dataclass(slots=True)
class _PoolBucket:
    w_p: int
    w_s: int
    hit_w: tuple[int, ...]
    blk_w: tuple[int, ...]
    blk_lvls: tuple[tuple[tuple[int, int], ...], ...]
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
class _StateTransitions:
    action_idx: int
    cost_ex: float
    # Pairs of (next_state_id, probability). next_state_id == -1 denotes penalty/brick fallback.
    outcomes: tuple[tuple[int, float], ...]
    extra_penalty_ex: float = 0.0


@dataclass(slots=True)
class MdpSolution:
    states: list[MdpState | None]
    state_to_id: dict[MdpState, int]
    actions: list[MdpAction]
    transitions: list[list[_StateTransitions]]
    values: list[float]
    alphas: list[float]
    betas: list[float]
    policy: list[int]  # action_idx, or _RESTART_ACTION (-1), or -2 (terminal/unreachable)
    restart_cost_ex: float
    normal_state_id: int | None
    init_state_id: int
    can_restart: bool
    specs: list[TargetSpec]
    full_hit_mask: int
    solver: CraftingMdpSolver

    def action_for_state(self, abs_state: MdpState) -> MdpAction | None:
        sid = self.state_to_id.get(abs_state)
        if sid is None and abs_state[8]:
            sid = self.state_to_id.get(
                (
                    abs_state[0],
                    abs_state[1],
                    abs_state[2],
                    abs_state[3],
                    abs_state[4],
                    abs_state[5],
                    abs_state[6],
                    abs_state[7],
                    False,
                    abs_state[9],
                )
            )
        if sid is None or sid == _TERM_ID:
            return None
        act_idx = self.policy[sid]
        if act_idx < 0:
            return None
        return self.actions[act_idx]

    def q_value_for_action(
        self,
        state_id: int,
        lever_name: str,
        omens: Sequence[str],
    ) -> tuple[float, float, float] | None:
        """Return `(q_total_ex, miss_cost_ex, hit_prob)` for `(state_id, lever, omens)`."""
        key_om = tuple(omens)
        for tr in self.transitions[state_id]:
            act = self.actions[tr.action_idx]
            if act.transfer_branches:
                continue  # A mark batch and an ordinary Fracturing Orb have different costs.
            if act.lever.name == lever_name and tuple(o.name for o in act.omens) == key_om:
                return self._decompose_q(state_id, tr)
        return None

    def eval_single_action_q(
        self,
        state_id: int,
        lever: LeverEntry,
        omens: tuple[LeverEntry, ...],
        cost_ex: float,
    ) -> tuple[float, float, float] | None:
        """Compute exact Bellman `(q_total_ex, miss_cost_ex, hit_prob)` for any legal action."""
        existing = self.q_value_for_action(state_id, lever.name, [o.name for o in omens])
        if existing is not None:
            return existing
        st = self.states[state_id]
        if st is None:
            return None
        spec = self.solver.engine.kernel.operator_for(lever)
        if spec is None:
            return None
        flags = spec.omen_flags(omens)
        forced_mod: ModEntry | None = None
        forced_ti: int | None = None
        if spec.is_deterministic_forced:
            forced_mod = self.solver.engine._lookup_forced_mod_entry(self.solver.base, lever)
            if forced_mod is not None:
                for ti, tsp in enumerate(self.specs):
                    if forced_mod.mod_id in tsp.matching_mod_ids:
                        forced_ti = ti
                        break
        tmp_act = MdpAction(
            action_idx=-1,
            lever=lever,
            omens=omens,
            kind=spec.kind,
            cost_ex=cost_ex,
            floor=spec.min_mod_level,
            side_con=flags.side_con,
            boss_con=flags.boss_con,
            has_whittling=flags.has_whittling,
            has_light=flags.has_light,
            has_echoes=flags.has_echoes,
            has_catalysing=flags.has_catalysing,
            has_greater_exalt=flags.has_greater_exalt,
            forced_mod=forced_mod,
            forced_target_idx=forced_ti,
            label=lever.name,
            lever_ids=(lever.lever_id, *(o.lever_id for o in omens)),
        )
        expanded = self.solver._expand_action(st, tmp_act)
        if expanded is None:
            return None
        raw_outcomes, extra_pen = expanded
        if not raw_outcomes:
            return None

        cur_hit = st[1]
        q_total = cost_ex + extra_pen
        p_hit = 0.0
        miss_ev = extra_pen
        for nxt_st, prob in raw_outcomes:
            if prob <= 0.0:
                continue
            if nxt_st[1] == self.full_hit_mask:
                p_hit += prob
                continue
            nid = self.state_to_id.get(nxt_st)
            if nid is None and nxt_st[8]:
                nid = self.state_to_id.get(
                    (
                        nxt_st[0],
                        nxt_st[1],
                        nxt_st[2],
                        nxt_st[3],
                        nxt_st[4],
                        nxt_st[5],
                        nxt_st[6],
                        nxt_st[7],
                        False,
                        nxt_st[9],
                    )
                )
            v_nxt = self.values[nid] if nid is not None else self.restart_cost_ex
            if not math.isfinite(v_nxt):
                return None
            q_total += prob * v_nxt
            if nxt_st[1].bit_count() > cur_hit.bit_count():
                p_hit += prob
            else:
                miss_ev += prob * v_nxt
        return q_total, miss_ev, p_hit

    def _decompose_q(self, state_id: int, tr: _StateTransitions) -> tuple[float, float, float]:
        cur_state = self.states[state_id]
        cur_hit_cnt = cur_state[1].bit_count() if cur_state is not None else 0
        q_total = tr.cost_ex + tr.extra_penalty_ex
        p_hit = 0.0
        miss_ev = tr.extra_penalty_ex
        for nxt_id, prob in tr.outcomes:
            v_nxt = self.values[nxt_id]
            q_total += prob * v_nxt
            if nxt_id == _TERM_ID:
                p_hit += prob
            else:
                nxt_st = self.states[nxt_id]
                nxt_hit_cnt = nxt_st[1].bit_count() if nxt_st is not None else 0
                if nxt_hit_cnt > cur_hit_cnt:
                    p_hit += prob
                else:
                    miss_ev += prob * v_nxt
        return q_total, miss_ev, p_hit


class _HitMaskTagsMixin:
    k: int
    base_no_tags: tuple[str, ...]
    spec_adds_no_tags: tuple[tuple[str, ...], ...]
    _no_tags_cache: dict[int, tuple[str, ...]]

    def _crafted_capacity(self, hit_mask: int, mod_count: int) -> bool:
        # Tracked crafted targets leave the mask when removed. For anonymous rolls
        # reserve capacity until the remaining junk slots prove they were removed.
        crafted = {m.mod_id for m in self.init_state.mods if m.crafted}
        target_bits = 0
        for i, ids in enumerate(self.spec_ids):
            if crafted & ids:
                target_bits |= 1 << i
        junk = max(0, self.init_state.crafted_count - target_bits.bit_count())
        for action in self.actions:
            if (
                action.forced_target_idx is not None
                and self.engine.kernel.operator_for(action.lever).rule.adds_crafted
            ):
                target_bits |= 1 << action.forced_target_idx
        occupied = (hit_mask & target_bits).bit_count() + min(
            junk, max(0, mod_count - hit_mask.bit_count())
        )
        return occupied < self.init_state.crafted_modifier_limit

    def _initial_recipes(self, initial, intern, transition):
        """Only the original item has known tiers and exact Essence family conflicts."""
        recipes = []
        for act in self.actions:
            if act.kind == OperatorKind.MARK_PREPARATION:
                prefix = act.side_con == AffixSide.PREFIX
                # The two expendable rolls are opposite every goal and no jackpots are tracked.
                dest = intern(
                    (
                        2,
                        initial[1],
                        0,
                        initial[3] + 2 * prefix,
                        initial[4] + 2 * (not prefix),
                        *initial[5:],
                    )
                )
                if dest < 0:
                    continue
            elif act.kind in (OperatorKind.RESIST_FLUX, OperatorKind.UPGRADING_FORGEMARK):
                dest = _TERM_ID
            else:
                continue
            recipes.append(transition(act.action_idx, act.cost_ex, ((dest, 1.0),)))
        return recipes

    def _forge_outcomes(self, state, act, fracture, *, is_last, pack):
        """Shared v1/v2 transitions. Keep each conditional cleanup cost on its own edge."""
        rarity, hit, block, p, s, desec = state[:6]
        if rarity != 2 or desec:
            return []
        prefix = act.side_con == AffixSide.PREFIX
        if act.kind == OperatorKind.FRACTURE_TRANSFER:
            if isinstance(fracture, PendingTransfer):
                if not act.transfer_cleanup or fracture.remaining_marks != act.remaining_marks:
                    return []
                extra = fracture.remaining_marks
                locks = ForgeLocks(extra, 0) if prefix else ForgeLocks(0, extra)
                return [
                    (
                        pack(
                            hit,
                            0,
                            p if not prefix else extra,
                            s if prefix else extra,
                            locks if extra else True,
                            hit,
                        ),
                        1.0,
                    )
                ]
            if (
                fracture
                or act.transfer_cleanup
                or block
                or hit.bit_count() != 1
                or p + s != len(act.lever_ids)
                or (s if prefix else p) != 1
            ):
                return []
            return [
                (
                    pack(hit, 0, p, s, PendingTransfer(0 if direct else act.remaining_marks), hit),
                    prob,
                )
                for direct, prob in ((True, 1 / (p + s)), (False, 1 - 1 / (p + s)))
            ]
        if fracture or not is_last or self.imp_prot_p or self.imp_prot_s:
            return []
        hp, hs, bp, bs = self._mask_side_counts(hit, block)
        if (p <= hp and prefix) or (s <= hs and not prefix):
            return []
        # Remove a same-family blocker first. A different remaining blocker prevents a finish.
        if block and (bp if prefix else bs) != block.bit_count():
            return []
        sub = pack(hit, 0, p - prefix, s - (not prefix), False, 0)
        draws = self._single_draw_dist(sub, next_rarity_int=2, side_con=None, floor=act.floor)
        # All non-goal outcomes go to the graph's restart node (locked miss).
        return [(pack(n[1], n[2], n[3], n[4], True, n[1] & ~hit), pr) for n, pr in draws]

    def _no_tags_for_hit_mask(self, hit_mask: int) -> tuple[str, ...]:
        cached = self._no_tags_cache.get(hit_mask)
        if cached is not None:
            return cached
        tags = set(self.base_no_tags)
        for i in range(self.k):
            if hit_mask & (1 << i):
                tags.update(self.spec_adds_no_tags[i])
        res = tuple(sorted(tags))
        self._no_tags_cache[hit_mask] = res
        return res


class CraftingMdpSolver(_HitMaskTagsMixin):
    """Exact Howard Policy Iteration Bellman MDP solver over compact PoE2 crafting states."""

    def __init__(
        self,
        engine: ModPoolEngine,
        base: BaseItemEntry,
        ilvl: int,
        specs: list[TargetSpec],
        price_book: PriceBook,
        base_cost_ex: float,
        *,
        can_restart: bool,
        use_fallback_prices: bool,
        init_state: CraftingState,
        extra_protected_mods: Sequence[CraftingMod] = (),
        extra_protected_penalty_ex: float = 0.0,
        exploit_mode: bool = False,
    ) -> None:
        self.exploit_mode = exploit_mode
        self.engine = engine
        self.base = base
        self.ilvl = ilvl
        self.specs = list(specs)
        self.k = len(specs)
        self.full_hit_mask = (1 << self.k) - 1
        self.price_book = price_book
        self.base_cost_ex = base_cost_ex
        self.can_restart = can_restart
        self.use_fallback_prices = use_fallback_prices
        self.init_state = init_state
        self.max_p = base.max_prefixes
        self.max_s = base.max_suffixes
        self.use_catalyst = bool(init_state.quality > 0 and init_state.catalyst_tag)
        self.catalyst_tag = init_state.catalyst_tag
        self.quality = init_state.quality

        self.spec_is_prefix: tuple[bool, ...] = tuple(
            sp.affix_side == AffixSide.PREFIX for sp in specs
        )
        # A target only rollable from the Desecrated pool makes Desecration mandatory, so
        # restarting is never a cheaper substitute for it.
        self.needs_desecration = any(
            sp.matching_entries and all(e.source_pool == "desecrated" for e in sp.matching_entries)
            for sp in specs
        )
        self.spec_fams: tuple[str, ...] = tuple(sp.family_id for sp in specs)
        self.spec_ids: tuple[frozenset[str], ...] = tuple(sp.matching_mod_ids for sp in specs)
        self.spec_adds_no_tags: tuple[tuple[str, ...], ...] = tuple(
            tuple(sorted(t for t in sp.matching_entries[0].adds_tags if t.startswith("no_")))
            if sp.matching_entries
            else ()
            for sp in specs
        )

        # Hit required levels (prefer concrete level if already present on init_state)
        hit_lvls: list[int] = []
        for sp in specs:
            concrete = [
                m.required_level for m in init_state.mods if m.mod_id in sp.matching_mod_ids
            ]
            if concrete:
                hit_lvls.append(min(concrete))
            elif sp.matching_entries:
                hit_lvls.append(min(e.required_level for e in sp.matching_entries))
            else:
                hit_lvls.append(1)
        self.spec_hit_req_lvls: tuple[int, ...] = tuple(hit_lvls)

        # Fixed non-target fractured mods & implicit protected non-target mods on starting_state
        all_spec_ids = {mid for sp in specs for mid in sp.matching_mod_ids}
        self.fixed_frac_junk_p = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids and m.affix_side == AffixSide.PREFIX
        )
        self.fixed_frac_junk_s = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids and m.affix_side == AffixSide.SUFFIX
        )
        self.fixed_extra_fams: frozenset[str] = frozenset(
            f
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_spec_ids
            for f in m.families
        ) | frozenset(f for m in extra_protected_mods for f in m.families)

        self.imp_prot_p = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.PREFIX
        )
        self.imp_prot_s = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.SUFFIX
        )
        self.protected_ids = frozenset(m.mod_id for m in extra_protected_mods)
        self.imp_min_lvl = min(
            (m.required_level for m in extra_protected_mods if not m.fractured), default=999
        )
        self.imp_penalty_ex = extra_protected_penalty_ex

        base_no = {t for t in base.tags if t.startswith("no_")}
        for m in init_state.mods:
            if m.fractured and m.mod_id not in all_spec_ids:
                base_no.update(t for t in m.adds_tags if t.startswith("no_"))
        self.base_no_tags: tuple[str, ...] = tuple(sorted(base_no))

        self._no_tags_cache: dict[int, tuple[str, ...]] = {}
        self._pool_cache: dict[tuple[Any, ...], _PoolBucket] = {}
        self._single_draw_cache: dict[tuple[Any, ...], list[tuple[MdpState, float]]] = {}
        self._alchemy_cache: dict[AffixSide | None, list[tuple[MdpState, float]]] = {}
        self._unveil_cache: dict[
            tuple[Any, ...], tuple[float, list[tuple[int, float]], float, float]
        ] = {}

        # Precompute which targets have non-target blocking tiers in the normal pool
        self.has_blocking_tiers: list[bool] = [False] * self.k
        normal_mods = engine.get_mod_tiers(base.poe2db_slug, "normal")
        for i, sp in enumerate(specs):
            for m in normal_mods:
                if (
                    m.required_level <= ilvl
                    and m.weight > 0
                    and m.family_id == sp.family_id
                    and m.mod_id not in sp.matching_mod_ids
                ):
                    self.has_blocking_tiers[i] = True
                    break

        self.actions: list[MdpAction] = self._compile_actions()
        self._has_perf_ess: bool = any(
            a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY for a in self.actions
        )
        self._prefix_target_mask: int = sum(
            (1 << i) for i in range(self.k) if self.spec_is_prefix[i]
        )
        self._suffix_target_mask: int = sum(
            (1 << i) for i in range(self.k) if not self.spec_is_prefix[i]
        )
        self._forge_actions = [
            a
            for a in self.actions
            if a.kind in (OperatorKind.FORGEMARK, OperatorKind.FRACTURE_TRANSFER)
        ]
        self._actions_normal: list[MdpAction] = [
            a for a in self.actions if a.kind in (OperatorKind.TRANSMUTE, OperatorKind.ALCHEMY)
        ]
        self._actions_magic: list[MdpAction] = [
            a
            for a in self.actions
            if (
                a.kind
                in (
                    OperatorKind.AUGMENT,
                    OperatorKind.REGAL,
                    OperatorKind.REGULAR_ESSENCE,
                    OperatorKind.ALCHEMY,
                )
                or (a.kind == OperatorKind.ANNUL and not a.has_light and a.side_con is None)
            )
        ]
        self._actions_rare_exalt: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.EXALT
        ]
        self._actions_rare_chaos: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.CHAOS
        ]
        self._actions_rare_annul: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.ANNUL
        ]
        self._actions_rare_perf: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        ]
        self._actions_rare_frac: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.FRACTURE
        ]
        self._actions_rare_bone: list[MdpAction] = [
            a for a in self.actions if a.kind == OperatorKind.DESECRATION_BONE
        ]

    def _min_hit_req_lvl(self, hit_mask: int, locked_hit_mask: int) -> int:
        lvls = [
            self.spec_hit_req_lvls[i]
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_hit_mask & (1 << i))
        ]
        if self.imp_prot_p + self.imp_prot_s > 0:
            lvls.append(self.imp_min_lvl)
        return min(lvls) if lvls else 999

    def abstract_state(self, state: CraftingState) -> MdpState:
        hit_mask = 0
        blocked_mask = 0
        locked_hit_mask = 0
        for i, sp in enumerate(self.specs):
            if sp.is_satisfied_by(state):
                hit_mask |= 1 << i
                if any(m.fractured and m.mod_id in sp.matching_mod_ids for m in state.mods):
                    locked_hit_mask |= 1 << i
            elif sp.is_family_blocked_by_junk(state):
                blocked_mask |= 1 << i

        desec_flag = 0
        for mod in state.mods:
            if mod.is_desecrated:
                desec_flag = next(
                    (_DESEC_TARGET + i for i, ids in enumerate(self.spec_ids) if mod.mod_id in ids),
                    1 if mod.affix_side == AffixSide.PREFIX else 2,
                )

        rarity_int = _RARITY_TO_INT.get(state.rarity, 2)
        can_whittle = _whittle_minimum(state, self.specs, blocked_mask, self.protected_ids)
        no_tags = self._no_tags_for_hit_mask(hit_mask)
        return (
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            desec_flag,
            state.has_fractured,
            locked_hit_mask,
            can_whittle,
            no_tags,
        )

    def _canonicalize_whittle(
        self,
        rarity_int: int,
        hit_mask: int,
        blocked_mask: int,
        p_cnt: int,
        s_cnt: int,
        has_fractured: bool,
        locked_hit_mask: int,
        can_whittle: Whittle,
    ) -> Whittle:
        if rarity_int != 2 or not can_whittle:
            return False
        unfrac_hits = (hit_mask & ~locked_hit_mask).bit_count() + self.imp_prot_p + self.imp_prot_s
        if unfrac_hits <= 0:
            return False
        hit_p, hit_s, _, _ = self._mask_side_counts(hit_mask, blocked_mask)
        rem_nonhits = (p_cnt - hit_p - self.imp_prot_p - self.fixed_frac_junk_p) + (
            s_cnt - hit_s - self.imp_prot_s - self.fixed_frac_junk_s
        )
        if isinstance(has_fractured, ForgeLocks):
            rem_nonhits -= has_fractured.prefixes + has_fractured.suffixes
        elif (
            has_fractured
            and locked_hit_mask == 0
            and self.fixed_frac_junk_p + self.fixed_frac_junk_s == 0
        ):
            rem_nonhits -= 1
        return can_whittle if rem_nonhits > 0 else False

    def _mask_side_counts(self, hit_mask: int, blocked_mask: int) -> tuple[int, int, int, int]:
        hp = hs = bp = bs = 0
        for i in range(self.k):
            bit = 1 << i
            if hit_mask & bit:
                if self.spec_is_prefix[i]:
                    hp += 1
                else:
                    hs += 1
            elif blocked_mask & bit:
                if self.spec_is_prefix[i]:
                    bp += 1
                else:
                    bs += 1
        return hp, hs, bp, bs

    def _compile_actions(self) -> list[MdpAction]:
        return compile_solver_actions(self, self.specs, required_hits=self.k)

    def _get_pool_bucket(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        *,
        source_pool: str = "normal",
        boss_tag: str | None = None,
        floor: int = 1,
        use_catalyst: bool = False,
    ) -> _PoolBucket:
        key = (no_tags, occ_mask, source_pool, boss_tag, floor, use_catalyst)
        cached = self._pool_cache.get(key)
        if cached is not None:
            return cached

        blocked_fams: set[str] = set(self.fixed_extra_fams)
        for i in range(self.k):
            if occ_mask & (1 << i):
                blocked_fams.add(self.spec_fams[i])

        eff_tags = set(self.base.tags)
        eff_tags.update(no_tags)
        eff_tags.add("default")

        pools_to_scan = (
            [source_pool] if source_pool != "desecrated_combined" else ["normal", "desecrated"]
        )
        raw_cands: list[tuple[ModEntry, int]] = []
        for pname in pools_to_scan:
            for mod in self.engine.spawn_pool(
                self.base.poe2db_slug, pname, self.ilvl, frozenset(eff_tags), boss_tag
            ):
                if not blocked_fams.isdisjoint(mod.families):
                    continue
                w = 1000 if (boss_tag is not None and pname == "desecrated") else mod.weight
                if w <= 0:
                    continue
                if use_catalyst and self.catalyst_tag and self.quality > 0:
                    if self.catalyst_tag in mod.mod_tags:
                        w = int(round(w * (1.0 + self.quality / 20.0)))
                raw_cands.append((mod, w))

        if floor > 1:
            max_lvl_by_fam: dict[str, int] = {}
            for mod, _ in raw_cands:
                prev = max_lvl_by_fam.get(mod.family_id)
                if prev is None or mod.required_level > prev:
                    max_lvl_by_fam[mod.family_id] = mod.required_level
            elig: list[tuple[ModEntry, int]] = []
            for mod, w in raw_cands:
                fmax = max_lvl_by_fam[mod.family_id]
                if fmax >= floor:
                    if mod.required_level >= floor:
                        elig.append((mod, w))
                elif mod.required_level == fmax:
                    elig.append((mod, w))
        else:
            elig = raw_cands

        hit_w = [0] * self.k
        blk_w = [0] * self.k
        blk_lvls: list[list[tuple[int, int]]] = [[] for _ in range(self.k)]
        w_p = 0
        w_s = 0
        junk_p = 0
        junk_s = 0
        jp_lvl_map: dict[int, int] = {}
        js_lvl_map: dict[int, int] = {}
        jfam_p: dict[str, int] = {}
        jfam_s: dict[str, int] = {}
        elig_p: list[tuple[ModEntry, int]] = []
        elig_s: list[tuple[ModEntry, int]] = []

        open_fam_to_idx: dict[str, int] = {}
        for i in range(self.k):
            if not (occ_mask & (1 << i)):
                open_fam_to_idx[self.spec_fams[i]] = i

        for mod, w in elig:
            is_p = mod.affix_side == AffixSide.PREFIX
            if is_p:
                w_p += w
                elig_p.append((mod, w))
            else:
                w_s += w
                elig_s.append((mod, w))

            matched_target = False
            for i in range(self.k):
                if (occ_mask & (1 << i)) == 0 and mod.mod_id in self.spec_ids[i]:
                    hit_w[i] += w
                    matched_target = True
                    break
            if matched_target:
                continue

            blk_ti = open_fam_to_idx.get(mod.family_id)
            if blk_ti is not None:
                blk_w[blk_ti] += w
                blk_lvls[blk_ti].append((mod.required_level, w))
                continue

            if is_p:
                junk_p += w
                jp_lvl_map[mod.required_level] = jp_lvl_map.get(mod.required_level, 0) + w
                jfam_p[mod.family_id] = jfam_p.get(mod.family_id, 0) + w
            else:
                junk_s += w
                js_lvl_map[mod.required_level] = js_lvl_map.get(mod.required_level, 0) + w
                jfam_s[mod.family_id] = jfam_s.get(mod.family_id, 0) + w

        avg_jp = sum(v * v for v in jfam_p.values()) / junk_p if junk_p > 0 else 0.0
        avg_js = sum(v * v for v in jfam_s.values()) / junk_s if junk_s > 0 else 0.0

        bucket = _PoolBucket(
            w_p=w_p,
            w_s=w_s,
            hit_w=tuple(hit_w),
            blk_w=tuple(blk_w),
            blk_lvls=tuple(tuple(row) for row in blk_lvls),
            junk_p=junk_p,
            junk_s=junk_s,
            junk_p_lvls=tuple(sorted(jp_lvl_map.items())),
            junk_s_lvls=tuple(sorted(js_lvl_map.items())),
            avg_junk_fam_w_p=avg_jp,
            avg_junk_fam_w_s=avg_js,
            elig_p=tuple(elig_p),
            elig_s=tuple(elig_s),
        )
        self._pool_cache[key] = bucket
        return bucket

    def _single_draw_dist(
        self,
        state: MdpState,
        *,
        next_rarity_int: int,
        side_con: AffixSide | None,
        floor: int,
        use_catalyst: bool = False,
        junk_subtract_p: float = 0.0,
        junk_subtract_s: float = 0.0,
    ) -> list[tuple[MdpState, float]]:
        """Exact single-draw transition distribution from `state`."""
        use_cache = junk_subtract_p == 0.0 and junk_subtract_s == 0.0
        if use_cache:
            ckey = (state, next_rarity_int, side_con, floor, use_catalyst)
            cached = self._single_draw_cache.get(ckey)
            if cached is not None:
                return cached
        _, hit_mask, blocked_mask, p_cnt, s_cnt, desec, has_frac, locked_mask, can_w, no_tags = (
            state
        )
        max_p = 1 if next_rarity_int == 1 else self.max_p
        max_s = 1 if next_rarity_int == 1 else self.max_s
        open_p = p_cnt < max_p and side_con != AffixSide.SUFFIX
        open_s = s_cnt < max_s and side_con != AffixSide.PREFIX
        if not open_p and not open_s:
            if use_cache:
                self._single_draw_cache[ckey] = []
            return []

        bucket = self._get_pool_bucket(
            no_tags,
            hit_mask | blocked_mask,
            source_pool="normal",
            floor=floor,
            use_catalyst=use_catalyst,
        )
        eff_jp = max(0.0, bucket.junk_p - junk_subtract_p) if open_p else 0.0
        eff_js = max(0.0, bucket.junk_s - junk_subtract_s) if open_s else 0.0
        wp = (bucket.w_p - bucket.junk_p + eff_jp) if open_p else 0.0
        ws = (bucket.w_s - bucket.junk_s + eff_js) if open_s else 0.0
        w_tot = wp + ws
        if w_tot <= 0.0:
            return []

        inv_w = 1.0 / w_tot
        dist: dict[MdpState, float] = {}

        def _add_prob(st: MdpState, pr: float) -> None:
            if pr <= 0.0:
                return
            dist[st] = dist.get(st, 0.0) + pr

        min_hit_lvl = self._min_hit_req_lvl(hit_mask, locked_mask)

        for i in range(self.k):
            bit = 1 << i
            if (hit_mask | blocked_mask) & bit:
                continue
            is_p = self.spec_is_prefix[i]
            if is_p and not open_p:
                continue
            if not is_p and not open_s:
                continue
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)

            hw = bucket.hit_w[i]
            if hw > 0:
                nhit = hit_mask | bit
                ntags = self._no_tags_for_hit_mask(nhit)
                # Adding a hit mod keeps existing low-ilvl junk whittlable if already true
                ncw = self._canonicalize_whittle(
                    next_rarity_int, nhit, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                _add_prob(
                    (
                        next_rarity_int,
                        nhit,
                        blocked_mask,
                        np,
                        ns,
                        desec,
                        has_frac,
                        locked_mask,
                        ncw,
                        ntags,
                    ),
                    hw * inv_w,
                )

            bw = bucket.blk_w[i]
            if bw > 0:
                nblk = blocked_mask | bit
                if next_rarity_int == 2 and not can_w and min_hit_lvl < 999:
                    # Lower-tier blocking mod usually has req_lvl < min_hit_lvl
                    cw_yes = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, nblk, np, ns, has_frac, locked_mask, True
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            nblk,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            cw_yes,
                            no_tags,
                        ),
                        bw * inv_w,
                    )
                else:
                    ncw = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, nblk, np, ns, has_frac, locked_mask, can_w
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            nblk,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            ncw,
                            no_tags,
                        ),
                        bw * inv_w,
                    )

        for is_p, jw in ((True, eff_jp), (False, eff_js)):
            if jw <= 0.0:
                continue
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            pr = jw * inv_w
            if next_rarity_int == 2 and not can_w and min_hit_lvl < 999:
                p_low = bucket.low_junk_frac(is_p, min_hit_lvl)
                if p_low > 0.0:
                    cw_yes = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, True
                    )
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            blocked_mask,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            cw_yes,
                            no_tags,
                        ),
                        pr * p_low,
                    )
                if p_low < 1.0:
                    _add_prob(
                        (
                            next_rarity_int,
                            hit_mask,
                            blocked_mask,
                            np,
                            ns,
                            desec,
                            has_frac,
                            locked_mask,
                            False,
                            no_tags,
                        ),
                        pr * (1.0 - p_low),
                    )
            else:
                ncw = self._canonicalize_whittle(
                    next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                _add_prob(
                    (
                        next_rarity_int,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        desec,
                        has_frac,
                        locked_mask,
                        ncw,
                        no_tags,
                    ),
                    pr,
                )

        res_list = list(dist.items())
        if use_cache:
            self._single_draw_cache[ckey] = res_list
        return res_list

    def _alchemy_dist(self, side_con: AffixSide | None) -> list[tuple[MdpState, float]]:
        cached = self._alchemy_cache.get(side_con)
        if cached is not None:
            return cached

        blank: MdpState = (2, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)
        if side_con == AffixSide.PREFIX:
            n_p = min(4, self.max_p)
            sides: list[AffixSide | None] = [AffixSide.PREFIX] * n_p + [AffixSide.SUFFIX] * max(
                0, 4 - n_p
            )
        elif side_con == AffixSide.SUFFIX:
            n_s = min(4, self.max_s)
            sides = [AffixSide.SUFFIX] * n_s + [AffixSide.PREFIX] * max(0, 4 - n_s)
        else:
            sides = [None] * min(4, self.max_p + self.max_s)

        cur: dict[MdpState, float] = {blank: 1.0}
        for ds in sides:
            nxt: dict[MdpState, float] = {}
            for st, pr in cur.items():
                if pr <= 0.0:
                    continue
                if st[1] == self.full_hit_mask:
                    nxt[st] = nxt.get(st, 0.0) + pr
                    continue
                b = self._get_pool_bucket(st[9], st[1] | st[2], floor=1)
                hp, hs, bp, bs = self._mask_side_counts(st[1], st[2])
                jp_used = max(0, st[3] - hp - bp)
                js_used = max(0, st[4] - hs - bs)
                sub_dist = self._single_draw_dist(
                    st,
                    next_rarity_int=2,
                    side_con=ds,
                    floor=1,
                    junk_subtract_p=jp_used * b.avg_junk_fam_w_p,
                    junk_subtract_s=js_used * b.avg_junk_fam_w_s,
                )
                if not sub_dist:
                    nxt[st] = nxt.get(st, 0.0) + pr
                else:
                    for st2, p2 in sub_dist:
                        nxt[st2] = nxt.get(st2, 0.0) + pr * p2
            cur = nxt

        res = list(cur.items())
        self._alchemy_cache[side_con] = res
        return res

    def _remove_one_dist(
        self,
        state: MdpState,
        *,
        side_con: AffixSide | None,
        whittling: bool = False,
        only_desecrated: bool = False,
    ) -> tuple[list[tuple[MdpState, float]], float]:
        """Exact removal distribution `(outcomes, imp_protected_hit_prob)`.

        `imp_protected_hit_prob` is the probability of destroying an implicit protected
        non-target mod (only nonzero when `imp_prot_p + imp_prot_s > 0`).
        """
        rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt, desec, has_frac, locked_mask, can_w, _ = (
            state
        )
        hp, hs, bp, bs = self._mask_side_counts(hit_mask, blocked_mask)
        frac_junk_p = self.fixed_frac_junk_p
        frac_junk_s = self.fixed_frac_junk_s
        if isinstance(has_frac, ForgeLocks):
            frac_junk_p, frac_junk_s = has_frac.prefixes, has_frac.suffixes
        elif has_frac and locked_mask == 0 and frac_junk_p + frac_junk_s == 0:
            # 1 generic fractured junk mod (assign conservatively to whichever side has junk)
            if p_cnt - hp - bp > 0:
                frac_junk_p = 1
            elif s_cnt - hs - bs > 0:
                frac_junk_s = 1

        rem_junk_p = max(0, p_cnt - hp - bp - self.imp_prot_p - frac_junk_p)
        rem_junk_s = max(0, s_cnt - hs - bs - self.imp_prot_s - frac_junk_s)

        if only_desecrated:
            if rarity_int != 2 or desec not in (1, 2):
                return [], 0.0
            # Omen of Light removes the Desecrated mod strictly on its side (1=prefix, 2=suffix)
            out_l: dict[MdpState, float] = {}
            if desec == 1:
                tot_p_nh = rem_junk_p + bp
                if tot_p_nh <= 0:
                    return [], 0.0
                inv_nh = 1.0 / tot_p_nh
                if rem_junk_p > 0:
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    st_n = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        0,
                        has_frac,
                        locked_mask,
                        ncw,
                        state[9],
                    )
                    out_l[st_n] = out_l.get(st_n, 0.0) + rem_junk_p * inv_nh
                for i in range(self.k):
                    bit = 1 << i
                    if (blocked_mask & bit) and self.spec_is_prefix[i]:
                        nblk = blocked_mask & ~bit
                        ncw = self._canonicalize_whittle(
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt - 1,
                            s_cnt,
                            has_frac,
                            locked_mask,
                            can_w,
                        )
                        st_n = (
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt - 1,
                            s_cnt,
                            0,
                            has_frac,
                            locked_mask,
                            ncw,
                            state[9],
                        )
                        out_l[st_n] = out_l.get(st_n, 0.0) + inv_nh
            else:
                tot_s_nh = rem_junk_s + bs
                if tot_s_nh <= 0:
                    return [], 0.0
                inv_nh = 1.0 / tot_s_nh
                if rem_junk_s > 0:
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    st_n = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        0,
                        has_frac,
                        locked_mask,
                        ncw,
                        state[9],
                    )
                    out_l[st_n] = out_l.get(st_n, 0.0) + rem_junk_s * inv_nh
                for i in range(self.k):
                    bit = 1 << i
                    if (blocked_mask & bit) and not self.spec_is_prefix[i]:
                        nblk = blocked_mask & ~bit
                        ncw = self._canonicalize_whittle(
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt,
                            s_cnt - 1,
                            has_frac,
                            locked_mask,
                            can_w,
                        )
                        st_n = (
                            rarity_int,
                            hit_mask,
                            nblk,
                            p_cnt,
                            s_cnt - 1,
                            0,
                            has_frac,
                            locked_mask,
                            ncw,
                            state[9],
                        )
                        out_l[st_n] = out_l.get(st_n, 0.0) + inv_nh
            return list(out_l.items()), 0.0

        rem_hits: list[int] = []
        rem_blks: list[int] = []
        for i in range(self.k):
            bit = 1 << i
            is_p = self.spec_is_prefix[i]
            if side_con == AffixSide.PREFIX and not is_p:
                continue
            if side_con == AffixSide.SUFFIX and is_p:
                continue
            if (hit_mask & bit) and not (locked_mask & bit):
                rem_hits.append(i)
            elif blocked_mask & bit:
                rem_blks.append(i)

        rj_p = rem_junk_p if side_con != AffixSide.SUFFIX else 0
        rj_s = rem_junk_s if side_con != AffixSide.PREFIX else 0
        ri_p = self.imp_prot_p if side_con != AffixSide.SUFFIX else 0
        ri_s = self.imp_prot_s if side_con != AffixSide.PREFIX else 0

        block_weights = dict.fromkeys(rem_blks, 1.0)
        if whittling:
            if can_w is True:
                rem_hits = []
                ri_p = ri_s = 0
                bucket = self._get_pool_bucket(state[9], hit_mask)
                block_weights, rj_p, rj_s = _pooled_whittle(
                    bucket, rem_blks, rj_p, rj_s, self._min_hit_req_lvl(hit_mask, locked_mask)
                )
            else:
                ties = can_w or ()
                level = ties[0][0] if ties else self._min_hit_req_lvl(hit_mask, locked_mask)
                rem_hits = [i for i in rem_hits if self.spec_hit_req_lvls[i] == level]
                block_weights = {i: 1.0 for i in rem_blks if (level, "block", i) in ties}
                ri_p = min(ri_p, ties.count((level, "protected", 1)))
                ri_s = min(ri_s, ties.count((level, "protected", 2)))
                rj_p = min(rj_p, sum(k in ("junk", "desecrated") and j == 1 for _, k, j in ties))
                rj_s = min(rj_s, sum(k in ("junk", "desecrated") and j == 2 for _, k, j in ties))

        n_rem = len(rem_hits) + sum(block_weights.values()) + rj_p + rj_s + ri_p + ri_s
        if n_rem <= 0:
            return [], 0.0

        inv_n = 1.0 / n_rem
        out: dict[MdpState, float] = {}
        imp_prob = (ri_p + ri_s) * inv_n

        for i in rem_hits:
            bit = 1 << i
            nhit = hit_mask & ~bit
            np = p_cnt - (1 if self.spec_is_prefix[i] else 0)
            ns = s_cnt - (0 if self.spec_is_prefix[i] else 1)
            ntags = self._no_tags_for_hit_mask(nhit)
            nd = 0 if desec == _DESEC_TARGET + i else desec
            ncw = self._canonicalize_whittle(
                rarity_int, nhit, blocked_mask, np, ns, has_frac, locked_mask, can_w
            )
            st_n = (rarity_int, nhit, blocked_mask, np, ns, nd, has_frac, locked_mask, ncw, ntags)
            out[st_n] = out.get(st_n, 0.0) + inv_n

        # Removing a blocking mod (clear desec flag only when removing from desecrated side)
        tot_p_nh_all = bp + rem_junk_p
        tot_s_nh_all = bs + rem_junk_s
        p_clear_desec_p = (1.0 / tot_p_nh_all) if (desec == 1 and tot_p_nh_all > 0) else 0.0
        p_clear_desec_s = (1.0 / tot_s_nh_all) if (desec == 2 and tot_s_nh_all > 0) else 0.0

        if whittling and can_w is not True:
            p_clear_desec_p = p_clear_desec_s = 0.0

        for i, weight in block_weights.items():
            bit = 1 << i
            nblk = blocked_mask & ~bit
            is_p = self.spec_is_prefix[i]
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            p_clr = p_clear_desec_p if is_p else p_clear_desec_s
            ncw = self._canonicalize_whittle(
                rarity_int,
                hit_mask,
                nblk,
                np,
                ns,
                has_frac,
                locked_mask,
                False if whittling else can_w,
            )
            if p_clr > 0.0:
                st_c = (rarity_int, hit_mask, nblk, np, ns, 0, has_frac, locked_mask, ncw, state[9])
                out[st_c] = out.get(st_c, 0.0) + weight * inv_n * p_clr
            if p_clr < 1.0:
                st_k = (
                    rarity_int,
                    hit_mask,
                    nblk,
                    np,
                    ns,
                    desec,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_k] = out.get(st_k, 0.0) + weight * inv_n * (1.0 - p_clr)

        for is_p, cnt in ((True, rj_p), (False, rj_s)):
            if cnt <= 0:
                continue
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            p_clr = p_clear_desec_p if is_p else p_clear_desec_s
            if whittling and can_w is not True:
                p_clr = ties.count((level, "desecrated", 1 if is_p else 2)) / cnt
            ncw = self._canonicalize_whittle(
                rarity_int,
                hit_mask,
                blocked_mask,
                np,
                ns,
                has_frac,
                locked_mask,
                False if whittling else can_w,
            )
            pr = cnt * inv_n
            if p_clr > 0.0:
                st_c = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    0,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_c] = out.get(st_c, 0.0) + pr * p_clr
            if p_clr < 1.0:
                st_k = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    desec,
                    has_frac,
                    locked_mask,
                    ncw,
                    state[9],
                )
                out[st_k] = out.get(st_k, 0.0) + pr * (1.0 - p_clr)

        return list(out.items()), imp_prob

    def _bone_unveil_probs(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        open_p: bool,
        open_s: bool,
        side_con: AffixSide | None,
        boss_con: str | None,
        floor: int,
        has_echoes: bool,
    ) -> tuple[float, list[tuple[int, float]], float, float]:
        """Return `(p_any_hit, [(target_idx, p_i)], p_miss_p, p_miss_s)` for 3-choice unveil."""
        key = (no_tags, occ_mask, open_p, open_s, side_con, boss_con, floor, has_echoes)
        cached = self._unveil_cache.get(key)
        if cached is not None:
            return cached

        eff_p = open_p and side_con != AffixSide.SUFFIX
        eff_s = open_s and side_con != AffixSide.PREFIX
        if not eff_p and not eff_s:
            res = (0.0, [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        pool_mode = "desecrated" if boss_con else "desecrated_combined"
        bucket = self._get_pool_bucket(
            no_tags, occ_mask, source_pool=pool_mode, boss_tag=boss_con, floor=floor
        )
        elig: list[tuple[ModEntry, int]] = []
        if eff_p:
            elig.extend(bucket.elig_p)
        if eff_s:
            elig.extend(bucket.elig_s)
        if not elig:
            res = (0.0, [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        missing_ids: set[str] = set()
        open_targets: list[int] = []
        for i in range(self.k):
            if (occ_mask & (1 << i)) == 0:
                if (self.spec_is_prefix[i] and eff_p) or (not self.spec_is_prefix[i] and eff_s):
                    if bucket.hit_w[i] > 0:
                        missing_ids.update(self.spec_ids[i])
                        open_targets.append(i)

        if not missing_ids:
            p_any = 0.0
            per_target: list[tuple[int, float]] = []
        else:
            p_any = exact_three_choice_unveil_prob(elig, missing_ids)
            if has_echoes:
                p_any = 1.0 - (1.0 - p_any) ** 2
            if len(open_targets) == 1:
                per_target = [(open_targets[0], p_any)]
            else:
                raw_ps: list[tuple[int, float]] = []
                for ti in open_targets:
                    pi = exact_three_choice_unveil_prob(elig, set(self.spec_ids[ti]))
                    if has_echoes:
                        pi = 1.0 - (1.0 - pi) ** 2
                    raw_ps.append((ti, pi))
                s_pi = sum(p for _, p in raw_ps)
                scale = (p_any / s_pi) if s_pi > 0 else 0.0
                per_target = [(ti, p * scale) for ti, p in raw_ps if p > 0]

        miss_w_p = bucket.w_p if eff_p else 0
        miss_w_s = bucket.w_s if eff_s else 0
        miss_tot = miss_w_p + miss_w_s
        p_miss_p = (miss_w_p / miss_tot) if miss_tot > 0 else 0.0
        p_miss_s = (miss_w_s / miss_tot) if miss_tot > 0 else 0.0
        res = (p_any, per_target, p_miss_p, p_miss_s)
        self._unveil_cache[key] = res
        return res

    def _expand_action(
        self,
        state: MdpState,
        act: MdpAction,
        rem_cache: dict[
            tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
        ]
        | None = None,
    ) -> tuple[list[tuple[MdpState, float]], float] | None:
        """Compute `(next_state_probs, extra_penalty_ex)` or `None` if illegal."""
        (
            rarity_int,
            hit_mask,
            blocked_mask,
            p_cnt,
            s_cnt,
            desec,
            has_frac,
            locked_mask,
            can_w,
            no_tags,
        ) = state

        def _get_rem(
            side_c: AffixSide | None, *, whit: bool = False, light: bool = False
        ) -> tuple[list[tuple[MdpState, float]], float]:
            if rem_cache is None:
                return self._remove_one_dist(
                    state, side_con=side_c, whittling=whit, only_desecrated=light
                )
            ckey = (side_c, whit, light)
            got = rem_cache.get(ckey)
            if got is None:
                got = self._remove_one_dist(
                    state, side_con=side_c, whittling=whit, only_desecrated=light
                )
                rem_cache[ckey] = got
            return got

        if act.kind in (OperatorKind.FORGEMARK, OperatorKind.FRACTURE_TRANSFER):
            outcomes = self._forge_outcomes(
                state,
                act,
                has_frac,
                is_last=hit_mask.bit_count() == self.k - 1,
                pack=lambda h, b, p, s, f, locks: (
                    2,
                    h,
                    b,
                    p,
                    s,
                    0,
                    f,
                    locks,
                    False,
                    self._no_tags_for_hit_mask(h),
                ),
            )
            return (outcomes, 0.0) if outcomes else None

        if act.kind == OperatorKind.TRANSMUTE:
            if rarity_int != 0:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.AUGMENT:
            if rarity_int != 1 or (p_cnt >= 1 and s_cnt >= 1):
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.ALCHEMY:
            if rarity_int not in (0, 1):
                return None
            if rarity_int == 1 and has_frac:
                return None
            # Wipes Magic mods (including any implicit protected mods on Magic)
            pen = (
                self.imp_penalty_ex
                if (rarity_int == 1 and self.imp_prot_p + self.imp_prot_s > 0)
                else 0.0
            )
            dist = self._alchemy_dist(act.side_con)
            return (dist, pen) if dist else None

        if act.kind == OperatorKind.REGAL:
            if rarity_int != 1:
                return None
            dist = self._single_draw_dist(
                state, next_rarity_int=2, side_con=act.side_con, floor=act.floor
            )
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.EXALT:
            if rarity_int != 2:
                return None
            open_p = self.max_p - p_cnt
            open_s = self.max_s - s_cnt
            if act.side_con == AffixSide.PREFIX:
                open_s = 0
            elif act.side_con == AffixSide.SUFFIX:
                open_p = 0
            if open_p + open_s <= 0:
                return None
            if act.has_greater_exalt:
                if open_p + open_s < 2:
                    return None
                # Exact 2-draw composition without replacement
                d1 = self._single_draw_dist(
                    state,
                    next_rarity_int=2,
                    side_con=act.side_con,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                if not d1:
                    return None
                b0 = self._get_pool_bucket(
                    no_tags,
                    hit_mask | blocked_mask,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                out2: dict[MdpState, float] = {}
                for st1, pr1 in d1:
                    if st1[1] == self.full_hit_mask:
                        out2[st1] = out2.get(st1, 0.0) + pr1
                        continue
                    added_jp = (
                        (st1[3] > p_cnt) and (st1[1] == hit_mask) and (st1[2] == blocked_mask)
                    )
                    added_js = (
                        (st1[4] > s_cnt) and (st1[1] == hit_mask) and (st1[2] == blocked_mask)
                    )
                    d2 = self._single_draw_dist(
                        st1,
                        next_rarity_int=2,
                        side_con=act.side_con,
                        floor=act.floor,
                        use_catalyst=act.has_catalysing,
                        junk_subtract_p=b0.avg_junk_fam_w_p if added_jp else 0.0,
                        junk_subtract_s=b0.avg_junk_fam_w_s if added_js else 0.0,
                    )
                    if not d2:
                        out2[st1] = out2.get(st1, 0.0) + pr1
                    else:
                        for st2, pr2 in d2:
                            out2[st2] = out2.get(st2, 0.0) + pr1 * pr2
                return list(out2.items()), 0.0

            dist = self._single_draw_dist(
                state,
                next_rarity_int=2,
                side_con=act.side_con,
                floor=act.floor,
                use_catalyst=act.has_catalysing,
            )
            return (dist, 0.0) if dist else None

        if act.kind == OperatorKind.REGULAR_ESSENCE:
            if rarity_int != 1 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            is_p = act.forced_mod.affix_side == AffixSide.PREFIX
            if is_p and p_cnt >= self.max_p:
                return None
            if not is_p and s_cnt >= self.max_s:
                return None
            nhit = hit_mask | bit
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            ntags = self._no_tags_for_hit_mask(nhit)
            ncw = self._canonicalize_whittle(2, nhit, blocked_mask, np, ns, False, 0, False)
            nxt_st: MdpState = (2, nhit, blocked_mask, np, ns, 0, False, 0, ncw, ntags)
            return [(nxt_st, 1.0)], 0.0

        if act.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if rarity_int != 2 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if hit_mask & bit:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con)
            if not rem_dist and imp_prob <= 0.0:
                return None
            is_p = act.forced_mod.affix_side == AffixSide.PREFIX
            rule = self.engine.kernel.operator_for(act.lever).rule
            if rule.adds_crafted and not self._crafted_capacity(hit_mask, p_cnt + s_cnt):
                return None
            lands_fractured = forced_mod_is_fractured(rule, act.forced_mod.stat_text)
            out_pe: dict[MdpState, float] = {}
            any_added = False
            for sub_st, pr in rem_dist:
                sr, sh, sb, sp_c, ss_c, sd, sf, sl, scw, snt = sub_st
                can_fit = (sp_c < self.max_p if is_p else ss_c < self.max_s) and (
                    (sh | sb) & bit
                ) == 0
                if can_fit:
                    any_added = True
                    nh = sh | bit
                    np = sp_c + (1 if is_p else 0)
                    ns = ss_c + (0 if is_p else 1)
                    nt = self._no_tags_for_hit_mask(nh)
                    if lands_fractured:
                        sf = True
                        sl |= bit
                    ncw = self._canonicalize_whittle(sr, nh, sb, np, ns, sf, sl, scw)
                    nxt_st = (sr, nh, sb, np, ns, sd, sf, sl, ncw, nt)
                else:
                    nxt_st = sub_st
                out_pe[nxt_st] = out_pe.get(nxt_st, 0.0) + pr
            if not any_added:
                return None
            return list(out_pe.items()), imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.ANNUL:
            if rarity_int not in (1, 2) or (p_cnt + s_cnt) <= 0:
                return None
            if act.has_light and (rarity_int != 2 or desec not in (1, 2)):
                return None
            if rarity_int == 1 and act.side_con is not None:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con, light=act.has_light)
            if not rem_dist:
                return None
            return rem_dist, imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.CHAOS:
            if rarity_int != 2 or (p_cnt + s_cnt) <= 0:
                return None
            rem_dist, imp_prob = _get_rem(act.side_con, whit=act.has_whittling)
            if not rem_dist:
                return None
            out_ch: dict[MdpState, float] = {}
            for sub_st, pr in rem_dist:
                add_dist = self._single_draw_dist(
                    sub_st, next_rarity_int=2, side_con=None, floor=act.floor
                )
                if not add_dist:
                    out_ch[sub_st] = out_ch.get(sub_st, 0.0) + pr
                else:
                    for st2, pr2 in add_dist:
                        out_ch[st2] = out_ch.get(st2, 0.0) + pr * pr2
            return list(out_ch.items()), imp_prob * self.imp_penalty_ex

        if act.kind == OperatorKind.FRACTURE:
            rule = self.engine.kernel.operator_for(act.lever).rule
            eligible, k_mods = _fracture_pool(state, rule)
            if rarity_int != 2 or has_frac or k_mods < rule.min_mods or not eligible:
                return None
            inv_k = 1.0 / k_mods
            out_fr: dict[MdpState, float] = {}
            n_hits = 0
            for i in range(self.k):
                bit = 1 << i
                if eligible & bit:
                    n_hits += 1
                    ncw = self._canonicalize_whittle(
                        2, hit_mask, blocked_mask, p_cnt, s_cnt, True, bit, can_w
                    )
                    st_l: MdpState = (
                        2,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt,
                        desec,
                        True,
                        bit,
                        ncw,
                        no_tags,
                    )
                    out_fr[st_l] = out_fr.get(st_l, 0.0) + inv_k
            n_non = k_mods - n_hits
            if n_non > 0:
                ncw_j = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt, True, 0, can_w
                )
                st_j: MdpState = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt,
                    desec,
                    True,
                    0,
                    ncw_j,
                    no_tags,
                )
                out_fr[st_j] = out_fr.get(st_j, 0.0) + n_non * inv_k
            return list(out_fr.items()), 0.0

        if act.kind == OperatorKind.DESECRATION_BONE:
            if rarity_int != 2 or desec != 0:
                return None
            needs_overwrite = (
                (p_cnt + s_cnt) >= (self.max_p + self.max_s)
                or (act.side_con == AffixSide.PREFIX and p_cnt >= self.max_p)
                or (act.side_con == AffixSide.SUFFIX and s_cnt >= self.max_s)
            )
            if needs_overwrite:
                pre_dist, imp_prob = _get_rem(act.side_con)
                if not pre_dist:
                    return None
            else:
                pre_dist = [(state, 1.0)]
                imp_prob = 0.0

            out_b: dict[MdpState, float] = {}
            any_unveil = False
            for sub_st, pr in pre_dist:
                sr, sh, sb, sp_c, ss_c, _, sf, sl, scw, snt = sub_st
                p_any, per_t, p_mp, p_ms = self._bone_unveil_probs(
                    snt,
                    sh | sb,
                    sp_c < self.max_p,
                    ss_c < self.max_s,
                    act.side_con,
                    act.boss_con,
                    act.floor,
                    act.has_echoes,
                )
                if p_any <= 0.0 and p_mp <= 0.0 and p_ms <= 0.0:
                    # Boss omen or side constraint has zero eligible mods on this post-remove side;
                    # preserve full probability mass (never drop mass to terminal!).
                    out_b[sub_st] = out_b.get(sub_st, 0.0) + pr
                    continue
                any_unveil = True
                used_p = 0.0
                for ti, p_ti in per_t:
                    bit = 1 << ti
                    nh = sh | bit
                    np = sp_c + (1 if self.spec_is_prefix[ti] else 0)
                    ns = ss_c + (0 if self.spec_is_prefix[ti] else 1)
                    nt = self._no_tags_for_hit_mask(nh)
                    ncw = self._canonicalize_whittle(sr, nh, sb, np, ns, sf, sl, scw)
                    st_h: MdpState = (sr, nh, sb, np, ns, _DESEC_TARGET + ti, sf, sl, ncw, nt)
                    out_b[st_h] = out_b.get(st_h, 0.0) + pr * p_ti
                    used_p += p_ti
                p_miss = max(0.0, 1.0 - used_p)
                if p_miss > 0.0:
                    m_p = p_mp if sp_c < self.max_p else 0.0
                    m_s = p_ms if ss_c < self.max_s else 0.0
                    m_tot = m_p + m_s
                    if m_tot <= 0.0:
                        out_b[sub_st] = out_b.get(sub_st, 0.0) + pr * p_miss
                    else:
                        if m_p > 0.0:
                            ncw = self._canonicalize_whittle(
                                sr, sh, sb, sp_c + 1, ss_c, sf, sl, scw
                            )
                            st_mp: MdpState = (sr, sh, sb, sp_c + 1, ss_c, 1, sf, sl, ncw, snt)
                            out_b[st_mp] = out_b.get(st_mp, 0.0) + pr * p_miss * (m_p / m_tot)
                        if m_s > 0.0:
                            ncw = self._canonicalize_whittle(
                                sr, sh, sb, sp_c, ss_c + 1, sf, sl, scw
                            )
                            st_ms: MdpState = (sr, sh, sb, sp_c, ss_c + 1, 2, sf, sl, ncw, snt)
                            out_b[st_ms] = out_b.get(st_ms, 0.0) + pr * p_miss * (m_s / m_tot)
            if not any_unveil or not out_b:
                return None
            return list(out_b.items()), imp_prob * self.imp_penalty_ex

        return None

    def _compute_fast_restart_upper_bound(self) -> tuple[float, dict[MdpState, float]]:
        """Compute a fast, guaranteed valid upper bound `(R_ub, V_ub_by_state)` (< 2ms).

        Uses only the core forward subset (Transmute, Augment, Alchemy, Regal, Exalt,
        Regular/Perfect Essences, Alloys) without Fracture/Whittling/Bones/Annul.
        Since restricting actions can only increase V*(s), any action on state `s` with
        `cost_ex >= min(R_ub, V_ub(s))` is strictly dominated and can never be optimal.
        """
        if not self.can_restart:
            return _INF, {}

        normal_abs: MdpState = (0, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)
        core_normal = self._actions_normal
        core_magic = [
            a
            for a in self._actions_magic
            if a.kind
            in (
                OperatorKind.AUGMENT,
                OperatorKind.REGAL,
                OperatorKind.REGULAR_ESSENCE,
            )
            and a.side_con is None
        ]
        # Keep Sinistral/Dextral Coronation only if Perfect Essence / Alloy exists
        if self._has_perf_ess:
            core_magic = [
                a
                for a in self._actions_magic
                if a.kind
                in (
                    OperatorKind.AUGMENT,
                    OperatorKind.REGAL,
                    OperatorKind.REGULAR_ESSENCE,
                )
            ]
        core_rare = [
            a
            for a in (*self._actions_rare_exalt, *self._actions_rare_perf)
            if not a.has_greater_exalt and (self._has_perf_ess or a.side_con is None)
        ]

        st_list: list[MdpState | None] = [None]
        s2id: dict[MdpState, int] = {}
        trs: list[list[tuple[float, tuple[tuple[int, float], ...]]]] = [[]]
        q: deque[int] = deque()

        def _intern_ub(st: MdpState) -> int:
            if st[1] == self.full_hit_mask:
                return _TERM_ID
            # Canonicalize can_whittle=False in fast forward upper bound (no Whittling)
            if st[8]:
                st = (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
            sid = s2id.get(st)
            if sid is not None:
                return sid
            sid = len(st_list)
            st_list.append(st)
            s2id[st] = sid
            trs.append([])
            q.append(sid)
            return sid

        norm_id = _intern_ub(normal_abs)
        while q:
            sid = q.popleft()
            st = st_list[sid]
            assert st is not None
            ri = st[0]
            if ri == 0:
                cands = core_normal
            elif ri == 1:
                cands = core_magic
            else:
                if st[3] >= self.max_p and st[4] >= self.max_s and not self._has_perf_ess:
                    continue
                cands = core_rare
            st_t: list[tuple[float, tuple[tuple[int, float], ...]]] = []
            rem_c: dict[
                tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
            ] = {}
            for act in cands:
                exp = self._expand_action(st, act, rem_c)
                if exp is None:
                    continue
                raw_o, _ = exp
                acc: dict[int, float] = {}
                for nst, pr in raw_o:
                    if pr > 0.0:
                        nid = _intern_ub(nst)
                        acc[nid] = acc.get(nid, 0.0) + pr
                if acc:
                    st_t.append((act.cost_ex, tuple(acc.items())))
            trs[sid] = st_t

        n_st = len(st_list)
        if n_st <= 1:
            return _INF, {}

        # Reverse-BFS proper init policy
        rev: list[list[tuple[int, int]]] = [[] for _ in range(n_st)]
        for s in range(1, n_st):
            for li, (_, outs) in enumerate(trs[s]):
                for nid, _ in outs:
                    rev[nid].append((s, li))
        dist = [-1] * n_st
        dist[0] = 0
        pol = [_RESTART_ACTION] * n_st
        pol[norm_id] = -2
        bq: deque[int] = deque([0])
        while bq:
            u = bq.popleft()
            for ps, li in rev[u]:
                if dist[ps] == -1:
                    dist[ps] = dist[u] + 1
                    pol[ps] = li
                    bq.append(ps)
        if pol[norm_id] < 0:
            return _INF, {}

        r_val = _INF
        vals: list[float] = [0.0] + [_INF] * (n_st - 1)
        for _ in range(12):
            active_outs = [trs[s][pol[s]][1] if pol[s] >= 0 else None for s in range(n_st)]
            active_outs[0] = None
            sccs = tarjan_sccs_active(n_st, range(1, n_st), active_outs, [-1] * n_st)
            al = [0.0] * n_st
            be = [0.0] * n_st
            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    pl = pol[s]
                    if pl == _RESTART_ACTION:
                        be[s] = 1.0
                    elif pl < 0:
                        al[s] = _INF
                    else:
                        bc, outs = trs[s][pl]
                        pself = 0.0
                        sa = bc
                        sb = 0.0
                        for nid, pr in outs:
                            if nid == s:
                                pself += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                                sb += pr * be[nid]
                        denom = 1.0 - pself
                        if denom <= 1e-15:
                            al[s] = _INF
                            be[s] = 1.0
                        else:
                            al[s] = sa / denom
                            be[s] = sb / denom
                else:
                    m = len(comp)
                    pos = {node: i for i, node in enumerate(comp)}
                    rows = []
                    ra_v = [0.0] * m
                    rb_v = [0.0] * m
                    for i, s in enumerate(comp):
                        ent = [(i, 1.0)]
                        bc, outs = trs[s][pol[s]]
                        ra = bc
                        rb = 0.0
                        for nid, pr in outs:
                            j = pos.get(nid)
                            if j is not None:
                                ent.append((j, -pr))
                            elif nid != 0:
                                ra += pr * al[nid]
                                rb += pr * be[nid]
                        rows.append(ent)
                        ra_v[i] = ra
                        rb_v[i] = rb
                    sa_v, sb_v = solve_multi_rhs_linear(m, rows, [ra_v, rb_v])
                    for i, s in enumerate(comp):
                        al[s] = sa_v[i]
                        be[s] = sb_v[i]
            p_s = 1.0 - be[norm_id]
            if p_s <= 1e-15 or al[norm_id] >= _INF:
                return _INF, {}
            r_val = (self.base_cost_ex + al[norm_id]) / p_s
            vals = [0.0] + [al[s] + be[s] * r_val for s in range(1, n_st)]
            changed = False
            for s in range(1, n_st):
                best_pl = pol[s]
                best_q = vals[s]
                tol = max(1e-7, 1e-8 * abs(best_q))
                if s != norm_id and r_val < best_q - tol:
                    best_q = r_val
                    best_pl = _RESTART_ACTION
                for li, (bc, outs) in enumerate(trs[s]):
                    qv = bc
                    for nid, pr in outs:
                        qv += pr * vals[nid]
                    if qv < best_q - tol:
                        best_q = qv
                        best_pl = li
                if best_pl != pol[s]:
                    pol[s] = best_pl
                    changed = True
            if not changed:
                break
        v_map = {st_list[s]: vals[s] for s in range(1, n_st) if st_list[s] is not None}
        return r_val, v_map

    def solve(self, *, include_normal_anchor: bool = False) -> MdpSolution:
        """Build reachable abstract MDP graph and solve exact Howard Policy Iteration."""
        init_abs = self.abstract_state(self.init_state)
        normal_abs: MdpState = (0, 0, 0, 0, 0, 0, False, 0, False, self.base_no_tags)

        # Exact upper bound (R_ub, V_ub): any action on state s with cost >= min(R_ub, V_ub(s))
        # is strictly dominated (still kept on init_id for craft_next Q* reporting).
        if self.can_restart:
            r_ub, v_ub_map = self._compute_fast_restart_upper_bound()
        else:
            r_ub, v_ub_map = _INF, {}
        whittle_possible = any(
            a.has_whittling and a.cost_ex < r_ub for a in self._actions_rare_chaos
        )
        if not whittle_possible:
            init_abs = (
                init_abs[0],
                init_abs[1],
                init_abs[2],
                init_abs[3],
                init_abs[4],
                init_abs[5],
                init_abs[6],
                init_abs[7],
                False,
                init_abs[9],
            )

        states: list[MdpState | None] = [None]  # index 0 = terminal (hit_mask == full_hit_mask)
        state_to_id: dict[MdpState, int] = {}
        transitions: list[list[_StateTransitions]] = [[]]
        queue: deque[int] = deque()

        def _intern(st: MdpState) -> int:
            if st[1] == self.full_hit_mask:
                return _TERM_ID
            if not whittle_possible and st[8]:
                st = (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
            sid = state_to_id.get(st)
            if sid is not None:
                return sid
            sid = len(states)
            states.append(st)
            state_to_id[st] = sid
            transitions.append([])
            queue.append(sid)
            return sid

        init_id = _intern(init_abs)
        recipes = self._initial_recipes(init_abs, _intern, _StateTransitions)
        normal_id: int | None = None
        if self.can_restart or include_normal_anchor:
            normal_id = _intern(normal_abs)

        # Collapse dominated fractured-junk states when restartable (worse than unfractured)
        brick_restart_id: int | None = None

        # Pre-filter active actions under exact upper bound R_ub for non-init states
        act_magic_ub = [a for a in self._actions_magic if a.cost_ex < r_ub]
        act_exalt_ub = [a for a in self._actions_rare_exalt if a.cost_ex < r_ub]
        act_chaos_ub = [a for a in self._actions_rare_chaos if a.cost_ex < r_ub]
        act_annul_ub = [a for a in self._actions_rare_annul if a.cost_ex < r_ub]
        act_perf_ub = [a for a in self._actions_rare_perf if a.cost_ex < r_ub]
        act_frac_ub = [a for a in self._actions_rare_frac if a.cost_ex < r_ub]
        act_bone_ub = [a for a in self._actions_rare_bone if a.cost_ex < r_ub]
        min_fresh_rare_cost = min(
            (
                self.base_cost_ex + a.cost_ex
                for a in self._actions_normal
                if a.kind == OperatorKind.ALCHEMY
            ),
            default=_INF,
        )

        while queue:
            sid = queue.popleft()
            st = states[sid]
            assert st is not None
            # When restartable and fractured a non-target mod (and not the caller's starting item),
            # optimal move is always RESTART — no need to expand its unpromising subtree.
            if self.can_restart and st[6] and st[7] == 0 and sid != init_id and sid != normal_id:
                continue

            st_trs: list[_StateTransitions] = []
            rarity_i = st[0]
            missing_mask = self.full_hit_mask & ~st[1]
            need_p = bool(missing_mask & self._prefix_target_mask) or self._has_perf_ess
            need_s = bool(missing_mask & self._suffix_target_mask) or self._has_perf_ess
            is_init_node = sid == init_id
            st_key_ub = (
                (st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7], False, st[9])
                if st[8]
                else st
            )
            state_ub = _INF if is_init_node else min(r_ub, v_ub_map.get(st_key_ub, _INF))

            if rarity_i == 0:
                cand_acts = self._actions_normal
            elif rarity_i == 1:
                src_m = self._actions_magic if is_init_node else act_magic_ub
                cand_acts = [
                    a
                    for a in src_m
                    if is_init_node
                    or (
                        a.cost_ex <= state_ub + 1e-9
                        and not (
                            a.kind == OperatorKind.REGAL
                            and (
                                (a.side_con == AffixSide.PREFIX and not need_p)
                                or (a.side_con == AffixSide.SUFFIX and not need_s)
                            )
                        )
                    )
                ]
            else:
                cand_acts = []
                p_c, s_c = st[3], st[4]
                zero_hit_restartable = self.can_restart and st[1] == 0 and not is_init_node
                src_ex = self._actions_rare_exalt if is_init_node else act_exalt_ub
                src_ch = self._actions_rare_chaos if is_init_node else act_chaos_ub
                src_an = self._actions_rare_annul if is_init_node else act_annul_ub
                src_pe = self._actions_rare_perf if is_init_node else act_perf_ub
                src_fr = self._actions_rare_frac if is_init_node else act_frac_ub
                src_bn = self._actions_rare_bone if is_init_node else act_bone_ub

                if p_c < self.max_p or s_c < self.max_s:
                    for a in src_ex:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.side_con == AffixSide.PREFIX and (p_c >= self.max_p or not need_p):
                                continue
                            if a.side_con == AffixSide.SUFFIX and (s_c >= self.max_s or not need_s):
                                continue
                            if a.has_greater_exalt and (self.max_p - p_c + self.max_s - s_c) < 2:
                                continue
                        cand_acts.append(a)
                if p_c + s_c > 0:
                    for a in src_ch:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.has_whittling and not st[8]:
                                continue
                            if a.side_con == AffixSide.PREFIX and p_c == 0:
                                continue
                            if a.side_con == AffixSide.SUFFIX and s_c == 0:
                                continue
                            if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                                continue
                        cand_acts.append(a)
                    for a in src_an:
                        if a.has_light and st[5] not in (1, 2):
                            continue
                        if not is_init_node and a.cost_ex > state_ub + 1e-9:
                            continue
                        if a.side_con == AffixSide.PREFIX and p_c == 0:
                            continue
                        if a.side_con == AffixSide.SUFFIX and s_c == 0:
                            continue
                        if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                            continue
                        cand_acts.append(a)
                    if src_pe:
                        for a in src_pe:
                            if is_init_node or a.cost_ex <= state_ub + 1e-9:
                                cand_acts.append(a)
                if not st[6] and st[1] != 0:
                    for a in src_fr:
                        if is_init_node or a.cost_ex <= state_ub + 1e-9:
                            cand_acts.append(a)
                if st[5] == 0:
                    for a in src_bn:
                        if not is_init_node:
                            if a.cost_ex > state_ub + 1e-9:
                                continue
                            if a.side_con == AffixSide.PREFIX and not need_p:
                                continue
                            if a.side_con == AffixSide.SUFFIX and not need_s:
                                continue
                            if (
                                zero_hit_restartable
                                and not self.needs_desecration
                                and a.cost_ex > min_fresh_rare_cost
                            ):
                                continue
                        cand_acts.append(a)

            if isinstance(st[6], PendingTransfer):
                cand_acts = [
                    a
                    for a in self._forge_actions
                    if a.transfer_cleanup and a.remaining_marks == st[6].remaining_marks
                ]
            elif rarity_i == 2 and not st[6] and not st[5]:
                cand_acts.extend(a for a in self._forge_actions if not a.transfer_cleanup)

            rem_cache: dict[
                tuple[AffixSide | None, bool, bool], tuple[list[tuple[MdpState, float]], float]
            ] = {}
            for act in cand_acts:
                expanded = self._expand_action(st, act, rem_cache)
                if expanded is None:
                    continue
                raw_outcomes, extra_pen = expanded
                if not raw_outcomes:
                    continue
                acc_ids: dict[int, float] = {}
                prob_sum = 0.0
                for nxt_st, prob in raw_outcomes:
                    if prob <= 0.0:
                        continue
                    prob_sum += prob
                    if self.can_restart and nxt_st[6] and nxt_st[7] == 0 and nxt_st != init_abs:
                        if brick_restart_id is None:
                            brick_restart_id = len(states)
                            states.append(nxt_st)
                            state_to_id[nxt_st] = brick_restart_id
                            transitions.append([])
                        nid = brick_restart_id
                    else:
                        nid = _intern(nxt_st)
                    acc_ids[nid] = acc_ids.get(nid, 0.0) + prob
                if not acc_ids:
                    continue
                # Enforce probability conservation when no implicit-protected brick branch exists
                if extra_pen == 0.0 and abs(prob_sum - 1.0) > 1e-5:
                    raise RuntimeError(
                        f"MDP transition probability conservation violated for {act.label} "
                        f"on state {st}: sum={prob_sum:.6f}"
                    )
                st_trs.append(
                    _StateTransitions(
                        action_idx=act.action_idx,
                        cost_ex=act.cost_ex,
                        outcomes=tuple(acc_ids.items()),
                        extra_penalty_ex=extra_pen,
                    )
                )
            transitions[sid] = st_trs

        if recipes and init_id != _TERM_ID:
            states.append(states[init_id])
            transitions.append(transitions[init_id] + recipes)
            init_id = len(states) - 1
        n_states = len(states)

        # Reverse-BFS from TERM (0) to construct a guaranteed proper initial policy pi_0
        rev_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_states)]
        for s in range(1, n_states):
            for local_i, tr in enumerate(transitions[s]):
                for nid, _ in tr.outcomes:
                    rev_edges[nid].append((s, local_i))

        dist_to_term = [-1] * n_states
        dist_to_term[0] = 0
        # policy_local[s] stores index into transitions[s], or _RESTART_ACTION (-1), or -2 (none)
        policy_local = [-2] * n_states
        bfs_q: deque[int] = deque([0])
        while bfs_q:
            u = bfs_q.popleft()
            du = dist_to_term[u]
            for prev_s, local_i in rev_edges[u]:
                if dist_to_term[prev_s] == -1:
                    dist_to_term[prev_s] = du + 1
                    policy_local[prev_s] = local_i
                    bfs_q.append(prev_s)

        if self.can_restart:
            for s in range(1, n_states):
                if policy_local[s] == -2 and s != normal_id:
                    policy_local[s] = _RESTART_ACTION

        values = [0.0] + [_INF] * (n_states - 1)
        alphas = [0.0] * n_states
        betas = [0.0] * n_states
        restart_cost = _INF

        def _evaluate_policy(
            prev_al: list[float], prev_be: list[float]
        ) -> tuple[list[float], list[float], list[float], float]:
            active_outs: list[tuple[tuple[int, float], ...] | None] = [None] * n_states
            for s in range(1, n_states):
                pl = policy_local[s]
                if pl >= 0:
                    active_outs[s] = packed_trs[s][pl][1]

            sccs = tarjan_sccs_active(n_states, range(1, n_states), active_outs, [-1] * n_states)
            al = [0.0] * n_states
            be = [0.0] * n_states

            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    pl = policy_local[s]
                    if pl == _RESTART_ACTION:
                        al[s] = 0.0
                        be[s] = 1.0
                    elif pl < 0:
                        al[s] = _INF
                        be[s] = 0.0
                    else:
                        base_c, outs = packed_trs[s][pl]
                        p_self = 0.0
                        sum_a = base_c
                        sum_b = 0.0
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sum_a += pr * al[nid]
                                sum_b += pr * be[nid]
                        denom = 1.0 - p_self
                        if denom <= 1e-15:
                            al[s] = _INF
                            be[s] = 1.0 if self.can_restart else 0.0
                        else:
                            inv_d = 1.0 / denom
                            al[s] = sum_a * inv_d
                            be[s] = sum_b * inv_d
                else:
                    m = len(comp)
                    pos = {node: idx for idx, node in enumerate(comp)}
                    if m <= 320:
                        rows: list[list[tuple[int, float]]] = []
                        rhs_a = [0.0] * m
                        rhs_b = [0.0] * m if self.can_restart else None
                        for idx, s in enumerate(comp):
                            row_entries: list[tuple[int, float]] = [(idx, 1.0)]
                            base_c, outs = packed_trs[s][policy_local[s]]
                            ra = base_c
                            rb = 0.0
                            for nid, pr in outs:
                                j = pos.get(nid)
                                if j is not None:
                                    row_entries.append((j, -pr))
                                elif nid != 0:
                                    ra += pr * al[nid]
                                    if rhs_b is not None:
                                        rb += pr * be[nid]
                            rows.append(row_entries)
                            rhs_a[idx] = ra
                            if rhs_b is not None:
                                rhs_b[idx] = rb
                        if rhs_b is not None:
                            sol_a, sol_b = solve_multi_rhs_linear(m, rows, [rhs_a, rhs_b])
                            for idx, s in enumerate(comp):
                                al[s] = sol_a[idx]
                                be[s] = sol_b[idx]
                        else:
                            (sol_a,) = solve_multi_rhs_linear(m, rows, [rhs_a])
                            for idx, s in enumerate(comp):
                                al[s] = sol_a[idx]
                    else:
                        # Warm-started Gauss-Seidel fallback only for giant SCCs (m > 320)
                        for s in comp:
                            if prev_al[s] < _INF:
                                al[s] = prev_al[s]
                                be[s] = prev_be[s]
                        for _ in range(600):
                            max_rel = 0.0
                            for s in comp:
                                base_c, outs = packed_trs[s][policy_local[s]]
                                na = base_c
                                nb = 0.0
                                for nid, pr in outs:
                                    if nid != 0:
                                        na += pr * al[nid]
                                        nb += pr * be[nid]
                                ra = abs(na - al[s]) / max(1.0, abs(na))
                                rb = abs(nb - be[s])
                                al[s] = na
                                be[s] = nb
                                if ra > max_rel:
                                    max_rel = ra
                                if rb > max_rel:
                                    max_rel = rb
                            if max_rel < 1e-10:
                                break

            if self.can_restart and normal_id is not None:
                p_succ = 1.0 - be[normal_id]
                if p_succ > 1e-15 and al[normal_id] < _INF:
                    r_val = (self.base_cost_ex + al[normal_id]) / p_succ
                else:
                    r_val = _INF
                vals = [0.0] + [
                    (al[s] + be[s] * r_val) if al[s] < _INF else _INF for s in range(1, n_states)
                ]
            else:
                r_val = _INF
                vals = [0.0] + [al[s] for s in range(1, n_states)]
            return al, be, vals, r_val

        # Pre-pack `(cost_plus_pen, outcomes)` tuples for fast Policy Improvement loop
        packed_trs: list[list[tuple[float, tuple[tuple[int, float], ...]]]] = [
            [(tr.cost_ex + tr.extra_penalty_ex, tr.outcomes) for tr in trs] for trs in transitions
        ]

        # Exact Howard Policy Iteration loop (typically converges in 4-10 iterations!)
        inf = _INF
        can_r = self.can_restart
        for _ in range(25):
            alphas, betas, values, restart_cost = _evaluate_policy(alphas, betas)
            vals = values
            changed = False
            for s in range(1, n_states):
                cur_pl = policy_local[s]
                best_pl = cur_pl
                best_q = vals[s]
                tol = 1e-7 if best_q >= inf else max(1e-7, 1e-8 * abs(best_q))

                if can_r and s != normal_id and restart_cost < best_q - tol:
                    best_q = restart_cost
                    best_pl = _RESTART_ACTION
                    tol = max(1e-7, 1e-8 * abs(best_q))

                for local_i, (base_c, outs) in enumerate(packed_trs[s]):
                    q = base_c
                    for nid, pr in outs:
                        vn = vals[nid]
                        if vn >= inf:
                            q = inf
                            break
                        q += pr * vn
                    if q < best_q - tol:
                        best_q = q
                        best_pl = local_i
                        tol = max(1e-7, 1e-8 * abs(best_q))

                if best_pl != cur_pl:
                    policy_local[s] = best_pl
                    changed = True

            if not changed:
                break

        policy_global = [-2] * n_states
        for s in range(1, n_states):
            pl = policy_local[s]
            if pl == _RESTART_ACTION:
                policy_global[s] = _RESTART_ACTION
            elif pl >= 0:
                policy_global[s] = transitions[s][pl].action_idx

        return MdpSolution(
            states=states,
            state_to_id=state_to_id,
            actions=self.actions,
            transitions=transitions,
            values=values,
            alphas=alphas,
            betas=betas,
            policy=policy_global,
            restart_cost_ex=restart_cost,
            normal_state_id=normal_id,
            init_state_id=init_id,
            can_restart=self.can_restart,
            specs=self.specs,
            full_hit_mask=self.full_hit_mask,
            solver=self,
        )
