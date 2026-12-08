// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
//! Shared C-ABI exports for both native `cdylib` (Python `ctypes`) and `wasm32-unknown-unknown`.

use std::alloc::{alloc, dealloc, Layout};
use std::slice;

use crate::hypergraph::HypergraphModel;
use crate::linalg::{solve_multi_rhs_linear, tarjan_sccs_active_csr};
use crate::montecarlo::{simulate_odds_trials, simulate_recipe_stages};

#[inline]
unsafe fn slice_or_empty<'a, T>(ptr: *const T, len: usize) -> &'a [T] {
    if len == 0 || ptr.is_null() {
        &[]
    } else {
        unsafe { slice::from_raw_parts(ptr, len) }
    }
}

#[inline]
unsafe fn slice_mut_or_empty<'a, T>(ptr: *mut T, len: usize) -> &'a mut [T] {
    if len == 0 || ptr.is_null() {
        &mut []
    } else {
        unsafe { slice::from_raw_parts_mut(ptr, len) }
    }
}

#[no_mangle]
pub extern "C" fn poe2_alloc_u8(len: usize) -> *mut u8 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::array::<u8>(len).unwrap();
    unsafe { alloc(layout) }
}

/// # Safety
/// `ptr` must have been returned by `poe2_alloc_u8` with the same `len`.
#[no_mangle]
pub unsafe extern "C" fn poe2_free_u8(ptr: *mut u8, len: usize) {
    if len == 0 || ptr.is_null() {
        return;
    }
    let layout = Layout::array::<u8>(len).unwrap();
    unsafe { dealloc(ptr, layout) };
}

#[no_mangle]
pub extern "C" fn poe2_alloc_u32(len: usize) -> *mut u32 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::array::<u32>(len).unwrap();
    unsafe { alloc(layout) as *mut u32 }
}

/// # Safety
/// `ptr` must have been returned by `poe2_alloc_u32` with the same `len`.
#[no_mangle]
pub unsafe extern "C" fn poe2_free_u32(ptr: *mut u32, len: usize) {
    if len == 0 || ptr.is_null() {
        return;
    }
    let layout = Layout::array::<u32>(len).unwrap();
    unsafe { dealloc(ptr as *mut u8, layout) };
}

#[no_mangle]
pub extern "C" fn poe2_alloc_i32(len: usize) -> *mut i32 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::array::<i32>(len).unwrap();
    unsafe { alloc(layout) as *mut i32 }
}

/// # Safety
/// `ptr` must have been returned by `poe2_alloc_i32` with the same `len`.
#[no_mangle]
pub unsafe extern "C" fn poe2_free_i32(ptr: *mut i32, len: usize) {
    if len == 0 || ptr.is_null() {
        return;
    }
    let layout = Layout::array::<i32>(len).unwrap();
    unsafe { dealloc(ptr as *mut u8, layout) };
}

#[no_mangle]
pub extern "C" fn poe2_alloc_f64(len: usize) -> *mut f64 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::array::<f64>(len).unwrap();
    unsafe { alloc(layout) as *mut f64 }
}

/// # Safety
/// `ptr` must have been returned by `poe2_alloc_f64` with the same `len`.
#[no_mangle]
pub unsafe extern "C" fn poe2_free_f64(ptr: *mut f64, len: usize) {
    if len == 0 || ptr.is_null() {
        return;
    }
    let layout = Layout::array::<f64>(len).unwrap();
    unsafe { dealloc(ptr as *mut u8, layout) };
}

