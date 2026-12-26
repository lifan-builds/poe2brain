# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path as get_gamedata_db_path
from poe2brain.crafting import mechanics
from poe2brain.crafting.mechanics import (
    OFFICIAL_1_0_PATCH_NOTES_URL,
    CurrencyRule,
    OmenEffect,
    OmenFlags,
    OmenRule,
    forced_mod_is_fractured,
    fracture_excludes_desecrated,
    omen_variants,
    parse_currency_rule,
    parse_omen_rule,
)
from poe2brain.crafting.mechanics import OperatorKind as OperatorKind
from poe2brain.crafting.odds import (
    SideStats,
    family_side_stats,
    multi_draw_hit_prob,
    single_draw_hit_prob,
    three_choice_unveil_prob,
)
from poe2brain.crafting.odds import compute_confidence_tries as compute_confidence_tries
from poe2brain.crafting.odds import simulate_odds_trials as simulate_odds_trials
from poe2brain.crafting.pool_catalog import (
    _RANGE_OR_NUM_TOKEN_RE as _RANGE_OR_NUM_TOKEN_RE,
)
from poe2brain.crafting.pool_catalog import (
    MARK_OF_ABYSS_MOD_ID as MARK_OF_ABYSS_MOD_ID,
)
from poe2brain.crafting.pool_catalog import (
    POB_CLASS_TO_SLUG_PREFIX as POB_CLASS_TO_SLUG_PREFIX,
)
from poe2brain.crafting.pool_catalog import (
    BaseItemEntry as BaseItemEntry,
)
from poe2brain.crafting.pool_catalog import (
    CraftingMod as CraftingMod,
)
from poe2brain.crafting.pool_catalog import (
    CraftingState as CraftingState,
)
from poe2brain.crafting.pool_catalog import (
    LeverEntry as LeverEntry,
)
from poe2brain.crafting.pool_catalog import (
    ModEntry as ModEntry,
)
from poe2brain.crafting.pool_catalog import (
    PoolCatalog as PoolCatalog,
)
from poe2brain.crafting.pool_catalog import (
    PoolEvalResult as PoolEvalResult,
)
from poe2brain.crafting.pool_catalog import (
    RemovedLeverError as RemovedLeverError,
)
from poe2brain.crafting.pool_catalog import (
    TargetSpec as TargetSpec,
)
from poe2brain.crafting.pool_catalog import (
    _extract_all_roll_bounds as _extract_all_roll_bounds,
)
from poe2brain.crafting.pool_catalog import (
    _extract_primary_roll_bounds as _extract_primary_roll_bounds,
)
from poe2brain.crafting.pool_catalog import (
    _norm_key as _norm_key,
)
from poe2brain.crafting.pool_catalog import (
    _split_stat_clauses as _split_stat_clauses,
)
from poe2brain.crafting.pool_catalog import (
    _strip_numbers_to_pattern as _strip_numbers_to_pattern,
)
from poe2brain.crafting.pool_catalog import (
    base_matches_target_class as base_matches_target_class,
)
from poe2brain.models.common import AffixSide as AffixSide
from poe2brain.models.crafting import ModTierSpec as ModTierSpec
from poe2brain.models.items import (
    ItemRarity as ItemRarity,
)
from poe2brain.models.items import (
    ModDomain as ModDomain,
)
from poe2brain.models.items import (
    ParsedItem as ParsedItem,
)

__all__ = [
    "ActionTransitionKernel",
    "AffixSide",
    "BaseItemEntry",
    "CraftingMod",
    "CraftingState",
    "ItemRarity",
    "LegalActionSpec",
    "LeverEntry",
    "MARK_OF_ABYSS_MOD_ID",
    "ModDomain",
    "ModEntry",
    "ModPoolEngine",
    "ModTierSpec",
    "OperatorKind",
    "OperatorSpec",
    "POB_CLASS_TO_SLUG_PREFIX",
    "ParsedItem",
    "PoolCatalog",
    "PoolEvalResult",
    "RemovedLeverError",
    "TargetSpec",
    "base_matches_target_class",
    "compute_confidence_tries",
    "exact_three_choice_unveil_prob",
    "exact_two_draw_hypergeometric_prob",
    "get_gamedata_db_path",
    "list_mod_pool",
    "simulate_odds_trials",
]


@dataclass(frozen=True, slots=True)
class OperatorSpec:
    lever: LeverEntry
    rule: CurrencyRule
    omen_rules: tuple[OmenRule, ...]

    @property
    def kind(self) -> OperatorKind:
        return self.rule.kind

    @property
    def allowed_rarities(self) -> tuple[ItemRarity, ...]:
        return self.rule.from_rarities

    @property
    def next_rarity(self) -> ItemRarity | None:
        return self.rule.to_rarity

    @property
    def min_mod_level(self) -> int:
        return self.rule.min_mod_level or self.lever.min_mod_level_floor or 1

    @property
    def max_item_level(self) -> int | None:
        return self.rule.max_ilvl or self.lever.max_item_level

    @property
    def compatible_omens(self) -> tuple[str, ...]:
        return tuple(r.lever_id for r in self.omen_rules)

    def omen_flags(self, omens: Sequence[LeverEntry]) -> OmenFlags:
        ids = {om.lever_id for om in omens}
        return OmenFlags.from_rules(r for r in self.omen_rules if r.lever_id in ids)

    @property
    def wipes_mods(self) -> bool:
        return self.rule.rerolls_all

    @property
    def is_deterministic_forced(self) -> bool:
        return self.rule.guaranteed


@dataclass(frozen=True, slots=True)
class LegalActionSpec:
    lever_name: str
    omens: tuple[str, ...] = ()
    is_recovery: bool = False


def _single_draw_hit_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
    *,
    side_split: bool = False,
) -> float:
    return single_draw_hit_prob(
        ((m.affix_side, w, m.mod_id in target_mod_ids) for m, w in eligible),
        side_split=side_split,
    )


def exact_three_choice_unveil_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
) -> float:
    """Exact probability that >=1 of 3 without-replacement weighted draws hits `target_mod_ids`."""
    return three_choice_unveil_prob((w, m.mod_id in target_mod_ids) for m, w in eligible)


