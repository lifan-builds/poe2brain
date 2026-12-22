# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Price finishing actions against the occupied affixes on a specific Trade2 base."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from copy import deepcopy
from functools import partial
from itertools import product
from typing import Any, NamedTuple

from poe2brain.crafting.auto_target import _normalize_pattern
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import OmenEffect, OperatorKind, forced_mod_is_fractured
from poe2brain.crafting.pool import (
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    OperatorSpec,
    TargetSpec,
    _extract_all_roll_bounds,
)
from poe2brain.crafting.pool_catalog import _split_stat_clauses
from poe2brain.crafting.synthesize import apply_finishing_step, apply_minimum_roll, median_roll
from poe2brain.knowledge.semantics import excludes_bolts, game_semantics, resistance_elements
from poe2brain.models.common import AffixSide
from poe2brain.models.items import EXPLICIT_DOMAINS, ItemRarity, ModDomain, ParsedItem
from poe2brain.trade.arbitrage_orderbook import _positive_rate, estimate_leg_gold, unit_exalted
from poe2brain.trade.economy_sources import (
    _LeagueSnapshot,
    normalize_market_slug,
)
from poe2brain.trade.stat_matcher import match_mod_line
from poe2brain.trade.trade2_client import Trade2Client, parse_fetch_item, with_trade_status


def _successful_roll(
    text: str,
    bounds: dict[str, float],
    excluded: Collection[dict[str, float]],
    accept_roll: Callable[[str], bool] | None = None,
) -> tuple[float, str] | None:
    """Count permitted rolls and render a median from the same distribution."""
    rolls = _extract_all_roll_bounds(text)
    low = bounds.get("min", -math.inf)
    high = bounds.get("max", math.inf)
    forbidden = [(f.get("min", -math.inf), f.get("max", math.inf)) for f in excluded]
    if not rolls:
        # EE2 encodes fixed values for descriptions such as "an additional time".
        stat = match_mod_line(text)
        if stat is None or stat.value is None:
            if bounds or forbidden or (accept_roll and not accept_roll(text)):
                return None
            return 1.0, text
        rolls = [(stat.value, stat.value)]
    minimum = sum(a for a, _ in rolls) / len(rolls)
    maximum = sum(b for _, b in rolls) / len(rolls)
    if minimum > high or maximum < low:
        return None
    integral = all(a.is_integer() and b.is_integer() for a, b in rolls)
    if low <= minimum and maximum <= high and all(b < minimum or a > maximum for a, b in forbidden):
        rolled = median_roll(text, bounds)
        if accept_roll is None:
            return 1.0, rolled
        if minimum == maximum:
            return (1.0, rolled) if accept_roll(rolled) else None
        # Fractional tiers lack a known step. Check the representative roll too.
        if (
            not integral
            and accept_roll(rolled)
            and all(
                accept_roll(median_roll(text, {"min": v, "max": v})) for v in (minimum, maximum)
            )
        ):
            return 1.0, rolled
    if not integral:
        return None

    # Trade2 compares the average of paired damage rolls. A numeric constraint
    # or a literal mod exclusion can forbid a roll between two valid endpoints.
    ranges = [range(int(a), int(b) + 1) for a, b in rolls]
    allowed = Counter()
    for values in product(*ranges):
        value = sum(values) / len(values)
        if low <= value <= high and not any(a <= value <= b for a, b in forbidden):
            allowed[value] += 1
    if accept_roll:
        for value in list(allowed):
            if not accept_roll(median_roll(text, {"min": value, "max": value})):
                del allowed[value]
    count = allowed.total()
    if not count:
        return None
    rank = (count + 1) // 2
    for value, weight in sorted(allowed.items()):
        rank -= weight
        if rank <= 0:
            return count / math.prod(map(len, ranges)), median_roll(
                text, {"min": value, "max": value}
            )


def _open(state: CraftingState, side: AffixSide) -> bool:
    if side == AffixSide.PREFIX:
        return state.has_open_prefix(ItemRarity.RARE)
    return state.has_open_suffix(ItemRarity.RARE)


def _opposite(side: AffixSide) -> AffixSide:
    return AffixSide.SUFFIX if side == AffixSide.PREFIX else AffixSide.PREFIX


def _removal_lines(item: ParsedItem, state: CraftingState, index: int) -> list[int]:
    # The state parser can join adjacent Trade2 lines into a single hybrid affix.
    explicit = [i for i, m in enumerate(item.mods) if m.domain in EXPLICIT_DOMAINS]
    cursor = 0
    for mod in state.mods[: index + 1]:
        size = 1
        if (
            len(_split_stat_clauses(mod.stat_text)) == 2
            and "\n" not in item.mods[explicit[cursor]].raw_text
        ):
            size = 2
        lines = explicit[cursor : cursor + size]
        cursor += size
    return lines