/// # Safety
/// All pointer buffers must be valid for the indicated lengths.
#[no_mangle]
pub unsafe extern "C" fn poe2_solve_multi_rhs_linear(
    n: u32,
    row_ptr: *const u32,
    col_idx: *const u32,
    vals: *const f64,
    n_rhs: u32,
    rhs_flat: *const f64,
    out_flat: *mut f64,
) -> i32 {
    let n_u = n as usize;
    let nr_u = n_rhs as usize;
    if n_u == 0 || nr_u == 0 {
        return 0;
    }
    if row_ptr.is_null() || rhs_flat.is_null() || out_flat.is_null() {
        return -1;
    }
    let rp = unsafe { slice::from_raw_parts(row_ptr, n_u + 1) };
    let nnz = rp[n_u] as usize;
    let ci = unsafe { slice_or_empty(col_idx, nnz) };
    let vs = unsafe { slice_or_empty(vals, nnz) };
    let rhs = unsafe { slice::from_raw_parts(rhs_flat, nr_u * n_u) };
    let out = unsafe { slice::from_raw_parts_mut(out_flat, nr_u * n_u) };
    if solve_multi_rhs_linear(n_u, rp, ci, vs, nr_u, rhs, out) {
        0
    } else {
        -2
    }
}

/// # Safety
/// All pointer buffers must be valid for the indicated lengths.
/// `scc_nodes_out` must hold at least `n_active` u32s, `scc_offsets_out` at least `n_active + 1` u32s.
/// Returns the number of SCCs (`>= 0`) or `< 0` on invalid input.
#[no_mangle]
pub unsafe extern "C" fn poe2_tarjan_sccs_active(
    n_nodes: u32,
    n_active: u32,
    active_nodes: *const u32,
    out_ptr: *const u32,
    out_dst: *const u32,
    indices: *mut i32,
    scc_nodes_out: *mut u32,
    scc_offsets_out: *mut u32,
) -> i32 {
    let nn = n_nodes as usize;
    let na = n_active as usize;
    if nn == 0 || na == 0 {
        if !scc_offsets_out.is_null() {
            unsafe { *scc_offsets_out = 0 };
        }
        return 0;
    }
    if active_nodes.is_null()
        || out_ptr.is_null()
        || indices.is_null()
        || scc_nodes_out.is_null()
        || scc_offsets_out.is_null()
    {
        return -1;
    }
    let active = unsafe { slice::from_raw_parts(active_nodes, na) };
    let op = unsafe { slice::from_raw_parts(out_ptr, nn + 1) };
    let n_edges = op[nn] as usize;
    let od = unsafe { slice_or_empty(out_dst, n_edges) };
    let idx_mut = unsafe { slice::from_raw_parts_mut(indices, nn) };

    let mut scc_nodes = Vec::with_capacity(na);
    let mut scc_offsets = Vec::with_capacity(na + 1);
    tarjan_sccs_active_csr(nn, active, op, od, idx_mut, &mut scc_nodes, &mut scc_offsets);

    let n_sccs = scc_offsets.len().saturating_sub(1);
    let out_nodes = unsafe { slice::from_raw_parts_mut(scc_nodes_out, na) };
    let out_offs = unsafe { slice::from_raw_parts_mut(scc_offsets_out, na + 1) };
    out_nodes[..scc_nodes.len()].copy_from_slice(&scc_nodes);
    out_offs[..scc_offsets.len()].copy_from_slice(&scc_offsets);
    n_sccs as i32
}