def _exact_k_family_draw_hit_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
    k: int,
) -> float:
    """Exact without-replacement hit probability in `k` family-exclusive draws."""
    if k <= 0 or not eligible:
        return 0.0

    fam_tot: dict[str, int] = {}
    fam_hit: dict[str, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        fam_tot[m.family_id] = fam_tot.get(m.family_id, 0) + w
        if m.mod_id in target_mod_ids:
            fam_hit[m.family_id] = fam_hit.get(m.family_id, 0) + w

    total_w = sum(fam_tot.values())
    total_hit = sum(fam_hit.values())
    if total_w <= 0 or total_hit <= 0:
        return 0.0
    if k == 1:
        return min(1.0, total_hit / total_w)

    fams = list(fam_tot.keys())
    w_list = [fam_tot[f] for f in fams]
    m_list = [fam_tot[f] - fam_hit.get(f, 0) for f in fams]
    miss_total = sum(m_list)
    if miss_total <= 0:
        return 1.0

    if k == 2:
        p_all_miss = 0.0
        for i, wi in enumerate(w_list):
            mi = m_list[i]
            if mi <= 0:
                continue
            rem1 = total_w - wi
            if rem1 <= 0:
                p_all_miss += mi / total_w
                continue
            rem_miss = miss_total - mi
            if rem_miss > 0:
                p_all_miss += (mi / total_w) * (rem_miss / rem1)
        return max(0.0, min(1.0, 1.0 - p_all_miss))

    # k == 3 (used for Sinistral / Dextral Alchemy max 3 prefixes or 3 suffixes)
    p_all_miss = 0.0
    n_f = len(fams)
    for i in range(n_f):
        mi = m_list[i]
        if mi <= 0:
            continue
        wi = w_list[i]
        rem1 = total_w - wi
        if rem1 <= 0:
            p_all_miss += mi / total_w
            continue
        p1 = mi / total_w
        inner = 0.0
        for j in range(n_f):
            if i == j:
                continue
            mj = m_list[j]
            if mj <= 0:
                continue
            wj = w_list[j]
            rem2 = rem1 - wj
            if rem2 <= 0:
                inner += mj / rem1
                continue
            rem_miss2 = miss_total - mi - mj
            if rem_miss2 > 0:
                inner += (mj / rem1) * (rem_miss2 / rem2)
        p_all_miss += p1 * inner
    return max(0.0, min(1.0, 1.0 - p_all_miss))


def exact_two_draw_hypergeometric_prob(
    eligible: list[tuple[ModEntry, int]],
    target_mod_ids: set[str],
    *,
    open_prefixes: int,
    open_suffixes: int,
    base_effective_tags: set[str] | None = None,
    tag_filter_fn: Any | None = None,
    side_split: bool = False,
) -> float:
    """Exact probability that >=1 of 2 draws without replacement hits `target_mod_ids`.

    Accounts for family mutual exclusion, prefix/suffix slot saturation (e.g. rolling
    the last open prefix forces draw 2 onto suffixes), dynamic `adds_tags` filtering,
    and optional 50/50 prefix-vs-suffix side selection (`side_split=True`).
    """
    if not eligible:
        return 0.0
    total_w = sum(w for _, w in eligible if w > 0)
    if total_w <= 0:
        return 0.0
    hit_w = sum(w for m, w in eligible if w > 0 and m.mod_id in target_mod_ids)
    if hit_w <= 0:
        return 0.0

    # Pre-aggregate per-side totals and per-family totals for O(1) standard updates
    w_prefix = sum(w for m, w in eligible if w > 0 and m.affix_side == AffixSide.PREFIX)
    h_prefix = sum(
        w
        for m, w in eligible
        if w > 0 and m.affix_side == AffixSide.PREFIX and m.mod_id in target_mod_ids
    )
    w_suffix = total_w - w_prefix
    h_suffix = hit_w - h_prefix

    if side_split and open_prefixes > 0 and open_suffixes > 0 and w_prefix > 0 and w_suffix > 0:
        p_side_p = 0.5
        p_side_s = 0.5
        p1 = 0.5 * (h_prefix / w_prefix) + 0.5 * (h_suffix / w_suffix)
    else:
        p_side_p = (w_prefix / total_w) if w_prefix > 0 else 0.0
        p_side_s = (w_suffix / total_w) if w_suffix > 0 else 0.0
        p1 = hit_w / total_w

    if open_prefixes + open_suffixes <= 1 or p1 >= 1.0:
        return min(1.0, p1)

    # Group miss weight by (affix_side, families, adds_tags) so draw-2 conditioning is exact
    groups: dict[tuple[AffixSide, tuple[str, ...], tuple[str, ...]], int] = {}
    for m, w in eligible:
        if w <= 0 or m.mod_id in target_mod_ids:
            continue
        key = (m.affix_side, m.families, m.adds_tags)
        groups[key] = groups.get(key, 0) + w

    p_hit = p1
    base_tags = base_effective_tags or set()

    single_fam_w: dict[str, int] = {}
    single_fam_h: dict[str, int] = {}
    single_fam_p_w: dict[str, int] = {}
    single_fam_p_h: dict[str, int] = {}
    single_fam_s_w: dict[str, int] = {}
    single_fam_s_h: dict[str, int] = {}
    for m, w in eligible:
        if w <= 0:
            continue
        is_hit = m.mod_id in target_mod_ids
        is_p = m.affix_side == AffixSide.PREFIX
        for f in m.families:
            single_fam_w[f] = single_fam_w.get(f, 0) + w
            if is_hit:
                single_fam_h[f] = single_fam_h.get(f, 0) + w
            if is_p:
                single_fam_p_w[f] = single_fam_p_w.get(f, 0) + w
                if is_hit:
                    single_fam_p_h[f] = single_fam_p_h.get(f, 0) + w
            else:
                single_fam_s_w[f] = single_fam_s_w.get(f, 0) + w
                if is_hit:
                    single_fam_s_h[f] = single_fam_s_h.get(f, 0) + w

    for (side, fams, adds_tags), miss_w in groups.items():
        next_open_p = open_prefixes - (1 if side == AffixSide.PREFIX else 0)
        next_open_s = open_suffixes - (1 if side == AffixSide.SUFFIX else 0)
        if next_open_p <= 0 and next_open_s <= 0:
            continue

        if side_split and open_prefixes > 0 and open_suffixes > 0 and w_prefix > 0 and w_suffix > 0:
            p_miss1 = (
                (p_side_p * miss_w / w_prefix)
                if side == AffixSide.PREFIX
                else (p_side_s * miss_w / w_suffix)
            )
        else:
            p_miss1 = miss_w / total_w

        if adds_tags and tag_filter_fn is not None:
            eff2 = base_tags | set(adds_tags)
            fam_set = set(fams)
            rem_p_tot = rem_p_hit = rem_s_tot = rem_s_hit = 0
            for m, w in eligible:
                if w <= 0:
                    continue
                if m.affix_side == AffixSide.PREFIX and next_open_p <= 0:
                    continue
                if m.affix_side == AffixSide.SUFFIX and next_open_s <= 0:
                    continue
                if fam_set.intersection(m.families):
                    continue
                if not tag_filter_fn(m, eff2):
                    continue
                if m.affix_side == AffixSide.PREFIX:
                    rem_p_tot += w
                    if m.mod_id in target_mod_ids:
                        rem_p_hit += w
                else:
                    rem_s_tot += w
                    if m.mod_id in target_mod_ids:
                        rem_s_hit += w
        elif len(fams) == 1:
            f0 = fams[0]
            rem_p_tot = (w_prefix - single_fam_p_w.get(f0, 0)) if next_open_p > 0 else 0
            rem_p_hit = (h_prefix - single_fam_p_h.get(f0, 0)) if next_open_p > 0 else 0
            rem_s_tot = (w_suffix - single_fam_s_w.get(f0, 0)) if next_open_s > 0 else 0
            rem_s_hit = (h_suffix - single_fam_s_h.get(f0, 0)) if next_open_s > 0 else 0
        else:
            fam_set = set(fams)
            rem_p_tot = rem_p_hit = rem_s_tot = rem_s_hit = 0
            for m, w in eligible:
                if w <= 0:
                    continue
                if m.affix_side == AffixSide.PREFIX and next_open_p <= 0:
                    continue
                if m.affix_side == AffixSide.SUFFIX and next_open_s <= 0:
                    continue
                if fam_set.intersection(m.families):
                    continue
                if m.affix_side == AffixSide.PREFIX:
                    rem_p_tot += w
                    if m.mod_id in target_mod_ids:
                        rem_p_hit += w
                else:
                    rem_s_tot += w
                    if m.mod_id in target_mod_ids:
                        rem_s_hit += w

        if side_split and rem_p_tot > 0 and rem_s_tot > 0:
            p2 = 0.5 * (rem_p_hit / rem_p_tot) + 0.5 * (rem_s_hit / rem_s_tot)
        else:
            rem_tot = rem_p_tot + rem_s_tot
            rem_hit = rem_p_hit + rem_s_hit
            p2 = (rem_hit / rem_tot) if (rem_tot > 0 and rem_hit > 0) else 0.0

        if p2 > 0.0:
            p_hit += p_miss1 * p2

    return max(0.0, min(1.0, p_hit))


def _weighted_pick(pool: list[tuple[ModEntry, int]], rng: random.Random) -> ModEntry | None:
    tot = sum(w for _, w in pool)
    if tot <= 0:
        return None
    r = rng.uniform(0, tot)
    acc = 0.0
    for m, w in pool:
        acc += w
        if r <= acc:
            return m
    return pool[-1][0]


class ActionTransitionKernel:
    """Single declarative PoE2 crafting transition kernel backed by SQLite `crafting_levers`.

    Drives `evaluate_action()`, `sample_transition()`, and `enumerate_legal_actions()` from one
    operator table so probabilities, preconditions, and stochastic rollouts can never drift.
    """

    def __init__(self, engine: ModPoolEngine) -> None:
        self._engine = engine
        self._catalog = engine._catalog
        self._operators_by_id: dict[str, OperatorSpec] = {}
        self._operators_by_kind: dict[OperatorKind, list[OperatorSpec]] = {
            k: [] for k in OperatorKind
        }
        self._build_operator_table()

    def _build_operator_table(self) -> None:
        self._operators_by_id.clear()
        for lst in self._operators_by_kind.values():
            lst.clear()
        omen_rules = [
            r
            for lv in self._catalog.list_levers("omen", active_only=True)
            if (r := parse_omen_rule(lv)) is not None and r.is_modeled
        ]
        for lv in self._catalog.list_levers(active_only=True):
            rule = parse_currency_rule(lv, db_path=self._catalog.db_path)
            if rule is None:
                continue
            spec = OperatorSpec(
                lever=lv,
                rule=rule,
                omen_rules=tuple(
                    sorted(
                        (
                            r
                            for r in omen_rules
                            if r.target == rule.kind and r.applies_to_classes(lv.target_classes)
                        ),
                        key=OmenRule.sort_key,
                    )
                ),
            )
            self._operators_by_id[lv.lever_id] = spec
            self._operators_by_kind[spec.kind].append(spec)

    def operator_for(self, lever: LeverEntry) -> OperatorSpec | None:
        return self._operators_by_id.get(lever.lever_id)

    def operators_of_kind(self, kind: OperatorKind) -> list[OperatorSpec]:
        return list(self._operators_by_kind.get(kind, ()))

    def omen_for(
        self, kind: OperatorKind, effect: OmenEffect, side: AffixSide | None = None
    ) -> LeverEntry | None:
        """Return the active Omen that gives operator `kind` the `effect` (on `side`)."""
        for sp in self._operators_by_kind.get(kind, ()):
            for r in sp.omen_rules:
                if effect in r.effects and r.side == side:
                    return self._catalog.resolve_lever(r.lever_id)
        return None

    @staticmethod
    def can_apply_forced_mod(
        state: CraftingState, forced: ModEntry, target_rarity: ItemRarity
    ) -> bool:
        """Single source of truth for forced Essence/Alloy open-slot + family checks."""
        if forced.affix_side == AffixSide.PREFIX and not state.has_open_prefix(target_rarity):
            return False
        if forced.affix_side == AffixSide.SUFFIX and not state.has_open_suffix(target_rarity):
            return False
        if any(f in state.blocked_families() for f in forced.families):
            return False
        return True

    def _forced_pools_after_removal(
        self, state: CraftingState, lever: LeverEntry, side: AffixSide | None
    ) -> dict[int, list[tuple[ModEntry, int]]]:
        entries = self._catalog.forced_mod_entries(state.base, lever)
        pools = {}
        for idx in self._engine._removable_indices(state, side_constraint=side):
            sub = state.clone()
            sub.mods.pop(idx)
            pools[idx] = [
                (mod, 1 if lever.forced_mods else mod.weight)
                for mod in entries
                if self.can_apply_forced_mod(sub, mod, ItemRarity.RARE)
                and (
                    lever.forced_mods
                    or (
                        mod.required_level <= sub.ilvl
                        and self._engine._is_tag_eligible(mod, sub.effective_tags())
                    )
                )
            ]
        return pools

    @staticmethod
    def bone_needs_overwrite(state: CraftingState, side_con: AffixSide | None) -> bool:
        """Single source of truth for full-item / full-side Desecration overwrite checks."""
        if len(state.mods) >= (state.base.max_prefixes + state.base.max_suffixes):
            return True
        if side_con == AffixSide.PREFIX and not state.has_open_prefix(ItemRarity.RARE):
            return True
        if side_con == AffixSide.SUFFIX and not state.has_open_suffix(ItemRarity.RARE):
            return True
        return False

    def validate_preconditions(self, state: CraftingState, lever: LeverEntry) -> None:
        """Enforce ilvl caps and SQLite `target_classes` base-class guardrails identically."""
        spec = self.operator_for(lever)
        if spec and spec.rule.adds_crafted and state.crafted_count >= state.crafted_modifier_limit:
            raise ValueError(f"Maximum {state.crafted_modifier_limit} crafted modifiers per item")
        cap = spec.max_item_level if spec else lever.max_item_level
        if cap is not None and state.ilvl > cap:
            raise ValueError(f"{lever.name} has max item level {cap}, got ilvl={state.ilvl}")
        if (
            spec
            and spec.rule.item_classes
            and not self._engine.lever_matches_base_class(state.base, lever)
        ):
            if spec.kind != OperatorKind.DESECRATION_BONE:
                raise ValueError(
                    f"{lever.name} only applies to {', '.join(spec.rule.item_classes)}, "
                    f"not {state.base.name}"
                )
            match_bone = self._catalog.matching_bone_for_base(state.base, lever)
            if match_bone is not None:
                raise ValueError(
                    f"{lever.name} only applies to {', '.join(lever.target_classes)}, "
                    f"not {state.base.name} ({state.base.item_class}). "
                    f"Use {match_bone.name} instead."
                )
            raise ValueError(
                f"{lever.name} cannot be applied to {state.base.name} "
                f"({state.base.item_class}); Desecration Bones apply to Equipment & Jewels "
                "(Jawbone: Weapons/Quivers, Rib: Armour/Shields/Foci, "
                "Collarbone: Jewellery, Cranium: Jewels)."
            )

    def _rarity_hint_for_mismatch(self, spec: OperatorSpec, state: CraftingState) -> str:
        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            if state.rarity == ItemRarity.RARE:
                return (
                    "Requires Magic item: in PoE2, Lesser/Normal/Greater Essences act as "
                    "targeted Regal Orbs (Magic -> Rare). On a Rare item, use a Perfect Essence, "
                    "Corrupted Essence, or Verisium Alloy instead (removes 1 random mod + adds "
                    "1 guaranteed mod; pair with Omen of Sinistral/Dextral Crystallisation)."
                )
            return (
                "Requires Magic item: in PoE2, Lesser/Normal/Greater Essences upgrade Magic -> "
                "Rare (apply an Orb of Transmutation to a Normal base first)."
            )
        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if state.rarity == ItemRarity.MAGIC:
                return (
                    "Requires Rare item: in PoE2, Perfect/Corrupted Essences and Verisium Alloys "
                    "modify Rare items (remove 1 random mod + add 1 guaranteed mod). On a Magic "
                    "item, use a Lesser/Normal/Greater Essence or upgrade with a Regal Orb first."
                )
            return (
                "Requires Rare item: in PoE2, Perfect/Corrupted Essences and Verisium Alloys "
                "modify Rare items only (upgrade Normal -> Magic -> Rare or use Orb of Alchemy)."
            )
        req = "/".join(r.value.capitalize() for r in spec.allowed_rarities)
        return f"Requires {req} item"

    def _eval_alchemy_hit_prob(
        self,
        blank_rare: CraftingState,
        target_mod_ids: set[str],
        side_con: AffixSide | None,
        *,
        n_mods: int,
        side_split: bool = False,
    ) -> tuple[float, int, int, tuple[ModEntry, ...]]:
        """Exact/without-replacement `n_mods`-mod Rare hit probability for Orb of Alchemy."""
        max_p, max_s = blank_rare.max_slots_for_rarity(ItemRarity.RARE)
        elig_all = self._engine.eligible_pool(
            blank_rare,
            source_pool="normal",
            target_rarity=ItemRarity.RARE,
            side_constraint=None,
            min_mod_level=1,
        )
        elig_p = [(m, w) for m, w in elig_all if m.affix_side == AffixSide.PREFIX]
        elig_s = [(m, w) for m, w in elig_all if m.affix_side == AffixSide.SUFFIX]

        if side_con == AffixSide.PREFIX:
            n_p = min(n_mods, max_p)
            n_s = max(0, n_mods - n_p)
            p_p = _exact_k_family_draw_hit_prob(elig_p, target_mod_ids, n_p)
            p_s = _exact_k_family_draw_hit_prob(elig_s, target_mod_ids, n_s)
            prob = 1.0 - (1.0 - p_p) * (1.0 - p_s)
            tw = sum(w for _, w in elig_p) if n_s == 0 else sum(w for _, w in elig_all)
            hw = (
                sum(w for m, w in elig_p if m.mod_id in target_mod_ids)
                if n_s == 0
                else sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
            )
            mt = tuple(
                m for m, _ in (elig_p if n_s == 0 else elig_all) if m.mod_id in target_mod_ids
            )
            return prob, tw, hw, mt

        if side_con == AffixSide.SUFFIX:
            n_s = min(n_mods, max_s)
            n_p = max(0, n_mods - n_s)
            p_s = _exact_k_family_draw_hit_prob(elig_s, target_mod_ids, n_s)
            p_p = _exact_k_family_draw_hit_prob(elig_p, target_mod_ids, n_p)
            prob = 1.0 - (1.0 - p_p) * (1.0 - p_s)
            tw = sum(w for _, w in elig_s) if n_p == 0 else sum(w for _, w in elig_all)
            hw = (
                sum(w for m, w in elig_s if m.mod_id in target_mod_ids)
                if n_p == 0
                else sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
            )
            mt = tuple(
                m for m, _ in (elig_s if n_p == 0 else elig_all) if m.mod_id in target_mod_ids
            )
            return prob, tw, hw, mt

        tw = sum(w for _, w in elig_all)
        hw = sum(w for m, w in elig_all if m.mod_id in target_mod_ids)
        mt = tuple(m for m, _ in elig_all if m.mod_id in target_mod_ids)
        if tw <= 0 or hw <= 0:
            return 0.0, tw, hw, mt

        def _stats(pool: list[tuple[ModEntry, int]]) -> SideStats:
            return family_side_stats((m.family_id, w, m.mod_id in target_mod_ids) for m, w in pool)

        prob = multi_draw_hit_prob(
            _stats(elig_p), _stats(elig_s), max_p, max_s, n_mods, side_split=side_split
        )
        return prob, tw, hw, mt

    def evaluate_action(
        self,
        state: CraftingState,
        target_mod_ids: set[str],
        lever_name: str,
        omens: list[str] | None = None,
        *,
        protected_mod_ids: set[str] | None = None,
        side_split: bool = False,
    ) -> PoolEvalResult:
        lever = self._catalog.resolve_lever(lever_name)
        omen_entries = tuple(self._catalog.resolve_lever(om) for om in (omens or []))
        protected = protected_mod_ids or set()
        self.validate_preconditions(state, lever)

        spec = self.operator_for(lever)
        if spec is None:
            return PoolEvalResult(
                lever, omen_entries, 0.0, 0.0, 0, 0, (), "Unsupported action state"
            )

        flags = spec.omen_flags(omen_entries)

        if state.rarity not in spec.allowed_rarities:
            return PoolEvalResult(
                lever,
                omen_entries,
                0.0,
                0.0,
                0,
                0,
                (),
                self._rarity_hint_for_mismatch(spec, state),
            )

        floor = spec.min_mod_level

        if spec.kind in (
            OperatorKind.TRANSMUTE,
            OperatorKind.AUGMENT,
            OperatorKind.REGAL,
            OperatorKind.EXALT,
        ):
            next_rar = spec.next_rarity or state.rarity
            elig = self._engine.eligible_pool(
                state,
                source_pool="normal",
                target_rarity=next_rar,
                side_constraint=flags.side_con,
                min_mod_level=floor,
                use_catalyst=flags.has_catalysing,
            )
            tot_w = sum(w for _, w in elig)
            hits = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
            hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)

            note_parts = [f"floor={floor}"]
            if flags.side_con is not None:
                note_parts.append(f"side={flags.side_con.value}")
            has_both_sides = any(
                m.affix_side == AffixSide.PREFIX for m, w in elig if w > 0
            ) and any(m.affix_side == AffixSide.SUFFIX for m, w in elig if w > 0)
            if side_split and has_both_sides:
                note_parts.append("side_split=50/50")

            if spec.kind == OperatorKind.EXALT and flags.has_greater_exalt and tot_w > 0:
                max_p, max_s = state.max_slots_for_rarity(next_rar)
                open_p = max(0, max_p - state.prefix_count)
                open_s = max(0, max_s - state.suffix_count)
                if flags.side_con == AffixSide.PREFIX:
                    open_s = 0
                elif flags.side_con == AffixSide.SUFFIX:
                    open_p = 0
                p_hit = exact_two_draw_hypergeometric_prob(
                    elig,
                    target_mod_ids,
                    open_prefixes=open_p,
                    open_suffixes=open_s,
                    base_effective_tags=state.effective_tags(),
                    tag_filter_fn=self._engine._is_tag_eligible,
                    side_split=side_split,
                )
                if open_p + open_s >= 2:
                    note_parts.append("2-mod hypergeometric (without replacement)")
                else:
                    note_parts.append("only 1 open slot remaining (adds 1 mod)")
            else:
                p_hit = _single_draw_hit_prob(elig, target_mod_ids, side_split=side_split)

            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit,
                collateral_remove_probability=0.0,
                eligible_pool_weight=tot_w,
                target_weight=hit_w,
                matching_tiers=hits,
                notes=", ".join(note_parts),
            )

        if spec.kind == OperatorKind.ALCHEMY:
            non_frac_protected = [
                m for m in state.mods if not m.fractured and m.mod_id in protected
            ]
            collat = 1.0 if (state.rarity == ItemRarity.MAGIC and non_frac_protected) else 0.0
            blank_rare = CraftingState(
                base=state.base,
                ilvl=state.ilvl,
                rarity=ItemRarity.RARE,
                mods=[m for m in state.mods if m.fractured],
                crafted_modifier_limit=state.crafted_modifier_limit,
                quality=state.quality,
                catalyst_tag=state.catalyst_tag,
                extra_blocked_families=state.extra_blocked_families,
            )
            n_mods = spec.rule.result_mods or 0
            p_hit, tw, hw, mt = self._eval_alchemy_hit_prob(
                blank_rare,
                target_mod_ids,
                flags.side_con,
                n_mods=n_mods,
                side_split=side_split,
            )
            note = (
                f"Magic->Rare wipe + {n_mods}-mod reforge"
                if state.rarity == ItemRarity.MAGIC
                else f"{n_mods}-mod Rare opener"
            )
            if flags.side_con == AffixSide.PREFIX:
                note += " (Sinistral: max prefixes)"
            elif flags.side_con == AffixSide.SUFFIX:
                note += " (Dextral: max suffixes)"
            if side_split and flags.side_con is None:
                note += ", side_split=50/50"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=p_hit,
                collateral_remove_probability=collat,
                eligible_pool_weight=tw,
                target_weight=hw,
                matching_tiers=mt,
                notes=note,
            )

        if spec.kind == OperatorKind.ANNUL:
            rem = self._engine._removable_indices(
                state, side_constraint=flags.side_con, only_desecrated=flags.has_light
            )
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")
            n_rem = len(rem)
            good_rem = sum(1 for idx in rem if state.mods[idx].mod_id not in protected)
            if flags.has_greater_annul and n_rem >= 2:
                # Probability both randomly removed mods are non-protected
                p_safe = (good_rem * max(0, good_rem - 1)) / (n_rem * (n_rem - 1))
                collat = 1.0 - p_safe
                return PoolEvalResult(
                    lever=lever,
                    omens=omen_entries,
                    hit_probability=p_safe,
                    collateral_remove_probability=collat,
                    eligible_pool_weight=n_rem,
                    target_weight=good_rem,
                    matching_tiers=(),
                    notes="Removes 2 non-protected mods"
                    + (" (Desecrated only)" if flags.has_light else ""),
                )
            collat = (n_rem - good_rem) / n_rem
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=good_rem / n_rem,
                collateral_remove_probability=collat,
                eligible_pool_weight=n_rem,
                target_weight=good_rem,
                matching_tiers=(),
                notes="Removes 1 non-protected mod"
                + (" (Desecrated only)" if flags.has_light else ""),
            )

        if spec.kind == OperatorKind.CHAOS:
            rem = self._engine._removable_indices(
                state, side_constraint=flags.side_con, whittling=flags.has_whittling
            )
            if not rem:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")

            total_hit_prob = 0.0
            collat_prob = 0.0
            last_tot_w = 0
            last_hit_w = 0
            matched_map: dict[str, ModEntry] = {}

            for idx in rem:
                p_rem = 1.0 / len(rem)
                if state.mods[idx].mod_id in protected:
                    collat_prob += p_rem
                    continue
                sub_state = state.clone()
                sub_state.mods.pop(idx)
                elig = self._engine.eligible_pool(
                    sub_state,
                    source_pool="normal",
                    target_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                )
                tot_w = sum(w for _, w in elig)
                hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                for m, _ in elig:
                    if m.mod_id in target_mod_ids:
                        matched_map[m.mod_id] = m
                last_tot_w = tot_w
                last_hit_w = hit_w
                if tot_w > 0:
                    total_hit_prob += p_rem * _single_draw_hit_prob(
                        elig, target_mod_ids, side_split=side_split
                    )

            note_parts = [f"floor={floor}"]
            if side_split:
                note_parts.append("side_split=50/50")
            if flags.has_whittling:
                removed_lvls = sorted({state.mods[i].required_level for i in rem})
                sniped_desc = ", ".join(
                    f"{state.mods[i].stat_text.splitlines()[0]} "
                    f"(T{state.mods[i].display_tier}, req_lvl={state.mods[i].required_level})"
                    for i in rem
                )
                note_parts.append(
                    f"Whittling removes min_ilvl={removed_lvls[0]} ({len(rem)} tied: {sniped_desc})"
                )
            if flags.side_con:
                note_parts.append(f"Erasure side={flags.side_con.value}")

            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=total_hit_prob,
                collateral_remove_probability=collat_prob,
                eligible_pool_weight=last_tot_w,
                target_weight=last_hit_w,
                matching_tiers=tuple(matched_map.values()),
                notes=", ".join(note_parts),
            )

        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            forced = self._catalog.lookup_forced_mod_entry(state.base, lever)
            if forced is None:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Not applicable to base"
                )
            if not self.can_apply_forced_mod(state, forced, ItemRarity.RARE):
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Mod family already present or side full",
                )
            is_hit = 1.0 if forced.mod_id in target_mod_ids else 0.0
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=is_hit,
                collateral_remove_probability=0.0,
                eligible_pool_weight=1,
                target_weight=int(is_hit),
                matching_tiers=(forced,) if is_hit else (),
                notes=f"Deterministic Magic->Rare: {forced.stat_text}",
            )

        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            pools = self._forced_pools_after_removal(state, lever, flags.side_con)
            if not pools:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods")
            if not any(pools.values()):
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "No eligible forced modifier"
                )

            # Removal is uniform. Normalize each conditional draw before combining branches.
            totals = {i: sum(w for _, w in pool) for i, pool in pools.items()}
            scale = math.lcm(*(w for w in totals.values() if w))
            collat = hits = 0
            matching = {}
            for idx, pool in pools.items():
                if state.mods[idx].mod_id in protected:
                    collat += 1
                    continue
                for mod, weight in pool:
                    if mod.mod_id in target_mod_ids:
                        hits += weight * (scale // totals[idx])
                        matching[mod.mod_id] = mod
            total = scale * len(pools)
            if not lever.forced_mods and hits % len(pools) == 0:
                hits //= len(pools)
                total = scale
            side_label = flags.side_con.value if flags.side_con else "any"
            grants = {m.mod_id: m for pool in pools.values() for m, _ in pool}
            note = f"Removes 1 ({side_label}) + forces " + " or ".join(
                m.stat_text for m in grants.values()
            )
            if all(forced_mod_is_fractured(spec.rule, m.stat_text) for m in grants.values()):
                note += f" (Fractured in PoE2 1.0.0; {OFFICIAL_1_0_PATCH_NOTES_URL})"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=hits / total,
                collateral_remove_probability=collat / len(pools),
                eligible_pool_weight=total,
                target_weight=hits,
                matching_tiers=tuple(matching.values()),
                notes=note,
            )

        if spec.kind == OperatorKind.FRACTURE:
            min_mods = spec.rule.min_mods
            excl_desec = fracture_excludes_desecrated(spec.rule)
            eligible_idxs = self._fracturable_indices(state, spec.rule)
            k = len(eligible_idxs)
            if k < min_mods or state.has_fractured:
                if excl_desec and len(state.mods) >= min_mods and not state.has_fractured:
                    reason = (
                        f"Requires unfractured Rare item with >= {min_mods} Fracturable "
                        f"(non-Desecrated) modifiers; item has {k} Fracturable / "
                        f"{len(state.mods)} total (PoE2 1.0.0: Desecrated modifiers "
                        f"cannot be Fractured; {OFFICIAL_1_0_PATCH_NOTES_URL})"
                    )
                else:
                    reason = f"Requires unfractured Rare item with >= {min_mods} modifiers"
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    reason,
                )
            eligible_mods = [state.mods[i] for i in eligible_idxs]
            hits_on_item = sum(1 for m in eligible_mods if m.mod_id in target_mod_ids)
            warns: tuple[str, ...] = ()
            note = f"1/{k} fracture lock odds"
            if excl_desec and state.has_desecrated:
                note = f"{note} (excluding Desecrated modifier — cannot be Fractured in PoE2 1.0.0)"
            if k > min_mods:
                warn_msg = (
                    f"Suboptimal Fracturing Orb on {k}-mod Rare ({100.0 / k:.1f}% lock odds "
                    f"vs {100.0 / min_mods:.1f}% on a {min_mods}-mod Rare); consider annulling "
                    f"down to {min_mods} mods first if safe."
                )
                warns = (warn_msg,)
                note = f"{note}; WARNING: {warn_msg}"
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=hits_on_item / k,
                collateral_remove_probability=0.0,
                eligible_pool_weight=k,
                target_weight=hits_on_item,
                matching_tiers=(),
                notes=note,
                warnings=warns,
            )

        if spec.kind == OperatorKind.DESECRATION_BONE:
            if state.has_desecrated:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Item already has a Desecrated modifier (use Annul + Omen of Light first)",
                )

            pool_mode = "desecrated" if flags.boss_con else "desecrated_combined"

            def _eval_unveil_on(
                sub_st: CraftingState,
            ) -> tuple[float, int, int, tuple[ModEntry, ...]]:
                elig = self._engine.eligible_pool(
                    sub_st,
                    source_pool=pool_mode,
                    target_rarity=ItemRarity.RARE,
                    side_constraint=flags.side_con,
                    min_mod_level=floor,
                    boss_tag=flags.boss_con,
                )
                p3 = exact_three_choice_unveil_prob(elig, target_mod_ids)
                if flags.has_echoes:
                    p3 = 1.0 - (1.0 - p3) ** 2
                tw = sum(w for _, w in elig)
                hw = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                mt = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
                return p3, tw, hw, mt

            if state.has_abyss_mark:
                sub = state.clone()
                sub.mods = [m for m in sub.mods if not m.is_abyss_mark]
                p_hit, tw, hw, mt = _eval_unveil_on(sub)
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    p_hit,
                    0.0,
                    tw,
                    hw,
                    mt,
                    "Replaces Mark of the Abyssal Lord + 3-choice Well of Souls unveil"
                    + (" + Echoes reroll" if flags.has_echoes else ""),
                )

            if self.bone_needs_overwrite(state, flags.side_con):
                rem = self._engine._removable_indices(state, side_constraint=flags.side_con)
                if not rem:
                    return PoolEvalResult(
                        lever, omen_entries, 0.0, 0.0, 0, 0, (), "No removable mods"
                    )
                p_acc = 0.0
                collat = 0.0
                tw_last, hw_last = 0, 0
                mt_last: tuple[ModEntry, ...] = ()
                for idx in rem:
                    if state.mods[idx].mod_id in protected:
                        collat += 1.0 / len(rem)
                        continue
                    sub = state.clone()
                    sub.mods.pop(idx)
                    p3, tw_last, hw_last, mt_last = _eval_unveil_on(sub)
                    p_acc += (1.0 / len(rem)) * p3
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    p_acc,
                    collat,
                    tw_last,
                    hw_last,
                    mt_last,
                    f"Full-affix overwrite + 3-choice unveil (floor={floor})",
                )

            p_hit, tw, hw, mt = _eval_unveil_on(state)
            return PoolEvalResult(
                lever,
                omen_entries,
                p_hit,
                0.0,
                tw,
                hw,
                mt,
                f"3-choice Well of Souls unveil (floor={floor}"
                + (f", boss={flags.boss_con}" if flags.boss_con else "")
                + (", Echoes=2x" if flags.has_echoes else "")
                + ")",
            )

        if spec.kind == OperatorKind.FORGEMARK:
            if state.has_fractured:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Cannot Forgemark an item that already has a Fractured modifier",
                )
            rem = self._mark_indices(state, spec)
            if not rem:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Requires a Rare item with at least 1 modifier to replace",
                )
            safe_choices = [i for i in rem if state.mods[i].mod_id not in protected]
            collat = 0.0 if safe_choices else 1.0
            choices = safe_choices or rem
            best_p = -1.0
            best_res: tuple[int, int, tuple[ModEntry, ...]] = (0, 0, ())
            for idx in choices:
                sub = state.clone()
                sub.mods.pop(idx)
                elig = self._engine.eligible_pool(
                    sub,
                    source_pool="normal",
                    target_rarity=ItemRarity.RARE,
                    min_mod_level=floor,
                )
                tot_w = sum(w for _, w in elig)
                hit_w = sum(w for m, w in elig if m.mod_id in target_mod_ids)
                hits = tuple(m for m, _ in elig if m.mod_id in target_mod_ids)
                p_idx = _single_draw_hit_prob(elig, target_mod_ids, side_split=side_split)
                if p_idx > best_p:
                    best_p = p_idx
                    best_res = (tot_w, hit_w, hits)
            eff_p = 0.0 if collat >= 1.0 else max(0.0, best_p)
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=eff_p,
                collateral_remove_probability=collat,
                eligible_pool_weight=best_res[0],
                target_weight=best_res[1],
                matching_tiers=best_res[2],
                notes=(
                    f"Replaces chosen modifier with Fractured roll at Forgemaster's Bench "
                    f"(floor={floor}; blocks further Forgemarks)"
                ),
            )

        if spec.kind == OperatorKind.UPGRADING_FORGEMARK:
            if state.has_fractured:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Cannot apply an Upgrading Forgemark to an item that already has a "
                    "Fractured modifier",
                )
            rem = self._mark_indices(state, spec)
            if not rem:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Requires a Rare item with at least 1 modifier to upgrade",
                )
            upgraded_hits: list[ModEntry] = []
            upgradable_count = 0
            for idx in rem:
                nxt_entry = self.upgrade_tier(state, state.mods[idx])
                if nxt_entry is not None:
                    upgradable_count += 1
                    if nxt_entry.mod_id in target_mod_ids:
                        upgraded_hits.append(nxt_entry)
            is_hit = 1.0 if upgraded_hits else 0.0
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=is_hit,
                collateral_remove_probability=0.0,
                eligible_pool_weight=max(1, upgradable_count) if upgradable_count else 0,
                target_weight=len(upgraded_hits),
                matching_tiers=tuple(upgraded_hits),
                notes=(
                    "Upgrades chosen modifier tier by +1 at Forgemaster's Bench "
                    "(Acts 1-2, ilvl<=35, lands Fractured)"
                ),
            )

        if spec.kind == OperatorKind.BLOODMARK:
            if state.has_fractured:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Cannot Bloodmark an item that already has a Fractured modifier",
                )
            rem = self._mark_indices(state, spec)
            if not rem:
                return PoolEvalResult(
                    lever,
                    omen_entries,
                    0.0,
                    0.0,
                    0,
                    0,
                    (),
                    "Requires a Rare item with at least 1 removable Suffix modifier",
                )
            safe_choices = [i for i in rem if state.mods[i].mod_id not in protected]
            collat = 0.0 if safe_choices else 1.0
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=0.0,
                collateral_remove_probability=collat,
                eligible_pool_weight=0,
                target_weight=0,
                matching_tiers=(),
                notes=(
                    f"Replaces chosen Suffix with 1 exclusive Bloodforged Fractured Suffix at "
                    f"Forgemaster's Bench (floor={floor}, max 1 Bloodmark/item; "
                    "Bloodforged pool unmodeled)"
                ),
            )

        if spec.kind == OperatorKind.RESIST_FLUX:
            dst = spec.rule.flux_to_type
            srcs = spec.rule.flux_from_types
            if not dst or not srcs:
                return PoolEvalResult(
                    lever, omen_entries, 0.0, 0.0, 0, 0, (), "Unsupported flux rule"
                )

            pairs, reason = self.flux_choices(state, spec.rule)
            if not pairs:
                return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), reason)
            hit_cnt = 0
            prot_cnt = 0
            matched_dst: dict[str, ModEntry] = {}
            for idx, equiv in pairs.items():
                src_mod = state.mods[idx]
                if src_mod.mod_id in protected:
                    prot_cnt += 1
                    continue
                if equiv is not None and equiv.mod_id in target_mod_ids:
                    hit_cnt += 1
                    matched_dst[equiv.mod_id] = equiv
            n_src = len(pairs)
            return PoolEvalResult(
                lever=lever,
                omens=omen_entries,
                hit_probability=hit_cnt / n_src,
                collateral_remove_probability=prot_cnt / n_src,
                eligible_pool_weight=n_src,
                target_weight=hit_cnt,
                matching_tiers=tuple(matched_dst.values()),
                notes=(
                    f"Transforms 1 random {'/'.join(s.capitalize() for s in srcs)} Resistance "
                    f"modifier into an equivalent-tier {dst.capitalize()} Resistance modifier"
                ),
            )

        return PoolEvalResult(lever, omen_entries, 0.0, 0.0, 0, 0, (), "Unsupported action state")

    def flux_choices(
        self, state: CraftingState, rule: CurrencyRule
    ) -> tuple[dict[int, ModEntry | None], str]:
        dst, srcs = rule.flux_to_type, rule.flux_from_types

        def _single_resist_type(stat_text: str) -> str | None:
            low = stat_text.lower()
            if "all elemental" in low:
                return None
            matched = [
                r for r in ("fire", "cold", "lightning", "chaos") if f"to {r} resistance" in low
            ]
            return matched[0] if len(matched) == 1 else None

        if any(_single_resist_type(m.stat_text) == dst for m in state.mods):
            return {}, f"Item already has a {dst.capitalize()} Resistance modifier (duplicate)"
        rem_src = [
            idx
            for idx in self._engine._removable_indices(state)
            if _single_resist_type(state.mods[idx].stat_text) in srcs
        ]
        if not rem_src:
            return {}, f"Requires a removable {'/'.join(srcs)} Resistance modifier"
        dst_pool = [
            e
            for e in self._engine.get_mod_tiers(state.base.poe2db_slug, "normal")
            if e.affix_side == AffixSide.SUFFIX
            and _single_resist_type(e.stat_text) == dst
            and e.required_level <= state.ilvl
        ]
        destinations = {e.display_tier: e for e in dst_pool}
        pairs = {i: destinations.get(state.mods[i].display_tier) for i in rem_src}
        return pairs, ""

    def upgrade_tier(self, state: CraftingState, mod: CraftingMod) -> ModEntry | None:
        tiers = self._engine.get_mod_tiers(state.base.poe2db_slug, "normal")
        current = next((m for m in tiers if m.mod_id == mod.mod_id), None)
        if current is None:
            return None
        # The material caps input ilvl. This is a tier upgrade, not a fresh ilvl-gated draw.
        return next(
            (
                m
                for m in tiers
                if m.family_id == current.family_id
                and m.mod_type == current.mod_type
                and m.affix_side == current.affix_side
                and m.internal_rank_asc == current.internal_rank_asc + 1
            ),
            None,
        )

    def _mark_indices(self, state: CraftingState, op: OperatorSpec) -> list[int]:
        if op.rule.max_per_item:
            used = sum(
                self._catalog.resolve_lever(m.pending_mark).category == op.lever.category
                for m in state.mods
                if m.pending_mark
            )
            if used >= op.rule.max_per_item:
                return []
        return [
            i
            for i, m in enumerate(state.mods)
            if not m.pending_mark
            and not m.is_desecrated
            and (not op.rule.side or op.rule.side == m.affix_side)
        ]

    def mark(self, state: CraftingState, lever: LeverEntry, index: int) -> CraftingState:
        """Replace a chosen line without changing its slot or revealing the mark."""
        self.validate_preconditions(state, lever)
        op = self.operator_for(lever)
        if not op or not op.rule.chooses_modifier or state.rarity not in op.allowed_rarities:
            raise ValueError(f"Cannot mark this item with {lever.name}")
        if state.has_fractured:
            raise ValueError("Cannot mark an item with a Fractured modifier")
        if not 0 <= index < len(state.mods):
            raise ValueError("Choose an existing modifier")
        old = state.mods[index]
        if old.pending_mark or old.is_desecrated:
            raise ValueError("Choose an unmarked, non-Desecrated modifier")
        if op.rule.side and op.rule.side != old.affix_side:
            raise ValueError(f"{lever.name} requires a {op.rule.side.value}")
        if index not in self._mark_indices(state, op):
            raise ValueError(f"Maximum {op.rule.max_per_item} {lever.category} per item")
        nxt = state.clone()
        if op.kind == OperatorKind.UPGRADING_FORGEMARK:
            if self.upgrade_tier(state, old) is None:
                raise ValueError("No higher tier for this modifier")
            nxt.mods[index] = replace(old, pending_mark=lever.lever_id)
        else:
            nxt.mods[index] = CraftingMod(
                mod_id=lever.lever_id,
                mod_type=op.kind.value,
                family_id=op.kind.value,
                families=(),
                affix_side=old.affix_side,
                display_tier=1,
                required_level=op.min_mod_level,
                stat_text=lever.name,
                pending_mark=lever.lever_id,
            )
        return nxt

    def reforge(
        self, state: CraftingState, rng: random.Random, *, exploit_mode: bool = False
    ) -> CraftingState:
        """Reveal together, excluding families already present or drawn earlier in this batch."""
        pending = [i for i, m in enumerate(state.mods) if m.pending_mark]
        if not pending:
            raise ValueError("No pending Forgemarks or Bloodmarks")
        transfer = any(state.mods[i].fractured for i in pending)
        if transfer and not (exploit_mode and mechanics.FRACTURE_TRANSFER_AVAILABLE):
            raise ValueError(f"Locked mark requires exploit_mode. {mechanics.TRANSFER_WARNING}")
        nxt = state.clone()
        for i in pending:
            mod = state.mods[i]
            lever = self._catalog.resolve_lever(mod.pending_mark)
            op = self.operator_for(lever)
            if op.kind == OperatorKind.BLOODMARK:
                # Bloodforged weights are absent from the synced data. Reserve the slot.
                nxt.mods[i] = replace(
                    mod,
                    fractured=True,
                    pending_mark=None,
                    reforged_by=lever.lever_id,
                    stat_text="Bloodforged (unknown roll)",
                )
                continue
            if op.kind == OperatorKind.UPGRADING_FORGEMARK:
                pick = self.upgrade_tier(nxt, mod)
            else:
                sub = nxt.clone()
                sub.mods.pop(i)
                pick = _weighted_pick(
                    self._engine.eligible_pool(
                        sub,
                        side_constraint=mod.affix_side if transfer else None,
                        min_mod_level=op.min_mod_level,
                    ),
                    rng,
                )
            if pick is None:
                raise ValueError(f"No legal reveal for {lever.name}")
            nxt.mods[i] = replace(
                CraftingMod.from_entry(pick, fractured=True), reforged_by=lever.lever_id
            )
        if transfer:
            candidates = [
                i for i, m in enumerate(nxt.mods) if not m.fractured and not m.is_desecrated
            ]
            if len(candidates) != 1:
                raise ValueError("Transfer requires exactly one eligible unmarked modifier.")
            i = candidates[0]
            nxt.mods[i] = replace(nxt.mods[i], fractured=True)
        return nxt

    def sample_transition(
        self,
        state: CraftingState,
        lever_name: str,
        omens: list[str] | None,
        desired_mod_ids: set[str],
        rng: random.Random,
    ) -> CraftingState:
        """Apply a concrete stochastic transition using the exact same operator table & checks."""
        lever = self._catalog.resolve_lever(lever_name)
        omen_entries = [self._catalog.resolve_lever(om) for om in (omens or [])]
        self.validate_preconditions(state, lever)

        nxt = state.clone()
        spec = self.operator_for(lever)
        if spec is None or nxt.rarity not in spec.allowed_rarities:
            return nxt

        flags = spec.omen_flags(omen_entries)
        floor = spec.min_mod_level

        if spec.rule.chooses_modifier:
            raise ValueError("Choose a modifier with --mod-index before reforge")
        if spec.kind == OperatorKind.RESIST_FLUX:
            choices, reason = self.flux_choices(state, spec.rule)
            if not choices or None in choices.values():
                raise ValueError(reason or "No equivalent resistance tier in the synced pool")
            idx = rng.choice(list(choices))
            nxt.mods[idx] = CraftingMod.from_entry(choices[idx])
            return nxt

        if spec.kind == OperatorKind.TRANSMUTE:
            nxt.rarity = ItemRarity.MAGIC
            pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.AUGMENT:
            pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.ALCHEMY:
            n = spec.rule.result_mods or 0
            nxt.rarity = ItemRarity.RARE
            nxt.mods = [m for m in nxt.mods if m.fractured]
            max_p, max_s = nxt.max_slots_for_rarity(ItemRarity.RARE)
            if flags.side_con == AffixSide.PREFIX:
                draw_sides: list[AffixSide | None] = [AffixSide.PREFIX] * min(n, max_p) + [
                    AffixSide.SUFFIX
                ] * max(0, n - min(n, max_p))
            elif flags.side_con == AffixSide.SUFFIX:
                draw_sides = [AffixSide.SUFFIX] * min(n, max_s) + [AffixSide.PREFIX] * max(
                    0, n - min(n, max_s)
                )
            else:
                draw_sides = [None] * min(n, max_p + max_s)
            for ds in draw_sides:
                pool = self._engine.eligible_pool(
                    nxt,
                    source_pool="normal",
                    target_rarity=ItemRarity.RARE,
                    side_constraint=ds,
                    min_mod_level=1,
                )
                pick = _weighted_pick(pool, rng)
                if pick is not None:
                    nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.REGAL:
            nxt.rarity = ItemRarity.RARE
            pick = _weighted_pick(
                self._engine.eligible_pool(
                    nxt, side_constraint=flags.side_con, min_mod_level=floor
                ),
                rng,
            )
            if pick is not None:
                nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.EXALT:
            n_draws = 2 if flags.has_greater_exalt else 1
            for _ in range(n_draws):
                pool = self._engine.eligible_pool(
                    nxt,
                    side_constraint=flags.side_con,
                    min_mod_level=floor,
                    use_catalyst=flags.has_catalysing,
                )
                pick = _weighted_pick(pool, rng)
                if pick is None:
                    break
                nxt.mods.append(CraftingMod.from_entry(pick))
            if flags.has_catalysing:
                nxt.quality = 0
            return nxt

        if spec.kind == OperatorKind.ANNUL:
            rem = self._engine._removable_indices(
                nxt, side_constraint=flags.side_con, only_desecrated=flags.has_light
            )
            if flags.has_greater_annul and len(rem) >= 2:
                to_drop = sorted(rng.sample(rem, 2), reverse=True)
                for idx in to_drop:
                    nxt.mods.pop(idx)
            elif rem:
                nxt.mods.pop(rng.choice(rem))
            return nxt

        if spec.kind == OperatorKind.CHAOS:
            rem = self._engine._removable_indices(
                nxt, side_constraint=flags.side_con, whittling=flags.has_whittling
            )
            if rem:
                nxt.mods.pop(rng.choice(rem))
                pick = _weighted_pick(self._engine.eligible_pool(nxt, min_mod_level=floor), rng)
                if pick is not None:
                    nxt.mods.append(CraftingMod.from_entry(pick))
            return nxt

        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            forced = self._catalog.lookup_forced_mod_entry(nxt.base, lever)
            if forced is not None and self.can_apply_forced_mod(nxt, forced, ItemRarity.RARE):
                nxt.rarity = ItemRarity.RARE
                nxt.mods.append(CraftingMod.from_entry(forced))
            return nxt

        if spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            pools = self._forced_pools_after_removal(nxt, lever, flags.side_con)
            if not any(pools.values()):
                return nxt
            idx = rng.choice(list(pools))
            nxt.mods.pop(idx)
            pool = pools[idx]
            forced = pool[0][0] if len(pool) == 1 else _weighted_pick(pool, rng)
            if forced is not None:
                nxt.mods.append(
                    CraftingMod.from_entry(
                        forced,
                        fractured=forced_mod_is_fractured(spec.rule, forced.stat_text),
                        crafted=spec.rule.adds_crafted,
                    )
                )
            return nxt

        if spec.kind == OperatorKind.FRACTURE:
            eligible_idxs = self._fracturable_indices(nxt, spec.rule)
            if len(eligible_idxs) >= spec.rule.min_mods and not nxt.has_fractured:
                idx = rng.choice(eligible_idxs)
                nxt.mods[idx] = replace(nxt.mods[idx], fractured=True)
            return nxt

        if spec.kind == OperatorKind.DESECRATION_BONE:
            if nxt.has_desecrated:
                return nxt
            if nxt.has_abyss_mark:
                nxt.mods = [m for m in nxt.mods if not m.is_abyss_mark]
            elif self.bone_needs_overwrite(nxt, flags.side_con):
                rem = self._engine._removable_indices(nxt, side_constraint=flags.side_con)
                if not rem:
                    return nxt
                nxt.mods.pop(rng.choice(rem))

            pool_mode = "desecrated" if flags.boss_con else "desecrated_combined"
            elig = self._engine.eligible_pool(
                nxt,
                source_pool=pool_mode,
                side_constraint=flags.side_con,
                min_mod_level=floor,
                boss_tag=flags.boss_con,
            )

            def _draw_three(pool_items: list[tuple[ModEntry, int]]) -> list[ModEntry]:
                local_pool = list(pool_items)
                picks: list[ModEntry] = []
                for _ in range(min(3, len(local_pool))):
                    chosen = _weighted_pick(local_pool, rng)
                    if chosen is None:
                        break
                    picks.append(chosen)
                    local_pool = [(m, w) for m, w in local_pool if m.mod_id != chosen.mod_id]
                return picks

            choices = _draw_three(elig)
            hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)
            if hit_choice is None and flags.has_echoes:
                choices = _draw_three(elig)
                hit_choice = next((c for c in choices if c.mod_id in desired_mod_ids), None)

            selected = hit_choice or (choices[0] if choices else None)
            if selected is not None:
                nxt.mods.append(CraftingMod.from_entry(selected, is_desecrated=True))
            return nxt

        return nxt

    def enumerate_legal_actions(
        self,
        state: CraftingState,
        target_ids: set[str] | None = None,
        *,
        include_recovery: bool = False,
        missing_specs: Sequence[TargetSpec] | None = None,
        protected_ids: set[str] | None = None,
        include_magic_alchemy: bool = True,
    ) -> list[LegalActionSpec]:
        """Enumerate legal active-patch actions from each operator's parsed currency/Omen rules."""
        seen: set[tuple[str, tuple[str, ...]]] = set()
        out: list[LegalActionSpec] = []
        prot = protected_ids or set()

        def _add(
            lever_name: str, omens: tuple[str, ...] = (), *, is_recovery: bool = False
        ) -> None:
            key = (lever_name, omens)
            if key in seen:
                return
            seen.add(key)
            out.append(LegalActionSpec(lever_name=lever_name, omens=omens, is_recovery=is_recovery))

        has_desec_target = target_ids is None or any(
            m.mod_id in target_ids
            for m in self._engine.get_mod_tiers(state.base.poe2db_slug, "desecrated")
        )
        for kind in _FORWARD_KIND_ORDER:
            if kind == OperatorKind.ALCHEMY and state.rarity == ItemRarity.MAGIC:
                if not include_magic_alchemy:
                    continue
            for sp in self._operators_by_kind[kind]:
                if not self._operator_fits(sp, state, target_ids):
                    continue
                for omens in omen_variants(
                    sp.omen_rules,
                    lambda r, sp=sp: self._omen_fits(sp, r, state, has_desec_target),
                ):
                    _add(sp.lever.name, tuple(r.name for r in omens))

        if not include_recovery or not state.mods:
            return out
        annuls = self._operators_by_kind[OperatorKind.ANNUL]
        if not annuls or state.rarity not in annuls[0].allowed_rarities:
            return out
        annul = annuls[0]

        def _annul_omen(effect: OmenEffect, side: AffixSide | None = None) -> str | None:
            om = self.omen_for(OperatorKind.ANNUL, effect, side)
            return om.name if om is not None else None

        m_specs = list(missing_specs or ())
        max_p, max_s = state.max_slots_for_rarity()
        open_p = max(0, max_p - state.prefix_count)
        open_s = max(0, max_s - state.suffix_count)
        if state.rarity == ItemRarity.MAGIC:
            needs_clear = (
                not m_specs
                or any(msp.is_family_blocked_by_junk(state) for msp in m_specs)
                or (open_p == 0 and any(msp.affix_side == AffixSide.PREFIX for msp in m_specs))
                or (open_s == 0 and any(msp.affix_side == AffixSide.SUFFIX for msp in m_specs))
            )
            if needs_clear:
                _add(annul.lever.name, is_recovery=True)
            return out

        if any(m.is_desecrated and not m.fractured and m.mod_id not in prot for m in state.mods):
            if light := _annul_omen(OmenEffect.DESECRATED_ONLY):
                _add(annul.lever.name, (light,), is_recovery=True)
        need_p_space = not m_specs or any(
            msp.affix_side == AffixSide.PREFIX
            and (open_p == 0 or msp.is_family_blocked_by_junk(state))
            for msp in m_specs
        )
        need_s_space = not m_specs or any(
            msp.affix_side == AffixSide.SUFFIX
            and (open_s == 0 or msp.is_family_blocked_by_junk(state))
            for msp in m_specs
        )
        if need_p_space and state.prefix_count > 0:
            if om := _annul_omen(OmenEffect.SIDE_ONLY, AffixSide.PREFIX):
                _add(annul.lever.name, (om,), is_recovery=True)
        if need_s_space and state.suffix_count > 0:
            if om := _annul_omen(OmenEffect.SIDE_ONLY, AffixSide.SUFFIX):
                _add(annul.lever.name, (om,), is_recovery=True)
        if need_p_space or need_s_space:
            _add(annul.lever.name, is_recovery=True)
        return out

    @staticmethod
    def _fracturable_indices(state: CraftingState, rule: CurrencyRule) -> list[int]:
        if not fracture_excludes_desecrated(rule):
            return list(range(len(state.mods)))
        return [i for i, m in enumerate(state.mods) if not m.is_desecrated]

    def _operator_fits(
        self, sp: OperatorSpec, state: CraftingState, target_ids: set[str] | None
    ) -> bool:
        """Generic precondition check derived from what the operator adds/removes."""
        rule = sp.rule
        if state.rarity not in rule.from_rarities:
            return False
        if rule.adds_crafted and state.crafted_count >= state.crafted_modifier_limit:
            return False
        if rule.guaranteed:
            if not any(
                m.mod_id != MARK_OF_ABYSS_MOD_ID and (target_ids is None or m.mod_id in target_ids)
                for m in self._catalog.forced_mod_entries(state.base, sp.lever)
            ):
                return False
        if rule.removes and not state.mods:
            return False
        if rule.kind == OperatorKind.FRACTURE:
            return (
                len(self._fracturable_indices(state, rule)) >= rule.min_mods
                and not state.has_fractured
            )
        if rule.kind == OperatorKind.DESECRATION_BONE:
            return (
                not rule.unmodeled_outcomes
                and not state.has_desecrated
                and self._catalog.lever_matches_base_class(state.base, sp.lever)
                and (sp.max_item_level is None or state.ilvl <= sp.max_item_level)
            )
        if rule.adds and not rule.removes and rule.result_mods is None and not rule.guaranteed:
            max_p, max_s = state.max_slots_for_rarity(rule.to_rarity or state.rarity)
            return state.prefix_count < max_p or state.suffix_count < max_s
        return True

    @staticmethod
    def _omen_fits(
        sp: OperatorSpec, rule: OmenRule, state: CraftingState, has_desec_target: bool
    ) -> bool:
        """Whether an Omen can change the outcome of `sp` on `state` (else it is wasted)."""
        effects = rule.effects
        if OmenEffect.SAME_TYPE in effects:
            return False
        if effects & {OmenEffect.REROLL_REVEAL, OmenEffect.GUARANTEE_BOSS}:
            return has_desec_target
        if OmenEffect.CONSUME_CATALYST in effects:
            return state.quality > 0 and bool(state.catalyst_tag)
        if OmenEffect.DOUBLE in effects:
            if sp.rule.removes:
                return False
            max_p, max_s = state.max_slots_for_rarity(sp.next_rarity or state.rarity)
            return (max_p - state.prefix_count) + (max_s - state.suffix_count) >= 2
        if OmenEffect.SIDE_ONLY in effects and rule.side is not None:
            if sp.rule.removes:
                is_prefix = rule.side == AffixSide.PREFIX
                return (state.prefix_count if is_prefix else state.suffix_count) > 0
            if sp.kind != OperatorKind.DESECRATION_BONE:
                rar = sp.next_rarity or state.rarity
                return (
                    state.has_open_prefix(rar)
                    if rule.side == AffixSide.PREFIX
                    else state.has_open_suffix(rar)
                )
        return True