def _operators(engine: ModPoolEngine, state: CraftingState) -> Iterator[OperatorSpec]:
    for kind in (
        OperatorKind.REGULAR_ESSENCE,
        OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
        OperatorKind.DESECRATION_BONE,
        OperatorKind.RESIST_FLUX,
    ):
        for spec in engine.kernel.operators_of_kind(kind):
            if state.rarity not in spec.allowed_rarities:
                continue
            if spec.max_item_level is not None and state.ilvl > spec.max_item_level:
                continue
            if not engine.lever_matches_base_class(state.base, spec.lever):
                continue
            # Legacy alloy tiers remain searchable after their grant has been removed.
            if (
                spec.lever.category == "alloy"
                and state.base.poe2db_slug not in spec.lever.forced_mods
            ):
                continue
            if kind == OperatorKind.REGULAR_ESSENCE and not spec.lever.name.startswith("Greater "):
                continue
            if kind == OperatorKind.DESECRATION_BONE and not spec.lever.name.startswith(
                "Preserved "
            ):
                continue
            yield spec


def semi_recipes(engine: ModPoolEngine, slot: str, ilvl: int) -> dict[str, Any]:
    from poe2brain.crafting.catalog_data import _CLASS_ALIAS_TO_EXACT_SLUG
    from poe2brain.knowledge.zh_aliases import translate_zh_query
    from poe2brain.pob.slots import normalize_slot_name
    from poe2brain.trade.item_parser import resolve_slot_or_category
    from poe2brain.trade.link_builder import _TRADE_CAT_TO_MOD_SLUGS, matches_mod_pool

    # A slot can span several crafting pools. Resolve each once and label its recipes.
    name = translate_zh_query(slot.strip())
    canonical = normalize_slot_name(name)
    if name.lower() in _CLASS_ALIAS_TO_EXACT_SLUG:
        # Let the crafting catalog resolve the exact class before Trade2 groups it.
        prefixes = ()
    elif canonical.startswith("Weapon 2"):
        prefixes = ("Shields_", "Quivers", "Bucklers", "Foci")
    else:
        category = resolve_slot_or_category(canonical)
        prefixes = tuple(
            prefix
            for key, names in _TRADE_CAT_TO_MOD_SLUGS.items()
            if key == category or key.startswith(f"{category}.")
            for prefix in names
        )
    pools = (
        sorted(
            {
                b.slug
                for b in game_semantics(engine.db_path).bases.values()
                if b.live and b.craftable and b.slug and matches_mod_pool(b.slug, prefixes)
            }
        )
        if prefixes
        else []
    )
    bases = [engine.resolve_base(pool) for pool in pools] or [engine.resolve_base(slot)]
    rows = []
    for base, rarity in product(bases, (ItemRarity.MAGIC, ItemRarity.RARE)):
        state = CraftingState(base=base, rarity=rarity, ilvl=ilvl)
        for spec in _operators(engine, state):
            if spec.kind == OperatorKind.RESIST_FLUX and rarity == ItemRarity.MAGIC:
                continue
            forced = engine._lookup_forced_mod_entry(base, spec.lever)
            if spec.rule.guaranteed and not forced:
                continue
            rows.append(
                {
                    "base_group": base.poe2db_slug,
                    "lever": spec.lever.name,
                    "kind": spec.kind.value,
                    "rarity": rarity.value,
                    "grant": forced.stat_text if forced else None,
                    "side": forced.affix_side if forced else None,
                    "side_omens": {r.side.value: r.name for r in spec.omen_rules if r.side},
                    "boss_omens": {r.boss: r.name for r in spec.omen_rules if r.boss},
                }
            )
    return {
        "slot": slot,
        "base": bases[0].name if len(bases) == 1 else None,
        "ilvl": ilvl,
        "recipes": rows,
    }


class _Outcome(NamedTuple):
    mod: ModEntry
    probability: float
    removed: int | None = None


def _equipment_properties(text: str) -> set[str]:
    """Panel filters depend on local affixes, including both halves of a hybrid."""
    properties = set()
    for clause in _split_stat_clauses(text):
        line = clause.lower()
        if line.endswith("attack speed"):
            properties.update(("aps", "dps", "pdps", "edps"))
        if line.startswith("adds ") or "increased " in line:
            if line.endswith("physical damage"):
                properties.update(("pdps", "dps"))
            if line.endswith(
                ("fire damage", "cold damage", "lightning damage", "elemental damage")
            ):
                properties.update(("edps", "dps"))
            if line.endswith("chaos damage"):
                properties.add("dps")
        for word, key in (
            ("armour", "ar"),
            ("evasion", "ev"),
            ("energy shield", "es"),
            ("ward", "ward"),
            ("block", "block"),
            ("spirit", "spirit"),
            ("critical hit chance", "crit"),
            ("reload", "reload_time"),
            ("socket", "total_augment_sockets"),
            ("socket", "rune_sockets"),
        ):
            if word in line:
                properties.add(key)
    return properties


class _Branch(NamedTuple):
    probability: float
    step: dict[str, Any]
    follow_ups: list[_Action]


class _Quote(NamedTuple):
    probability: float
    material: float | None
    steps: list[dict[str, Any]]

    def total(self, base: float) -> float | None:
        return (base + self.material) / self.probability if self.material is not None else None