/// # Safety
/// All pointer arguments must point to valid buffers for their declared sizes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn poe2_hg_create(
    n_states: u32,
    normal_id: i32,
    can_restart: u32,
    base_cost_ex: f64,
    n_jackpots: u32,
    jackpot_resales: *const f64,
    state_jp_idx: *const i32,
    n_state_order: u32,
    state_order: *const u32,
    tr_offsets: *const u32,
    tr_base_cost: *const f64,
    tr_raw_cost: *const f64,
    tr_is_click: *const u8,
    tr_col_prob: *const f64,
    tr_chaos_floor: *const i32,
    out_offsets: *const u32,
    n_out_edges: u32,
    out_nid: *const u32,
    out_prob: *const f64,
    rem_offsets: *const u32,
    n_rem_edges: u32,
    rem_rid: *const u32,
    rem_prob: *const f64,
    n_chaos_floors: u32,
    n_rem_max: u32,
    add_offsets: *const u32,
    n_add_edges: u32,
    add_nid: *const u32,
    add_prob: *const f64,
) -> *mut HypergraphModel {
    let ns = n_states as usize;
    if ns == 0 || tr_offsets.is_null() || state_jp_idx.is_null() {
        return std::ptr::null_mut();
    }
    let tr_off = unsafe { slice::from_raw_parts(tr_offsets, ns + 1) };
    let n_trs = tr_off[ns] as usize;
    let jp_res = unsafe { slice_or_empty(jackpot_resales, n_jackpots as usize) };
    let st_jp = unsafe { slice::from_raw_parts(state_jp_idx, ns) };
    let st_ord = unsafe { slice_or_empty(state_order, n_state_order as usize) };
    let bc = unsafe { slice_or_empty(tr_base_cost, n_trs) };
    let rc = unsafe { slice_or_empty(tr_raw_cost, n_trs) };
    let ic = unsafe { slice_or_empty(tr_is_click, n_trs) };
    let cp = unsafe { slice_or_empty(tr_col_prob, n_trs) };
    let cf = unsafe { slice_or_empty(tr_chaos_floor, n_trs) };
    let oo = unsafe { slice_or_empty(out_offsets, n_trs + 1) };
    let on = unsafe { slice_or_empty(out_nid, n_out_edges as usize) };
    let op = unsafe { slice_or_empty(out_prob, n_out_edges as usize) };
    let ro = unsafe { slice_or_empty(rem_offsets, n_trs + 1) };
    let rr = unsafe { slice_or_empty(rem_rid, n_rem_edges as usize) };
    let rp = unsafe { slice_or_empty(rem_prob, n_rem_edges as usize) };

    let ncf = n_chaos_floors as usize;
    let nrm = n_rem_max as usize;
    let ao_len = if ncf > 0 && nrm > 0 { ncf * nrm + 1 } else { 0 };
    let ao = unsafe { slice_or_empty(add_offsets, ao_len) };
    let an = unsafe { slice_or_empty(add_nid, n_add_edges as usize) };
    let ap = unsafe { slice_or_empty(add_prob, n_add_edges as usize) };

    match HypergraphModel::new(
        ns,
        normal_id,
        can_restart != 0,
        base_cost_ex,
        jp_res,
        st_jp,
        st_ord,
        tr_off,
        bc,
        rc,
        ic,
        cp,
        cf,
        oo,
        on,
        op,
        ro,
        rr,
        rp,
        ncf,
        nrm,
        ao,
        an,
        ap,
    ) {
        Some(model) => Box::into_raw(Box::new(model)),
        None => std::ptr::null_mut(),
    }
}

/// # Safety
/// `ptr` must be null or returned by `poe2_hg_create` and not previously freed.
#[no_mangle]
pub unsafe extern "C" fn poe2_hg_free(ptr: *mut HypergraphModel) {
    if !ptr.is_null() {
        drop(unsafe { Box::from_raw(ptr) });
    }
}

/// # Safety
/// `ptr` must be a valid `HypergraphModel` pointer; `initial_policy` and `policy_out` must hold `n_states` i32s.
#[no_mangle]
pub unsafe extern "C" fn poe2_hg_solve_pi(
    ptr: *mut HypergraphModel,
    initial_policy: *const i32,
    click_penalty_ex: f64,
    restart_penalty_ex: f64,
    collateral_penalty_ex: f64,
    policy_out: *mut i32,
) -> i32 {
    if ptr.is_null() || initial_policy.is_null() || policy_out.is_null() {
        return -1;
    }
    let model = unsafe { &mut *ptr };
    let ns = model.n_states;
    let init_pol = unsafe { slice::from_raw_parts(initial_policy, ns) };
    let solved = model.solve_policy_iteration(
        init_pol,
        click_penalty_ex,
        restart_penalty_ex,
        collateral_penalty_ex,
    );
    let out = unsafe { slice::from_raw_parts_mut(policy_out, ns) };
    out.copy_from_slice(&solved);
    0
}

