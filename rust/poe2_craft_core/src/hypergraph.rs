// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
//! Compiled Hypergraph SSP/MDP Howard Policy Iteration, exact SCC evaluation, and renewal MC.

use std::collections::VecDeque;

use crate::linalg::{solve_multi_rhs_linear, TarjanWorkspace};
use crate::montecarlo::percentile_sorted;
use crate::mt19937::PyMt19937;

pub const TERM_ID: usize = 0;
pub const RESTART_ACTION: i32 = -1;
pub const UNREACHABLE_ACTION: i32 = -2;
pub const SELL_JACKPOT_ACTION: i32 = -3;

#[derive(Clone, Debug)]
struct ActionStateEntry {
    s: u32,
    jp_idx: i32,
    direct_tids: Vec<u32>,
    chaos_tids: Vec<u32>,
    can_hit_term: bool,
}

#[derive(Clone, Debug)]
pub struct PolicyEvalResult {
    pub values_net: Vec<f64>,
    pub alphas_gross: Vec<f64>,
    pub alphas_credit: Vec<f64>,
    pub alphas_clicks: Vec<f64>,
    pub betas: Vec<f64>,
    pub gammas_flat: Vec<f64>,
    pub restart_net_ex: f64,
    pub restart_gross_ex: f64,
    pub restart_credit_ex: f64,
    pub restart_clicks: f64,
    pub restart_restarts: f64,
    pub p_goal_normal: f64,
    pub p_jackpot_by_idx: Vec<f64>,
    pub credit_by_jackpot_idx: Vec<f64>,
}

/// Flat, cache-friendly compiled Hypergraph SSP model reusable across homotopy PI sweeps,
/// exact policy evaluations, and renewal-reward Monte Carlo simulations.
pub struct HypergraphModel {
    pub n_states: usize,
    pub normal_id: Option<usize>,
    pub can_restart: bool,
    pub base_cost_ex: f64,
    pub n_jackpots: usize,
    pub jackpot_resales: Vec<f64>,
    pub state_jp_idx: Vec<i32>,

    // Per-state transition CSR: transitions for state `s` are `tr_offsets[s]..tr_offsets[s + 1]`
    pub tr_offsets: Vec<u32>,
    pub tr_local_idx: Vec<i32>,
    pub tr_base_cost: Vec<f64>,
    pub tr_raw_cost: Vec<f64>,
    pub tr_is_click: Vec<u8>,
    pub tr_col_prob: Vec<f64>,
    pub tr_chaos_floor: Vec<i32>,

    // Direct transition outcomes CSR (empty for factored chaos transitions)
    pub out_offsets: Vec<u32>,
    pub out_nid: Vec<u32>,
    pub out_prob: Vec<f64>,

    // Factored chaos removal outcomes CSR
    pub rem_offsets: Vec<u32>,
    pub rem_rid: Vec<u32>,
    pub rem_prob: Vec<f64>,

    // Shared chaos add outcomes CSR indexed by `f_i * n_rem_max + rid`
    pub n_chaos_floors: usize,
    pub n_rem_max: usize,
    pub add_offsets: Vec<u32>,
    pub add_nid: Vec<u32>,
    pub add_prob: Vec<f64>,
    active_rids_by_floor: Vec<Vec<u32>>,
    has_any_chaos: bool,

    // Preclassified state partitions for fast Howard PI
    jp_sinks: Vec<u32>,
    restart_sinks: Vec<u32>,
    jp_decisions: Vec<(u32, usize, usize)>,
    action_states: Vec<ActionStateEntry>,

    // Lazy materialization cache for factored chaos transitions
    mat_ranges: Vec<(u32, u32)>,
    mat_nid: Vec<u32>,
    mat_prob: Vec<f64>,
    mat_slot: Vec<u32>,
    mat_stamp: Vec<u32>,
    mat_cur_stamp: u32,
}

