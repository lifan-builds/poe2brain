# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""State abstraction, symmetry compression, and BFS reachability graph builder."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from typing import Any

from poe2brain.crafting.hypergraph.models import (
    _DESEC_TARGET,
    _TERM_ID,
    FlexGroupSpec,
    HyperState,
    JackpotSpec,
    _fracture_pool,
    _HyperPoolBucket,
    _HyperTransition,
)
from poe2brain.crafting.mdp_solver import _RARITY_TO_INT, MdpAction, PriceBook
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    OperatorKind,
    TargetSpec,
)


class _GraphBuilderMixin:
    """Initialization, state canonicalization, and reachable hypergraph construction."""

    def __init__(
        self,
        engine: ModPoolEngine,
        base: BaseItemEntry,
        ilvl: int,
        *,
        want_specs: Sequence[TargetSpec],
        flex_raw_groups: Sequence[tuple[int, str, Sequence[TargetSpec]]],
        jackpots: Sequence[JackpotSpec],
        price_book: PriceBook,
        base_cost_ex: float,
        can_restart: bool,
        use_fallback_prices: bool,
        init_state: CraftingState,
        extra_protected_mods: Sequence[CraftingMod] = (),
        extra_protected_penalty_ex: float = 0.0,
    ) -> None:
        self.engine = engine
        self.base = base
        self.ilvl = ilvl
        self.price_book = price_book
        self.base_cost_ex = float(base_cost_ex)
        self.can_restart = can_restart
        self.use_fallback_prices = use_fallback_prices
        self.init_state = init_state
        self.max_p = base.max_prefixes
        self.max_s = base.max_suffixes
        self.use_catalyst = bool(init_state.quality > 0 and init_state.catalyst_tag)
        self.catalyst_tag = init_state.catalyst_tag
        self.quality = init_state.quality

        # Build deduplicated atom table: want atoms first, then flex alternatives
        atom_specs: list[TargetSpec] = []
        atom_key_to_idx: dict[tuple[str, frozenset[str]], int] = {}
        fam_to_atom_idx: dict[str, int] = {}

        def _register_atom(sp: TargetSpec, *, is_want: bool) -> int:
            key = (sp.family_id, sp.matching_mod_ids)
            if key in atom_key_to_idx:
                if is_want:
                    raise ValueError(f"Duplicate conjunctive target for family {sp.family_id!r}.")
                return atom_key_to_idx[key]
            if sp.family_id in fam_to_atom_idx:
                raise ValueError(
                    f"Conflicting tier specifications for mutually-exclusive family "
                    f"{sp.family_id!r}; combine them into one tier target."
                )
            idx = len(atom_specs)
            atom_specs.append(sp)
            atom_key_to_idx[key] = idx
            fam_to_atom_idx[sp.family_id] = idx
            return idx

        want_indices: list[int] = []
        for sp in want_specs:
            want_indices.append(_register_atom(sp, is_want=True))

        compiled_flex: list[FlexGroupSpec] = []
        for req_cnt, expr, alts in flex_raw_groups:
            grp_indices: list[int] = []
            for alt in alts:
                idx = _register_atom(alt, is_want=False)
                if idx not in grp_indices:
                    grp_indices.append(idx)
            if req_cnt > len(grp_indices):
                raise ValueError(
                    f"Flex target {expr!r} requires {req_cnt} distinct alternatives, "
                    f"but only {len(grp_indices)} unique families were resolved."
                )
            grp_mask = sum(1 << i for i in grp_indices)
            compiled_flex.append(
                FlexGroupSpec(
                    required_count=req_cnt,
                    expression=expr,
                    atom_indices=tuple(grp_indices),
                    atom_mask=grp_mask,
                    alternatives=tuple(atom_specs[i] for i in grp_indices),
                )
            )

        self.want_specs: list[TargetSpec] = list(want_specs)
        self.want_indices: tuple[int, ...] = tuple(want_indices)
        self.want_mask: int = sum(1 << i for i in want_indices)
        self.flex_groups: list[FlexGroupSpec] = compiled_flex
        self.atom_specs: list[TargetSpec] = atom_specs
        self.needs_desecration = any(
            sp.matching_entries
            and all(e.source_pool == "desecrated" for e in sp.matching_entries)
            for sp in atom_specs
        )
        self.k: int = len(atom_specs)
        if self.k == 0:
            raise ValueError("Hypergraph solver requires at least one want or flex target.")

        # Validate slot feasibility (minimum prefixes/suffixes needed by want + flex)
        self._validate_slot_feasibility()

        # Filter jackpots: exclude any jackpot whose family overlaps a want atom
        want_fams = {sp.family_id for sp in self.want_specs}
        all_atom_fams = {sp.family_id for sp in self.atom_specs}
        clean_jackpots: list[JackpotSpec] = []
        seen_jp_fams: set[str] = set()
        for jp in sorted(jackpots, key=lambda j: -j.resale_ex):
            if jp.spec.family_id in want_fams or jp.spec.family_id in seen_jp_fams:
                continue
            if jp.spec.family_id in all_atom_fams:
                continue
            seen_jp_fams.add(jp.spec.family_id)
            clean_jackpots.append(jp)
        self.jackpots: list[JackpotSpec] = clean_jackpots
        self.n_jackpots: int = len(clean_jackpots)
        self.jackpot_is_prefix: tuple[bool, ...] = tuple(
            jp.spec.affix_side == AffixSide.PREFIX for jp in clean_jackpots
        )
        self.jackpot_fams: tuple[str, ...] = tuple(jp.spec.family_id for jp in clean_jackpots)
        self.jackpot_ids: tuple[frozenset[str], ...] = tuple(
            jp.spec.matching_mod_ids for jp in clean_jackpots
        )
        self.jackpot_resales: tuple[float, ...] = tuple(jp.resale_ex for jp in clean_jackpots)

        self.spec_is_prefix: tuple[bool, ...] = tuple(
            sp.affix_side == AffixSide.PREFIX for sp in self.atom_specs
        )
        self.spec_fams: tuple[str, ...] = tuple(sp.family_id for sp in self.atom_specs)
        self.spec_ids: tuple[frozenset[str], ...] = tuple(
            sp.matching_mod_ids for sp in self.atom_specs
        )
        self.spec_adds_no_tags: tuple[tuple[str, ...], ...] = tuple(
            tuple(sorted(t for t in sp.matching_entries[0].adds_tags if t.startswith("no_")))
            if sp.matching_entries
            else ()
            for sp in self.atom_specs
        )

        # Required levels for Whittling calculation
        hit_lvls: list[int] = []
        for sp in self.atom_specs:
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

        all_atom_ids = {mid for sp in self.atom_specs for mid in sp.matching_mod_ids}
        self.fixed_frac_junk_p = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_atom_ids and m.affix_side == AffixSide.PREFIX
        )
        self.fixed_frac_junk_s = sum(
            1
            for m in init_state.mods
            if m.fractured and m.mod_id not in all_atom_ids and m.affix_side == AffixSide.SUFFIX
        )
        self.fixed_extra_fams: frozenset[str] = (
            frozenset(
                f
                for m in init_state.mods
                if m.fractured and m.mod_id not in all_atom_ids
                for f in m.families
            )
            | frozenset(f for m in extra_protected_mods for f in m.families)
            | init_state.extra_blocked_families
        )
        self.imp_prot_p = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.PREFIX
        )
        self.imp_prot_s = sum(
            1 for m in extra_protected_mods if not m.fractured and m.affix_side == AffixSide.SUFFIX
        )
        self.imp_min_lvl = min((m.required_level for m in extra_protected_mods), default=999)
        self.imp_penalty_ex = float(extra_protected_penalty_ex)

        base_no = {t for t in base.tags if t.startswith("no_")}
        for m in init_state.mods:
            if m.fractured and m.mod_id not in all_atom_ids:
                base_no.update(t for t in m.adds_tags if t.startswith("no_"))
        self.base_no_tags: tuple[str, ...] = tuple(sorted(base_no))

        # Track exact blocked_mask on want atoms always, and on flex atoms when total <= 4
        normal_mods = engine.get_mod_tiers(base.poe2db_slug, "normal")
        has_blk = [False] * self.k
        for i, sp in enumerate(self.atom_specs):
            for m in normal_mods:
                if (
                    m.required_level <= ilvl
                    and m.weight > 0
                    and m.family_id == sp.family_id
                    and m.mod_id not in sp.matching_mod_ids
                ):
                    has_blk[i] = True
                    break
        if self.k <= 4:
            self.track_blocked_mask = sum((1 << i) for i in range(self.k) if has_blk[i])
        else:
            self.track_blocked_mask = sum((1 << i) for i in self.want_indices if has_blk[i])

        self._no_tags_cache: dict[int, tuple[str, ...]] = {}
        self._pool_cache: dict[tuple[Any, ...], _HyperPoolBucket] = {}
        self._base_pool_cache: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        self._single_draw_cache: dict[tuple[Any, ...], list[tuple[HyperState, float]]] = {}
        self._single_draw_core_cache: dict[
            tuple[Any, ...],
            list[tuple[int, int, int, int, int, int, bool, int, bool, float]],
        ] = {}
        self._alchemy_cache: dict[AffixSide | None, list[tuple[HyperState, float]]] = {}
        self._unveil_cache: dict[
            tuple[Any, ...],
            tuple[float, list[tuple[int, float]], list[tuple[int, float]], float, float],
        ] = {}

        # Precomputed bitmask LUTs for O(1) inner-loop lookups
        self._use_lut: bool = self.k <= 12
        if self._use_lut:
            n_masks = 1 << self.k
            is_goal_l: list[bool] = [False] * n_masks
            active_l: list[int] = [0] * n_masks
            need_p_l: list[bool] = [False] * n_masks
            need_s_l: list[bool] = [False] * n_masks
            prog_l: list[int] = [0] * n_masks
            mp_l: list[int] = [0] * n_masks
            ms_l: list[int] = [0] * n_masks
            mp_idxs_l: list[tuple[int, ...]] = [()] * n_masks
            ms_idxs_l: list[tuple[int, ...]] = [()] * n_masks
            min_lvl_l: list[int] = [999] * n_masks
            has_imp = self.imp_prot_p + self.imp_prot_s > 0
            imp_lvl = self.imp_min_lvl
            for m in range(n_masks):
                # Side counts, index tuples & min level
                pi_list: list[int] = []
                si_list: list[int] = []
                ml = imp_lvl if has_imp else 999
                for i in range(self.k):
                    if m & (1 << i):
                        if self.spec_is_prefix[i]:
                            pi_list.append(i)
                        else:
                            si_list.append(i)
                        rl = self.spec_hit_req_lvls[i]
                        if rl < ml:
                            ml = rl
                mp_l[m] = len(pi_list)
                ms_l[m] = len(si_list)
                mp_idxs_l[m] = tuple(pi_list)
                ms_idxs_l[m] = tuple(si_list)
                min_lvl_l[m] = ml

                # Goal / progress / active target mask
                ok = (m & self.want_mask) == self.want_mask
                act_m = self.want_mask & ~m
                score = (m & self.want_mask).bit_count()
                for grp in self.flex_groups:
                    cnt = (m & grp.atom_mask).bit_count()
                    if cnt < grp.required_count:
                        ok = False
                        act_m |= grp.atom_mask & ~m
                        score += cnt
                    else:
                        score += grp.required_count
                is_goal_l[m] = ok
                active_l[m] = act_m
                prog_l[m] = score
                need_p_l[m] = any(
                    (act_m & (1 << i)) and self.spec_is_prefix[i] for i in range(self.k)
                )
                need_s_l[m] = any(
                    (act_m & (1 << i)) and not self.spec_is_prefix[i] for i in range(self.k)
                )
            self._is_goal_lut: tuple[bool, ...] = tuple(is_goal_l)
            self._active_mask_lut: tuple[int, ...] = tuple(active_l)
            self._need_p_lut: tuple[bool, ...] = tuple(need_p_l)
            self._need_s_lut: tuple[bool, ...] = tuple(need_s_l)
            self._goal_progress_lut: tuple[int, ...] = tuple(prog_l)
            self._mask_p_cnt: tuple[int, ...] = tuple(mp_l)
            self._mask_s_cnt: tuple[int, ...] = tuple(ms_l)
            self._mask_p_idxs: tuple[tuple[int, ...], ...] = tuple(mp_idxs_l)
            self._mask_s_idxs: tuple[tuple[int, ...], ...] = tuple(ms_idxs_l)
            self._min_lvl_lut: tuple[int, ...] = tuple(min_lvl_l)
        else:
            self._is_goal_lut = ()
            self._active_mask_lut = ()
            self._need_p_lut = ()
            self._need_s_lut = ()
            self._goal_progress_lut = ()
            self._mask_p_cnt = ()
            self._mask_s_cnt = ()
            self._mask_p_idxs = ()
            self._mask_s_idxs = ()
            self._min_lvl_lut = ()

        self.actions: list[MdpAction] = self._compile_actions()
        self._actions_normal = [
            a for a in self.actions if a.kind in (OperatorKind.TRANSMUTE, OperatorKind.ALCHEMY)
        ]
        self._actions_magic = [
            a
            for a in self.actions
            if a.kind
            in (
                OperatorKind.AUGMENT,
                OperatorKind.REGAL,
                OperatorKind.REGULAR_ESSENCE,
                OperatorKind.ALCHEMY,
            )
            or (a.kind == OperatorKind.ANNUL and not a.has_light and a.side_con is None)
        ]
        self._actions_rare_exalt = [a for a in self.actions if a.kind == OperatorKind.EXALT]
        self._actions_rare_chaos = [a for a in self.actions if a.kind == OperatorKind.CHAOS]
        self._actions_rare_annul = [a for a in self.actions if a.kind == OperatorKind.ANNUL]
        self._actions_rare_perf = [
            a for a in self.actions if a.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        ]
        self._actions_rare_frac = [a for a in self.actions if a.kind == OperatorKind.FRACTURE]
        self._actions_rare_bone = [
            a for a in self.actions if a.kind == OperatorKind.DESECRATION_BONE
        ]
        self._chaos_floors: tuple[int, ...] = tuple(
            sorted({a.floor for a in self._actions_rare_chaos})
        )
        self._chaos_floor_to_idx: dict[int, int] = {
            fl: idx for idx, fl in enumerate(self._chaos_floors)
        }
        self._chaos_add_outs: list[list[tuple[tuple[int, float], ...] | None]] = []
        self._pi_layout_cache: dict[tuple[int, int, int | None], Any] = {}
        self._native_hg_cache: dict[tuple[int, int, int | None], Any] = {}
        # Exact symmetry quotient classes across flex atoms with identical transition distributions
        self._sym_classes: tuple[tuple[int, ...], ...] = self._detect_symmetry_classes()
        self._canon_cache: dict[tuple[int, ...], tuple[int, int, int, int]] = {}

    def _detect_symmetry_classes(self) -> tuple[tuple[int, ...], ...]:
        """Group probabilistically isomorphic non-want flex atoms for lossless state compression."""
        if not self.flex_groups:
            return ()
        # Compute per-atom signature across normal pool floors & compiled essence/bone actions
        floors = sorted({1, *(a.floor for a in self.actions)})
        normal_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "normal")
        desec_mods = self.engine.get_mod_tiers(self.base.poe2db_slug, "desecrated")

        # Map atom_idx -> sorted tuple of forced essence (kind, cost_ex)
        ess_sig: dict[int, list[tuple[str, float]]] = {i: [] for i in range(self.k)}
        for a in self.actions:
            if a.forced_target_idx is not None:
                ess_sig[a.forced_target_idx].append((a.kind.value, round(a.cost_ex, 4)))

        # Map atom_idx -> which flex groups contain it
        grp_sig: dict[int, tuple[int, ...]] = {
            i: tuple(gi for gi, g in enumerate(self.flex_groups) if i in g.atom_indices)
            for i in range(self.k)
        }

        sig_buckets: dict[tuple[Any, ...], list[int]] = {}
        for i in range(self.k):
            if self.want_mask & (1 << i):
                continue  # Never merge conjunctive want atoms
            if not grp_sig[i]:
                continue
            sp = self.atom_specs[i]
            # Per-floor exact hit weight and block weight
            floor_weights: list[tuple[int, int, int]] = []
            for fl in floors:
                fam_mods = [
                    m
                    for m in normal_mods
                    if m.family_id == sp.family_id
                    and m.required_level <= self.ilvl
                    and m.weight > 0
                ]
                fmax = max((m.required_level for m in fam_mods), default=0)
                if fl > 1:
                    elig = [
                        m
                        for m in fam_mods
                        if (m.required_level >= fl if fmax >= fl else m.required_level == fmax)
                    ]
                else:
                    elig = fam_mods
                hw = sum(m.weight for m in elig if m.mod_id in sp.matching_mod_ids)
                bw = sum(m.weight for m in elig if m.mod_id not in sp.matching_mod_ids)
                floor_weights.append((fl, hw, bw))

            desec_hw = sum(
                m.weight
                for m in desec_mods
                if m.required_level <= self.ilvl and m.mod_id in sp.matching_mod_ids
            )
            desec_boss = tuple(
                sorted(
                    {
                        m.boss_tag or ""
                        for m in desec_mods
                        if m.required_level <= self.ilvl and m.mod_id in sp.matching_mod_ids
                    }
                )
            )
            sig = (
                sp.affix_side.value,
                grp_sig[i],
                tuple(floor_weights),
                self.spec_hit_req_lvls[i],
                self.spec_adds_no_tags[i],
                bool(self.track_blocked_mask & (1 << i)),
                tuple(sorted(ess_sig[i])),
                desec_hw,
                desec_boss,
            )
            sig_buckets.setdefault(sig, []).append(i)

        return tuple(tuple(idxs) for idxs in sig_buckets.values() if len(idxs) >= 2)

    def _validate_slot_feasibility(self) -> None:
        want_p = sum(
            1 for i in self.want_indices if self.atom_specs[i].affix_side == AffixSide.PREFIX
        )
        want_s = sum(
            1 for i in self.want_indices if self.atom_specs[i].affix_side == AffixSide.SUFFIX
        )
        if want_p > self.max_p or want_s > self.max_s:
            raise ValueError(
                f"Conjunctive targets require {want_p}P/{want_s}S, exceeding {self.base.name} "
                f"limits ({self.max_p}P/{self.max_s}S)."
            )
        min_extra_p = 0
        min_extra_s = 0
        for grp in self.flex_groups:
            non_want = [i for i in grp.atom_indices if not (self.want_mask & (1 << i))]
            already_w = len(grp.atom_indices) - len(non_want)
            rem_req = max(0, grp.required_count - already_w)
            n_p = sum(1 for i in non_want if self.atom_specs[i].affix_side == AffixSide.PREFIX)
            n_s = sum(1 for i in non_want if self.atom_specs[i].affix_side == AffixSide.SUFFIX)
            min_extra_p += max(0, rem_req - n_s)
            min_extra_s += max(0, rem_req - n_p)
        if want_p + min_extra_p > self.max_p or want_s + min_extra_s > self.max_s:
            raise ValueError(
                f"Targets + flex groups require at least {want_p + min_extra_p}P/"
                f"{want_s + min_extra_s}S, exceeding {self.base.name} limits "
                f"({self.max_p}P/{self.max_s}S)."
            )

    def is_goal(self, hit_mask: int) -> bool:
        if self._use_lut:
            return self._is_goal_lut[hit_mask]
        if (hit_mask & self.want_mask) != self.want_mask:
            return False
        for grp in self.flex_groups:
            if (hit_mask & grp.atom_mask).bit_count() < grp.required_count:
                return False
        return True

    def _goal_progress_score(self, hit_mask: int) -> int:
        if self._use_lut:
            return self._goal_progress_lut[hit_mask]
        score = (hit_mask & self.want_mask).bit_count()
        for grp in self.flex_groups:
            score += min(grp.required_count, (hit_mask & grp.atom_mask).bit_count())
        return score

    def _total_required_hits(self) -> int:
        return len(self.want_indices) + sum(g.required_count for g in self.flex_groups)

    def _active_target_mask(self, hit_mask: int) -> int:
        """Bitmask of atoms that still contribute to reaching the goal from `hit_mask`."""
        if self._use_lut:
            return self._active_mask_lut[hit_mask]
        active = self.want_mask & ~hit_mask
        for grp in self.flex_groups:
            if (hit_mask & grp.atom_mask).bit_count() < grp.required_count:
                active |= grp.atom_mask & ~hit_mask
        return active

    def _canonicalize_masks(
        self, hit_mask: int, blocked_mask: int, locked_hit_mask: int, desec: int = 0
    ) -> tuple[int, int, int, int]:
        """Clear irrelevant blocked bits and apply exact symmetry quotient over flex classes."""
        if not self._sym_classes:
            active = (
                self._active_mask_lut[hit_mask]
                if self._use_lut
                else self._active_target_mask(hit_mask)
            )
            return (
                hit_mask,
                blocked_mask & active & self.track_blocked_mask & ~hit_mask,
                locked_hit_mask & hit_mask,
                desec,
            )
        ckey = (hit_mask, blocked_mask, locked_hit_mask, desec)
        cached = self._canon_cache.get(ckey)
        if cached is not None:
            return cached
        active = (
            self._active_mask_lut[hit_mask] if self._use_lut else self._active_target_mask(hit_mask)
        )
        clean_blk = blocked_mask & active & self.track_blocked_mask & ~hit_mask
        clean_lock = locked_hit_mask & hit_mask
        h_out = hit_mask
        b_out = clean_blk
        l_out = clean_lock
        # Pack locks first, then the Desecrated hit, then ordinary hits.
        # Ordinary draws therefore never move an existing Desecrated hit.
        for cls_idxs in self._sym_classes:
            n_lock = 0
            n_hit = 0
            n_blk = 0
            for idx in cls_idxs:
                bit = 1 << idx
                if l_out & bit:
                    n_lock += 1
                elif h_out & bit:
                    n_hit += 1
                elif b_out & bit:
                    n_blk += 1
                h_out &= ~bit
                b_out &= ~bit
                l_out &= ~bit
            pos = 0
            for _ in range(n_lock):
                bit = 1 << cls_idxs[pos]
                h_out |= bit
                l_out |= bit
                pos += 1
            if desec - _DESEC_TARGET in cls_idxs:
                desec = _DESEC_TARGET + cls_idxs[pos]
            for _ in range(n_hit):
                bit = 1 << cls_idxs[pos]
                h_out |= bit
                pos += 1
            for _ in range(n_blk):
                bit = 1 << cls_idxs[pos]
                b_out |= bit
                pos += 1
        res = (h_out, b_out, l_out, desec)
        self._canon_cache[ckey] = res
        return res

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

    def _mask_side_counts(self, hit_mask: int, blocked_mask: int) -> tuple[int, int, int, int]:
        if self._use_lut:
            blk_only = blocked_mask & ~hit_mask
            return (
                self._mask_p_cnt[hit_mask],
                self._mask_s_cnt[hit_mask],
                self._mask_p_cnt[blk_only],
                self._mask_s_cnt[blk_only],
            )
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

    def _min_hit_req_lvl(self, hit_mask: int, locked_hit_mask: int) -> int:
        if self._use_lut:
            return self._min_lvl_lut[hit_mask & ~locked_hit_mask]
        lvls = [
            self.spec_hit_req_lvls[i]
            for i in range(self.k)
            if (hit_mask & (1 << i)) and not (locked_hit_mask & (1 << i))
        ]
        if self.imp_prot_p + self.imp_prot_s > 0:
            lvls.append(self.imp_min_lvl)
        return min(lvls) if lvls else 999

    def _canonicalize_whittle(
        self,
        rarity_int: int,
        hit_mask: int,
        blocked_mask: int,
        p_cnt: int,
        s_cnt: int,
        has_fractured: bool,
        locked_hit_mask: int,
        can_whittle: bool,
    ) -> bool:
        if rarity_int != 2 or not can_whittle:
            return False
        unfrac_hits = (hit_mask & ~locked_hit_mask).bit_count() + self.imp_prot_p + self.imp_prot_s
        if unfrac_hits <= 0:
            return False
        if self._use_lut:
            hit_p = self._mask_p_cnt[hit_mask]
            hit_s = self._mask_s_cnt[hit_mask]
        else:
            hit_p, hit_s, _, _ = self._mask_side_counts(hit_mask, blocked_mask)
        rem_nonhits = (p_cnt - hit_p - self.imp_prot_p - self.fixed_frac_junk_p) + (
            s_cnt - hit_s - self.imp_prot_s - self.fixed_frac_junk_s
        )
        if (
            has_fractured
            and locked_hit_mask == 0
            and self.fixed_frac_junk_p + self.fixed_frac_junk_s == 0
        ):
            rem_nonhits -= 1
        return rem_nonhits > 0

    def abstract_state(self, state: CraftingState) -> HyperState:
        hit_mask = 0
        blocked_mask = 0
        locked_hit_mask = 0
        desec_mod = next((m for m in state.mods if m.is_desecrated), None)
        desec_flag = 0
        if desec_mod:
            desec_flag = 1 if desec_mod.affix_side == AffixSide.PREFIX else 2
        for i, sp in enumerate(self.atom_specs):
            if sp.is_satisfied_by(state):
                hit_mask |= 1 << i
                if desec_mod and desec_mod.mod_id in sp.matching_mod_ids:
                    desec_flag = _DESEC_TARGET + i
                if any(m.fractured and m.mod_id in sp.matching_mod_ids for m in state.mods):
                    locked_hit_mask |= 1 << i
            elif (self.track_blocked_mask & (1 << i)) and sp.is_family_blocked_by_junk(state):
                blocked_mask |= 1 << i

        hit_mask, blocked_mask, locked_hit_mask, desec_flag = self._canonicalize_masks(
            hit_mask, blocked_mask, locked_hit_mask, desec_flag
        )

        # Highest-value active jackpot mod on item (jackpots are sorted desc by resale_ex)
        jp_idx = -1
        for j, jp in enumerate(self.jackpots):
            if jp.spec.is_satisfied_by(state):
                jp_idx = j
                break

        all_hit_ids = {mid for sp in self.atom_specs for mid in sp.matching_mod_ids}
        rarity_int = _RARITY_TO_INT.get(state.rarity, 2)
        min_junk_lvl = min(
            (
                m.required_level
                for m in state.mods
                if not m.fractured
                and m.mod_id not in all_hit_ids
                and (
                    self.imp_prot_p + self.imp_prot_s == 0
                    or not (m.display_tier <= 3 or m.is_desecrated)
                )
            ),
            default=999,
        )
        min_hit_lvl = min(
            (
                m.required_level
                for m in state.mods
                if not m.fractured
                and (
                    m.mod_id in all_hit_ids
                    or (
                        self.imp_prot_p + self.imp_prot_s > 0
                        and (m.display_tier <= 3 or m.is_desecrated)
                    )
                )
            ),
            default=999,
        )
        can_whittle = self._canonicalize_whittle(
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            state.has_fractured,
            locked_hit_mask,
            rarity_int == 2 and min_junk_lvl < min_hit_lvl and min_hit_lvl < 999,
        )
        return (
            rarity_int,
            hit_mask,
            blocked_mask,
            state.prefix_count,
            state.suffix_count,
            desec_flag,
            jp_idx,
            state.has_fractured,
            locked_hit_mask,
            can_whittle,
        )


    def build_graph(
        self,
        *,
        include_normal_anchor: bool = False,
        max_states: int = 8000,
        allow_fracture: bool = True,
    ) -> tuple[
        list[HyperState | None],
        dict[HyperState, int],
        list[list[_HyperTransition]],
        int | None,
        int,
    ]:
        """Build the reachable compressed hypergraph over `(states, transitions)`."""
        states: list[HyperState | None] = [None]  # index 0 = _TERM_ID
        state_to_id: dict[HyperState, int] = {}
        transitions: list[list[_HyperTransition]] = [[]]
        queue: deque[int] = deque()
        fracture_frontier: list[int] = []

        use_lut = self._use_lut
        is_goal_lut = self._is_goal_lut
        can_restart = self.can_restart
        brick_restart_id: int | None = None
        init_abs = self.abstract_state(self.init_state)

        def _intern(st: HyperState) -> int:
            hm = st[1]
            if is_goal_lut[hm] if use_lut else self.is_goal(hm):
                return _TERM_ID
            sid = state_to_id.get(st)
            if sid is not None:
                return sid
            if len(states) >= max_states:
                return -1
            sid = len(states)
            states.append(st)
            state_to_id[st] = sid
            transitions.append([])
            queue.append(sid)
            return sid

        def _intern_or_brick(st: HyperState) -> int:
            nonlocal brick_restart_id
            hm = st[1]
            if is_goal_lut[hm] if use_lut else self.is_goal(hm):
                return _TERM_ID
            if can_restart and st[7] and st[8] == 0 and st != init_abs:
                if brick_restart_id is None:
                    if len(states) >= max_states:
                        return -1
                    brick_restart_id = len(states)
                    states.append(st)
                    state_to_id[st] = brick_restart_id
                    transitions.append([])
                return brick_restart_id
            sid = state_to_id.get(st)
            if sid is not None:
                return sid
            if len(states) >= max_states:
                return -1
            sid = len(states)
            states.append(st)
            state_to_id[st] = sid
            transitions.append([])
            queue.append(sid)
            return sid

        normal_abs: HyperState = (0, 0, 0, 0, 0, 0, -1, False, 0, False)

        normal_id: int | None = None
        if can_restart or include_normal_anchor or init_abs[0] == 0:
            normal_id = _intern(normal_abs)
        init_id = _intern(init_abs)

        min_trans = min((a.cost_ex for a in self._actions_normal), default=1.0)
        min_fresh_rare_cost = self.base_cost_ex + min_trans + 3.0

        # Factored Chaos tables: intermediate removal states -> per-floor single-draw outcomes
        n_chaos_floors = len(self._chaos_floors)
        chaos_floors = self._chaos_floors
        chaos_floor_to_idx = self._chaos_floor_to_idx
        rem_state_to_id: dict[HyperState, int] = {}
        rem_states: list[HyperState] = []
        # Sentinel: False = not yet computed, None = overflowed max_states, tuple = computed
        chaos_add_raw: list[list[Any]] = [[] for _ in range(n_chaos_floors)]

        def _get_rem_id(st_rem: HyperState) -> int:
            rid = rem_state_to_id.get(st_rem)
            if rid is None:
                rid = len(rem_states)
                rem_states.append(st_rem)
                rem_state_to_id[st_rem] = rid
                for f_list in chaos_add_raw:
                    f_list.append(False)
            return rid

        def _ensure_chaos_add(f_idx: int, rid: int) -> tuple[tuple[int, float], ...] | None:
            cached = chaos_add_raw[f_idx][rid]
            if cached is not False:
                return cached
            st_rem = rem_states[rid]
            desec_r = st_rem[5]
            core = self._single_draw_core(
                st_rem[1],
                st_rem[2],
                st_rem[3],
                st_rem[4],
                st_rem[6],
                st_rem[7],
                st_rem[8],
                st_rem[9],
                next_rarity_int=2,
                side_con=None,
                floor=chaos_floors[f_idx],
                use_catalyst=False,
            )
            if not core:
                nid = _intern_or_brick(st_rem)
                res = None if nid < 0 else ((nid, 1.0),)
            else:
                acc_c: dict[int, float] = {}
                overflow = False
                for r, hm, bm, np, ns, njp, hf, nl, ncw, pr in core:
                    if use_lut and is_goal_lut[hm]:
                        acc_c[0] = acc_c.get(0, 0.0) + pr
                        continue
                    nid = _intern_or_brick((r, hm, bm, np, ns, desec_r, njp, hf, nl, ncw))
                    if nid < 0:
                        overflow = True
                        break
                    acc_c[nid] = acc_c.get(nid, 0.0) + pr
                res = None if (overflow or not acc_c) else tuple(acc_c.items())
            chaos_add_raw[f_idx][rid] = res
            return res

        need_p_lut = self._need_p_lut
        need_s_lut = self._need_s_lut
        active_mask_lut = self._active_mask_lut

        def _add_direct_core(
            st_cur: HyperState,
            st_trs_out: list[_HyperTransition],
            act: MdpAction,
            next_rarity_int: int,
            side_con: AffixSide | None,
            use_cat: bool = False,
        ) -> None:
            core = self._single_draw_core(
                st_cur[1],
                st_cur[2],
                st_cur[3],
                st_cur[4],
                st_cur[6],
                st_cur[7],
                st_cur[8],
                st_cur[9],
                next_rarity_int=next_rarity_int,
                side_con=side_con,
                floor=act.floor,
                use_catalyst=use_cat,
            )
            if not core:
                return
            desec_c = st_cur[5]
            acc_ids: dict[int, float] = {}
            for r, hm, bm, np, ns, njp, hf, nl, ncw, pr in core:
                if use_lut and is_goal_lut[hm]:
                    acc_ids[0] = acc_ids.get(0, 0.0) + pr
                    continue
                nid = _intern_or_brick((r, hm, bm, np, ns, desec_c, njp, hf, nl, ncw))
                if nid < 0:
                    return
                acc_ids[nid] = acc_ids.get(nid, 0.0) + pr
            if acc_ids:
                st_trs_out.append(
                    _HyperTransition(
                        action_idx=act.action_idx,
                        cost_ex=act.cost_ex,
                        outcomes=tuple(acc_ids.items()),
                        extra_penalty_ex=0.0,
                        collateral_brick_prob=0.0,
                    )
                )

        def _add_general_action(
            st_cur: HyperState,
            st_trs_out: list[_HyperTransition],
            rem_cache_cur: dict[
                tuple[AffixSide | None, bool, bool],
                tuple[list[tuple[HyperState, float]], float, float],
            ],
            act: MdpAction,
        ) -> None:
            expanded = self._expand_action(st_cur, act, rem_cache_cur)
            if expanded is None:
                return
            raw_outcomes, extra_pen, collat = expanded
            if not raw_outcomes:
                return
            acc_ids: dict[int, float] = {}
            for nxt_st, prob in raw_outcomes:
                if prob <= 0.0:
                    continue
                nid = _intern_or_brick(nxt_st)
                if nid < 0:
                    return
                acc_ids[nid] = acc_ids.get(nid, 0.0) + prob
            if acc_ids:
                st_trs_out.append(
                    _HyperTransition(
                        action_idx=act.action_idx,
                        cost_ex=act.cost_ex,
                        outcomes=tuple(acc_ids.items()),
                        extra_penalty_ex=extra_pen,
                        collateral_brick_prob=collat,
                    )
                )

        while queue:
            sid = queue.popleft()
            st = states[sid]
            assert st is not None
            (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt,
                s_cnt,
                desec,
                jp_idx,
                has_frac,
                locked_mask,
                can_w,
            ) = st
            is_init_node = sid == init_id

            # If a zero-hit non-init restartable state is already blocked/dead, leave only restart
            if not is_init_node and self._is_dead_on_zero_hits(st):
                continue

            # Exact jackpot decision-node compression
            if can_restart and jp_idx >= 0 and not is_init_node:
                if hit_mask != 0:
                    cont_st: HyperState = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt,
                        desec,
                        -1,
                        has_frac,
                        locked_mask,
                        can_w,
                    )
                    cont_id = _intern(cont_st)
                    if cont_id >= 0:
                        transitions[sid] = [
                            _HyperTransition(
                                action_idx=-1,  # 0-cost continue decision (forfeit jackpot sale)
                                cost_ex=0.0,
                                outcomes=((cont_id, 1.0),),
                                extra_penalty_ex=0.0,
                                collateral_brick_prob=0.0,
                            )
                        ]
                continue

            if use_lut:
                active_mask = active_mask_lut[hit_mask]
                need_p = need_p_lut[hit_mask]
                need_s = need_s_lut[hit_mask]
            else:
                active_mask = self._active_target_mask(hit_mask)
                need_p = any(
                    (active_mask & (1 << i)) and self.spec_is_prefix[i] for i in range(self.k)
                )
                need_s = any(
                    (active_mask & (1 << i)) and not self.spec_is_prefix[i] for i in range(self.k)
                )
            zero_hit_restartable = can_restart and hit_mask == 0 and not is_init_node

            rem_cache: dict[
                tuple[AffixSide | None, bool, bool],
                tuple[list[tuple[HyperState, float]], float, float],
            ] = {}
            rem_id_cache: dict[
                tuple[AffixSide | None, bool],
                tuple[tuple[tuple[int, float], ...], float, float] | None,
            ] = {}
            st_trs: list[_HyperTransition] = []

            if rarity_int == 0:
                for a in self._actions_normal:
                    if a.kind == OperatorKind.TRANSMUTE:
                        _add_direct_core(st, st_trs, a, 1, None)
                    else:
                        _add_general_action(st, st_trs, rem_cache, a)
            elif rarity_int == 1:
                for a in self._actions_magic:
                    kind = a.kind
                    if kind == OperatorKind.ANNUL and not is_init_node and hit_mask == 0:
                        continue
                    if kind == OperatorKind.ALCHEMY and hit_mask != 0:
                        continue
                    if (
                        kind == OperatorKind.REGAL
                        and zero_hit_restartable
                        and a.cost_ex > min_fresh_rare_cost
                    ):
                        continue
                    if kind == OperatorKind.AUGMENT:
                        if p_cnt + s_cnt == 1:
                            _add_direct_core(st, st_trs, a, 1, None)
                    elif kind == OperatorKind.REGAL:
                        _add_direct_core(st, st_trs, a, 2, a.side_con)
                    else:
                        _add_general_action(st, st_trs, rem_cache, a)
            else:
                # Rare state actions: Exalt (skip when full; skip side-omen when 1 side full)
                has_open_p = p_cnt < self.max_p
                has_open_s = s_cnt < self.max_s
                if has_open_p or has_open_s:
                    both_open = has_open_p and has_open_s
                    open_total = (self.max_p - p_cnt) + (self.max_s - s_cnt)
                    for a in self._actions_rare_exalt:
                        if not is_init_node:
                            if a.side_con is not None:
                                if not both_open:
                                    continue
                                if a.side_con == AffixSide.PREFIX and not need_p:
                                    continue
                                if a.side_con == AffixSide.SUFFIX and not need_s:
                                    continue
                            if a.has_greater_exalt and open_total <= 1:
                                continue
                            if zero_hit_restartable and a.cost_ex > min_fresh_rare_cost:
                                continue
                        if a.has_greater_exalt:
                            _add_general_action(st, st_trs, rem_cache, a)
                        else:
                            _add_direct_core(st, st_trs, a, 2, a.side_con, a.has_catalysing)

                # Chaos (factored!), Annul, Perfect Essence, Fracture
                if is_init_node or not zero_hit_restartable:
                    both_sides_present = p_cnt > 0 and s_cnt > 0
                    for a in self._actions_rare_chaos:
                        if a.has_whittling and not can_w:
                            continue
                        if not is_init_node:
                            if a.side_con is not None and not both_sides_present:
                                continue
                            if hit_mask == 0 and a.cost_ex > min_fresh_rare_cost * 2:
                                continue
                        ckey_r = (a.side_con, a.has_whittling)
                        cached_rem = rem_id_cache.get(ckey_r)
                        if cached_rem is None and ckey_r not in rem_id_cache:
                            rkey = (a.side_con, a.has_whittling, False)
                            if rkey in rem_cache:
                                rem_out, pen, col = rem_cache[rkey]
                            else:
                                rem_out, pen, col = self._removal_dist(
                                    st,
                                    side_con=a.side_con,
                                    has_whittling=a.has_whittling,
                                    has_light=False,
                                )
                                rem_cache[rkey] = (rem_out, pen, col)
                            if not rem_out:
                                rem_id_cache[ckey_r] = None
                                cached_rem = None
                            else:
                                rids_tup = tuple(
                                    (_get_rem_id(st_r), p_r) for st_r, p_r in rem_out if p_r > 0.0
                                )
                                cached_rem = (rids_tup, pen, col) if rids_tup else None
                                rem_id_cache[ckey_r] = cached_rem
                        if cached_rem is None:
                            continue
                        rids_tup, pen, col = cached_rem
                        f_idx = chaos_floor_to_idx[a.floor]
                        overflow_c = False
                        for rid, _ in rids_tup:
                            if _ensure_chaos_add(f_idx, rid) is None:
                                overflow_c = True
                                break
                        if overflow_c:
                            continue
                        st_trs.append(
                            _HyperTransition(
                                action_idx=a.action_idx,
                                cost_ex=a.cost_ex,
                                outcomes=(),
                                extra_penalty_ex=pen,
                                collateral_brick_prob=col,
                                chaos_floor_idx=f_idx,
                                chaos_rem_outcomes=rids_tup,
                            )
                        )

                    for a in self._actions_rare_annul:
                        if a.has_light and not desec:
                            continue
                        if not is_init_node and a.side_con is not None and not both_sides_present:
                            continue
                        rkey = (a.side_con, False, a.has_light)
                        if rkey in rem_cache:
                            rem_out, pen, col = rem_cache[rkey]
                        else:
                            rem_out, pen, col = self._removal_dist(
                                st,
                                side_con=a.side_con,
                                has_whittling=False,
                                has_light=a.has_light,
                            )
                            rem_cache[rkey] = (rem_out, pen, col)
                        if not rem_out:
                            continue
                        acc_ids: dict[int, float] = {}
                        overflow_a = False
                        for nxt_st, prob in rem_out:
                            if prob <= 0.0:
                                continue
                            nid = _intern_or_brick(nxt_st)
                            if nid < 0:
                                overflow_a = True
                                break
                            acc_ids[nid] = acc_ids.get(nid, 0.0) + prob
                        if not overflow_a and acc_ids:
                            st_trs.append(
                                _HyperTransition(
                                    action_idx=a.action_idx,
                                    cost_ex=a.cost_ex,
                                    outcomes=tuple(acc_ids.items()),
                                    extra_penalty_ex=pen,
                                    collateral_brick_prob=col,
                                )
                            )
                    for a in self._actions_rare_perf:
                        if a.forced_target_idx is not None and not (
                            active_mask & (1 << a.forced_target_idx)
                        ):
                            continue
                        _add_general_action(st, st_trs, rem_cache, a)
                    if not has_frac and hit_mask != 0:
                        if allow_fracture:
                            for a in self._actions_rare_frac:
                                _add_general_action(st, st_trs, rem_cache, a)
                        elif self._actions_rare_frac:
                            fracture_frontier.append(sid)

                if desec == 0 and not has_frac and (has_open_p or has_open_s):
                    both_open = has_open_p and has_open_s
                    for a in self._actions_rare_bone:
                        if not is_init_node:
                            if a.side_con is not None:
                                if not both_open:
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
                        _add_general_action(st, st_trs, rem_cache, a)

            transitions[sid] = st_trs

        # Finalize factored Chaos add table (replacing any uncomputed False with None)
        self._chaos_add_outs = [
            [None if entry is False else entry for entry in f_list] for f_list in chaos_add_raw
        ]
        self._fracture_frontier = fracture_frontier
        return states, state_to_id, transitions, normal_id, init_id

    def _may_fracture_improve(
        self,
        states: list[HyperState | None],
        values_net: list[float],
        r_val: float,
    ) -> bool:
        """Return True if Fracturing Orb could possibly improve ANY state over `values_net`.

        Uses a rigorous optimistic lower bound V_god[hit_mask] <= V*(st_f) on a tiny 2^k DAG,
        accounting for occupied-junk-family denominator shrinkage, jackpots, essences, bones,
        and Greater Exaltation. If False, excluding `has_frac=True` is 100% mathematically lossless.
        """
        frontier = getattr(self, "_fracture_frontier", None)
        if not frontier or not self._actions_rare_frac:
            return False
        if not self.can_restart or not math.isfinite(r_val):
            return True

        cheapest = min(self._actions_rare_frac, key=lambda a: a.cost_ex)
        min_frac_cost = cheapest.cost_ex
        rule = self.engine.kernel.operator_for(cheapest.lever).rule
        n_jp = self.n_jackpots
        max_eff_credit = min(max(self.jackpot_resales), 0.95 * r_val) if n_jp else 0.0
        min_sell_q = (r_val - max_eff_credit) if n_jp else r_val

        # Fast rejection if even with V*(st_f) = 0 no state beats values_net[s]
        cand_states: list[tuple[int, int, float, float]] = []
        for s in frontier:
            st = states[s]
            assert st is not None
            hm = st[1]
            eligible, tot_m = _fracture_pool(st, rule)
            if not eligible or tot_m < rule.min_mods:
                continue
            n_hits = eligible.bit_count()
            p_miss = (tot_m - n_hits) / tot_m
            if min_frac_cost + p_miss * r_val < values_net[s] - 1e-6:
                cand_states.append((s, hm, p_miss, n_hits / tot_m))
        if not cand_states:
            return False

        # Compute rigorous V_god[hit_mask] <= V*(st_f) bottom-up over reachable hit_masks
        if self.k > 10:
            return True

        # Precompute top-(max_side-1) non-target family weights for denominator shrinkage
        n_masks = 1 << self.k
        v_god: list[float] = [0.0] * n_masks
        masks_desc = sorted(range(n_masks), key=lambda m: -m.bit_count())

        # Collect distinct rare add/swap action categories to upper-bound single-step leave prob
        exalt_floors: dict[tuple[int, bool], float] = {}
        greater_exalt_floors: dict[tuple[int, bool], float] = {}
        for a in self._actions_rare_exalt:
            key_f = (a.floor, a.has_catalysing)
            d = greater_exalt_floors if a.has_greater_exalt else exalt_floors
            if key_f not in d or a.cost_ex < d[key_f]:
                d[key_f] = a.cost_ex
        for a in self._actions_rare_chaos:
            key_f = (a.floor, False)
            if key_f not in exalt_floors or a.cost_ex < exalt_floors[key_f]:
                exalt_floors[key_f] = a.cost_ex

        bone_specs: dict[tuple[str | None, int, bool], float] = {}
        for a in self._actions_rare_bone:
            key_b = (a.boss_con, a.floor, a.has_echoes)
            if key_b not in bone_specs or a.cost_ex < bone_specs[key_b]:
                bone_specs[key_b] = a.cost_ex

        perf_by_atom: dict[int, float] = {}
        for a in self._actions_rare_perf:
            ti = a.forced_target_idx
            if ti is not None and (ti not in perf_by_atom or a.cost_ex < perf_by_atom[ti]):
                perf_by_atom[ti] = a.cost_ex

        def _shrink_denom(elig: tuple[tuple[ModEntry, int], ...], max_junk_slots: int) -> int:
            if max_junk_slots <= 0:
                return 0
            fam_w: dict[str, int] = {}
            for m, w in elig:
                fam_w[m.family_id] = fam_w.get(m.family_id, 0) + w
            if len(fam_w) <= max_junk_slots:
                return sum(fam_w.values())
            top = sorted(fam_w.values(), reverse=True)[:max_junk_slots]
            return sum(top)

        for hm in masks_desc:
            if self.is_goal(hm):
                v_god[hm] = 0.0
                continue
            active = self._active_target_mask(hm)
            if active == 0:
                v_god[hm] = 0.0
                continue
            min_next_hit = min(v_god[hm | (1 << i)] for i in range(self.k) if active & (1 << i))
            v_after = min(min_next_hit, min_sell_q)
            best = min_sell_q

            # Perfect Essence / Alloy deterministic hits
            for ti, c_perf in perf_by_atom.items():
                if active & (1 << ti):
                    cand = c_perf + v_god[hm | (1 << ti)]
                    if cand < best:
                        best = cand

            no_tags = self._no_tags_for_hit_mask(hm)
            for (fl, use_cat), c_ex in exalt_floors.items():
                b = self._get_pool_bucket(
                    no_tags, hm, -1, source_pool="normal", floor=fl, use_catalyst=use_cat
                )
                hp = sum(
                    b.hit_w[i]
                    for i in range(self.k)
                    if (active & (1 << i)) and self.spec_is_prefix[i]
                )
                hs = sum(
                    b.hit_w[i]
                    for i in range(self.k)
                    if (active & (1 << i)) and not self.spec_is_prefix[i]
                )
                jpp = (
                    sum(b.jackpot_w[j] for j in range(n_jp) if self.jackpot_is_prefix[j])
                    if n_jp
                    else 0
                )
                jps = (
                    sum(b.jackpot_w[j] for j in range(n_jp) if not self.jackpot_is_prefix[j])
                    if n_jp
                    else 0
                )
                sh_p = _shrink_denom(b.elig_p, self.max_p - 1)
                sh_s = _shrink_denom(b.elig_s, self.max_s - 1)
                wp_min = max(hp + jpp, b.w_p - sh_p)
                ws_min = max(hs + jps, b.w_s - sh_s)
                p_leave_p = (hp + jpp) / wp_min if wp_min > 0 else 0.0
                p_leave_s = (hs + jps) / ws_min if ws_min > 0 else 0.0
                p_leave = min(1.0, max(p_leave_p, p_leave_s))
                if p_leave > 0.0:
                    cand = c_ex / p_leave + v_after
                    if cand < best:
                        best = cand
                c_ge = greater_exalt_floors.get((fl, use_cat))
                if c_ge is not None and p_leave > 0.0:
                    p_ge = min(1.0, 2.0 * p_leave)
                    cand_ge = c_ge / p_ge + v_after
                    if cand_ge < best:
                        best = cand_ge

            for (b_tag, fl, h_ech), c_bone in bone_specs.items():
                p_max_b = 0.0
                for op, os in ((True, False), (False, True)):
                    p_any, _, jp_ps, _, _ = self._desecrate_unveil_probs(
                        no_tags,
                        hm,
                        -1,
                        open_p=op,
                        open_s=os,
                        boss_tag=b_tag,
                        floor=fl,
                        has_echoes=h_ech,
                    )
                    p_tot = p_any + sum(pj for _, pj in jp_ps)
                    if p_tot > p_max_b:
                        p_max_b = p_tot
                p_bone_ub = min(1.0, 1.5 * p_max_b)
                if p_bone_ub > 0.0:
                    cand_b = c_bone / p_bone_ub + v_after
                    if cand_b < best:
                        best = cand_b

            v_god[hm] = best

        for s, hm, p_miss, p_hit in cand_states:
            st = states[s]
            assert st is not None
            v_hit_lb = min(v_god[hm], min_sell_q) if st[6] >= 0 else v_god[hm]
            q_lb = min_frac_cost + p_miss * r_val + p_hit * v_hit_lb
            if q_lb < values_net[s] - 1e-6:
                return True
        return False