/// # Safety
/// `ptr` must be a valid `HypergraphModel` pointer and all output slices must have valid capacity:
/// - `values_net_out`, `alphas_gross_out`, `alphas_credit_out`, `alphas_clicks_out`, `betas_out`: `n_states`
/// - `gammas_flat_out`: `n_jackpots * n_states` (may be null if `n_jackpots == 0`)
/// - `summary_scalars_out`: 6 (`[restart_net, restart_gross, restart_credit, restart_clicks, restart_restarts, p_goal_normal]`)
/// - `jp_probs_out`, `jp_credits_out`: `n_jackpots` (may be null if `n_jackpots == 0`)
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn poe2_hg_eval_policy(
    ptr: *mut HypergraphModel,
    policy: *const i32,
    n_roots: u32,
    roots: *const u32,
    values_net_out: *mut f64,
    alphas_gross_out: *mut f64,
    alphas_credit_out: *mut f64,
    alphas_clicks_out: *mut f64,
    betas_out: *mut f64,
    gammas_flat_out: *mut f64,
    summary_scalars_out: *mut f64,
    jp_probs_out: *mut f64,
    jp_credits_out: *mut f64,
) -> i32 {
    if ptr.is_null()
        || policy.is_null()
        || values_net_out.is_null()
        || alphas_gross_out.is_null()
        || alphas_credit_out.is_null()
        || alphas_clicks_out.is_null()
        || betas_out.is_null()
        || summary_scalars_out.is_null()
    {
        return -1;
    }
    let model = unsafe { &mut *ptr };
    let ns = model.n_states;
    let n_jp = model.n_jackpots;
    let pol = unsafe { slice::from_raw_parts(policy, ns) };
    let root_opt = if n_roots > 0 && !roots.is_null() {
        Some(unsafe { slice::from_raw_parts(roots, n_roots as usize) })
    } else {
        None
    };

    let res = model.evaluate_policy_exact(pol, root_opt);

    unsafe {
        slice::from_raw_parts_mut(values_net_out, ns).copy_from_slice(&res.values_net);
        slice::from_raw_parts_mut(alphas_gross_out, ns).copy_from_slice(&res.alphas_gross);
        slice::from_raw_parts_mut(alphas_credit_out, ns).copy_from_slice(&res.alphas_credit);
        slice::from_raw_parts_mut(alphas_clicks_out, ns).copy_from_slice(&res.alphas_clicks);
        slice::from_raw_parts_mut(betas_out, ns).copy_from_slice(&res.betas);
        let summary = slice::from_raw_parts_mut(summary_scalars_out, 6);
        summary[0] = res.restart_net_ex;
        summary[1] = res.restart_gross_ex;
        summary[2] = res.restart_credit_ex;
        summary[3] = res.restart_clicks;
        summary[4] = res.restart_restarts;
        summary[5] = res.p_goal_normal;
        if n_jp > 0 {
            let gf = slice_mut_or_empty(gammas_flat_out, n_jp * ns);
            if !gf.is_empty() {
                gf.copy_from_slice(&res.gammas_flat);
            }
            let jp = slice_mut_or_empty(jp_probs_out, n_jp);
            if !jp.is_empty() {
                jp.copy_from_slice(&res.p_jackpot_by_idx);
            }
            let jc = slice_mut_or_empty(jp_credits_out, n_jp);
            if !jc.is_empty() {
                jc.copy_from_slice(&res.credit_by_jackpot_idx);
            }
        }
    }
    0
}