_FORWARD_KIND_ORDER: tuple[OperatorKind, ...] = (
    OperatorKind.TRANSMUTE,
    OperatorKind.AUGMENT,
    OperatorKind.REGAL,
    OperatorKind.REGULAR_ESSENCE,
    OperatorKind.ALCHEMY,
    OperatorKind.EXALT,
    OperatorKind.CHAOS,
    OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
    OperatorKind.FRACTURE,
    OperatorKind.DESECRATION_BONE,
)


class ModPoolEngine:
    """Exact PoE2 modifier pool & crafting probability engine backed by SQLite."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._catalog = PoolCatalog(db_path=db_path)
        self.db_path = self._catalog.db_path
        self._conn = self._catalog._conn
        self._levers_by_key = self._catalog._levers_by_key
        self._all_levers = self._catalog._all_levers
        self._mods_by_slug = self._catalog._mods_by_slug
        self._bases_cache = self._catalog._bases_cache
        self.kernel = ActionTransitionKernel(self)

    def close(self) -> None:
        self._catalog.close()

    def __enter__(self) -> ModPoolEngine:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_levers(self) -> None:
        self._catalog._load_levers()
        self.kernel._build_operator_table()

    def list_levers(
        self, category: str | None = None, *, active_only: bool = True
    ) -> list[LeverEntry]:
        return self._catalog.list_levers(category, active_only=active_only)

    def resolve_lever(self, name_or_id: str, *, allow_legacy: bool = False) -> LeverEntry:
        return self._catalog.resolve_lever(name_or_id, allow_legacy=allow_legacy)

    def resolve_base(self, base_name_or_slug: str) -> BaseItemEntry:
        raw = base_name_or_slug.strip()
        if raw.isascii():
            clean = raw
            for prefix in ("Superior ", "Exceptional ", "Runeforged ", "Runemastered "):
                if clean.startswith(prefix):
                    clean = clean[len(prefix) :].strip()
            low = clean.lower()
            if low == "precursor tablet":
                clean = "Irradiated Tablet"
                low = "irradiated tablet"
            elif "precursor tablet" in low:
                import re as _re

                clean = _re.sub(r"\bPrecursor\s+Tablet\b", "Tablet", clean, flags=_re.I).strip()
                low = clean.lower()
            cached = self._catalog._bases_cache.get(low)
            if cached is not None:
                return cached
            row = self._catalog._conn.execute(
                """
                SELECT * FROM base_items
                WHERE lower(name) = lower(?) AND poe2db_slug IS NOT NULL
                ORDER BY is_live_poe2 DESC, drop_level DESC
                LIMIT 1
                """,
                (clean,),
            ).fetchone()
            if row is not None:
                import json as _json

                entry = BaseItemEntry(
                    id=row["id"],
                    name=row["name"],
                    item_class=row["item_class"],
                    poe2db_slug=row["poe2db_slug"],
                    drop_level=int(row["drop_level"]),
                    max_prefixes=int(row["max_prefixes"]),
                    max_suffixes=int(row["max_suffixes"]),
                    tags=tuple(_json.loads(row["tags_json"])),
                    implicits=tuple(_json.loads(row["implicits_json"])),
                    is_live_poe2=bool(row["is_live_poe2"]),
                )
                self._catalog._bases_cache[low] = entry
                return entry
        return self._catalog.resolve_base(base_name_or_slug)

    def lever_matches_base_class(self, base: BaseItemEntry, lever: LeverEntry) -> bool:
        spec = self.kernel.operator_for(lever)
        if spec and spec.rule.item_bases:
            return base.name in spec.rule.item_bases
        if spec and "Time-Lost Jewel" in spec.rule.item_classes:
            return base.item_class == "Jewel" and "radius_jewel" in base.tags
        return self._catalog.lever_matches_base_class(base, lever)

    def bone_family_for_base(self, base: BaseItemEntry) -> str | None:
        return self._catalog.bone_family_for_base(base)

    def find_essence_tier_shortcuts(
        self, base: BaseItemEntry, ilvl: int, specs: Sequence[TargetSpec]
    ) -> list[str]:
        return self._catalog.find_essence_tier_shortcuts(base, ilvl, specs)

    def get_mod_tiers(self, base_slug: str, source_pool: str | None = None) -> list[ModEntry]:
        return self._catalog.get_mod_tiers(base_slug, source_pool=source_pool)

    def resolve_target(
        self,
        base_slug: str,
        target: str | dict[str, Any] | TargetSpec,
        ilvl: int = 82,
    ) -> TargetSpec:
        return self._catalog.resolve_target(base_slug, target, ilvl=ilvl)

    def resolve_item_target(
        self, state: CraftingState, target: str | dict[str, Any] | TargetSpec
    ) -> TargetSpec:
        """Consider reachable upgrades without raising the level of the natural draw pool."""
        upgrade_ids = frozenset()
        if not state.has_fractured and any(
            state.rarity in op.allowed_rarities
            and (op.max_item_level is None or state.ilvl <= op.max_item_level)
            and self.lever_matches_base_class(state.base, op.lever)
            for op in self.kernel.operators_of_kind(OperatorKind.UPGRADING_FORGEMARK)
        ):
            upgrade_ids = frozenset(
                nxt.mod_id
                for mod in state.mods
                if not mod.pending_mark
                and not mod.is_desecrated
                and (nxt := self.kernel.upgrade_tier(state, mod)) is not None
            )
        return self._catalog.resolve_target(
            state.base.poe2db_slug, target, state.ilvl, upgrade_ids=upgrade_ids
        )

    def synthetic_start_state(
        self,
        base: BaseItemEntry,
        ilvl: int,
        lever: LeverEntry | None,
        omens: Sequence[LeverEntry] = (),
        targets: Sequence[str] = (),
    ) -> CraftingState:
        """Build the blank item a single-step `lever` evaluation should start from.

        Operators that create an item's mods from scratch start on the emptiest rarity they
        accept; everything else starts on the most-crafted rarity it accepts. Removal and
        Fracture operators get neutral filler mods so their odds are meaningful.
        """
        rule = parse_currency_rule(lever, db_path=self._catalog.db_path) if lever else None
        if lever is None:
            rarity = ItemRarity.NORMAL
        elif rule is None:
            rarity = ItemRarity.RARE
        else:
            order = (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE)
            ranked = sorted(rule.from_rarities, key=order.index)
            rarity = ranked[0] if rule.result_mods is not None else ranked[-1]
        state = CraftingState(base=base, ilvl=ilvl, rarity=rarity)
        if rule is None:
            return state

        if rule.removes:
            flags = OmenFlags.from_levers(omens)
            state.mods.append(
                CraftingMod(
                    mod_id="__synthetic_removable__",
                    mod_type="__synthetic_removable__",
                    family_id="__synthetic_removable__",
                    families=("__synthetic_removable__",),
                    affix_side=flags.side_con or AffixSide.PREFIX,
                    display_tier=9,
                    required_level=1,
                    stat_text="Synthetic removable modifier",
                    is_desecrated=flags.has_light,
                )
            )
        elif rule.kind == OperatorKind.FRACTURE:
            target_id = "__target__"
            if targets:
                sp0 = self.resolve_target(base.poe2db_slug, targets[0], ilvl)
                if sp0.matching_entries:
                    state.mods.append(CraftingMod.from_entry(sp0.matching_entries[0]))
                    target_id = sp0.matching_entries[0].mod_id
            while len(state.mods) < rule.min_mods:
                idx = len(state.mods)
                state.mods.append(
                    CraftingMod(
                        mod_id=f"__filler_{idx}__" if idx > 0 else target_id,
                        mod_type=f"__filler_{idx}__",
                        family_id=f"__filler_{idx}__",
                        families=(f"__filler_{idx}__",),
                        affix_side=AffixSide.PREFIX if idx < 2 else AffixSide.SUFFIX,
                        display_tier=8,
                        required_level=1,
                        stat_text=f"Filler modifier #{idx}",
                    )
                )
        return state

    def parse_state_from_item(self, item: ParsedItem) -> CraftingState:
        return self._catalog._parse_state_from_item(item, self.resolve_base(item.base_type))

    def _lookup_forced_mod_entry(self, base: BaseItemEntry, lever: LeverEntry) -> ModEntry | None:
        return self._catalog.lookup_forced_mod_entry(base, lever)

    def _is_tag_eligible(self, mod: ModEntry, effective_tags: set[str] | frozenset[str]) -> bool:
        if not mod.spawn_weights:
            if (
                "fire" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_fire_spell_mods" in effective_tags
            ):
                return False
            if (
                "cold" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_cold_spell_mods" in effective_tags
            ):
                return False
            if (
                "lightning" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_lightning_spell_mods" in effective_tags
            ):
                return False
            if (
                "chaos" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_chaos_spell_mods" in effective_tags
            ):
                return False
            if (
                "physical" in mod.mod_tags
                and "caster" in mod.mod_tags
                and "no_physical_spell_mods" in effective_tags
            ):
                return False
            return True

        # First matching tag in GGG's ordered spawn_weights table wins!
        for tag, w in mod.spawn_weights:
            if tag in effective_tags:
                if tag == "default":
                    return w > 0 or mod.weight > 0
                return w > 0
        return True

    @cached_property
    def spawn_pool(self):
        return lru_cache(maxsize=128)(self._spawn_pool)

    def _spawn_pool(
        self, slug: str, pool: str, ilvl: int, tags: frozenset[str], boss_tag: str | None
    ) -> tuple[ModEntry, ...]:
        """Resolve static spawn rules once per base for both graph expansion and rolls."""
        return tuple(
            mod
            for mod in self.get_mod_tiers(slug, pool)
            if mod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX)
            and mod.required_level <= ilvl
            and (boss_tag is None or mod.boss_tag == boss_tag)
            and self._is_tag_eligible(mod, tags)
        )

    def eligible_pool(
        self,
        state: CraftingState,
        *,
        source_pool: str = "normal",
        target_rarity: ItemRarity | None = None,
        side_constraint: AffixSide | None = None,
        min_mod_level: int = 1,
        boss_tag: str | None = None,
        use_catalyst: bool = False,
    ) -> list[tuple[ModEntry, int]]:
        eff_rarity = target_rarity or state.rarity
        open_p = state.has_open_prefix(eff_rarity)
        open_s = state.has_open_suffix(eff_rarity)
        if side_constraint == AffixSide.PREFIX:
            open_s = False
        elif side_constraint == AffixSide.SUFFIX:
            open_p = False
        if not open_p and not open_s:
            return []

        blocked_fams = state.blocked_families()
        eff_tags = state.effective_tags()

        pools_to_scan = (
            [source_pool] if source_pool != "desecrated_combined" else ["normal", "desecrated"]
        )
        candidates: list[tuple[ModEntry, int]] = []

        for pname in pools_to_scan:
            for mod in self.spawn_pool(
                state.base.poe2db_slug, pname, state.ilvl, frozenset(eff_tags), boss_tag
            ):
                if mod.affix_side == AffixSide.PREFIX and not open_p:
                    continue
                if mod.affix_side == AffixSide.SUFFIX and not open_s:
                    continue
                if not blocked_fams.isdisjoint(mod.families):
                    continue
                w = mod.weight
                if boss_tag is not None and pname == "desecrated":
                    w = 1000
                if w <= 0:
                    continue
                if use_catalyst and state.catalyst_tag and state.quality > 0:
                    if state.catalyst_tag in mod.mod_tags:
                        w = int(round(w * (1.0 + state.quality / 20.0)))
                candidates.append((mod, w))

        if min_mod_level <= 1:
            return candidates

        # Currency-floor mod-family exemption: keep tiers >= min_mod_level when a family
        # reaches the floor within state.ilvl; otherwise keep its highest eligible tier(s)
        # so low-cap families are not wiped out by Greater/Perfect currency orbs.
        max_lvl_by_family: dict[str, int] = {}
        for mod, _ in candidates:
            prev = max_lvl_by_family.get(mod.family_id)
            if prev is None or mod.required_level > prev:
                max_lvl_by_family[mod.family_id] = mod.required_level

        out: list[tuple[ModEntry, int]] = []
        for mod, w in candidates:
            fam_max = max_lvl_by_family[mod.family_id]
            if fam_max >= min_mod_level:
                if mod.required_level >= min_mod_level:
                    out.append((mod, w))
            elif mod.required_level == fam_max:
                out.append((mod, w))

        return out

    def _removable_indices(
        self,
        state: CraftingState,
        *,
        side_constraint: AffixSide | None = None,
        only_desecrated: bool = False,
        whittling: bool = False,
    ) -> list[int]:
        idxs = [
            i
            for i, m in enumerate(state.mods)
            if not m.fractured
            and (side_constraint is None or m.affix_side == side_constraint)
            and (not only_desecrated or m.is_desecrated)
        ]
        if whittling and any(m.pending_mark for m in state.mods):
            raise ValueError("Targeting a pending mark with Whittling was reported fixed")
        if whittling and idxs:
            min_lvl = min(state.mods[i].required_level for i in idxs)
            idxs = [i for i in idxs if state.mods[i].required_level == min_lvl]
        return idxs

    def enumerate_legal_actions(
        self,
        state: CraftingState,
        target_ids: set[str] | None = None,
        *,
        include_recovery: bool = False,
        missing_specs: Sequence[TargetSpec] | None = None,
        protected_ids: set[str] | None = None,
        include_magic_alchemy: bool = True,
    ) -> list[LegalActionSpec]:
        return self.kernel.enumerate_legal_actions(
            state,
            target_ids,
            include_recovery=include_recovery,
            missing_specs=missing_specs,
            protected_ids=protected_ids,
            include_magic_alchemy=include_magic_alchemy,
        )

    def evaluate_action(
        self,
        state: CraftingState,
        target_mod_ids: set[str],
        lever_name: str,
        omens: list[str] | None = None,
        *,
        protected_mod_ids: set[str] | None = None,
        side_split: bool = False,
    ) -> PoolEvalResult:
        return self.kernel.evaluate_action(
            state,
            target_mod_ids,
            lever_name,
            omens,
            protected_mod_ids=protected_mod_ids,
            side_split=side_split,
        )

    def resolve_blocked_families(
        self,
        base_slug: str,
        blocked_queries: Sequence[str],
        ilvl: int = 82,
    ) -> tuple[list[str], frozenset[str]]:
        """Resolve repeatable `--block` queries to canonical group names & blocked family set."""
        ordered_groups: list[str] = []
        seen_groups: set[str] = set()
        all_fams: set[str] = set()
        for raw_q in blocked_queries:
            q = raw_q.strip()
            if not q:
                continue
            spec = self.resolve_target(base_slug, q, ilvl)
            if spec.family_id not in seen_groups:
                seen_groups.add(spec.family_id)
                ordered_groups.append(spec.family_id)
            all_fams.add(spec.family_id)
            for entry in spec.matching_entries:
                all_fams.update(entry.families)
        return ordered_groups, frozenset(all_fams)

    def list_mod_pool(
        self,
        base: str,
        ilvl: int = 82,
        side: str | None = None,
        tag: str | None = None,
        min_tier: int | None = None,
        *,
        source_pool: str = "normal",
    ) -> dict[str, Any]:
        """Return Craft-of-Exile grouped prefix/suffix mod pool table with weights & shares."""
        side_norm: str | None = None
        if side is not None and side.strip():
            s_low = side.strip().lower()
            if s_low in ("prefix", "prefixes", "p"):
                side_norm = "prefix"
            elif s_low in ("suffix", "suffixes", "s"):
                side_norm = "suffix"
            else:
                raise ValueError(
                    f"Unsupported affix side {side!r} (expected 'prefix' or 'suffix')."
                )

        if min_tier is not None and min_tier < 1:
            raise ValueError(f"min_tier must be >= 1, got {min_tier}")

        pool_norm = source_pool.strip().lower()
        if pool_norm not in ("normal", "desecrated", "all"):
            raise ValueError(
                f"Unsupported source_pool {source_pool!r} "
                "(expected 'normal', 'desecrated', or 'all')."
            )

        tag_norm = tag.strip().lower() if (tag is not None and tag.strip()) else None

        base_entry = self.resolve_base(base)
        eff_tags = set(base_entry.tags)
        eff_tags.add("default")

        pools_to_scan = ("normal", "desecrated") if pool_norm == "all" else (pool_norm,)
        eligible_all: list[ModEntry] = []
        for pname in pools_to_scan:
            for mod in self.get_mod_tiers(base_entry.poe2db_slug, pname):
                if mod.affix_side not in (AffixSide.PREFIX, AffixSide.SUFFIX):
                    continue
                if mod.required_level > ilvl or mod.weight <= 0:
                    continue
                if not self._is_tag_eligible(mod, eff_tags):
                    continue
                eligible_all.append(mod)

        total_prefix_weight = sum(
            m.weight for m in eligible_all if m.affix_side == AffixSide.PREFIX
        )
        total_suffix_weight = sum(
            m.weight for m in eligible_all if m.affix_side == AffixSide.SUFFIX
        )
        total_weight = total_prefix_weight + total_suffix_weight

        def _build_side_groups(target_side: AffixSide, side_total: int) -> list[dict[str, Any]]:
            if side_norm is not None and side_norm != target_side.value:
                return []
            grouped: dict[tuple[str, str], list[ModEntry]] = {}
            for m in eligible_all:
                if m.affix_side != target_side:
                    continue
                if tag_norm is not None and tag_norm not in {t.lower() for t in m.mod_tags}:
                    continue
                if min_tier is not None and m.display_tier > min_tier:
                    continue
                grouped.setdefault((m.family_id, m.mod_type), []).append(m)

            families_out: list[dict[str, Any]] = []
            for (fam_id, mod_type), entries in grouped.items():
                entries.sort(key=lambda e: (e.display_tier, e.required_level, e.mod_id))
                fam_weight = sum(e.weight for e in entries)
                fam_tags: list[str] = []
                seen_tags: set[str] = set()
                tiers_out: list[dict[str, Any]] = []
                for e in entries:
                    for tg in e.mod_tags:
                        if tg not in seen_tags:
                            seen_tags.add(tg)
                            fam_tags.append(tg)
                    tiers_out.append(
                        {
                            "mod_id": e.mod_id,
                            "display_tier": e.display_tier,
                            "mod_name": e.affix_name,
                            "stat_text": e.stat_text,
                            "min_ilvl": e.required_level,
                            "weight": e.weight,
                            "side_share_pct": (
                                round((e.weight / side_total) * 100.0, 4) if side_total > 0 else 0.0
                            ),
                            "pool_share_pct": (
                                round((e.weight / total_weight) * 100.0, 4)
                                if total_weight > 0
                                else 0.0
                            ),
                            "tags": list(e.mod_tags),
                        }
                    )
                families_out.append(
                    {
                        "family_id": fam_id,
                        "mod_type": mod_type,
                        "affix_side": target_side.value,
                        "stat_template": (
                            tiers_out[0]["stat_text"].splitlines()[0] if tiers_out else ""
                        ),
                        "tier_count": len(tiers_out),
                        "family_weight": fam_weight,
                        "side_share_pct": (
                            round((fam_weight / side_total) * 100.0, 4) if side_total > 0 else 0.0
                        ),
                        "pool_share_pct": (
                            round((fam_weight / total_weight) * 100.0, 4)
                            if total_weight > 0
                            else 0.0
                        ),
                        "tags": fam_tags,
                        "tiers": tiers_out,
                    }
                )
            families_out.sort(key=lambda f: (-f["family_weight"], f["family_id"], f["mod_type"]))
            return families_out

        prefixes = _build_side_groups(AffixSide.PREFIX, total_prefix_weight)
        suffixes = _build_side_groups(AffixSide.SUFFIX, total_suffix_weight)
        prefix_tier_count = sum(f["tier_count"] for f in prefixes)
        suffix_tier_count = sum(f["tier_count"] for f in suffixes)

        return {
            "base_type": base_entry.name,
            "base_group_slug": base_entry.poe2db_slug,
            "item_class": base_entry.item_class,
            "ilvl": ilvl,
            "source_pool": pool_norm,
            "side_filter": side_norm,
            "tag_filter": tag_norm,
            "min_tier_filter": min_tier,
            "total_prefix_weight": total_prefix_weight,
            "total_suffix_weight": total_suffix_weight,
            "total_weight": total_weight,
            "prefix_family_count": len(prefixes),
            "suffix_family_count": len(suffixes),
            "prefix_tier_count": prefix_tier_count,
            "suffix_tier_count": suffix_tier_count,
            "total_tier_count": prefix_tier_count + suffix_tier_count,
            "prefixes": prefixes,
            "suffixes": suffixes,
        }

    def sample_transition(
        self,
        state: CraftingState,
        lever_name: str,
        omens: list[str] | None,
        desired_mod_ids: set[str],
        rng: random.Random,
    ) -> CraftingState:
        return self.kernel.sample_transition(
            state,
            lever_name,
            omens,
            desired_mod_ids,
            rng,
        )


def list_mod_pool(
    base: str,
    ilvl: int = 82,
    side: str | None = None,
    tag: str | None = None,
    min_tier: int | None = None,
    *,
    source_pool: str = "normal",
    engine: ModPoolEngine | None = None,
) -> dict[str, Any]:
    """Return Craft-of-Exile grouped prefix/suffix mod pool table for `(base, ilvl)`."""
    if engine is not None:
        return engine.list_mod_pool(
            base, ilvl, side=side, tag=tag, min_tier=min_tier, source_pool=source_pool
        )
    with ModPoolEngine() as eng:
        return eng.list_mod_pool(
            base, ilvl, side=side, tag=tag, min_tier=min_tier, source_pool=source_pool
        )
