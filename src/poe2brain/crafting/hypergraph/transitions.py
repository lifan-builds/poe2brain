# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Pool bucket tables and exact single-step transition kernels for HypergraphSspSolver."""

from __future__ import annotations

from typing import Any

from poe2brain.crafting.hypergraph.models import (
    HyperState,
    _HyperPoolBucket,
    _HyperTransition,
)
from poe2brain.crafting.mdp_solver import MdpAction, compile_solver_actions
from poe2brain.crafting.mechanics import (
    forced_mod_is_fractured,
    fracture_excludes_desecrated,
    parse_currency_rule,
)
from poe2brain.crafting.pool import (
    AffixSide,
    ModEntry,
    OperatorKind,
    exact_three_choice_unveil_prob,
)


class _TransitionsMixin:
    """Pool-bucket compilation and exact transition-distribution methods."""

    def _compile_actions(self) -> list[MdpAction]:
        return compile_solver_actions(
            self, self.atom_specs, required_hits=self._total_required_hits()
        )

    def _get_base_pool_table(
        self,
        no_tags: tuple[str, ...],
        source_pool: str,
        boss_tag: str | None,
        floor: int,
        use_catalyst: bool,
    ) -> tuple[Any, ...]:
        """Pre-filter and pre-aggregate invariant pure-junk mods once per pool configuration."""
        bkey = (no_tags, source_pool, boss_tag, floor, use_catalyst)
        cached = self._base_pool_cache.get(bkey)
        if cached is not None:
            return cached

        fixed_extra = self.fixed_extra_fams
        eff_tags = set(self.base.tags)
        eff_tags.update(no_tags)
        eff_tags.add("default")

        pools_to_scan = (
            (source_pool,) if source_pool != "desecrated_combined" else ("normal", "desecrated")
        )
        all_track_fams: set[str] = set(self.spec_fams)
        all_track_fams.update(self.jackpot_fams)

        # First pass: collect tag/ilvl/fixed-blocked eligible mods and find any family_id
        # that touches a tracked target or jackpot family (including multi-family overlap).
        raw_all: list[tuple[ModEntry, int]] = []
        special_fids: set[str] = set(all_track_fams)
        get_tiers = self.engine.get_mod_tiers
        is_tag_ok = self.engine._is_tag_eligible
        slug = self.base.poe2db_slug
        ilvl = self.ilvl
        cat_tag = self.catalyst_tag
        qual = self.quality
        apply_cat = bool(use_catalyst and cat_tag and qual > 0)
        cat_mult = 1.0 + qual / 20.0 if apply_cat else 1.0

        for pname in pools_to_scan:
            is_desec = pname == "desecrated"
            for mod in get_tiers(slug, pname):
                if mod.affix_side not in (AffixSide.PREFIX, AffixSide.SUFFIX):
                    continue
                if mod.required_level > ilvl:
                    continue
                if boss_tag is not None and mod.boss_tag != boss_tag:
                    continue
                if fixed_extra and any(f in fixed_extra for f in mod.families):
                    continue
                if not is_tag_ok(mod, eff_tags):
                    continue
                w = 1000 if (boss_tag is not None and is_desec) else mod.weight
                if w <= 0:
                    continue
                if apply_cat and cat_tag in mod.mod_tags:
                    w = int(round(w * cat_mult))
                raw_all.append((mod, w))
                if any(f in all_track_fams for f in mod.families):
                    special_fids.add(mod.family_id)

        # Split into invariant pure-junk vs tracked-family special mods
        junk_raw: list[tuple[ModEntry, int]] = []
        special_raw: list[tuple[ModEntry, int]] = []
        for mod, w in raw_all:
            if mod.family_id in special_fids:
                special_raw.append((mod, w))
            else:
                junk_raw.append((mod, w))

        if floor > 1 and junk_raw:
            max_lvl_j: dict[str, int] = {}
            for mod, _ in junk_raw:
                prev = max_lvl_j.get(mod.family_id)
                if prev is None or mod.required_level > prev:
                    max_lvl_j[mod.family_id] = mod.required_level
            junk_elig: list[tuple[ModEntry, int]] = []
            for mod, w in junk_raw:
                fmax = max_lvl_j[mod.family_id]
                if fmax >= floor:
                    if mod.required_level >= floor:
                        junk_elig.append((mod, w))
                elif mod.required_level == fmax:
                    junk_elig.append((mod, w))
        else:
            junk_elig = junk_raw

        base_wp = 0
        base_ws = 0
        jp_lvl_map: dict[int, int] = {}
        js_lvl_map: dict[int, int] = {}
        jfam_p: dict[str, int] = {}
        jfam_s: dict[str, int] = {}
        base_elig_p: list[tuple[ModEntry, int]] = []
        base_elig_s: list[tuple[ModEntry, int]] = []
        for mod, w in junk_elig:
            if mod.affix_side == AffixSide.PREFIX:
                base_wp += w
                base_elig_p.append((mod, w))
                jp_lvl_map[mod.required_level] = jp_lvl_map.get(mod.required_level, 0) + w
                jfam_p[mod.family_id] = jfam_p.get(mod.family_id, 0) + w
            else:
                base_ws += w
                base_elig_s.append((mod, w))
                js_lvl_map[mod.required_level] = js_lvl_map.get(mod.required_level, 0) + w
                jfam_s[mod.family_id] = jfam_s.get(mod.family_id, 0) + w

        base_jp_lvls = tuple(sorted(jp_lvl_map.items()))
        base_js_lvls = tuple(sorted(js_lvl_map.items()))
        base_jfam_p_sq = sum(v * v for v in jfam_p.values())
        base_jfam_s_sq = sum(v * v for v in jfam_s.values())

        # Precompute bitmasks on special_raw so _get_pool_bucket never scans mod_tiers again
        spec_fam_to_bit = {f: (1 << i) for i, f in enumerate(self.spec_fams)}
        jp_fam_to_bit = {f: (1 << (self.k + j)) for j, f in enumerate(self.jackpot_fams)}
        spec_prepared: list[tuple[ModEntry, int, bool, int, int, int]] = []
        for mod, w in special_raw:
            is_p = mod.affix_side == AffixSide.PREFIX
            fam_mask = 0
            for f in mod.families:
                b = spec_fam_to_bit.get(f)
                if b is not None:
                    fam_mask |= b
                jb = jp_fam_to_bit.get(f)
                if jb is not None:
                    fam_mask |= jb
            hit_i = -1
            for i in range(self.k):
                if mod.mod_id in self.spec_ids[i]:
                    hit_i = i
                    break
            jp_j = -1
            for j in range(self.n_jackpots):
                if mod.mod_id in self.jackpot_ids[j]:
                    jp_j = j
                    break
            spec_prepared.append((mod, w, is_p, fam_mask, hit_i, jp_j))

        table = (
            base_wp,
            base_ws,
            jp_lvl_map,
            js_lvl_map,
            base_jp_lvls,
            base_js_lvls,
            jfam_p,
            jfam_s,
            base_jfam_p_sq,
            base_jfam_s_sq,
            tuple(base_elig_p),
            tuple(base_elig_s),
            tuple(spec_prepared),
        )
        self._base_pool_cache[bkey] = table
        return table

    def _get_pool_bucket(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        jp_idx: int,
        *,
        source_pool: str = "normal",
        boss_tag: str | None = None,
        floor: int = 1,
        use_catalyst: bool = False,
    ) -> _HyperPoolBucket:
        key = (no_tags, occ_mask, jp_idx, source_pool, boss_tag, floor, use_catalyst)
        cached = self._pool_cache.get(key)
        if cached is not None:
            return cached

        (
            base_wp,
            base_ws,
            base_jp_lvl_map,
            base_js_lvl_map,
            base_jp_lvls,
            base_js_lvls,
            base_jfam_p,
            base_jfam_s,
            base_jfam_p_sq,
            base_jfam_s_sq,
            base_elig_p,
            base_elig_s,
            spec_prepared,
        ) = self._get_base_pool_table(no_tags, source_pool, boss_tag, floor, use_catalyst)

        blocked_mask = occ_mask | ((1 << (self.k + jp_idx)) if jp_idx >= 0 else 0)
        if blocked_mask:
            spec_unblocked = [
                item for item in spec_prepared if (item[3] & blocked_mask) == 0
            ]
        else:
            spec_unblocked = list(spec_prepared)

        if floor > 1 and spec_unblocked:
            max_lvl_s: dict[str, int] = {}
            for mod, _, _, _, _, _ in spec_unblocked:
                prev = max_lvl_s.get(mod.family_id)
                if prev is None or mod.required_level > prev:
                    max_lvl_s[mod.family_id] = mod.required_level
            spec_elig: list[tuple[ModEntry, int, bool, int, int, int]] = []
            for item in spec_unblocked:
                mod = item[0]
                fmax = max_lvl_s[mod.family_id]
                if fmax >= floor:
                    if mod.required_level >= floor:
                        spec_elig.append(item)
                elif mod.required_level == fmax:
                    spec_elig.append(item)
        else:
            spec_elig = spec_unblocked

        hit_w = [0] * self.k
        blk_w = [0] * self.k
        jp_w = [0] * self.n_jackpots
        w_p = base_wp
        w_s = base_ws
        junk_p = base_wp
        junk_s = base_ws
        extra_jp_lvls: dict[int, int] | None = None
        extra_js_lvls: dict[int, int] | None = None
        extra_jfam_p: dict[str, int] | None = None
        extra_jfam_s: dict[str, int] | None = None

        need_elig = source_pool != "normal" or (occ_mask == 0 and jp_idx == -1)
        spec_elig_p: list[tuple[ModEntry, int]] = []
        spec_elig_s: list[tuple[ModEntry, int]] = []

        open_fam_to_idx: dict[str, int] = {}
        for i in range(self.k):
            if not (occ_mask & (1 << i)):
                open_fam_to_idx[self.spec_fams[i]] = i

        for mod, w, is_p, _fm, hit_i, jp_j in spec_elig:
            if is_p:
                w_p += w
                if need_elig:
                    spec_elig_p.append((mod, w))
            else:
                w_s += w
                if need_elig:
                    spec_elig_s.append((mod, w))

            if hit_i >= 0 and (occ_mask & (1 << hit_i)) == 0:
                hit_w[hit_i] += w
                continue

            blk_ti = open_fam_to_idx.get(mod.family_id)
            if blk_ti is not None:
                blk_w[blk_ti] += w
                continue

            if jp_j >= 0 and jp_j != jp_idx:
                jp_w[jp_j] += w
                continue

            if is_p:
                junk_p += w
                if extra_jp_lvls is None:
                    extra_jp_lvls = dict(base_jp_lvl_map)
                    extra_jfam_p = dict(base_jfam_p)
                extra_jp_lvls[mod.required_level] = extra_jp_lvls.get(mod.required_level, 0) + w
                assert extra_jfam_p is not None
                extra_jfam_p[mod.family_id] = extra_jfam_p.get(mod.family_id, 0) + w
            else:
                junk_s += w
                if extra_js_lvls is None:
                    extra_js_lvls = dict(base_js_lvl_map)
                    extra_jfam_s = dict(base_jfam_s)
                extra_js_lvls[mod.required_level] = extra_js_lvls.get(mod.required_level, 0) + w
                assert extra_jfam_s is not None
                extra_jfam_s[mod.family_id] = extra_jfam_s.get(mod.family_id, 0) + w

        if extra_jp_lvls is None:
            jp_lvls_out = base_jp_lvls
            avg_jp = base_jfam_p_sq / junk_p if junk_p > 0 else 0.0
        else:
            jp_lvls_out = tuple(sorted(extra_jp_lvls.items()))
            assert extra_jfam_p is not None
            avg_jp = sum(v * v for v in extra_jfam_p.values()) / junk_p if junk_p > 0 else 0.0

        if extra_js_lvls is None:
            js_lvls_out = base_js_lvls
            avg_js = base_jfam_s_sq / junk_s if junk_s > 0 else 0.0
        else:
            js_lvls_out = tuple(sorted(extra_js_lvls.items()))
            assert extra_jfam_s is not None
            avg_js = sum(v * v for v in extra_jfam_s.values()) / junk_s if junk_s > 0 else 0.0

        elig_p_out = (base_elig_p + tuple(spec_elig_p)) if need_elig else ()
        elig_s_out = (base_elig_s + tuple(spec_elig_s)) if need_elig else ()

        bucket = _HyperPoolBucket(
            w_p=w_p,
            w_s=w_s,
            hit_w=tuple(hit_w),
            blk_w=tuple(blk_w),
            jackpot_w=tuple(jp_w),
            junk_p=junk_p,
            junk_s=junk_s,
            junk_p_lvls=jp_lvls_out,
            junk_s_lvls=js_lvls_out,
            avg_junk_fam_w_p=avg_jp,
            avg_junk_fam_w_s=avg_js,
            elig_p=elig_p_out,
            elig_s=elig_s_out,
        )
        self._pool_cache[key] = bucket
        return bucket

    def _single_draw_core(
        self,
        hit_mask: int,
        blocked_mask: int,
        p_cnt: int,
        s_cnt: int,
        jp_idx: int,
        has_frac: bool,
        locked_mask: int,
        can_w: bool,
        *,
        next_rarity_int: int,
        side_con: AffixSide | None,
        floor: int,
        use_catalyst: bool = False,
        junk_subtract_p: float = 0.0,
        junk_subtract_s: float = 0.0,
    ) -> list[tuple[int, int, int, int, int, int, bool, int, bool, float]]:
        """Desecration-independent single-draw outcome distribution.

        Returns tuples `(next_rarity_int, nhit, nblk, np, ns, njp, has_frac, nlock, ncw, prob)`
        so callers with different `desec` flags share the exact same cached probability table.
        """
        use_cache = junk_subtract_p == 0.0 and junk_subtract_s == 0.0
        if use_cache:
            ckey = (
                hit_mask,
                blocked_mask,
                p_cnt,
                s_cnt,
                jp_idx,
                has_frac,
                locked_mask,
                can_w,
                next_rarity_int,
                side_con,
                floor,
                use_catalyst,
            )
            cached = self._single_draw_core_cache.get(ckey)
            if cached is not None:
                return cached

        max_p = 1 if next_rarity_int == 1 else self.max_p
        max_s = 1 if next_rarity_int == 1 else self.max_s
        open_p = p_cnt < max_p and side_con != AffixSide.SUFFIX
        open_s = s_cnt < max_s and side_con != AffixSide.PREFIX
        if not open_p and not open_s:
            if use_cache:
                self._single_draw_core_cache[ckey] = []
            return []

        no_tags = self._no_tags_for_hit_mask(hit_mask)
        occ_mask = hit_mask | blocked_mask
        bucket = self._get_pool_bucket(
            no_tags,
            occ_mask,
            jp_idx,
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
            if use_cache:
                self._single_draw_core_cache[ckey] = []
            return []

        inv_w = 1.0 / w_tot
        dist: dict[tuple[int, int, int, int, int, int, bool, int, bool], float] = {}

        active_mask = self._active_target_mask(hit_mask)
        min_hit_lvl = self._min_hit_req_lvl(hit_mask, locked_mask)
        extra_junk_p = 0.0
        extra_junk_s = 0.0
        hit_w = bucket.hit_w
        blk_w = bucket.blk_w
        spec_is_prefix = self.spec_is_prefix
        track_blk = self.track_blocked_mask

        for i in range(self.k):
            bit = 1 << i
            if occ_mask & bit:
                continue
            is_p = spec_is_prefix[i]
            if is_p:
                if not open_p:
                    continue
            elif not open_s:
                continue

            hw = hit_w[i]
            bw = blk_w[i]

            if not (active_mask & bit):
                if is_p:
                    extra_junk_p += hw + bw
                else:
                    extra_junk_s += hw + bw
                continue

            np = p_cnt + 1 if is_p else p_cnt
            ns = s_cnt if is_p else s_cnt + 1

            if hw > 0:
                nhit, nblk, nlock = self._canonicalize_masks(
                    hit_mask | bit, blocked_mask, locked_mask
                )
                ncw = self._canonicalize_whittle(
                    next_rarity_int, nhit, nblk, np, ns, has_frac, nlock, can_w
                )
                st_k = (next_rarity_int, nhit, nblk, np, ns, jp_idx, has_frac, nlock, ncw)
                dist[st_k] = dist.get(st_k, 0.0) + hw * inv_w

            if bw > 0:
                if track_blk & bit:
                    nhit2, nblk2, nlock2 = self._canonicalize_masks(
                        hit_mask, blocked_mask | bit, locked_mask
                    )
                    cw_cand = (
                        True
                        if (next_rarity_int == 2 and not can_w and min_hit_lvl < 999)
                        else can_w
                    )
                    ncw2 = self._canonicalize_whittle(
                        next_rarity_int, nhit2, nblk2, np, ns, has_frac, nlock2, cw_cand
                    )
                    st_k2 = (next_rarity_int, nhit2, nblk2, np, ns, jp_idx, has_frac, nlock2, ncw2)
                    dist[st_k2] = dist.get(st_k2, 0.0) + bw * inv_w
                elif is_p:
                    extra_junk_p += bw
                else:
                    extra_junk_s += bw

        # Jackpot mod draws
        if self.n_jackpots:
            jp_w = bucket.jackpot_w
            jp_is_p = self.jackpot_is_prefix
            for j in range(self.n_jackpots):
                jw_j = jp_w[j]
                if jw_j <= 0:
                    continue
                is_p = jp_is_p[j]
                if is_p:
                    if not open_p:
                        continue
                    np = p_cnt + 1
                    ns = s_cnt
                else:
                    if not open_s:
                        continue
                    np = p_cnt
                    ns = s_cnt + 1
                njp = j if (jp_idx < 0 or j < jp_idx) else jp_idx
                ncw = self._canonicalize_whittle(
                    next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                st_kj = (
                    next_rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    njp,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                dist[st_kj] = dist.get(st_kj, 0.0) + jw_j * inv_w

        # Regular junk draws
        need_whittle_split = next_rarity_int == 2 and not can_w and min_hit_lvl < 999
        for is_p, jw in ((True, eff_jp + extra_junk_p), (False, eff_js + extra_junk_s)):
            if jw <= 0.0:
                continue
            np = p_cnt + 1 if is_p else p_cnt
            ns = s_cnt if is_p else s_cnt + 1
            pr = jw * inv_w
            if need_whittle_split:
                p_low = bucket.low_junk_frac(is_p, min_hit_lvl)
                if p_low > 0.0:
                    cw_yes = self._canonicalize_whittle(
                        next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, True
                    )
                    st_ky = (
                        next_rarity_int,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        cw_yes,
                    )
                    dist[st_ky] = dist.get(st_ky, 0.0) + pr * p_low
                if p_low < 1.0:
                    st_kn = (
                        next_rarity_int,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        False,
                    )
                    dist[st_kn] = dist.get(st_kn, 0.0) + pr * (1.0 - p_low)
            else:
                ncw = self._canonicalize_whittle(
                    next_rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                st_k = (
                    next_rarity_int,
                    hit_mask,
                    blocked_mask,
                    np,
                    ns,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                dist[st_k] = dist.get(st_k, 0.0) + pr

        res_list = [(*k, p) for k, p in dist.items() if p > 0.0]
        if use_cache:
            self._single_draw_core_cache[ckey] = res_list
        return res_list

    def _single_draw_dist(
        self,
        state: HyperState,
        *,
        next_rarity_int: int,
        side_con: AffixSide | None,
        floor: int,
        use_catalyst: bool = False,
        junk_subtract_p: float = 0.0,
        junk_subtract_s: float = 0.0,
    ) -> list[tuple[HyperState, float]]:
        _, hit_mask, blocked_mask, p_cnt, s_cnt, desec, jp_idx, has_frac, locked_mask, can_w = state
        core = self._single_draw_core(
            hit_mask,
            blocked_mask,
            p_cnt,
            s_cnt,
            jp_idx,
            has_frac,
            locked_mask,
            can_w,
            next_rarity_int=next_rarity_int,
            side_con=side_con,
            floor=floor,
            use_catalyst=use_catalyst,
            junk_subtract_p=junk_subtract_p,
            junk_subtract_s=junk_subtract_s,
        )
        return [
            ((r, hm, bm, np, ns, desec, njp, hf, nl, ncw), pr)
            for (r, hm, bm, np, ns, njp, hf, nl, ncw, pr) in core
        ]

    def _alchemy_dist(self, side_con: AffixSide | None) -> list[tuple[HyperState, float]]:
        cached = self._alchemy_cache.get(side_con)
        if cached is not None:
            return cached

        blank: HyperState = (2, 0, 0, 0, 0, 0, -1, False, 0, False)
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

        cur: dict[HyperState, float] = {blank: 1.0}
        for ds in sides:
            nxt: dict[HyperState, float] = {}
            for st, pr in cur.items():
                if pr <= 0.0:
                    continue
                if self.is_goal(st[1]):
                    nxt[st] = nxt.get(st, 0.0) + pr
                    continue
                b = self._get_pool_bucket(
                    self._no_tags_for_hit_mask(st[1]), st[1] | st[2], st[6], floor=1
                )
                hp, hs, bp, bs = self._mask_side_counts(st[1], st[2])
                jp_used = max(0, st[3] - hp - bp)
                js_used = max(0, st[4] - hs - bs)
                sub = self._single_draw_dist(
                    st,
                    next_rarity_int=2,
                    side_con=ds,
                    floor=1,
                    junk_subtract_p=jp_used * b.avg_junk_fam_w_p,
                    junk_subtract_s=js_used * b.avg_junk_fam_w_s,
                )
                if not sub:
                    nxt[st] = nxt.get(st, 0.0) + pr
                else:
                    for st2, p2 in sub:
                        nxt[st2] = nxt.get(st2, 0.0) + pr * p2
            cur = nxt

        res = list(cur.items())
        self._alchemy_cache[side_con] = res
        return res

    def _removal_dist(
        self,
        state: HyperState,
        *,
        side_con: AffixSide | None,
        has_whittling: bool,
        has_light: bool,
    ) -> tuple[list[tuple[HyperState, float]], float, float]:
        """Exact removal distribution `(outcomes, extra_penalty_ex, collateral_brick_prob)`."""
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
        ) = state

        # Omen of Light removes ONLY the desecrated modifier
        if has_light:
            if desec == 0:
                return [], 0.0, 0.0
            if desec == 1:
                if p_cnt <= 0:
                    return [], 0.0, 0.0
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt - 1,
                    s_cnt,
                    has_frac,
                    locked_mask,
                    False,
                )
                return (
                    [
                        (
                            (
                                rarity_int,
                                hit_mask,
                                blocked_mask,
                                p_cnt - 1,
                                s_cnt,
                                0,
                                jp_idx,
                                has_frac,
                                locked_mask,
                                ncw,
                            ),
                            1.0,
                        )
                    ],
                    0.0,
                    0.0,
                )
            if desec == 2:
                if s_cnt <= 0:
                    return [], 0.0, 0.0
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt - 1,
                    has_frac,
                    locked_mask,
                    False,
                )
                return (
                    [
                        (
                            (
                                rarity_int,
                                hit_mask,
                                blocked_mask,
                                p_cnt,
                                s_cnt - 1,
                                0,
                                jp_idx,
                                has_frac,
                                locked_mask,
                                ncw,
                            ),
                            1.0,
                        )
                    ],
                    0.0,
                    0.0,
                )
            return [], 0.0, 0.0

        hit_p, hit_s, blk_p, blk_s = self._mask_side_counts(hit_mask, blocked_mask)
        frac_junk_p = self.fixed_frac_junk_p
        frac_junk_s = self.fixed_frac_junk_s
        if has_frac and locked_mask == 0 and frac_junk_p + frac_junk_s == 0:
            if p_cnt - hit_p > 0:
                frac_junk_p = 1
            elif s_cnt - hit_s > 0:
                frac_junk_s = 1

        # Removable items on each side:
        # unfractured hits, blocked mods, active jackpot mod, implicit protected mods, regular junk
        if self._use_lut:
            unfrac_m = hit_mask & ~locked_mask
            unfrac_hits_p = self._mask_p_idxs[unfrac_m]
            unfrac_hits_s = self._mask_s_idxs[unfrac_m]
            blks_p = self._mask_p_idxs[blocked_mask]
            blks_s = self._mask_s_idxs[blocked_mask]
        else:
            unfrac_hits_p = tuple(
                i
                for i in range(self.k)
                if (hit_mask & (1 << i)) and not (locked_mask & (1 << i)) and self.spec_is_prefix[i]
            )
            unfrac_hits_s = tuple(
                i
                for i in range(self.k)
                if (hit_mask & (1 << i))
                and not (locked_mask & (1 << i))
                and not self.spec_is_prefix[i]
            )
            blks_p = tuple(
                i for i in range(self.k) if (blocked_mask & (1 << i)) and self.spec_is_prefix[i]
            )
            blks_s = tuple(
                i for i in range(self.k) if (blocked_mask & (1 << i)) and not self.spec_is_prefix[i]
            )

        jp_on_p = 1 if (jp_idx >= 0 and self.jackpot_is_prefix[jp_idx]) else 0
        jp_on_s = 1 if (jp_idx >= 0 and not self.jackpot_is_prefix[jp_idx]) else 0

        imp_p = min(self.imp_prot_p, max(0, p_cnt - hit_p - blk_p - frac_junk_p))
        imp_s = min(self.imp_prot_s, max(0, s_cnt - hit_s - blk_s - frac_junk_s))
        junk_p = max(0, p_cnt - hit_p - blk_p - frac_junk_p - imp_p - jp_on_p)
        junk_s = max(0, s_cnt - hit_s - blk_s - frac_junk_s - imp_s - jp_on_s)

        # Omen of Whittling targets the lowest-required-level unfractured modifier
        if has_whittling and can_w:
            cand_p = len(blks_p) + junk_p
            cand_s = len(blks_s) + junk_s
            tot_w = cand_p + cand_s
            if tot_w > 0:
                out_w: dict[HyperState, float] = {}
                inv = 1.0 / tot_w
                for bi in blks_p:
                    nhit_w, nblk_w, nlock_w = self._canonicalize_masks(
                        hit_mask, blocked_mask & ~(1 << bi), locked_mask
                    )
                    ncw = self._canonicalize_whittle(
                        rarity_int, nhit_w, nblk_w, p_cnt - 1, s_cnt, has_frac, nlock_w, False
                    )
                    st2 = (
                        rarity_int,
                        nhit_w,
                        nblk_w,
                        p_cnt - 1,
                        s_cnt,
                        desec,
                        jp_idx,
                        has_frac,
                        nlock_w,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + inv
                for bi in blks_s:
                    nhit_w, nblk_w, nlock_w = self._canonicalize_masks(
                        hit_mask, blocked_mask & ~(1 << bi), locked_mask
                    )
                    ncw = self._canonicalize_whittle(
                        rarity_int, nhit_w, nblk_w, p_cnt, s_cnt - 1, has_frac, nlock_w, False
                    )
                    st2 = (
                        rarity_int,
                        nhit_w,
                        nblk_w,
                        p_cnt,
                        s_cnt - 1,
                        desec,
                        jp_idx,
                        has_frac,
                        nlock_w,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + inv
                if junk_p > 0:
                    nd = 0 if (desec == 1 and junk_p == 1) else desec
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        has_frac,
                        locked_mask,
                        False,
                    )
                    st2 = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt - 1,
                        s_cnt,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + junk_p * inv
                if junk_s > 0:
                    nd = 0 if (desec == 2 and junk_s == 1) else desec
                    ncw = self._canonicalize_whittle(
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        has_frac,
                        locked_mask,
                        False,
                    )
                    st2 = (
                        rarity_int,
                        hit_mask,
                        blocked_mask,
                        p_cnt,
                        s_cnt - 1,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                    out_w[st2] = out_w.get(st2, 0.0) + junk_s * inv
                return list(out_w.items()), 0.0, 0.0

        # Side filtering (Sinistral -> PREFIX only, Dextral -> SUFFIX only)
        if side_con == AffixSide.PREFIX:
            rem_hits = [(i, True) for i in unfrac_hits_p]
            rem_blks = [(i, True) for i in blks_p]
            rem_jp = [(jp_idx, True)] if jp_on_p else []
            rem_imp = imp_p
            rem_junk_p, rem_junk_s = junk_p, 0
        elif side_con == AffixSide.SUFFIX:
            rem_hits = [(i, False) for i in unfrac_hits_s]
            rem_blks = [(i, False) for i in blks_s]
            rem_jp = [(jp_idx, False)] if jp_on_s else []
            rem_imp = imp_s
            rem_junk_p, rem_junk_s = 0, junk_s
        else:
            rem_hits = [(i, True) for i in unfrac_hits_p] + [(i, False) for i in unfrac_hits_s]
            rem_blks = [(i, True) for i in blks_p] + [(i, False) for i in blks_s]
            rem_jp = ([(jp_idx, True)] if jp_on_p else []) + ([(jp_idx, False)] if jp_on_s else [])
            rem_imp = imp_p + imp_s
            rem_junk_p, rem_junk_s = junk_p, junk_s

        total_rem = len(rem_hits) + len(rem_blks) + len(rem_jp) + rem_imp + rem_junk_p + rem_junk_s
        if total_rem <= 0:
            return [], 0.0, 0.0

        inv = 1.0 / total_rem
        out: dict[HyperState, float] = {}
        extra_pen = 0.0
        collat_prob = (len(rem_hits) + rem_imp) * inv

        for hi, is_p in rem_hits:
            nhit, nblk, nlock = self._canonicalize_masks(
                hit_mask & ~(1 << hi), blocked_mask, locked_mask
            )
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            nd = 0 if (desec == 3 and nhit == 0) else desec
            ncw = self._canonicalize_whittle(rarity_int, nhit, nblk, np, ns, has_frac, nlock, can_w)
            st2 = (rarity_int, nhit, nblk, np, ns, nd, jp_idx, has_frac, nlock, ncw)
            out[st2] = out.get(st2, 0.0) + inv

        for bi, is_p in rem_blks:
            nhit, nblk, nlock = self._canonicalize_masks(
                hit_mask, blocked_mask & ~(1 << bi), locked_mask
            )
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            ncw = self._canonicalize_whittle(rarity_int, nhit, nblk, np, ns, has_frac, nlock, False)
            st2 = (rarity_int, nhit, nblk, np, ns, desec, jp_idx, has_frac, nlock, ncw)
            out[st2] = out.get(st2, 0.0) + inv

        for _j, is_p in rem_jp:
            np = p_cnt - (1 if is_p else 0)
            ns = s_cnt - (0 if is_p else 1)
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                np,
                ns,
                desec,
                -1,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + inv

        if rem_imp > 0:
            extra_pen += rem_imp * inv * self.imp_penalty_ex
            if imp_p > 0 and side_con != AffixSide.SUFFIX:
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    max(0, p_cnt - 1),
                    s_cnt,
                    has_frac,
                    locked_mask,
                    False,
                )
                st2 = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    max(0, p_cnt - 1),
                    s_cnt,
                    desec,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out[st2] = out.get(st2, 0.0) + imp_p * inv
            if imp_s > 0 and side_con != AffixSide.PREFIX:
                ncw = self._canonicalize_whittle(
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    max(0, s_cnt - 1),
                    has_frac,
                    locked_mask,
                    False,
                )
                st2 = (
                    rarity_int,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    max(0, s_cnt - 1),
                    desec,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out[st2] = out.get(st2, 0.0) + imp_s * inv

        if rem_junk_p > 0:
            nd = 0 if (desec == 1 and rem_junk_p == 1) else desec
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, p_cnt - 1, s_cnt, has_frac, locked_mask, False
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt - 1,
                s_cnt,
                nd,
                jp_idx,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + rem_junk_p * inv

        if rem_junk_s > 0:
            nd = 0 if (desec == 2 and rem_junk_s == 1) else desec
            ncw = self._canonicalize_whittle(
                rarity_int, hit_mask, blocked_mask, p_cnt, s_cnt - 1, has_frac, locked_mask, False
            )
            st2 = (
                rarity_int,
                hit_mask,
                blocked_mask,
                p_cnt,
                s_cnt - 1,
                nd,
                jp_idx,
                has_frac,
                locked_mask,
                ncw,
            )
            out[st2] = out.get(st2, 0.0) + rem_junk_s * inv

        return list(out.items()), extra_pen, collat_prob

    def _desecrate_unveil_probs(
        self,
        no_tags: tuple[str, ...],
        occ_mask: int,
        jp_idx: int,
        *,
        open_p: bool,
        open_s: bool,
        boss_tag: str | None,
        floor: int,
        has_echoes: bool,
    ) -> tuple[float, list[tuple[int, float]], list[tuple[int, float]], float, float]:
        key = (no_tags, occ_mask, jp_idx, open_p, open_s, boss_tag, floor, has_echoes)
        cached = self._unveil_cache.get(key)
        if cached is not None:
            return cached

        bucket = self._get_pool_bucket(
            no_tags,
            occ_mask,
            jp_idx,
            source_pool="desecrated" if boss_tag is not None else "desecrated_combined",
            boss_tag=boss_tag,
            floor=floor,
        )
        elig: list[tuple[ModEntry, int]] = []
        if open_p:
            elig.extend(bucket.elig_p)
        if open_s:
            elig.extend(bucket.elig_s)
        if not elig:
            res = (0.0, [], [], 0.0, 0.0)
            self._unveil_cache[key] = res
            return res

        # Exact 3-choice unveil probability per open target atom (with Abyssal Echoes reroll)
        active_atoms = [
            i
            for i in range(self.k)
            if (occ_mask & (1 << i)) == 0
            and ((self.spec_is_prefix[i] and open_p) or (not self.spec_is_prefix[i] and open_s))
        ]
        all_t_ids = {mid for i in active_atoms for mid in self.spec_ids[i]}
        p_any_raw = exact_three_choice_unveil_prob(elig, all_t_ids) if all_t_ids else 0.0
        p_any = (1.0 - (1.0 - p_any_raw) ** 2) if has_echoes else p_any_raw

        per_atom_raw: list[tuple[int, float]] = []
        for i in active_atoms:
            pi = exact_three_choice_unveil_prob(elig, set(self.spec_ids[i]))
            if pi > 0.0:
                per_atom_raw.append((i, pi))
        sum_raw = sum(p for _, p in per_atom_raw)
        atom_probs: list[tuple[int, float]] = (
            [(i, p_any * (pi / sum_raw)) for i, pi in per_atom_raw]
            if (sum_raw > 0.0 and p_any > 0.0)
            else []
        )

        # Jackpot unveil probabilities (conditional on not hitting a target)
        p_rem = max(0.0, 1.0 - p_any)
        jp_probs: list[tuple[int, float]] = []
        if self.n_jackpots > 0 and p_rem > 0.0:
            active_jps = [
                j
                for j in range(self.n_jackpots)
                if j != jp_idx
                and (
                    (self.jackpot_is_prefix[j] and open_p)
                    or (not self.jackpot_is_prefix[j] and open_s)
                )
            ]
            all_jp_ids = {mid for j in active_jps for mid in self.jackpot_ids[j]}
            if all_jp_ids:
                p_jp_raw = exact_three_choice_unveil_prob(elig, all_jp_ids)
                p_jp_any = min(p_rem, (1.0 - (1.0 - p_jp_raw) ** 2) if has_echoes else p_jp_raw)
                per_jp: list[tuple[int, float]] = []
                for j in active_jps:
                    pj = exact_three_choice_unveil_prob(elig, set(self.jackpot_ids[j]))
                    if pj > 0.0:
                        per_jp.append((j, pj))
                sum_jp = sum(p for _, p in per_jp)
                if sum_jp > 0.0 and p_jp_any > 0.0:
                    jp_probs = [(j, p_jp_any * (pj / sum_jp)) for j, pj in per_jp]
                    p_rem = max(0.0, p_rem - p_jp_any)

        wp_miss = bucket.w_p if open_p else 0
        ws_miss = bucket.w_s if open_s else 0
        w_tot = wp_miss + ws_miss
        p_miss_p = p_rem * (wp_miss / w_tot) if w_tot > 0 else 0.0
        p_miss_s = p_rem * (ws_miss / w_tot) if w_tot > 0 else 0.0

        res = (p_any, atom_probs, jp_probs, p_miss_p, p_miss_s)
        self._unveil_cache[key] = res
        return res

    def _expand_action(
        self,
        state: HyperState,
        act: MdpAction,
        rem_cache: dict[
            tuple[AffixSide | None, bool, bool],
            tuple[list[tuple[HyperState, float]], float, float],
        ]
        | None = None,
    ) -> tuple[list[tuple[HyperState, float]], float, float] | None:
        """Expand `(state, act)` -> `(outcomes, extra_penalty_ex, collateral_brick_prob)`."""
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
        ) = state
        kind = act.kind

        if kind == OperatorKind.TRANSMUTE:
            if rarity_int != 0:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.ALCHEMY:
            if rarity_int not in (0, 1) or has_frac:
                return None
            if rarity_int == 1 and (hit_mask != 0 or self.imp_prot_p + self.imp_prot_s > 0):
                return None
            dist = self._alchemy_dist(act.side_con)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.AUGMENT:
            if rarity_int != 1 or p_cnt + s_cnt != 1:
                return None
            dist = self._single_draw_dist(state, next_rarity_int=1, side_con=None, floor=act.floor)
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.REGAL:
            if rarity_int != 1:
                return None
            dist = self._single_draw_dist(
                state, next_rarity_int=2, side_con=act.side_con, floor=act.floor
            )
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.REGULAR_ESSENCE:
            if rarity_int != 1 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            if not (self._active_target_mask(hit_mask) & bit):
                return None
            is_p = self.spec_is_prefix[ti]
            if is_p and p_cnt >= self.max_p:
                return None
            if not is_p and s_cnt >= self.max_s:
                return None
            nhit, nblk, nlock = self._canonicalize_masks(hit_mask | bit, blocked_mask, locked_mask)
            np = p_cnt + (1 if is_p else 0)
            ns = s_cnt + (0 if is_p else 1)
            ncw = self._canonicalize_whittle(2, nhit, nblk, np, ns, has_frac, nlock, can_w)
            return [((2, nhit, nblk, np, ns, desec, jp_idx, has_frac, nlock, ncw), 1.0)], 0.0, 0.0

        if kind == OperatorKind.EXALT:
            if rarity_int != 2:
                return None
            if act.has_greater_exalt:
                # Adds 2 sequential mods
                d1 = self._single_draw_dist(
                    state,
                    next_rarity_int=2,
                    side_con=act.side_con,
                    floor=act.floor,
                    use_catalyst=act.has_catalysing,
                )
                if not d1:
                    return None
                acc: dict[HyperState, float] = {}
                for st1, p1 in d1:
                    if self.is_goal(st1[1]):
                        acc[st1] = acc.get(st1, 0.0) + p1
                        continue
                    d2 = self._single_draw_dist(
                        st1,
                        next_rarity_int=2,
                        side_con=act.side_con,
                        floor=act.floor,
                        use_catalyst=act.has_catalysing,
                    )
                    if not d2:
                        acc[st1] = acc.get(st1, 0.0) + p1
                    else:
                        for st2, p2 in d2:
                            acc[st2] = acc.get(st2, 0.0) + p1 * p2
                return list(acc.items()), 0.0, 0.0
            dist = self._single_draw_dist(
                state,
                next_rarity_int=2,
                side_con=act.side_con,
                floor=act.floor,
                use_catalyst=act.has_catalysing,
            )
            return (dist, 0.0, 0.0) if dist else None

        if kind == OperatorKind.ANNUL:
            if rarity_int not in (1, 2):
                return None
            if rarity_int == 1 and (act.side_con is not None or act.has_light):
                return None
            rkey = (act.side_con, False, act.has_light)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=False, has_light=act.has_light
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            return (rem_out, pen, col) if rem_out else None

        if kind == OperatorKind.CHAOS:
            if rarity_int != 2:
                return None
            if act.has_whittling and not can_w:
                return None
            rkey = (act.side_con, act.has_whittling, False)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=act.has_whittling, has_light=False
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            if not rem_out:
                return None
            acc_c: dict[HyperState, float] = {}
            for st_rem, p_rem in rem_out:
                d_add = self._single_draw_dist(
                    st_rem, next_rarity_int=2, side_con=None, floor=act.floor
                )
                if not d_add:
                    acc_c[st_rem] = acc_c.get(st_rem, 0.0) + p_rem
                else:
                    for st2, p2 in d_add:
                        acc_c[st2] = acc_c.get(st2, 0.0) + p_rem * p2
            return list(acc_c.items()), pen, col

        if kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
            if rarity_int != 2 or act.forced_mod is None or act.forced_target_idx is None:
                return None
            ti = act.forced_target_idx
            bit = 1 << ti
            if (hit_mask | blocked_mask) & bit:
                return None
            if not (self._active_target_mask(hit_mask) & bit):
                return None
            is_p = self.spec_is_prefix[ti]
            rkey = (act.side_con, False, False)
            if rem_cache is not None and rkey in rem_cache:
                rem_out, pen, col = rem_cache[rkey]
            else:
                rem_out, pen, col = self._removal_dist(
                    state, side_con=act.side_con, has_whittling=False, has_light=False
                )
                if rem_cache is not None:
                    rem_cache[rkey] = (rem_out, pen, col)
            if not rem_out:
                return None
            rule_p = parse_currency_rule(act.lever)
            lands_fractured = forced_mod_is_fractured(rule_p, act.forced_mod.stat_text)
            acc_p: dict[HyperState, float] = {}
            total_valid = 0.0
            for st_rem, p_rem in rem_out:
                rp, rs = st_rem[3], st_rem[4]
                if is_p and rp >= self.max_p:
                    continue
                if not is_p and rs >= self.max_s:
                    continue
                new_has_frac = st_rem[7] or lands_fractured
                new_locked = (st_rem[8] | bit) if lands_fractured else st_rem[8]
                nhit, nblk, nlock = self._canonicalize_masks(
                    st_rem[1] | bit, st_rem[2], new_locked
                )
                np = rp + (1 if is_p else 0)
                ns = rs + (0 if is_p else 1)
                ncw = self._canonicalize_whittle(
                    2, nhit, nblk, np, ns, new_has_frac, nlock, st_rem[9]
                )
                st2 = (2, nhit, nblk, np, ns, st_rem[5], st_rem[6], new_has_frac, nlock, ncw)
                acc_p[st2] = acc_p.get(st2, 0.0) + p_rem
                total_valid += p_rem
            if total_valid <= 0.0:
                return None
            if total_valid < 1.0 - 1e-9:
                return None
            return list(acc_p.items()), pen, col

        if kind == OperatorKind.FRACTURE:
            rule = parse_currency_rule(act.lever)
            min_mods = rule.min_mods if rule is not None and rule.min_mods > 0 else 4
            excl_desec = fracture_excludes_desecrated(rule)
            desec_cnt = 1 if (excl_desec and desec != 0) else 0
            fracturable_mods = (p_cnt + s_cnt) - desec_cnt
            if rarity_int != 2 or has_frac or fracturable_mods < min_mods or hit_mask == 0:
                return None
            hit_indices = [i for i in range(self.k) if hit_mask & (1 << i)]
            if excl_desec and desec == 3:
                fracturable_hits = len(hit_indices) - 1
                if fracturable_hits <= 0:
                    return None
                per_hit_prob = (fracturable_hits / len(hit_indices)) / fracturable_mods
            else:
                fracturable_hits = len(hit_indices)
                per_hit_prob = 1.0 / fracturable_mods
            out_f: dict[HyperState, float] = {}
            for hi in hit_indices:
                nhit_f, nblk_f, nlock_f = self._canonicalize_masks(
                    hit_mask, blocked_mask, locked_mask | (1 << hi)
                )
                ncw = self._canonicalize_whittle(
                    2, nhit_f, nblk_f, p_cnt, s_cnt, True, nlock_f, can_w
                )
                st2 = (2, nhit_f, nblk_f, p_cnt, s_cnt, desec, jp_idx, True, nlock_f, ncw)
                out_f[st2] = out_f.get(st2, 0.0) + per_hit_prob
            miss_cnt = fracturable_mods - fracturable_hits
            miss_prob = miss_cnt / fracturable_mods
            if miss_cnt > 0:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt, True, locked_mask, can_w
                )
                st_m = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt,
                    desec,
                    jp_idx,
                    True,
                    locked_mask,
                    ncw,
                )
                out_f[st_m] = out_f.get(st_m, 0.0) + miss_prob
            return list(out_f.items()), 0.0, miss_prob

        if kind == OperatorKind.DESECRATION_BONE:
            if rarity_int != 2 or desec != 0:
                return None
            open_p = p_cnt < self.max_p and act.side_con != AffixSide.SUFFIX
            open_s = s_cnt < self.max_s and act.side_con != AffixSide.PREFIX
            if not open_p and not open_s:
                return None
            _, atom_probs, jp_probs, p_miss_p, p_miss_s = self._desecrate_unveil_probs(
                self._no_tags_for_hit_mask(hit_mask),
                hit_mask | blocked_mask,
                jp_idx,
                open_p=open_p,
                open_s=open_s,
                boss_tag=act.boss_con,
                floor=act.floor,
                has_echoes=act.has_echoes,
            )
            out_d: dict[HyperState, float] = {}
            active_mask = self._active_target_mask(hit_mask)
            for ti, pt in atom_probs:
                if pt <= 0.0:
                    continue
                is_p = self.spec_is_prefix[ti]
                np = p_cnt + (1 if is_p else 0)
                ns = s_cnt + (0 if is_p else 1)
                if active_mask & (1 << ti):
                    nhit, nblk, nlock = self._canonicalize_masks(
                        hit_mask | (1 << ti), blocked_mask, locked_mask
                    )
                    ncw = self._canonicalize_whittle(2, nhit, nblk, np, ns, has_frac, nlock, can_w)
                    st2 = (2, nhit, nblk, np, ns, 3, jp_idx, has_frac, nlock, ncw)
                else:
                    nd = 1 if is_p else 2
                    ncw = self._canonicalize_whittle(
                        2, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                    )
                    st2 = (
                        2,
                        hit_mask,
                        blocked_mask,
                        np,
                        ns,
                        nd,
                        jp_idx,
                        has_frac,
                        locked_mask,
                        ncw,
                    )
                out_d[st2] = out_d.get(st2, 0.0) + pt

            for j, pj in jp_probs:
                if pj <= 0.0:
                    continue
                is_p = self.jackpot_is_prefix[j]
                np = p_cnt + (1 if is_p else 0)
                ns = s_cnt + (0 if is_p else 1)
                njp = j if (jp_idx < 0 or j < jp_idx) else jp_idx
                nd = 1 if is_p else 2
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, np, ns, has_frac, locked_mask, can_w
                )
                st2 = (2, hit_mask, blocked_mask, np, ns, nd, njp, has_frac, locked_mask, ncw)
                out_d[st2] = out_d.get(st2, 0.0) + pj

            if p_miss_p > 0.0 and open_p:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt + 1, s_cnt, has_frac, locked_mask, can_w
                )
                st2 = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt + 1,
                    s_cnt,
                    1,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out_d[st2] = out_d.get(st2, 0.0) + p_miss_p
            if p_miss_s > 0.0 and open_s:
                ncw = self._canonicalize_whittle(
                    2, hit_mask, blocked_mask, p_cnt, s_cnt + 1, has_frac, locked_mask, can_w
                )
                st2 = (
                    2,
                    hit_mask,
                    blocked_mask,
                    p_cnt,
                    s_cnt + 1,
                    2,
                    jp_idx,
                    has_frac,
                    locked_mask,
                    ncw,
                )
                out_d[st2] = out_d.get(st2, 0.0) + p_miss_s
            return (list(out_d.items()), 0.0, 0.0) if out_d else None

        return None

    def _is_dead_on_zero_hits(self, st: HyperState) -> bool:
        """True if `st` has 0 hits, no jackpot, and can_restart is True with an impossible goal."""
        if not self.can_restart or st[1] != 0 or st[6] >= 0:
            return False
        # Check if any want target is blocked or any flex group cannot reach required_count
        blk = st[2]
        if blk & self.want_mask:
            return True
        for grp in self.flex_groups:
            unblocked = (grp.atom_mask & ~blk).bit_count()
            if unblocked < grp.required_count:
                return True
        return False

    def materialize_transition_outcomes(
        self, tr: _HyperTransition
    ) -> tuple[tuple[int, float], ...]:
        """Materialize flat `(nid, prob)` outcomes for a factored Chaos transition on demand."""
        if tr.outcomes or tr.chaos_floor_idx < 0:
            return tr.outcomes
        adds = self._chaos_add_outs[tr.chaos_floor_idx]
        acc: dict[int, float] = {}
        for rid, p_rem in tr.chaos_rem_outcomes:
            sub = adds[rid]
            if sub is None:
                continue
            for nid, p2 in sub:
                acc[nid] = acc.get(nid, 0.0) + p_rem * p2
        outs = tuple(acc.items())
        tr.outcomes = outs
        return outs