/// # Safety
/// `ptr` must be a valid `HypergraphModel` pointer; arrays hold `n_states` elements;
/// `out_percentiles` holds 3 f64s (`[p50, p80, p95]`).
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn poe2_hg_simulate_percentiles(
    ptr: *mut HypergraphModel,
    policy: *const i32,
    betas: *const f64,
    alphas_gross: *const f64,
    alphas_credit: *const f64,
    values_net: *const f64,
    restart_net_ex: f64,
    p_goal_normal: f64,
    start_id: u32,
    include_initial_base_cost: u32,
    n_sims: u32,
    seed: u64,
    out_percentiles: *mut f64,
) -> i32 {
    if ptr.is_null()
        || policy.is_null()
        || betas.is_null()
        || alphas_gross.is_null()
        || alphas_credit.is_null()
        || values_net.is_null()
        || out_percentiles.is_null()
    {
        return -1;
    }
    let model = unsafe { &mut *ptr };
    let ns = model.n_states;
    let pol = unsafe { slice::from_raw_parts(policy, ns) };
    let be = unsafe { slice::from_raw_parts(betas, ns) };
    let ag = unsafe { slice::from_raw_parts(alphas_gross, ns) };
    let ac = unsafe { slice::from_raw_parts(alphas_credit, ns) };
    let vn = unsafe { slice::from_raw_parts(values_net, ns) };

    let (p50, p80, p95) = model.simulate_policy_percentiles(
        pol,
        be,
        ag,
        ac,
        vn,
        restart_net_ex,
        p_goal_normal,
        start_id as usize,
        include_initial_base_cost != 0,
        n_sims as usize,
        seed,
    );
    let out = unsafe { slice::from_raw_parts_mut(out_percentiles, 3) };
    out[0] = p50;
    out[1] = p80;
    out[2] = p95;
    0
}

/// # Safety
/// `out_mean_tries` holds 1 f64; `out_percentiles_u32` holds 3 u32s (`[p50, p80, p90]`).
#[no_mangle]
pub unsafe extern "C" fn poe2_simulate_odds_trials(
    hit_probability: f64,
    n_trials: u32,
    seed: u64,
    out_mean_tries: *mut f64,
    out_percentiles_u32: *mut u32,
) -> i32 {
    if n_trials == 0
        || hit_probability <= 0.0
        || hit_probability >= 1.0
        || out_mean_tries.is_null()
        || out_percentiles_u32.is_null()
    {
        return -1;
    }
    let res = simulate_odds_trials(hit_probability, n_trials as usize, seed);
    unsafe {
        *out_mean_tries = res.mean_tries;
        let out_p = slice::from_raw_parts_mut(out_percentiles_u32, 3);
        out_p[0] = res.p50;
        out_p[1] = res.p80;
        out_p[2] = res.p90;
    }
    0
}

/// # Safety
/// Stage arrays each hold `n_stages` elements; `out_stats` holds 5 f64s
/// (`[exp_bases_mean, exp_craft_mean, p50, p80, p95]`).
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn poe2_simulate_recipe_stages(
    n_stages: u32,
    stage_kinds: *const u32,
    p0: *const f64,
    p1: *const f64,
    p2: *const f64,
    p3: *const f64,
    p4: *const f64,
    p5: *const f64,
    unit_base_cost_ex: f64,
    n_sims: u32,
    seed: u64,
    out_stats: *mut f64,
) -> i32 {
    if n_sims == 0 || out_stats.is_null() {
        return -1;
    }
    let ns = n_stages as usize;
    let sk = unsafe { slice_or_empty(stage_kinds, ns) };
    let v0 = unsafe { slice_or_empty(p0, ns) };
    let v1 = unsafe { slice_or_empty(p1, ns) };
    let v2 = unsafe { slice_or_empty(p2, ns) };
    let v3 = unsafe { slice_or_empty(p3, ns) };
    let v4 = unsafe { slice_or_empty(p4, ns) };
    let v5 = unsafe { slice_or_empty(p5, ns) };

    let res = simulate_recipe_stages(sk, v0, v1, v2, v3, v4, v5, unit_base_cost_ex, n_sims as usize, seed);
    let out = unsafe { slice::from_raw_parts_mut(out_stats, 5) };
    out[0] = res.exp_bases_mean;
    out[1] = res.exp_craft_mean;
    out[2] = res.p50;
    out[3] = res.p80;
    out[4] = res.p95;
    0
}