impl HypergraphModel {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        n_states: usize,
        normal_id: i32,
        can_restart: bool,
        base_cost_ex: f64,
        jackpot_resales: &[f64],
        state_jp_idx: &[i32],
        state_order: &[u32],
        tr_offsets: &[u32],
        tr_base_cost: &[f64],
        tr_raw_cost: &[f64],
        tr_is_click: &[u8],
        tr_col_prob: &[f64],
        tr_chaos_floor: &[i32],
        out_offsets: &[u32],
        out_nid: &[u32],
        out_prob: &[f64],
        rem_offsets: &[u32],
        rem_rid: &[u32],
        rem_prob: &[f64],
        n_chaos_floors: usize,
        n_rem_max: usize,
        add_offsets: &[u32],
        add_nid: &[u32],
        add_prob: &[f64],
    ) -> Option<Self> {
        if n_states == 0 || tr_offsets.len() < n_states + 1 || state_jp_idx.len() < n_states {
            return None;
        }
        let n_trs = tr_offsets[n_states] as usize;
        if tr_base_cost.len() < n_trs
            || tr_raw_cost.len() < n_trs
            || tr_is_click.len() < n_trs
            || tr_col_prob.len() < n_trs
            || tr_chaos_floor.len() < n_trs
            || out_offsets.len() < n_trs + 1
            || rem_offsets.len() < n_trs + 1
        {
            return None;
        }
        let normal_opt = if normal_id >= 0 && (normal_id as usize) < n_states {
            Some(normal_id as usize)
        } else {
            None
        };

        let mut tr_local_idx = vec![0i32; n_trs];
        for s in 0..n_states {
            let start = tr_offsets[s] as usize;
            let end = tr_offsets[s + 1] as usize;
            for (local_i, tid) in (start..end).enumerate() {
                tr_local_idx[tid] = local_i as i32;
            }
        }

        let mut jp_sinks = Vec::new();
        let mut restart_sinks = Vec::new();
        let mut jp_decisions = Vec::new();
        let mut action_states_by_s: Vec<Option<ActionStateEntry>> = vec![None; n_states];
        let mut active_rids_flags = vec![vec![false; n_rem_max]; n_chaos_floors];

        for s in 1..n_states {
            let start = tr_offsets[s] as usize;
            let end = tr_offsets[s + 1] as usize;
            let n_s_trs = end - start;
            let jp_idx = state_jp_idx[s];

            if n_s_trs == 0 {
                if can_restart && normal_opt != Some(s) {
                    if jp_idx >= 0 {
                        jp_sinks.push(s as u32);
                    } else {
                        restart_sinks.push(s as u32);
                    }
                }
                continue;
            }

            if can_restart
                && normal_opt != Some(s)
                && jp_idx >= 0
                && n_s_trs == 1
                && tr_is_click[start] == 0
                && tr_raw_cost[start] == 0.0
                && tr_base_cost[start] == 0.0
                && tr_col_prob[start] == 0.0
                && tr_chaos_floor[start] < 0
            {
                let o0 = out_offsets[start] as usize;
                let o1 = out_offsets[start + 1] as usize;
                if o1 - o0 == 1 && out_prob[o0] == 1.0 {
                    jp_decisions.push((s as u32, jp_idx as usize, out_nid[o0] as usize));
                    continue;
                }
            }

            let mut direct_tids: Vec<u32> = Vec::new();
            let mut chaos_tids: Vec<u32> = Vec::new();
            let mut can_hit_term = false;

            for tid in start..end {
                let f_i = tr_chaos_floor[tid];
                if f_i >= 0 {
                    let fu = f_i as usize;
                    if fu < n_chaos_floors {
                        let r0 = rem_offsets[tid] as usize;
                        let r1 = rem_offsets[tid + 1] as usize;
                        for &rid in &rem_rid[r0..r1] {
                            let ru = rid as usize;
                            if ru < n_rem_max {
                                active_rids_flags[fu][ru] = true;
                            }
                        }
                    }
                    chaos_tids.push(tid as u32);
                } else {
                    let o0 = out_offsets[tid] as usize;
                    let o1 = out_offsets[tid + 1] as usize;
                    if !can_hit_term && out_nid[o0..o1].contains(&0) {
                        can_hit_term = true;
                    }
                    direct_tids.push(tid as u32);
                }
            }

            if direct_tids.len() > 1 {
                direct_tids.sort_by(|&a, &b| {
                    tr_base_cost[a as usize].total_cmp(&tr_base_cost[b as usize])
                });
            }
            if chaos_tids.len() > 1 {
                chaos_tids.sort_by(|&a, &b| {
                    tr_base_cost[a as usize].total_cmp(&tr_base_cost[b as usize])
                });
            }

            action_states_by_s[s] = Some(ActionStateEntry {
                s: s as u32,
                jp_idx,
                direct_tids,
                chaos_tids,
                can_hit_term,
            });
        }

        let mut action_states = Vec::with_capacity(n_states);
        if !state_order.is_empty() {
            for &s_u32 in state_order {
                let s = s_u32 as usize;
                if s < n_states {
                    if let Some(entry) = action_states_by_s[s].take() {
                        action_states.push(entry);
                    }
                }
            }
        }
        for entry in action_states_by_s.into_iter().flatten() {
            action_states.push(entry);
        }

        let mut active_rids_by_floor = Vec::with_capacity(n_chaos_floors);
        let mut has_any_chaos = false;
        for flags in &active_rids_flags {
            let mut rids = Vec::new();
            for (rid, &flag) in flags.iter().enumerate() {
                if flag {
                    rids.push(rid as u32);
                }
            }
            if !rids.is_empty() {
                has_any_chaos = true;
            }
            active_rids_by_floor.push(rids);
        }

        Some(Self {
            n_states,
            normal_id: normal_opt,
            can_restart,
            base_cost_ex,
            n_jackpots: jackpot_resales.len(),
            jackpot_resales: jackpot_resales.to_vec(),
            state_jp_idx: state_jp_idx[..n_states].to_vec(),
            tr_offsets: tr_offsets[..=n_states].to_vec(),
            tr_local_idx,
            tr_base_cost: tr_base_cost[..n_trs].to_vec(),
            tr_raw_cost: tr_raw_cost[..n_trs].to_vec(),
            tr_is_click: tr_is_click[..n_trs].to_vec(),
            tr_col_prob: tr_col_prob[..n_trs].to_vec(),
            tr_chaos_floor: tr_chaos_floor[..n_trs].to_vec(),
            out_offsets: out_offsets[..=n_trs].to_vec(),
            out_nid: out_nid.to_vec(),
            out_prob: out_prob.to_vec(),
            rem_offsets: rem_offsets[..=n_trs].to_vec(),
            rem_rid: rem_rid.to_vec(),
            rem_prob: rem_prob.to_vec(),
            n_chaos_floors,
            n_rem_max,
            add_offsets: add_offsets.to_vec(),
            add_nid: add_nid.to_vec(),
            add_prob: add_prob.to_vec(),
            active_rids_by_floor,
            has_any_chaos,
            jp_sinks,
            restart_sinks,
            jp_decisions,
            action_states,
            mat_ranges: vec![(0, 0); n_trs],
            mat_nid: Vec::new(),
            mat_prob: Vec::new(),
            mat_slot: vec![0; n_states],
            mat_stamp: vec![0; n_states],
            mat_cur_stamp: 1,
        })
    }

    #[inline]
    fn tid_for(&self, s: usize, pl: i32) -> usize {
        self.tr_offsets[s] as usize + pl as usize
    }

    /// Materialize factored chaos transition `tid` on demand, preserving exact Python insertion order.
    fn ensure_materialized(&mut self, tid: usize) {
        let f_i = self.tr_chaos_floor[tid];
        if f_i < 0 || self.mat_ranges[tid].1 > self.mat_ranges[tid].0 {
            return;
        }
        let r0 = self.rem_offsets[tid] as usize;
        let r1 = self.rem_offsets[tid + 1] as usize;
        let base_off = self.mat_nid.len();
        let floor_base = (f_i as usize) * self.n_rem_max;
        let cur_s = self.mat_cur_stamp;

        for ri in r0..r1 {
            let rid = self.rem_rid[ri] as usize;
            let p_rem = self.rem_prob[ri];
            let a_idx = floor_base + rid;
            if a_idx + 1 >= self.add_offsets.len() {
                continue;
            }
            let a0 = self.add_offsets[a_idx] as usize;
            let a1 = self.add_offsets[a_idx + 1] as usize;
            for ai in a0..a1 {
                let nid = self.add_nid[ai];
                let nu = nid as usize;
                let contrib = p_rem * self.add_prob[ai];
                if self.mat_stamp[nu] == cur_s {
                    let slot = self.mat_slot[nu] as usize;
                    self.mat_prob[slot] += contrib;
                } else {
                    self.mat_stamp[nu] = cur_s;
                    let slot = self.mat_nid.len();
                    self.mat_slot[nu] = slot as u32;
                    self.mat_nid.push(nid);
                    self.mat_prob.push(contrib);
                }
            }
        }

        let end_off = self.mat_nid.len();
        self.mat_ranges[tid] = (base_off as u32, end_off as u32);
        self.mat_cur_stamp = self.mat_cur_stamp.wrapping_add(1);
        if self.mat_cur_stamp == 0 {
            self.mat_stamp.fill(0);
            self.mat_cur_stamp = 1;
        }
    }

    #[inline]
    fn outcomes_of(&self, tid: usize) -> (&[u32], &[f64]) {
        if self.tr_chaos_floor[tid] < 0 {
            let s = self.out_offsets[tid] as usize;
            let e = self.out_offsets[tid + 1] as usize;
            (&self.out_nid[s..e], &self.out_prob[s..e])
        } else {
            let (s, e) = self.mat_ranges[tid];
            (&self.mat_nid[s as usize..e as usize], &self.mat_prob[s as usize..e as usize])
        }
    }

    /// Exact Tarjan-SCC sparse-linear Howard Policy Iteration matching `_solve_policy_iteration`.
    pub fn solve_policy_iteration(
        &mut self,
        initial_policy: &[i32],
        click_penalty_ex: f64,
        restart_penalty_ex: f64,
        collateral_penalty_ex: f64,
    ) -> Vec<i32> {
        let n_states = self.n_states;
        let mut policy_local = initial_policy[..n_states].to_vec();
        let eff_base_cost = self.base_cost_ex + restart_penalty_ex;
        let can_r = self.can_restart;
        let n_jp = self.n_jackpots;
        let normal_id = self.normal_id;
        let inf = f64::INFINITY;

        let no_col = collateral_penalty_ex == 0.0;
        let add_click = if no_col { click_penalty_ex } else { 0.0 };
        let has_add_click = add_click != 0.0;

        let n_trs = self.tr_base_cost.len();
        let mut tr_eff_bc = vec![0.0f64; n_trs];
        for (tid, eff) in tr_eff_bc.iter_mut().enumerate() {
            let click_c = if self.tr_is_click[tid] != 0 {
                click_penalty_ex
            } else {
                0.0
            };
            *eff = self.tr_base_cost[tid] + click_c + collateral_penalty_ex * self.tr_col_prob[tid];
        }

        // Only re-sort per-state action lists when collateral penalty alters cost ordering
        let col_sorted_actions: Option<Vec<(Vec<u32>, Vec<u32>)>> = if no_col {
            None
        } else {
            let mut v = Vec::with_capacity(self.action_states.len());
            for entry in &self.action_states {
                let mut d = entry.direct_tids.clone();
                if d.len() > 1 {
                    d.sort_by(|&a, &b| tr_eff_bc[a as usize].total_cmp(&tr_eff_bc[b as usize]));
                }
                let mut c = entry.chaos_tids.clone();
                if c.len() > 1 {
                    c.sort_by(|&a, &b| tr_eff_bc[a as usize].total_cmp(&tr_eff_bc[b as usize]));
                }
                v.push((d, c));
            }
            Some(v)
        };

        let mut e_add: Vec<f64> = vec![0.0; self.n_chaos_floors * self.n_rem_max];
        let mut al = vec![0.0f64; n_states];
        let mut al_gross_s = if n_jp > 0 {
            vec![0.0f64; n_states]
        } else {
            Vec::new()
        };
        let mut be = vec![0.0f64; n_states];
        let mut active_tid = vec![u32::MAX; n_states];
        let mut active_bc = vec![0.0f64; n_states];
        let mut vals = vec![0.0f64; n_states];

        // Reusable evaluation scratch buffers
        let mut indices = vec![-2i32; n_states];
        let mut eval_nodes: Vec<u32> = Vec::with_capacity(n_states);
        let mut scc_nodes: Vec<u32> = Vec::with_capacity(n_states);
        let mut scc_offsets: Vec<u32> = Vec::with_capacity(n_states + 1);
        let mut tarjan = TarjanWorkspace::new(n_states);
        let mut pos_map = vec![u32::MAX; n_states];
        let mut pos_stamp = vec![0u32; n_states];
        let mut cur_pos_stamp = 1u32;
        let mut row_ptr: Vec<u32> = Vec::with_capacity(321);
        let mut col_idx: Vec<u32> = Vec::with_capacity(1024);
        let mut mat_vals: Vec<f64> = Vec::with_capacity(1024);
        let mut rhs_buf: Vec<f64> = Vec::with_capacity(960);
        let mut sol_buf: Vec<f64> = Vec::with_capacity(960);

        // Flat linked-list reverse graph for incremental dirty-SCC propagation
        let mut rev_head = vec![u32::MAX; n_states];
        let mut rev_src: Vec<u32> = Vec::with_capacity(n_states * 4);
        let mut rev_next: Vec<u32> = Vec::with_capacity(n_states * 4);
        let mut in_dirty = vec![false; n_states];
        let mut dirty_q: VecDeque<u32> = VecDeque::with_capacity(256);

        let mut sinks_initialized = false;
        let mut changed_states: Option<Vec<u32>> = None;
        let mut next_changed: Vec<u32> = Vec::with_capacity(256);
        let mut sell_qs = vec![0.0f64; n_jp];

        for _iter in 0..25 {
            eval_nodes.clear();
            if let Some(ref changed) = changed_states {
                for &s_u32 in changed {
                    let s = s_u32 as usize;
                    let pl = policy_local[s];
                    if pl >= 0 {
                        let tid = self.tid_for(s, pl);
                        self.ensure_materialized(tid);
                        active_tid[s] = tid as u32;
                        active_bc[s] = tr_eff_bc[tid];
                    } else {
                        active_tid[s] = u32::MAX;
                        if pl == RESTART_ACTION {
                            al[s] = 0.0;
                            if n_jp > 0 {
                                al_gross_s[s] = 0.0;
                            }
                            be[s] = 1.0;
                        } else if pl == SELL_JACKPOT_ACTION {
                            let j_idx = self.state_jp_idx[s];
                            al[s] = if j_idx >= 0 {
                                -self.jackpot_resales[j_idx as usize]
                            } else {
                                0.0
                            };
                            if n_jp > 0 {
                                al_gross_s[s] = 0.0;
                            }
                            be[s] = 1.0;
                        } else {
                            al[s] = inf;
                            if n_jp > 0 {
                                al_gross_s[s] = inf;
                            }
                            be[s] = 0.0;
                        }
                    }
                }

                rev_head.fill(u32::MAX);
                rev_src.clear();
                rev_next.clear();
                for (s, &tid_u32) in active_tid.iter().enumerate().take(n_states).skip(1) {
                    if tid_u32 != u32::MAX {
                        let (nids, _) = self.outcomes_of(tid_u32 as usize);
                        for &nid in nids {
                            let nu = nid as usize;
                            if nu != 0 && nu != s {
                                let edge_idx = rev_src.len() as u32;
                                rev_src.push(s as u32);
                                rev_next.push(rev_head[nu]);
                                rev_head[nu] = edge_idx;
                            }
                        }
                    }
                }

                in_dirty.fill(false);
                dirty_q.clear();
                for &s_u32 in changed {
                    let s = s_u32 as usize;
                    if !in_dirty[s] {
                        in_dirty[s] = true;
                        dirty_q.push_back(s_u32);
                    }
                }
                while let Some(v_u32) = dirty_q.pop_front() {
                    let mut e = rev_head[v_u32 as usize];
                    while e != u32::MAX {
                        let u = rev_src[e as usize] as usize;
                        if !in_dirty[u] {
                            in_dirty[u] = true;
                            dirty_q.push_back(u as u32);
                        }
                        e = rev_next[e as usize];
                    }
                }

                indices.fill(-2);
                for s in 1..n_states {
                    if in_dirty[s] && active_tid[s] != u32::MAX {
                        indices[s] = -1;
                        eval_nodes.push(s as u32);
                    }
                }
            } else {
                indices.fill(-1);
                indices[0] = -2;
                for s in 1..n_states {
                    let pl = policy_local[s];
                    if pl >= 0 {
                        let tid = self.tid_for(s, pl);
                        self.ensure_materialized(tid);
                        eval_nodes.push(s as u32);
                        active_tid[s] = tid as u32;
                        active_bc[s] = tr_eff_bc[tid];
                    } else {
                        indices[s] = -2;
                        active_tid[s] = u32::MAX;
                        if pl == RESTART_ACTION {
                            al[s] = 0.0;
                            if n_jp > 0 {
                                al_gross_s[s] = 0.0;
                            }
                            be[s] = 1.0;
                        } else if pl == SELL_JACKPOT_ACTION {
                            let j_idx = self.state_jp_idx[s];
                            al[s] = if j_idx >= 0 {
                                -self.jackpot_resales[j_idx as usize]
                            } else {
                                0.0
                            };
                            if n_jp > 0 {
                                al_gross_s[s] = 0.0;
                            }
                            be[s] = 1.0;
                        } else {
                            al[s] = inf;
                            if n_jp > 0 {
                                al_gross_s[s] = inf;
                            }
                            be[s] = 0.0;
                        }
                    }
                }
            }

            {
                let active_tid_ref = &active_tid;
                let tr_chaos_floor = &self.tr_chaos_floor;
                let out_offsets = &self.out_offsets;
                let out_nid = &self.out_nid;
                let mat_ranges = &self.mat_ranges;
                let mat_nid = &self.mat_nid;
                tarjan.run(
                    n_states,
                    &eval_nodes,
                    |v| {
                        let tid_u32 = active_tid_ref[v];
                        if tid_u32 == u32::MAX {
                            &[]
                        } else {
                            let tid = tid_u32 as usize;
                            if tr_chaos_floor[tid] < 0 {
                                &out_nid[out_offsets[tid] as usize..out_offsets[tid + 1] as usize]
                            } else {
                                let (a, b) = mat_ranges[tid];
                                &mat_nid[a as usize..b as usize]
                            }
                        }
                    },
                    &mut indices,
                    &mut scc_nodes,
                    &mut scc_offsets,
                );
            }

            let n_sccs = scc_offsets.len() - 1;
            for ci in 0..n_sccs {
                let c_start = scc_offsets[ci] as usize;
                let c_end = scc_offsets[ci + 1] as usize;
                let comp = &scc_nodes[c_start..c_end];
                if comp.len() == 1 {
                    let s = comp[0] as usize;
                    let bc = active_bc[s];
                    let tid = active_tid[s] as usize;
                    let (nids, probs) = self.outcomes_of(tid);
                    let mut p_self = 0.0;
                    let mut sa = bc;
                    let mut sb = 0.0;
                    if n_jp > 0 {
                        let mut sg = bc;
                        for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                            let nid = nid_u32 as usize;
                            if nid == s {
                                p_self += pr;
                            } else if nid != 0 {
                                sa += pr * al[nid];
                                sg += pr * al_gross_s[nid];
                                sb += pr * be[nid];
                            }
                        }
                        let denom = 1.0 - p_self;
                        if denom <= 1e-15 {
                            al[s] = inf;
                            al_gross_s[s] = inf;
                            be[s] = if can_r { 1.0 } else { 0.0 };
                        } else {
                            let inv_d = 1.0 / denom;
                            al[s] = sa * inv_d;
                            al_gross_s[s] = sg * inv_d;
                            if can_r {
                                be[s] = sb * inv_d;
                            }
                        }
                    } else if can_r {
                        for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                            let nid = nid_u32 as usize;
                            if nid == s {
                                p_self += pr;
                            } else if nid != 0 {
                                sa += pr * al[nid];
                                sb += pr * be[nid];
                            }
                        }
                        let denom = 1.0 - p_self;
                        if denom <= 1e-15 {
                            al[s] = inf;
                            be[s] = 1.0;
                        } else {
                            let inv_d = 1.0 / denom;
                            al[s] = sa * inv_d;
                            be[s] = sb * inv_d;
                        }
                    } else {
                        for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                            let nid = nid_u32 as usize;
                            if nid == s {
                                p_self += pr;
                            } else if nid != 0 {
                                sa += pr * al[nid];
                            }
                        }
                        let denom = 1.0 - p_self;
                        if denom <= 1e-15 {
                            al[s] = inf;
                            be[s] = 0.0;
                        } else {
                            al[s] = sa / denom;
                        }
                    }
                } else {
                    let m = comp.len();
                    if m <= 320 {
                        for (idx, &node_u32) in comp.iter().enumerate() {
                            let nu = node_u32 as usize;
                            pos_stamp[nu] = cur_pos_stamp;
                            pos_map[nu] = idx as u32;
                        }

                        let n_rhs = 1 + usize::from(n_jp > 0) + usize::from(can_r);
                        row_ptr.clear();
                        row_ptr.push(0);
                        col_idx.clear();
                        mat_vals.clear();
                        rhs_buf.clear();
                        rhs_buf.resize(n_rhs * m, 0.0);
                        sol_buf.resize(n_rhs * m, 0.0);

                        let rg_off = if n_jp > 0 { m } else { 0 };
                        let rb_off = if n_jp > 0 { 2 * m } else { m };

                        for (idx, &s_u32) in comp.iter().enumerate() {
                            let s = s_u32 as usize;
                            let bc = active_bc[s];
                            let tid = active_tid[s] as usize;
                            let (nids, probs) = self.outcomes_of(tid);
                            col_idx.push(idx as u32);
                            mat_vals.push(1.0);
                            let mut va = bc;
                            let mut vg = bc;
                            let mut vb = 0.0;
                            for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                                let nid = nid_u32 as usize;
                                if pos_stamp[nid] == cur_pos_stamp {
                                    col_idx.push(pos_map[nid]);
                                    mat_vals.push(-pr);
                                } else if nid != 0 {
                                    va += pr * al[nid];
                                    if n_jp > 0 {
                                        vg += pr * al_gross_s[nid];
                                    }
                                    if can_r {
                                        vb += pr * be[nid];
                                    }
                                }
                            }
                            row_ptr.push(col_idx.len() as u32);
                            rhs_buf[idx] = va;
                            if n_jp > 0 {
                                rhs_buf[rg_off + idx] = vg;
                            }
                            if can_r {
                                rhs_buf[rb_off + idx] = vb;
                            }
                        }

                        solve_multi_rhs_linear(
                            m,
                            &row_ptr,
                            &col_idx,
                            &mat_vals,
                            n_rhs,
                            &rhs_buf,
                            &mut sol_buf,
                        );

                        for (idx, &s_u32) in comp.iter().enumerate() {
                            let s = s_u32 as usize;
                            al[s] = sol_buf[idx];
                            if n_jp > 0 {
                                al_gross_s[s] = sol_buf[rg_off + idx];
                            }
                            if can_r {
                                be[s] = sol_buf[rb_off + idx];
                            }
                        }

                        cur_pos_stamp = cur_pos_stamp.wrapping_add(1);
                        if cur_pos_stamp == 0 {
                            pos_stamp.fill(0);
                            cur_pos_stamp = 1;
                        }
                    } else {
                        for _ in 0..500 {
                            let mut md = 0.0f64;
                            for &s_u32 in comp {
                                let s = s_u32 as usize;
                                let bc = active_bc[s];
                                let tid = active_tid[s] as usize;
                                let (nids, probs) = self.outcomes_of(tid);
                                let mut na = bc;
                                let mut ng = bc;
                                let mut nb = 0.0;
                                for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                                    let nid = nid_u32 as usize;
                                    if nid != 0 {
                                        na += pr * al[nid];
                                        if n_jp > 0 {
                                            ng += pr * al_gross_s[nid];
                                        }
                                        if can_r {
                                            nb += pr * be[nid];
                                        }
                                    }
                                }
                                let ra = (na - al[s]).abs() / na.abs().max(1.0);
                                let rb = (nb - be[s]).abs();
                                md = md.max(ra).max(rb);
                                al[s] = na;
                                if n_jp > 0 {
                                    al_gross_s[s] = ng;
                                }
                                if can_r {
                                    be[s] = nb;
                                }
                            }
                            if md < 1e-9 {
                                break;
                            }
                        }
                    }
                }
            }

            let (r_val, p_succ) = if can_r {
                if let Some(nid) = normal_id {
                    let ps = 1.0 - be[nid];
                    let rv = if ps > 1e-15 && al[nid].is_finite() {
                        let gross_src = if n_jp > 0 { al_gross_s[nid] } else { al[nid] };
                        let gross_r = (eff_base_cost + gross_src) / ps;
                        let raw_r = (eff_base_cost + al[nid]) / ps;
                        (0.25 * gross_r).max(raw_r)
                    } else {
                        inf
                    };
                    vals[0] = 0.0;
                    for s in 1..n_states {
                        vals[s] = if al[s].is_finite() {
                            al[s] + be[s] * rv
                        } else {
                            inf
                        };
                    }
                    (rv, ps)
                } else {
                    vals[0] = 0.0;
                    vals[1..n_states].copy_from_slice(&al[1..n_states]);
                    (inf, 1.0)
                }
            } else {
                vals[0] = 0.0;
                vals[1..n_states].copy_from_slice(&al[1..n_states]);
                (inf, 1.0)
            };

            if can_r && p_succ <= 1e-15 {
                break;
            }

            next_changed.clear();
            let r_finite = r_val.is_finite();

            if !sinks_initialized && can_r && r_finite {
                for &s_u32 in &self.restart_sinks {
                    let s = s_u32 as usize;
                    if policy_local[s] != RESTART_ACTION {
                        policy_local[s] = RESTART_ACTION;
                        next_changed.push(s_u32);
                    }
                }
                for &s_u32 in &self.jp_sinks {
                    let s = s_u32 as usize;
                    if policy_local[s] != SELL_JACKPOT_ACTION {
                        policy_local[s] = SELL_JACKPOT_ACTION;
                        next_changed.push(s_u32);
                    }
                }
                sinks_initialized = true;
            }

            if can_r && n_jp > 0 {
                if r_finite {
                    for (j, &resale) in self.jackpot_resales.iter().enumerate() {
                        sell_qs[j] = r_val - resale.min(0.95 * r_val);
                    }
                } else {
                    sell_qs.fill(inf);
                }
            }

            for &(s_u32, jp_idx, cont_id) in &self.jp_decisions {
                let s = s_u32 as usize;
                let cur_pl = policy_local[s];
                let mut best_pl = cur_pl;
                let mut best_q = vals[s];
                let mut tol = if best_q >= inf {
                    1e-7
                } else {
                    (1e-8 * best_q.abs()).max(1e-7)
                };
                let sq = sell_qs[jp_idx];
                if sq < best_q - tol {
                    best_q = sq;
                    best_pl = SELL_JACKPOT_ACTION;
                    tol = (1e-8 * best_q.abs()).max(1e-7);
                }
                let cq = vals[cont_id];
                if cq < best_q - tol {
                    best_q = cq;
                    best_pl = 0;
                }
                if best_pl != cur_pl {
                    policy_local[s] = best_pl;
                    vals[s] = best_q;
                    next_changed.push(s_u32);
                }
            }

            let mut has_inf = false;
            let mut min_v = inf;
            let mut min_v_nt = inf;
            for (s, &v) in vals.iter().enumerate() {
                if v >= inf {
                    has_inf = true;
                } else {
                    if v < min_v {
                        min_v = v;
                    }
                    if s > 0 && v < min_v_nt {
                        min_v_nt = v;
                    }
                }
            }
            if min_v >= inf {
                min_v = 0.0;
            }
            if has_inf || n_states <= 1 || min_v_nt >= inf {
                min_v_nt = min_v;
            }
            let mut min_v_lb = if min_v >= 0.0 {
                min_v * (1.0 - 1e-9) - 1e-9
            } else {
                min_v * (1.0 + 1e-9) - 1e-9
            };
            let mut min_v_nt_lb = if min_v_nt >= 0.0 {
                min_v_nt * (1.0 - 1e-9) - 1e-9
            } else {
                min_v_nt * (1.0 + 1e-9) - 1e-9
            };

            let mut min_e_lb = min_v_lb;
            if self.has_any_chaos {
                if !has_inf {
                    let mut min_e_global = inf;
                    for f_i in 0..self.n_chaos_floors {
                        let f_off = f_i * self.n_rem_max;
                        for &rid_u32 in &self.active_rids_by_floor[f_i] {
                            let rid = rid_u32 as usize;
                            let a_idx = f_off + rid;
                            let a0 = self.add_offsets[a_idx] as usize;
                            let a1 = self.add_offsets[a_idx + 1] as usize;
                            let mut acc = 0.0;
                            for ai in a0..a1 {
                                acc += self.add_prob[ai] * vals[self.add_nid[ai] as usize];
                            }
                            e_add[a_idx] = acc;
                            if acc < min_e_global {
                                min_e_global = acc;
                            }
                        }
                    }
                    if min_e_global < inf {
                        let cand_e_lb = if min_e_global >= 0.0 {
                            min_e_global * (1.0 - 1e-9) - 1e-9
                        } else {
                            min_e_global * (1.0 + 1e-9) - 1e-9
                        };
                        if cand_e_lb > min_e_lb {
                            min_e_lb = cand_e_lb;
                        }
                    }
                } else {
                    for f_i in 0..self.n_chaos_floors {
                        let f_off = f_i * self.n_rem_max;
                        for &rid_u32 in &self.active_rids_by_floor[f_i] {
                            let rid = rid_u32 as usize;
                            let a_idx = f_off + rid;
                            let a0 = self.add_offsets[a_idx] as usize;
                            let a1 = self.add_offsets[a_idx + 1] as usize;
                            let mut acc = 0.0;
                            for ai in a0..a1 {
                                let vn = vals[self.add_nid[ai] as usize];
                                if vn >= inf {
                                    acc = inf;
                                    break;
                                }
                                acc += self.add_prob[ai] * vn;
                            }
                            e_add[a_idx] = acc;
                        }
                    }
                }
            }

            if !has_inf {
                for (a_idx, entry) in self.action_states.iter().enumerate() {
                    let s = entry.s as usize;
                    let cur_pl = policy_local[s];
                    let mut best_pl = cur_pl;
                    let mut best_q = vals[s];
                    let mut tol = (1e-8 * best_q.abs()).max(1e-7);
                    let mut best_thresh = best_q - tol;

                    if can_r && normal_id != Some(s) {
                        if entry.jp_idx >= 0 {
                            let sq = sell_qs[entry.jp_idx as usize];
                            if sq < best_thresh {
                                best_q = sq;
                                best_pl = SELL_JACKPOT_ACTION;
                                tol = (1e-8 * best_q.abs()).max(1e-7);
                                best_thresh = best_q - tol;
                            }
                        } else if r_val < best_thresh {
                            best_q = r_val;
                            best_pl = RESTART_ACTION;
                            tol = (1e-8 * best_q.abs()).max(1e-7);
                            best_thresh = best_q - tol;
                        }
                    }

                    let (direct_l, chaos_l): (&[u32], &[u32]) =
                        if let Some(ref sorted_v) = col_sorted_actions {
                            (&sorted_v[a_idx].0, &sorted_v[a_idx].1)
                        } else {
                            (&entry.direct_tids, &entry.chaos_tids)
                        };

                    let d_lb = if entry.can_hit_term {
                        min_v_lb
                    } else {
                        min_v_nt_lb
                    };

                    if has_add_click {
                        let mut cutoff = best_thresh - d_lb - add_click;
                        for &tid_u32 in direct_l {
                            let tid = tid_u32 as usize;
                            let bc = self.tr_base_cost[tid];
                            if bc >= cutoff {
                                break;
                            }
                            let mut q = if self.tr_is_click[tid] != 0 {
                                bc + add_click
                            } else {
                                bc
                            };
                            let o0 = self.out_offsets[tid] as usize;
                            let o1 = self.out_offsets[tid + 1] as usize;
                            for oi in o0..o1 {
                                q += self.out_prob[oi] * vals[self.out_nid[oi] as usize];
                            }
                            if q < best_thresh {
                                best_q = q;
                                best_pl = self.tr_local_idx[tid];
                                tol = (1e-8 * best_q.abs()).max(1e-7);
                                best_thresh = best_q - tol;
                                cutoff = best_thresh - d_lb - add_click;
                            }
                        }
                        if !chaos_l.is_empty() {
                            let mut c_cutoff = best_thresh - min_e_lb - add_click;
                            for &tid_u32 in chaos_l {
                                let tid = tid_u32 as usize;
                                let bc = self.tr_base_cost[tid];
                                if bc >= c_cutoff {
                                    break;
                                }
                                let mut q = bc + add_click;
                                let f_off = (self.tr_chaos_floor[tid] as usize) * self.n_rem_max;
                                let r0 = self.rem_offsets[tid] as usize;
                                let r1 = self.rem_offsets[tid + 1] as usize;
                                for ri in r0..r1 {
                                    q += self.rem_prob[ri] * e_add[f_off + self.rem_rid[ri] as usize];
                                }
                                if q < best_thresh {
                                    best_q = q;
                                    best_pl = self.tr_local_idx[tid];
                                    tol = (1e-8 * best_q.abs()).max(1e-7);
                                    best_thresh = best_q - tol;
                                    c_cutoff = best_thresh - min_e_lb - add_click;
                                }
                            }
                        }
                    } else {
                        let mut cutoff = best_thresh - d_lb;
                        for &tid_u32 in direct_l {
                            let tid = tid_u32 as usize;
                            let bc = if no_col {
                                self.tr_base_cost[tid]
                            } else {
                                tr_eff_bc[tid]
                            };
                            if bc >= cutoff {
                                break;
                            }
                            let mut q = bc;
                            let o0 = self.out_offsets[tid] as usize;
                            let o1 = self.out_offsets[tid + 1] as usize;
                            for oi in o0..o1 {
                                q += self.out_prob[oi] * vals[self.out_nid[oi] as usize];
                            }
                            if q < best_thresh {
                                best_q = q;
                                best_pl = self.tr_local_idx[tid];
                                tol = (1e-8 * best_q.abs()).max(1e-7);
                                best_thresh = best_q - tol;
                                cutoff = best_thresh - d_lb;
                            }
                        }
                        if !chaos_l.is_empty() {
                            let mut c_cutoff = best_thresh - min_e_lb;
                            for &tid_u32 in chaos_l {
                                let tid = tid_u32 as usize;
                                let bc = if no_col {
                                    self.tr_base_cost[tid]
                                } else {
                                    tr_eff_bc[tid]
                                };
                                if bc >= c_cutoff {
                                    break;
                                }
                                let mut q = bc;
                                let f_off = (self.tr_chaos_floor[tid] as usize) * self.n_rem_max;
                                let r0 = self.rem_offsets[tid] as usize;
                                let r1 = self.rem_offsets[tid + 1] as usize;
                                for ri in r0..r1 {
                                    q += self.rem_prob[ri] * e_add[f_off + self.rem_rid[ri] as usize];
                                }
                                if q < best_thresh {
                                    best_q = q;
                                    best_pl = self.tr_local_idx[tid];
                                    tol = (1e-8 * best_q.abs()).max(1e-7);
                                    best_thresh = best_q - tol;
                                    c_cutoff = best_thresh - min_e_lb;
                                }
                            }
                        }
                    }

                    if best_pl != cur_pl {
                        policy_local[s] = best_pl;
                        vals[s] = best_q;
                        if best_q < min_v_nt {
                            min_v_nt = best_q;
                            min_v_nt_lb = if min_v_nt >= 0.0 {
                                min_v_nt * (1.0 - 1e-9) - 1e-9
                            } else {
                                min_v_nt * (1.0 + 1e-9) - 1e-9
                            };
                            if best_q < min_v {
                                min_v = best_q;
                                min_v_lb = min_v_nt_lb;
                            }
                        }
                        next_changed.push(entry.s);
                    }
                }
            } else {
                for (a_idx, entry) in self.action_states.iter().enumerate() {
                    let s = entry.s as usize;
                    let cur_pl = policy_local[s];
                    let mut best_pl = cur_pl;
                    let mut best_q = vals[s];
                    let mut tol = if best_q >= inf {
                        1e-7
                    } else {
                        (1e-8 * best_q.abs()).max(1e-7)
                    };

                    if can_r && normal_id != Some(s) {
                        if entry.jp_idx >= 0 {
                            let sq = sell_qs[entry.jp_idx as usize];
                            if sq < best_q - tol {
                                best_q = sq;
                                best_pl = SELL_JACKPOT_ACTION;
                                tol = (1e-8 * best_q.abs()).max(1e-7);
                            }
                        } else if r_val < best_q - tol {
                            best_q = r_val;
                            best_pl = RESTART_ACTION;
                            tol = (1e-8 * best_q.abs()).max(1e-7);
                        }
                    }

                    let (direct_l, chaos_l): (&[u32], &[u32]) =
                        if let Some(ref sorted_v) = col_sorted_actions {
                            (&sorted_v[a_idx].0, &sorted_v[a_idx].1)
                        } else {
                            (&entry.direct_tids, &entry.chaos_tids)
                        };

                    let mut cutoff = if best_q >= inf {
                        inf
                    } else {
                        best_q - tol - min_v_lb - add_click
                    };
                    for &tid_u32 in direct_l {
                        let tid = tid_u32 as usize;
                        let bc = if no_col {
                            self.tr_base_cost[tid]
                        } else {
                            tr_eff_bc[tid]
                        };
                        if bc >= cutoff {
                            break;
                        }
                        let mut q = if has_add_click && self.tr_is_click[tid] != 0 {
                            bc + add_click
                        } else {
                            bc
                        };
                        let o0 = self.out_offsets[tid] as usize;
                        let o1 = self.out_offsets[tid + 1] as usize;
                        for oi in o0..o1 {
                            let vn = vals[self.out_nid[oi] as usize];
                            if vn >= inf {
                                q = inf;
                                break;
                            }
                            q += self.out_prob[oi] * vn;
                        }
                        if q < best_q - tol {
                            best_q = q;
                            best_pl = self.tr_local_idx[tid];
                            tol = (1e-8 * best_q.abs()).max(1e-7);
                            cutoff = best_q - tol - min_v_lb - add_click;
                        }
                    }

                    if !chaos_l.is_empty() {
                        for &tid_u32 in chaos_l {
                            let tid = tid_u32 as usize;
                            let bc = if no_col {
                                self.tr_base_cost[tid]
                            } else {
                                tr_eff_bc[tid]
                            };
                            if bc >= cutoff {
                                break;
                            }
                            let mut q = bc + add_click;
                            let f_off = (self.tr_chaos_floor[tid] as usize) * self.n_rem_max;
                            let r0 = self.rem_offsets[tid] as usize;
                            let r1 = self.rem_offsets[tid + 1] as usize;
                            for ri in r0..r1 {
                                let ev_r = e_add[f_off + self.rem_rid[ri] as usize];
                                if ev_r >= inf {
                                    q = inf;
                                    break;
                                }
                                q += self.rem_prob[ri] * ev_r;
                            }
                            if q < best_q - tol {
                                best_q = q;
                                best_pl = self.tr_local_idx[tid];
                                tol = (1e-8 * best_q.abs()).max(1e-7);
                                cutoff = best_q - tol - min_v_lb - add_click;
                            }
                        }
                    }

                    if best_pl != cur_pl {
                        policy_local[s] = best_pl;
                        vals[s] = best_q;
                        next_changed.push(entry.s);
                    }
                }
            }

            if next_changed.is_empty() {
                break;
            }
            changed_states = Some(next_changed.clone());
        }

        policy_local
    }

    /// Exact Tarjan-SCC sparse-linear evaluation matching `evaluate_policy_exact`.
    pub fn evaluate_policy_exact(
        &mut self,
        policy_local: &[i32],
        roots: Option<&[u32]>,
    ) -> PolicyEvalResult {
        let n_states = self.n_states;
        let n_jp = self.n_jackpots;
        let inf = f64::INFINITY;

        let mut al_gross = vec![0.0f64; n_states];
        let mut al_credit = vec![0.0f64; n_states];
        let mut al_clicks = vec![0.0f64; n_states];
        let mut be = vec![0.0f64; n_states];
        let mut gammas_flat = vec![0.0f64; n_jp * n_states];

        let mut indices = vec![-1i32; n_states];
        indices[0] = -2;
        let mut active_nodes: Vec<u32> = Vec::with_capacity(n_states);
        let mut active_tid = vec![u32::MAX; n_states];

        if let Some(root_slice) = roots {
            indices.fill(-2);
            let mut seen = vec![false; n_states];
            seen[0] = true;
            let mut rq: VecDeque<usize> = VecDeque::new();
            for &r_u32 in root_slice {
                let r = r_u32 as usize;
                if r > 0 && r < n_states && !seen[r] {
                    seen[r] = true;
                    rq.push_back(r);
                }
            }
            while let Some(s) = rq.pop_front() {
                let pl = policy_local[s];
                if pl >= 0 {
                    let tid = self.tid_for(s, pl);
                    self.ensure_materialized(tid);
                    indices[s] = -1;
                    active_nodes.push(s as u32);
                    active_tid[s] = tid as u32;
                    let (nids, _) = self.outcomes_of(tid);
                    for &nid_u32 in nids {
                        let nid = nid_u32 as usize;
                        if nid < n_states && !seen[nid] {
                            seen[nid] = true;
                            rq.push_back(nid);
                        }
                    }
                } else if pl == RESTART_ACTION {
                    be[s] = 1.0;
                } else if pl == SELL_JACKPOT_ACTION {
                    let j_idx = self.state_jp_idx[s];
                    al_credit[s] = if j_idx >= 0 {
                        self.jackpot_resales[j_idx as usize]
                    } else {
                        0.0
                    };
                    be[s] = 1.0;
                    if j_idx >= 0 && (j_idx as usize) < n_jp {
                        gammas_flat[(j_idx as usize) * n_states + s] = 1.0;
                    }
                } else {
                    al_gross[s] = inf;
                }
            }
        } else {
            for s in 1..n_states {
                let pl = policy_local[s];
                if pl >= 0 {
                    let tid = self.tid_for(s, pl);
                    self.ensure_materialized(tid);
                    active_nodes.push(s as u32);
                    active_tid[s] = tid as u32;
                } else {
                    indices[s] = -2;
                    if pl == RESTART_ACTION {
                        be[s] = 1.0;
                    } else if pl == SELL_JACKPOT_ACTION {
                        let j_idx = self.state_jp_idx[s];
                        al_credit[s] = if j_idx >= 0 {
                            self.jackpot_resales[j_idx as usize]
                        } else {
                            0.0
                        };
                        be[s] = 1.0;
                        if j_idx >= 0 && (j_idx as usize) < n_jp {
                            gammas_flat[(j_idx as usize) * n_states + s] = 1.0;
                        }
                    } else {
                        al_gross[s] = inf;
                    }
                }
            }
        }

        let mut tarjan = TarjanWorkspace::new(n_states);
        let mut scc_nodes = Vec::with_capacity(active_nodes.len());
        let mut scc_offsets = Vec::with_capacity(active_nodes.len() + 1);
        {
            let active_tid_ref = &active_tid;
            let tr_chaos_floor = &self.tr_chaos_floor;
            let out_offsets = &self.out_offsets;
            let out_nid = &self.out_nid;
            let mat_ranges = &self.mat_ranges;
            let mat_nid = &self.mat_nid;
            tarjan.run(
                n_states,
                &active_nodes,
                |v| {
                    let tid_u32 = active_tid_ref[v];
                    if tid_u32 == u32::MAX {
                        &[]
                    } else {
                        let tid = tid_u32 as usize;
                        if tr_chaos_floor[tid] < 0 {
                            &out_nid[out_offsets[tid] as usize..out_offsets[tid + 1] as usize]
                        } else {
                            let (a, b) = mat_ranges[tid];
                            &mat_nid[a as usize..b as usize]
                        }
                    }
                },
                &mut indices,
                &mut scc_nodes,
                &mut scc_offsets,
            );
        }

        let mut pos_map = vec![u32::MAX; n_states];
        let mut pos_stamp = vec![0u32; n_states];
        let mut cur_pos_stamp = 1u32;
        let mut s_gam = vec![0.0f64; n_jp];

        let n_sccs = scc_offsets.len() - 1;
        for ci in 0..n_sccs {
            let c_start = scc_offsets[ci] as usize;
            let c_end = scc_offsets[ci + 1] as usize;
            let comp = &scc_nodes[c_start..c_end];
            if comp.len() == 1 {
                let s = comp[0] as usize;
                let tid = active_tid[s] as usize;
                let (nids, probs) = self.outcomes_of(tid);
                let mut p_self = 0.0;
                let mut sg = self.tr_base_cost[tid];
                let mut sc = 0.0;
                let mut sk = if self.tr_is_click[tid] != 0 { 1.0 } else { 0.0 };
                let mut sb = 0.0;
                if n_jp > 0 {
                    s_gam.fill(0.0);
                    for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                        let nid = nid_u32 as usize;
                        if nid == s {
                            p_self += pr;
                        } else if nid != 0 {
                            sg += pr * al_gross[nid];
                            sc += pr * al_credit[nid];
                            sk += pr * al_clicks[nid];
                            sb += pr * be[nid];
                            for (j, gj) in s_gam.iter_mut().enumerate() {
                                *gj += pr * gammas_flat[j * n_states + nid];
                            }
                        }
                    }
                } else {
                    for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                        let nid = nid_u32 as usize;
                        if nid == s {
                            p_self += pr;
                        } else if nid != 0 {
                            sg += pr * al_gross[nid];
                            sk += pr * al_clicks[nid];
                            sb += pr * be[nid];
                        }
                    }
                }
                let denom = 1.0 - p_self;
                if denom <= 1e-15 {
                    al_gross[s] = inf;
                    be[s] = if self.can_restart { 1.0 } else { 0.0 };
                } else {
                    let inv_d = 1.0 / denom;
                    al_gross[s] = sg * inv_d;
                    al_credit[s] = sc * inv_d;
                    al_clicks[s] = sk * inv_d;
                    be[s] = sb * inv_d;
                    if n_jp > 0 {
                        for (j, &gj) in s_gam.iter().enumerate() {
                            gammas_flat[j * n_states + s] = gj * inv_d;
                        }
                    }
                }
            } else {
                let m = comp.len();
                if m <= 320 {
                    for (idx, &node_u32) in comp.iter().enumerate() {
                        let nu = node_u32 as usize;
                        pos_stamp[nu] = cur_pos_stamp;
                        pos_map[nu] = idx as u32;
                    }

                    let mut row_ptr = Vec::with_capacity(m + 1);
                    row_ptr.push(0u32);
                    let mut col_idx = Vec::with_capacity(m * 4);
                    let mut mat_vals = Vec::with_capacity(m * 4);
                    let mut rhs_g = vec![0.0f64; m];
                    let mut rhs_b = vec![0.0f64; m];
                    let mut rhs_k = vec![0.0f64; m];
                    let mut rhs_c = vec![0.0f64; m];
                    let mut rhs_gam = vec![vec![0.0f64; m]; n_jp];

                    for (idx, &s_u32) in comp.iter().enumerate() {
                        let s = s_u32 as usize;
                        let tid = active_tid[s] as usize;
                        let (nids, probs) = self.outcomes_of(tid);
                        col_idx.push(idx as u32);
                        mat_vals.push(1.0);
                        let mut rg = self.tr_base_cost[tid];
                        let mut rc = 0.0;
                        let mut rk = if self.tr_is_click[tid] != 0 { 1.0 } else { 0.0 };
                        let mut rb = 0.0;
                        for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                            let nid = nid_u32 as usize;
                            if pos_stamp[nid] == cur_pos_stamp {
                                col_idx.push(pos_map[nid]);
                                mat_vals.push(-pr);
                            } else if nid != 0 {
                                rg += pr * al_gross[nid];
                                rk += pr * al_clicks[nid];
                                rb += pr * be[nid];
                                if n_jp > 0 {
                                    rc += pr * al_credit[nid];
                                    for (j, rgj) in rhs_gam.iter_mut().enumerate() {
                                        rgj[idx] += pr * gammas_flat[j * n_states + nid];
                                    }
                                }
                            }
                        }
                        row_ptr.push(col_idx.len() as u32);
                        rhs_g[idx] = rg;
                        rhs_b[idx] = rb;
                        rhs_c[idx] = rc;
                        rhs_k[idx] = rk;
                    }

                    let mut active_jp_rhs: Vec<usize> = Vec::new();
                    for (j, rgj) in rhs_gam.iter().enumerate() {
                        if rgj.iter().any(|&v| v > 0.0) {
                            active_jp_rhs.push(j);
                        }
                    }

                    let n_rhs = 3 + usize::from(n_jp > 0) + active_jp_rhs.len();
                    let mut rhs_all = Vec::with_capacity(n_rhs * m);
                    rhs_all.extend_from_slice(&rhs_g);
                    rhs_all.extend_from_slice(&rhs_b);
                    rhs_all.extend_from_slice(&rhs_k);
                    if n_jp > 0 {
                        rhs_all.extend_from_slice(&rhs_c);
                    }
                    for &j in &active_jp_rhs {
                        rhs_all.extend_from_slice(&rhs_gam[j]);
                    }

                    let mut sols = vec![0.0f64; n_rhs * m];
                    solve_multi_rhs_linear(
                        m, &row_ptr, &col_idx, &mat_vals, n_rhs, &rhs_all, &mut sols,
                    );

                    for (idx, &s_u32) in comp.iter().enumerate() {
                        let s = s_u32 as usize;
                        al_gross[s] = sols[idx];
                        be[s] = sols[m + idx];
                        al_clicks[s] = sols[2 * m + idx];
                    }
                    if n_jp > 0 {
                        for (idx, &s_u32) in comp.iter().enumerate() {
                            al_credit[s_u32 as usize] = sols[3 * m + idx];
                        }
                        for (offset, &j) in active_jp_rhs.iter().enumerate() {
                            let base_sol = (4 + offset) * m;
                            for (idx, &s_u32) in comp.iter().enumerate() {
                                gammas_flat[j * n_states + s_u32 as usize] = sols[base_sol + idx];
                            }
                        }
                    }

                    cur_pos_stamp = cur_pos_stamp.wrapping_add(1);
                    if cur_pos_stamp == 0 {
                        pos_stamp.fill(0);
                        cur_pos_stamp = 1;
                    }
                } else {
                    for _ in 0..600 {
                        let mut max_rel = 0.0f64;
                        for &s_u32 in comp {
                            let s = s_u32 as usize;
                            let tid = active_tid[s] as usize;
                            let (nids, probs) = self.outcomes_of(tid);
                            let mut ng = self.tr_base_cost[tid];
                            let mut nc = 0.0;
                            let mut nk = if self.tr_is_click[tid] != 0 { 1.0 } else { 0.0 };
                            let mut nb = 0.0;
                            for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                                let nid = nid_u32 as usize;
                                if nid != 0 {
                                    ng += pr * al_gross[nid];
                                    nc += pr * al_credit[nid];
                                    nk += pr * al_clicks[nid];
                                    nb += pr * be[nid];
                                }
                            }
                            let rg = (ng - al_gross[s]).abs() / ng.abs().max(1.0);
                            let rb = (nb - be[s]).abs();
                            al_gross[s] = ng;
                            al_credit[s] = nc;
                            al_clicks[s] = nk;
                            be[s] = nb;
                            max_rel = max_rel.max(rg).max(rb);
                        }
                        if max_rel < 1e-10 {
                            break;
                        }
                    }
                    for j in 0..n_jp {
                        let j_off = j * n_states;
                        for _ in 0..300 {
                            let mut max_d = 0.0f64;
                            for &s_u32 in comp {
                                let s = s_u32 as usize;
                                let tid = active_tid[s] as usize;
                                let (nids, probs) = self.outcomes_of(tid);
                                let mut ngj = 0.0;
                                for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                                    let nid = nid_u32 as usize;
                                    if nid != 0 {
                                        ngj += pr * gammas_flat[j_off + nid];
                                    }
                                }
                                max_d = max_d.max((ngj - gammas_flat[j_off + s]).abs());
                                gammas_flat[j_off + s] = ngj;
                            }
                            if max_d < 1e-10 {
                                break;
                            }
                        }
                    }
                }
            }
        }

        let mut p_jp_by = vec![0.0f64; n_jp];
        let mut cred_by = vec![0.0f64; n_jp];
        let mut vals_net = vec![0.0f64; n_states];
        let (p_goal, r_gross, r_credit, r_net, r_clicks, r_restarts);

        if let (true, Some(nid)) = (self.can_restart, self.normal_id) {
            p_goal = (1.0 - be[nid]).clamp(0.0, 1.0);
            if p_goal > 1e-15 && al_gross[nid].is_finite() {
                r_gross = (self.base_cost_ex + al_gross[nid]) / p_goal;
                r_credit = al_credit[nid] / p_goal;
                r_net = r_gross - r_credit;
                r_clicks = al_clicks[nid] / p_goal;
                r_restarts = be[nid] / p_goal;
                for j in 0..n_jp {
                    let g = gammas_flat[j * n_states + nid];
                    p_jp_by[j] = g;
                    cred_by[j] = (g * self.jackpot_resales[j]) / p_goal;
                }
            } else {
                r_gross = inf;
                r_net = inf;
                r_clicks = inf;
                r_restarts = inf;
                r_credit = 0.0;
            }
            for s in 1..n_states {
                vals_net[s] = if al_gross[s].is_finite() {
                    al_gross[s] - al_credit[s] + be[s] * r_net
                } else {
                    inf
                };
            }
        } else {
            p_goal = 1.0;
            r_gross = inf;
            r_net = inf;
            r_clicks = inf;
            r_restarts = inf;
            r_credit = 0.0;
            for s in 1..n_states {
                vals_net[s] = if al_gross[s].is_finite() {
                    al_gross[s] - al_credit[s]
                } else {
                    inf
                };
            }
        }

        PolicyEvalResult {
            values_net: vals_net,
            alphas_gross: al_gross,
            alphas_credit: al_credit,
            alphas_clicks: al_clicks,
            betas: be,
            gammas_flat,
            restart_net_ex: r_net,
            restart_gross_ex: r_gross,
            restart_credit_ex: r_credit,
            restart_clicks: r_clicks,
            restart_restarts: r_restarts,
            p_goal_normal: p_goal,
            p_jackpot_by_idx: p_jp_by,
            credit_by_jackpot_idx: cred_by,
        }
    }

    /// Exact renewal-reward Monte Carlo percentiles matching `simulate_policy_percentiles`.
    #[allow(clippy::too_many_arguments)]
    pub fn simulate_policy_percentiles(
        &mut self,
        policy_local: &[i32],
        betas: &[f64],
        alphas_gross: &[f64],
        alphas_credit: &[f64],
        values_net: &[f64],
        restart_net_ex: f64,
        p_goal_normal: f64,
        start_id: usize,
        include_initial_base_cost: bool,
        n_sims: usize,
        seed: u64,
    ) -> (f64, f64, f64) {
        if start_id == TERM_ID {
            return (0.0, 0.0, 0.0);
        }
        let init_base = if include_initial_base_cost {
            self.base_cost_ex
        } else {
            0.0
        };
        let exact_v = if include_initial_base_cost
            && self.can_restart
            && self.normal_id == Some(start_id)
        {
            restart_net_ex
        } else {
            init_base + values_net[start_id]
        };
        if !exact_v.is_finite() {
            return (0.0, 0.0, 0.0);
        }

        // Ensure all active policy transitions are materialized before sampling
        let n_states = self.n_states;
        for (s, &pl) in policy_local.iter().enumerate().take(n_states).skip(1) {
            if pl >= 0 {
                let tid = self.tid_for(s, pl);
                self.ensure_materialized(tid);
            }
        }

        let mut h_prob = vec![1.0f64; n_states];
        if self.can_restart {
            for s in 1..n_states {
                h_prob[s] = (1.0 - betas[s]).max(0.0);
            }
        }

        let mut rng = PyMt19937::from_u64(seed);

        let sample_success_cost = |this: &Self, rng: &mut PyMt19937, from_id: usize, base_c: f64| -> f64 {
            let mut cur = from_id;
            let mut spend = base_c;
            for _ in 0..400 {
                if cur == TERM_ID {
                    return spend;
                }
                let pl = policy_local[cur];
                if pl < 0 {
                    return spend;
                }
                let tid = this.tid_for(cur, pl);
                spend += this.tr_raw_cost[tid];
                let (nids, probs) = this.outcomes_of(tid);
                let mut tot = 0.0;
                let mut last_pos = 0usize;
                for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                    let nid = nid_u32 as usize;
                    let w = pr * h_prob[nid];
                    if w > 0.0 {
                        tot += w;
                        last_pos = nid;
                    }
                }
                if tot <= 0.0 {
                    return spend;
                }
                let r = rng.uniform(0.0, tot);
                let mut acc = 0.0;
                let mut picked = last_pos;
                for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                    let nid = nid_u32 as usize;
                    let w = pr * h_prob[nid];
                    if w > 0.0 {
                        acc += w;
                        if r <= acc {
                            picked = nid;
                            break;
                        }
                    }
                }
                cur = picked;
            }
            spend
        };

        let sample_single_attempt =
            |this: &Self, rng: &mut PyMt19937, from_id: usize, base_c: f64| -> (bool, f64) {
                let mut cur = from_id;
                let mut spend = base_c;
                for _ in 0..250 {
                    if cur == TERM_ID {
                        return (true, spend);
                    }
                    let pl = policy_local[cur];
                    if pl == RESTART_ACTION {
                        return (false, spend);
                    }
                    if pl == SELL_JACKPOT_ACTION {
                        let j_idx = this.state_jp_idx[cur];
                        let credit = if j_idx >= 0 {
                            this.jackpot_resales[j_idx as usize]
                        } else {
                            0.0
                        };
                        return (false, spend - credit);
                    }
                    if pl < 0 {
                        return (false, spend);
                    }
                    let tid = this.tid_for(cur, pl);
                    spend += this.tr_raw_cost[tid];
                    let (nids, probs) = this.outcomes_of(tid);
                    let r = rng.random();
                    let mut acc = 0.0;
                    let mut picked = nids[nids.len() - 1] as usize;
                    for (&nid_u32, &pr) in nids.iter().zip(probs.iter()) {
                        acc += pr;
                        if r <= acc {
                            picked = nid_u32 as usize;
                            break;
                        }
                    }
                    cur = picked;
                }
                (false, spend)
            };

        let p_succ_start = h_prob[start_id];
        if !self.can_restart || p_succ_start >= 1.0 - 1e-12 {
            if p_succ_start >= 1.0 - 1e-12 {
                let mut cur = start_id;
                let mut det_c = init_base;
                let mut is_det = true;
                let mut seen = vec![false; n_states];
                while cur != TERM_ID {
                    if seen[cur] {
                        is_det = false;
                        break;
                    }
                    seen[cur] = true;
                    let pl = policy_local[cur];
                    if pl < 0 {
                        is_det = false;
                        break;
                    }
                    let tid = self.tid_for(cur, pl);
                    let (nids, probs) = self.outcomes_of(tid);
                    if nids.len() != 1 || (probs[0] - 1.0).abs() > 1e-9 {
                        is_det = false;
                        break;
                    }
                    det_c += self.tr_raw_cost[tid];
                    cur = nids[0] as usize;
                }
                if is_det {
                    return (det_c, det_c, det_c);
                }
            }
            let mut samples = Vec::with_capacity(n_sims);
            for _ in 0..n_sims {
                samples.push(sample_success_cost(self, &mut rng, start_id, init_base));
            }
            samples.sort_unstable_by(f64::total_cmp);
            return (
                percentile_sorted(&samples, 0.50),
                percentile_sorted(&samples, 0.80),
                percentile_sorted(&samples, 0.95),
            );
        }

        let norm_id = self.normal_id.unwrap_or(start_id);
        let p_goal_norm = p_goal_normal.max(1e-12);
        let beta_norm = (1.0 - p_goal_norm).clamp(0.0, 1.0);

        let mut succ_norm = [0.0f64; 64];
        let mut sum_succ = 0.0;
        let mut comp_succ = 0.0;
        for slot in &mut succ_norm {
            let v = sample_success_cost(self, &mut rng, norm_id, self.base_cost_ex);
            *slot = v;
            let t = sum_succ + v;
            if sum_succ.abs() >= v.abs() {
                comp_succ += (sum_succ - t) + v;
            } else {
                comp_succ += (v - t) + sum_succ;
            }
            sum_succ = t;
        }
        let mean_succ_norm = (sum_succ + comp_succ) / 64.0;
        let mean_att_norm = self.base_cost_ex + alphas_gross[norm_id] - alphas_credit[norm_id];
        let exact_mean_fail = if beta_norm > 1e-12 {
            (mean_att_norm - p_goal_norm * mean_succ_norm) / beta_norm
        } else {
            self.base_cost_ex
        };

        let mut fail_samples: Vec<f64> = Vec::with_capacity(80);
        for _ in 0..160 {
            let (ok, c_att) = sample_single_attempt(self, &mut rng, norm_id, self.base_cost_ex);
            if !ok {
                fail_samples.push(c_att);
            }
            if fail_samples.len() >= 80 {
                break;
            }
        }

        let (adj_fails, std_fail): (Vec<f64>, f64) = if !fail_samples.is_empty() {
            let first_f = fail_samples[0];
            if fail_samples.iter().all(|&x| x == first_f) {
                (vec![exact_mean_fail; fail_samples.len()], 0.0)
            } else {
                let mut s_emp = 0.0;
                let mut c_emp = 0.0;
                for &x in &fail_samples {
                    let t = s_emp + x;
                    if s_emp.abs() >= x.abs() {
                        c_emp += (s_emp - t) + x;
                    } else {
                        c_emp += (x - t) + s_emp;
                    }
                    s_emp = t;
                }
                let emp_mean = (s_emp + c_emp) / fail_samples.len() as f64;
                let shift = exact_mean_fail - emp_mean;
                let adj: Vec<f64> = fail_samples.iter().map(|&x| x + shift).collect();
                let mut s_var = 0.0;
                let mut c_var = 0.0;
                for &x in &adj {
                    let d = x - exact_mean_fail;
                    let d2 = d * d;
                    let t = s_var + d2;
                    if s_var.abs() >= d2.abs() {
                        c_var += (s_var - t) + d2;
                    } else {
                        c_var += (d2 - t) + s_var;
                    }
                    s_var = t;
                }
                let var_fail = (s_var + c_var) / adj.len() as f64;
                (adj, var_fail.sqrt())
            }
        } else {
            (Vec::new(), 0.0)
        };

        let log_q = if beta_norm > 0.0 {
            beta_norm.max(1e-15).ln()
        } else {
            -1.0
        };
        let need_prefix_attempt = start_id != norm_id;
        let n_adj = adj_fails.len();
        let adj_bits = if n_adj > 0 {
            32 - (n_adj as u32).leading_zeros()
        } else {
            0
        };
        let n_succ = succ_norm.len();
        let succ_bits = 32 - (n_succ as u32).leading_zeros();

        let mut completed = Vec::with_capacity(n_sims);
        for _ in 0..n_sims {
            let mut prefix_cost = 0.0;
            if need_prefix_attempt {
                let (ok0, c0) = sample_single_attempt(self, &mut rng, start_id, init_base);
                if ok0 {
                    completed.push(c0);
                    continue;
                }
                prefix_cost = c0;
            }

            let k_fails: usize = if beta_norm <= 1e-15 {
                0
            } else {
                let mut u = rng.random();
                if u < 1e-15 {
                    u = 1e-15;
                }
                (u.ln() / log_q).floor().max(0.0) as usize
            };

            let idx_s = rng.randbelow(n_succ, succ_bits);
            let c_succ = succ_norm[idx_s];
            let c_fail_sum = if k_fails == 0 {
                0.0
            } else if n_adj > 0 && k_fails <= 24 {
                let mut s_f = 0.0;
                for _ in 0..k_fails {
                    let idx_f = rng.randbelow(n_adj, adj_bits);
                    s_f += adj_fails[idx_f];
                }
                s_f
            } else if std_fail > 0.0 {
                (k_fails as f64) * exact_mean_fail
                    + (k_fails as f64).sqrt() * std_fail * rng.gauss_std()
            } else {
                (k_fails as f64) * exact_mean_fail
            };
            completed.push(prefix_cost + c_fail_sum + c_succ);
        }

        completed.sort_unstable_by(f64::total_cmp);
        (
            percentile_sorted(&completed, 0.50),
            percentile_sorted(&completed, 0.80),
            percentile_sorted(&completed, 0.95),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn simple_restartable_hypergraph_exact_ev_and_pi() {
        // 3 states: 0=TERM, 1=NORMAL (start), 2=MISS (restart or retry)
        // From state 1:
        //   action 0 (cost=1.0): 0.25 -> 0 (TERM), 0.75 -> 2 (MISS)
        //   action 1 (cost=5.0): 0.50 -> 0 (TERM), 0.50 -> 2 (MISS)
        // From state 2:
        //   action 0 (cost=10.0): 0.50 -> 0, 0.50 -> 2 (expected 20 Ex to finish from state 2)
        //   or RESTART (base_cost = 2.0): optimal from state 1 with action 0 + restart at state 2:
        //   E[cost] = (2.0 + 1.0) / 0.25 = 12.0 Ex! (Cheaper than action 1: (2+5)/0.5 = 14.0, and cheaper than retry at 2: 20.0)
        let mut model = HypergraphModel::new(
            3,
            1,
            true,
            2.0,
            &[],
            &[-1, -1, -1],
            &[2, 1],
            &[0, 0, 2, 3],
            &[1.0, 5.0, 10.0],
            &[1.0, 5.0, 10.0],
            &[1, 1, 1],
            &[0.0, 0.0, 0.0],
            &[-1, -1, -1],
            &[0, 2, 4, 6],
            &[0, 2, 0, 2, 0, 2],
            &[0.25, 0.75, 0.50, 0.50, 0.50, 0.50],
            &[0, 0, 0, 0],
            &[],
            &[],
            0,
            0,
            &[],
            &[],
            &[],
        )
        .unwrap();

        let init_pol = vec![UNREACHABLE_ACTION, 1, 0];
        let opt_pol = model.solve_policy_iteration(&init_pol, 0.0, 0.0, 0.0);
        assert_eq!(opt_pol[1], 0);
        assert_eq!(opt_pol[2], RESTART_ACTION);

        let met = model.evaluate_policy_exact(&opt_pol, None);
        assert!((met.restart_net_ex - 12.0).abs() < 1e-12);
        assert!((met.restart_clicks - 4.0).abs() < 1e-12);
        assert!((met.restart_restarts - 3.0).abs() < 1e-12);
        assert!((met.p_goal_normal - 0.25).abs() < 1e-12);

        let (p50, p80, p95) = model.simulate_policy_percentiles(
            &opt_pol,
            &met.betas,
            &met.alphas_gross,
            &met.alphas_credit,
            &met.values_net,
            met.restart_net_ex,
            met.p_goal_normal,
            1,
            true,
            2000,
            42,
        );
        assert!(p50 <= p80 && p80 <= p95 && p50 > 0.0);
    }
}