class _Action(NamedTuple):
    lever: str
    omens: tuple[str, ...]
    unit: float | None
    branches: list[_Branch]
    collateral: float
    n: int

    def quote(self, retry_cost: float) -> _Quote:
        """Choose a continuation for each observed outcome at the same retry cost."""
        material = self.unit
        successes = []
        for p, step, follow_ups in self.branches:
            path = [step]
            if follow_ups:
                # At a fixed cost of starting over, a success saves one retry.
                rest = min(
                    (action.quote(retry_cost) for action in follow_ups),
                    key=lambda q: (
                        q.material - retry_cost * q.probability
                        if q.material is not None
                        else math.inf,
                        -q.probability,
                    ),
                )
                if material is not None and rest.material is not None:
                    material += p * rest.material
                else:
                    material = None
                p *= rest.probability
                path.extend(rest.steps)
            successes.append((p, path))
        probability = math.fsum(p for p, _ in successes)
        # Only rendering uses a representative path.
        cumulative = 0.0
        for p, path in successes:
            cumulative += p
            if cumulative >= probability / 2:
                return _Quote(probability, material, path)

    def plan(self, base: float) -> dict[str, Any]:
        # Minimize (base + expected materials) / joint success across the
        # entire tree. Updating the retry cost to each improved ratio avoids
        # enumerating the Cartesian product of all branches' follow-ups.
        quote = self.quote(0)
        total = quote.total(base)
        while total is not None and any(branch.follow_ups for branch in self.branches):
            candidate = self.quote(total)
            cost = candidate.total(base)
            if cost is None or cost >= total:
                break
            quote, total = candidate, cost
        return {
            "lever": self.lever,
            "omens": list(self.omens),
            "steps": quote.steps,
            "hit_probability": quote.probability,
            "collateral_remove_probability": self.collateral,
            "unit_price_exalted": self.unit,
            "n_removable": self.n,
            "removal_probability": 1 / self.n if self.n else None,
            "success_prob": quote.probability,
            "craft_material_ex": quote.material,
            "base_replacement_cost": (1 - quote.probability) * base,
            "expected_finish_exalted": total - base if total is not None else None,
            "expected_total_ex": total,
        }


def _finishing_actions(
    engine: ModPoolEngine,
    prices: PriceBook,
    item: ParsedItem,
    *,
    label: str = "",
    bounds: dict[str, float] | None = None,
    side: str | None = None,
    retained: Collection[str] = (),
    excluded_rolls: Collection[dict[str, float]] = (),
    accept_item: Callable[[ParsedItem], bool] | None = None,
    lever: str | None = None,
    removal_side: str | None = None,
    protected_mod_ids: set[str] | None = None,
    target_ids: frozenset[str] | None = None,
    semi_finished: bool = True,
    target_domain: ModDomain | None = None,
    equipment_filters: Collection[str] = (),
    then: dict[str, Any] | None = None,
    max_steps: int = 2,
) -> tuple[list[_Action], str | None]:
    if ("reload" in label.casefold() or "bolt" in label.casefold()) and excludes_bolts(
        game_semantics(engine.db_path).base(item.base_type), item
    ):
        return [], "Grenade-only crossbow cannot use ammunition"
    if max_steps < 1:
        return [], "Step limit exceeded"
    if item.item_level is None:
        return [], "Missing item level"
    if (
        item.corrupted
        or item.sanctified
        or item.mirrored
        or item.veiled_desecrated
        or not item.identified
        or item.rarity not in (ItemRarity.RARE, ItemRarity.MAGIC)
    ):
        return [], "Item cannot be finished"
    try:
        state = engine.parse_state_from_item(item)
    except ValueError as exc:
        return [], str(exc)
    if any(m.mod_id.startswith("Unknown_") for m in state.mods) or any(
        m.domain == ModDomain.CRAFTED for m in item.mods
    ):
        return [], "Unresolved existing affix"
    pattern = _normalize_pattern(label)
    existing = set()
    for index, mod in enumerate(state.mods):
        family = _normalize_pattern(mod.stat_text)
        existing.add(family)
        if target_domain == ModDomain.DESECRATED and not mod.is_desecrated:
            continue
        if pattern != family and not (target_ids and mod.mod_id in target_ids):
            continue
        # The catalog entry describes a tier. Only the listing has the actual roll.
        actual = "; ".join(item.mods[i].raw_text for i in _removal_lines(item, state, index))
        if _successful_roll(actual, bounds or {}, excluded_rolls) and (
            accept_item is None or accept_item(item)
        ):
            return [], "Target family already present"
    retained = {_normalize_pattern(m) for m in retained}
    protected = set(protected_mod_ids or ())
    if equipment_filters:
        protected.update(
            m.mod_id
            for m in state.mods
            if not _equipment_properties(m.stat_text).isdisjoint(equipment_filters)
        )
    # Aggregate floors refer to contributions from several affixes, including
    # implicits. Keep the contributing explicits without protecting unrelated junk.
    for requirement in tuple(retained):
        if "total" in requirement and "resistance" in requirement:
            elements = ("fire", "cold", "lightning", "chaos")
            tag = next((f"{e}_resistance" for e in elements if e in requirement), "resistance")
            protected.update(m.mod_id for m in state.mods if tag in m.mod_tags)
            retained.remove(requirement)
        elif requirement == "# total maximum life":
            protected.update(m.mod_id for m in state.mods if "life" in m.mod_tags)
            retained.remove(requirement)
    protected.update(m.mod_id for m in state.mods if _normalize_pattern(m.stat_text) in retained)
    if not retained.issubset(existing):
        protected.update(m.mod_id for m in state.mods)

    def matches(mod: ModEntry) -> bool:
        if target_domain == ModDomain.DESECRATED and mod.source_pool != "desecrated":
            return False
        if side and mod.affix_side != side:
            return False
        if target_ids is not None:
            return mod.mod_id in target_ids
        return _normalize_pattern(mod.stat_text) == pattern or (
            not label and lever is not None and lever != "Exalted Orb"
        )

    options = []

    def add(
        spec: OperatorSpec,
        outcomes: list[_Outcome],
        *,
        omens: tuple[str, ...] = (),
        collateral: float = 0,
        n: int = 0,
    ) -> None:
        unit = prices.action_cost(spec.lever, [engine.resolve_lever(o) for o in omens])
        branches = []
        for mod, p, removed in sorted(outcomes, key=lambda o: o.mod.display_tier):
            if p <= 0:
                continue
            domain = ModDomain.EXPLICIT
            if spec.kind == OperatorKind.DESECRATION_BONE:
                domain = ModDomain.DESECRATED
            elif forced_mod_is_fractured(spec.rule, mod.stat_text):
                domain = ModDomain.FRACTURED
            step = {
                "lever": spec.lever.name,
                "omens": list(omens),
                "remove_indices": _removal_lines(item, state, removed)
                if removed is not None
                else [],
                "removed_mod_id": state.mods[removed].mod_id if removed is not None else None,
                "added_mod_id": mod.mod_id,
                "domain": domain.value,
                "rarity": (spec.next_rarity or state.rarity).value,
            }

            def accept_roll(text: str, step=step) -> bool:
                return accept_item is None or accept_item(
                    apply_finishing_step(item, {**step, "rolled_mod": text})
                )

            roll = _successful_roll(
                mod.stat_text, bounds or {}, excluded_rolls, accept_roll if accept_item else None
            )
            if roll is None:
                continue
            fraction, rolled = roll
            step["rolled_mod"] = rolled
            follow_ups = []
            if then:
                next_target = dict(then)
                next_target.pop("base_price", None)  # The root owns the cost of the base.
                next_target["protected_mod_ids"] = protected.union(
                    [mod.mod_id], then.get("protected_mod_ids", ())
                )
                next_target["retained"] = retained.union([rolled], then.get("retained", ()))
                follow_ups, _ = _finishing_actions(
                    engine,
                    prices,
                    apply_finishing_step(item, step),
                    max_steps=max_steps - 1,
                    **next_target,
                )
                if not follow_ups:
                    continue
            branches.append(_Branch(p * fraction, step, follow_ups))
        if branches:
            options.append(_Action(spec.lever.name, omens, unit, branches, collateral, n))

    tiers = [m for m in engine.get_mod_tiers(state.base.poe2db_slug) if matches(m)]
    if item.rarity == ItemRarity.RARE and lever in (None, "Exalted Orb"):
        exalt = engine.kernel.operator_for(engine.resolve_lever("Exalted Orb"))
        hits = []
        for mod in tiers:
            if mod.source_pool != "normal" or not _open(state, mod.affix_side):
                continue
            odds = engine.evaluate_action(state, {mod.mod_id}, exalt.lever.name)
            if odds.hit_probability:
                hits.append(_Outcome(mod, odds.hit_probability))
        if hits:
            add(exalt, hits)

    for spec in _operators(engine, state):
        lv = spec.lever
        if lever and lv.name != lever:
            continue
        if spec.kind == OperatorKind.RESIST_FLUX:
            if not semi_finished:
                continue
            choices, _ = engine.kernel.flux_choices(state, spec.rule)
            conversions = []
            for i, dest in choices.items():
                if dest and matches(dest) and state.mods[i].mod_id not in protected:
                    conversions.append(_Outcome(dest, 1 / len(choices), i))
            if conversions:
                add(
                    spec,
                    conversions,
                    n=len(choices),
                    collateral=sum(state.mods[j].mod_id in protected for j in choices)
                    / len(choices),
                )
            continue
        if spec.kind == OperatorKind.DESECRATION_BONE:
            if not (label or target_ids):
                continue
            if not semi_finished or state.has_desecrated or state.has_abyss_mark:
                continue
            for mod in tiers:
                if mod.source_pool != "desecrated" or not _open(state, mod.affix_side):
                    continue
                omens = [r.name for r in spec.omen_rules if r.boss and r.boss == mod.boss_tag]
                if _open(state, _opposite(mod.affix_side)):
                    omens.extend(r.name for r in spec.omen_rules if r.side == mod.affix_side)
                odds = engine.evaluate_action(state, {mod.mod_id}, lv.name, omens)
                add(spec, [_Outcome(mod, odds.hit_probability)], omens=tuple(omens))
            continue
        mod = engine._lookup_forced_mod_entry(state.base, lv)
        if not mod or not matches(mod):
            continue
        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            odds = engine.evaluate_action(state, {mod.mod_id}, lv.name)
            add(spec, [_Outcome(mod, odds.hit_probability)])
            continue
        # Each rule is one random action. Protected or incompatible removals
        # still consume their share of the draw but cannot lead to success.
        sides = [
            r
            for r in spec.omen_rules
            if OmenEffect.SIDE_ONLY in r.effects and (not removal_side or r.side == removal_side)
        ]
        for rule in [None, *sides] if semi_finished else [None]:
            pools = engine.kernel._forced_pools_after_removal(
                state, lv, rule.side if rule else None
            )
            outcomes = []
            collateral = 0
            for i, pool in pools.items():
                victim = state.mods[i]
                if victim.mod_id in protected or (
                    removal_side and victim.affix_side != removal_side
                ):
                    collateral += 1
                    continue
                weight = sum(w for grant, w in pool if grant.mod_id == mod.mod_id)
                if weight:
                    outcomes.append(_Outcome(mod, weight / sum(w for _, w in pool) / len(pools), i))
            if outcomes:
                add(
                    spec,
                    outcomes,
                    omens=(rule.name,) if rule else (),
                    n=len(pools),
                    collateral=collateral / len(pools),
                )

    return options, None if options else "No eligible craft reaches this roll"


def finishing_options(
    engine: ModPoolEngine,
    prices: PriceBook,
    item: ParsedItem,
    label: str = "",
    bounds: dict[str, float] | None = None,
    side: str | None = None,
    retained: Collection[str] = (),
    *,
    base_price: float = 0,
    **target: Any,
) -> tuple[list[dict[str, Any]], str | None]:
    actions, reason = _finishing_actions(
        engine, prices, item, label=label, bounds=bounds, side=side, retained=retained, **target
    )
    plans = [action.plan(base_price) for action in actions]
    plans.sort(
        key=lambda p: (
            p["expected_total_ex"] if p["expected_total_ex"] is not None else math.inf,
            -p["success_prob"],
        )
    )
    return plans, reason


def evaluate_finishing_plan(
    engine: ModPoolEngine,
    prices: PriceBook,
    item: ParsedItem,
    target_spec: TargetSpec | dict[str, Any],
    *,
    max_steps: int = 2,
) -> dict[str, Any] | None:
    """Cheapest eligible plan. A second target ('then') must keep the first grant."""
    target = (
        {"target_ids": target_spec.matching_mod_ids, "side": target_spec.affix_side}
        if isinstance(target_spec, TargetSpec)
        else target_spec
    )
    plans, _ = finishing_options(engine, prices, item, max_steps=max_steps, **target)
    return plans[0] if plans else None


def _resistances(item: ParsedItem) -> tuple[int, int]:
    total = chaos = 0
    for mod in item.mods:
        stat = match_mod_line(mod.raw_text, mod.domain)
        if stat is None or stat.value is None:
            continue
        elements = resistance_elements(stat.ref)
        roll = int(stat.value)
        total += roll * len(elements)
        if "Chaos" in elements:
            chaos += roll
    return total, chaos


def _flux_floor(engine: ModPoolEngine, item: ParsedItem, state: CraftingState) -> int | None:
    # The strategy buys a high innate Chaos roll and converts one ordinary T1 suffix.
    if item.quality or not any("to Chaos Resistance" in line for line in state.base.implicits):
        return None
    implicit = _resistances(
        item.model_copy(update={"mods": [m for m in item.mods if m.domain == ModDomain.IMPLICIT]})
    )[1]
    rule = engine.kernel.operator_for(engine.resolve_lever("Void Flux")).rule
    choices, _ = engine.kernel.flux_choices(state, rule)
    if implicit < 10 or len(choices) != 1:
        return None
    index, target = next(iter(choices.items()))
    removed = _removal_lines(item, state, index)
    source = item.mods[removed[0]]
    tier = state.mods[index]
    if (
        target is None
        or target.display_tier != 1
        or source.domain != ModDomain.EXPLICIT
        or tier.display_tier != 1
        or tier.required_level > state.ilvl
        or (source.tier_code and source.tier_code.upper() != "S1")
    ):
        return None
    roll = match_mod_line(source.raw_text, source.domain)
    low, high = _extract_all_roll_bounds(tier.stat_text)[0]
    if not roll or roll.value is None or not low <= roll.value <= high:
        return None
    return _resistances(apply_minimum_roll(item, target, removed))[1]


def _sovereign_floor(
    engine: ModPoolEngine, item: ParsedItem, state: CraftingState
) -> tuple[int, int] | None:
    if (
        (state.prefix_count, state.suffix_count) != (1, 2)
        or state.has_desecrated
        or state.has_abyss_mark
        or item.veiled_desecrated
        or any(m.fractured and m.affix_side == AffixSide.PREFIX for m in state.mods)
    ):
        return None
    lever = engine.resolve_lever("Sovereign Alloy")
    if not engine.lever_matches_base_class(state.base, lever):
        return None
    replacements = engine.kernel._forced_pools_after_removal(state, lever, AffixSide.PREFIX)
    if len(replacements) != 1:
        return None
    index, grants = next(iter(replacements.items()))
    if len(grants) != 1:
        return None
    alloy, _ = grants[0]
    if alloy.required_level > state.ilvl:
        return None
    # The Alloy replaces P1. After the two prefix-only slams only S3 is open.
    reveal_state = state.clone()
    reveal_state.mods = [m for m in state.mods if m.affix_side == AffixSide.SUFFIX]
    reveal_state.mods.append(CraftingMod.from_entry(alloy))
    pool = engine.eligible_pool(
        reveal_state, source_pool="desecrated", side_constraint=AffixSide.SUFFIX, boss_tag="ulaman"
    )
    hybrid = next((m for m, _ in pool if m.mod_type == "LightningAndChaosDamageResistance"), None)
    if hybrid is None:
        return None
    # Add the reveal before applying the magnitude so synthesis scales each
    # retained and revealed resistance once, rounding down separately.
    revealed = apply_minimum_roll(item, hybrid, [])
    return _resistances(apply_minimum_roll(revealed, alloy, _removal_lines(item, state, index)))


def gem_vaal_ev(
    base_ex: float,
    vaal_ex: float,
    uncut_20_ex: float,
    exit_ex: float,
    *,
    hit_probability: float = 1 / 8,
    residual_value: float = 0,
) -> dict[str, Any]:
    """Per attempt. The Lv20 Uncut is spent only on a confirmed corruption +1."""
    if not all(math.isfinite(x) and x > 0 for x in (base_ex, vaal_ex, uncut_20_ex, exit_ex)):
        raise ValueError("Positive gem, Vaal, Uncut Lv20 and exit quotes required")
    if not 0 < hit_probability <= 1 or not math.isfinite(residual_value) or residual_value < 0:
        raise ValueError("Invalid probability or residual value")

    def profit(p: float, resale: float) -> float:
        return p * (exit_ex - uncut_20_ex) + (1 - p) * resale - base_ex - vaal_ex

    return {
        "expected_cost_ex": base_ex + vaal_ex + hit_probability * uncut_20_ex,
        "completion_cost_ex": base_ex + vaal_ex + uncut_20_ex,
        "profit_ex": profit(hit_probability, residual_value),
        "uncut_20_ex": uncut_20_ex,
        "hit_probability": hit_probability,
        "residual_value": residual_value,
        "sensitivity": [
            {
                "hit_probability": p,
                "profit_ex": profit(p, residual_value),
                "zero_residual_profit_ex": profit(p, 0),
            }
            for p in dict.fromkeys((1 / 8, 0.08, hit_probability))
        ],
    }


_MAX_ES = "#% increased maximum Energy Shield"
_BODY_ES = "#% increased Energy Shield from Equipped Body Armour"


def _explicit_roll(item: ParsedItem, label: str) -> float | None:
    for mod in item.mods:
        if mod.domain in EXPLICIT_DOMAINS:
            stat = match_mod_line(mod.raw_text, mod.domain)
            if stat and stat.ref == label:
                return stat.value
    return None


def _matches_exit(kind: str, item: ParsedItem, recipe: dict[str, Any]) -> bool:
    if kind == "gem_vaal":
        return (
            item.rarity == ItemRarity.GEM
            and item.corrupted
            and item.gem_level == 21
            and item.quality == 20
            and item.gem_sockets == 5
        )
    if item.rarity != ItemRarity.RARE:
        return False
    if kind == "reload_crossbow":
        return _explicit_roll(item, "#% increased Reload speed") is not None
    if kind == "es_amulet":
        body = _explicit_roll(item, _BODY_ES)
        low, high = recipe["body_es_range"]
        return (
            _explicit_roll(item, _MAX_ES) == recipe["retained_es"]
            and body is not None
            and low <= body <= high
        )
    total, chaos = _resistances(item)
    if kind == "void_flux":
        return chaos >= 33 and (_explicit_roll(item, "# to maximum Life") or 0) >= 70
    return total >= 135 and chaos >= 20


def _craft_recipe(
    engine: ModPoolEngine,
    kind: str,
    item: ParsedItem,
    raw: dict[str, Any],
    prices: dict[str, float],
    hit_probability: float | None,
) -> dict[str, Any]:
    catalog = game_semantics(engine.db_path)
    if kind == "gem_vaal":
        gem = catalog.gem(item.base_type)
        if (
            item.rarity != ItemRarity.GEM
            or item.gem_level not in (18, 19)
            or item.quality != 20
            or item.gem_sockets != 5
            or gem is None
            or gem.category == "Support Gem"
        ):
            return {"rejection": "gem_base"}
        return {
            "uncut": f"Uncut {gem.category}",
            "materials": {"Vaal Orb": 1},
            "hit_probability": 1 / 8 if hit_probability is None else hit_probability,
        }

    classes = {
        "reload_crossbow": "Crossbow",
        "es_amulet": "Amulet",
        "void_flux": "Ring",
        "sovereign_alloy": "Ring",
    }
    if kind not in classes:
        raise ValueError(f"Unknown light craft {kind!r}")
    if item.rarity != ItemRarity.RARE or item.item_level is None:
        return {"rejection": "ineligible_base"}
    base = catalog.base(item.base_type)
    if not base or not base.live or base.item_class != classes[kind]:
        return {"rejection": "base_class_or_affixes"}
    if kind == "reload_crossbow" and excludes_bolts(base, item, raw):
        return {"rejection": "grenade_only"}
    try:
        state = engine.parse_state_from_item(item)
    except ValueError:
        return {"rejection": "base_class_or_affixes"}
    if any(m.mod_id.startswith("Unknown_") for m in state.mods):
        return {"rejection": "base_class_or_affixes"}

    if kind == "void_flux":
        floor = _flux_floor(engine, item, state)
        if floor is None or floor < 33 or (_explicit_roll(item, "# to maximum Life") or 0) < 70:
            return {"rejection": "flux_tier"}
        return {"chaos_floor": floor, "materials": {"Void Flux": 1}, "hit_probability": 1.0}

    if kind == "sovereign_alloy":
        floors = _sovereign_floor(engine, item, state)
        if floors is None:
            return {"rejection": "sovereign_affixes"}
        stats = {"total_floor": floors[0], "chaos_floor": floors[1]}
        if floors[0] < 135 or floors[1] < 20:
            return {**stats, "rejection": "sovereign_floor"}
        # The Alloy replaces the only prefix. Both subsequent slams must leave S3 open.
        return {
            **stats,
            "hit_probability": hit_probability,
            "materials": {
                "Omen of Sinistral Crystallisation": 1,
                "Sovereign Alloy": 1,
                "Omen of Sinistral Exaltation": 2,
                "Exalted Orb": 2,
                "Omen of the Sovereign": 1,
                "Preserved Collarbone": 1,
            },
        }

    if kind == "es_amulet":
        retained = _explicit_roll(item, _MAX_ES)
        if retained is None:
            return {"rejection": "missing_energy_shield"}
        pool = engine.eligible_pool(
            state, source_pool="desecrated", side_constraint=AffixSide.PREFIX
        )
        pattern = _normalize_pattern(_BODY_ES)
        body = next((m for m, _ in pool if _normalize_pattern(m.stat_text) == pattern), None)
        if body is None:
            return {"rejection": "no_desecration"}
        # The competitive exit determines the minimum roll worth crediting as a hit.
        return {
            "retained_es": retained,
            "body_es_range": _extract_all_roll_bounds(body.stat_text)[0],
        }

    return _desecration_recipe(
        engine,
        item,
        prices,
        hit_probability,
        label="#% increased Reload speed",
        lever="Preserved Jawbone",
    )


def _desecration_recipe(
    engine: ModPoolEngine,
    item: ParsedItem,
    prices: dict[str, float],
    hit_probability: float | None,
    **target: Any,
) -> dict[str, Any]:
    plan = evaluate_finishing_plan(
        engine,
        PriceBook.build(prices, use_fallback_prices=False),
        item,
        target,
    )
    if plan is None:
        return {"rejection": "no_desecration"}
    return {
        "materials": dict(Counter([*plan["omens"], plan["lever"]])),
        "hit_probability": plan["success_prob"] if hit_probability is None else hit_probability,
    }


def evaluate_light_craft(
    engine: ModPoolEngine,
    trade2: Trade2Client,
    market_prices: dict[str, float],
    snap: _LeagueSnapshot,
    *,
    league: str,
    kind: str,
    base: dict[str, Any],
    finished: list[dict[str, Any]] | None = None,
    finished_query: dict[str, Any] | None = None,
    prices_ex: dict[str, float] | None = None,
    hit_probability: float | None = None,
    residual_value: float = 0,
) -> dict[str, Any]:
    """Price Trade2 fetch records or a fresh, currency-unrestricted finished sample."""
    query = with_trade_status((finished_query or {}).get("query", finished_query or {}))
    instant = query["status"]["option"] == "securable"
    raw = base["item"]
    item = parse_fetch_item(raw)
    rates = {"exalted": 1.0, "divine": snap.rates.divine_exalted, "chaos": snap.rates.chaos_exalted}
    receipt: dict[str, Any] = {"kind": kind, "base_type": item.base_type, "base_id": base["id"]}

    def reject(reason: str) -> dict[str, Any]:
        return {**receipt, "rejection": reason}

    if not all(_positive_rate(r) for r in rates.values()):
        return reject("missing_currency_rate")
    listing = trade2.parse_listing(
        base, league=league, currency_rates=rates, allow_economy_lookup=False
    )
    if (
        listing is None
        or (instant and not listing.is_instant_buyout)
        or item.corrupted
        or item.sanctified
        or item.mirrored
        or not item.identified
    ):
        return reject("ineligible_base")
    prices = {**market_prices, **(prices_ex or {}), "Exalted Orb": 1.0}

    def record_recipe(recipe: dict[str, Any]) -> None:
        receipt.update(recipe)
        if "materials" in recipe:
            chance = recipe["hit_probability"]
            if chance is None or not 0 < chance <= 1:
                receipt["rejection"] = "missing_hit_probability"
            elif any(not _positive_rate(prices.get(key)) for key in recipe["materials"]):
                receipt["rejection"] = "missing_material_price"

    record_recipe(_craft_recipe(engine, kind, item, raw, prices, hit_probability))
    if "rejection" in receipt:
        return receipt
    meets_weights = None
    if finished_query is not None:
        from poe2brain.trade.ee2_bundle import get_default_bundle
        from poe2brain.trade.value_picks import _extract_weight_group_bounds, _matches_weight_bounds

        query = deepcopy(query)
        # Public search approximates a sum with a count. Score the original query on
        # both fetched listings and simulated rolls, before choosing the price floor.
        if weights := _extract_weight_group_bounds(query):
            meets_weights = partial(
                _matches_weight_bounds,
                raw_item=None,
                weight_bounds=weights,
                bundle=get_default_bundle(),
            )
        trade_filters = query.get("filters", {}).get("trade_filters", {}).get("filters", {})
        trade_filters.pop("price", None)
        trade_filters.pop("account", None)
        query["type"] = item.base_type
        payload = {"query": query, "sort": {"price": "asc"}}
        result = trade2.search(payload, league=league)
        receipt["search_total"] = result.total
        finished = trade2.fetch(result.result, query_id=result.id, max_items=10)

    comps = []
    for row in finished or ():
        other = parse_fetch_item(row["item"])
        if (
            other.base_type != item.base_type
            or row["id"] == base["id"]
            or (item.item_class and other.item_class and item.item_class != other.item_class)
        ):
            continue
        if kind == "reload_crossbow" and excludes_bolts(
            game_semantics(engine.db_path).base(other.base_type), other, row["item"]
        ):
            continue
        if not _matches_exit(kind, other, receipt) or (meets_weights and not meets_weights(other)):
            continue
        comp = trade2.parse_listing(
            row, league=league, currency_rates=rates, allow_economy_lookup=False
        )
        if comp is not None and (not instant or comp.is_instant_buyout):
            comps.append((comp, other))
    receipt.update(sample_size=len(finished or ()), matching_comps=len(comps))
    if not comps:
        return reject("no_matching_comp")
    cheapest, floor_item = min(comps, key=lambda pair: pair[0].price_exalted)
    if kind == "es_amulet":
        receipt["body_es_min"] = _explicit_roll(floor_item, _BODY_ES)
        record_recipe(
            _desecration_recipe(
                engine,
                item,
                prices,
                hit_probability,
                label=_BODY_ES,
                lever="Preserved Collarbone",
                retained=[_MAX_ES],
                bounds={"min": receipt["body_es_min"]},
                accept_item=meets_weights,
            )
        )
        if "rejection" in receipt:
            return receipt
    hit_probability = receipt["hit_probability"]
    materials = receipt["materials"]
    cost = sum(prices[key] * quantity for key, quantity in materials.items())
    material_gold = sum(
        estimate_leg_gold(normalize_market_slug(key).removesuffix("-orb"), n, prices[key])
        for key, n in materials.items()
    )
    receipt.update(
        material_gold=material_gold,
        finished_floor_ex=cheapest.price_exalted,
        floor_id=cheapest.listing_id,
        floor_currency=cheapest.price_currency,
        floor_amount=cheapest.price_amount,
        base_ex=listing.price_exalted,
        material_ex=cost,
        hit_probability=hit_probability,
        base_fee=listing.fee,
        residual_value=residual_value,
    )
    if kind == "gem_vaal":
        name = receipt["uncut"]
        slug = normalize_market_slug(name)
        uncut = prices.get(f"{name} Lv20", prices.get(f"{name} (Level 20)"))
        if uncut is None:
            # Uncut gems have their own exchange category, outside the crafting price book.
            uncut = unit_exalted(f"{slug}-20", snap)
        if not _positive_rate(uncut):
            return reject("missing_uncut_20_price")
        uncut_gold = estimate_leg_gold(f"{slug}-level-20", 1, uncut)
        receipt["completion_gold"] = (listing.fee or 0) + material_gold + uncut_gold
        receipt["material_gold"] += math.ceil(hit_probability * uncut_gold)
        receipt.update(
            gem_vaal_ev(
                listing.price_exalted,
                cost,
                uncut,
                cheapest.price_exalted,
                hit_probability=hit_probability,
                residual_value=residual_value,
            )
        )
    else:
        if not math.isfinite(residual_value) or residual_value < 0:
            raise ValueError("Invalid residual value")
        receipt["expected_cost_ex"] = listing.price_exalted + cost
        receipt["profit_ex"] = (
            hit_probability * cheapest.price_exalted
            + (1 - hit_probability) * residual_value
            - receipt["expected_cost_ex"]
        )
    return receipt
