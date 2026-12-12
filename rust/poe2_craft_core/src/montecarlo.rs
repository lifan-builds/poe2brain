// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
//! Monte Carlo kernels for `odds.py` (`simulate_odds_trials`) and `profit.py` (`CraftProfitScanner`).

use crate::mt19937::PyMt19937;

pub const STAGE_MAGIC_ANY: u32 = 0;
pub const STAGE_MAGIC_TARGET: u32 = 1;
pub const STAGE_FIXED: u32 = 2;
pub const STAGE_FRACTURE: u32 = 3;
pub const STAGE_SWAP: u32 = 4;
pub const STAGE_DESECRATE: u32 = 5;
pub const STAGE_CHANCE: u32 = 6;

/// Linear-interpolated percentile matching `poe2brain.crafting.mdp_solver._percentile`.
#[inline]
pub fn percentile_sorted(sorted_vals: &[f64], q: f64) -> f64 {
    if sorted_vals.is_empty() {
        return 0.0;
    }
    if sorted_vals.len() == 1 {
        return sorted_vals[0];
    }
    let pos = q * (sorted_vals.len() - 1) as f64;
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    if lo == hi {
        return sorted_vals[lo];
    }
    let frac = pos - lo as f64;
    sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac
}

#[derive(Clone, Copy, Debug)]
pub struct OddsSimResult {
    pub mean_tries: f64,
    pub p50: u32,
    pub p80: u32,
    pub p90: u32,
}

/// Exact geometric-draw Monte Carlo kernel matching `poe2brain.crafting.odds.simulate_odds_trials`.
pub fn simulate_odds_trials(hit_probability: f64, n_trials: usize, seed: u64) -> OddsSimResult {
    let mut rng = PyMt19937::from_u64(seed);
    let log_q = (-hit_probability).ln_1p();
    let mut samples: Vec<u32> = Vec::with_capacity(n_trials);
    let mut total_tries: u64 = 0;

    for _ in 0..n_trials {
        let mut u = rng.random();
        if u < 1e-15 {
            u = 1e-15;
        }
        let tries = 1u64 + (u.ln() / log_q).floor().max(0.0) as u64;
        samples.push(tries.min(u32::MAX as u64) as u32);
        total_tries += tries;
    }

    samples.sort_unstable();
    let q_idx = |prob: f64| -> u32 {
        let raw = (prob * n_trials as f64).ceil() as isize - 1;
        let idx = raw.clamp(0, (n_trials - 1) as isize) as usize;
        samples[idx]
    };

    OddsSimResult {
        mean_tries: total_tries as f64 / n_trials as f64,
        p50: q_idx(0.50),
        p80: q_idx(0.80),
        p90: q_idx(0.90),
    }
}

#[derive(Clone, Copy, Debug)]
pub struct RecipeSimResult {
    pub exp_bases_mean: f64,
    pub exp_craft_mean: f64,
    pub p50: f64,
    pub p80: f64,
    pub p95: f64,
}

/// Conditional failed Augmentations, using the same draws as Python's binomialvariate.
/// Skip geometric gaps for sparse successes, otherwise use Hörmann's BTRS sampler.
fn binomial(rng: &mut PyMt19937, n: usize, p: f64) -> usize {
    if p == 0.0 || p == 1.0 {
        return if p == 0.0 { 0 } else { n };
    }
    if n == 1 {
        return usize::from(rng.random() < p);
    }
    if p > 0.5 {
        return n - binomial(rng, n, 1.0 - p);
    }
    let mean = n as f64 * p;
    let q = 1.0 - p;
    if mean < 10.0 {
        let log_q = q.log2();
        let mut remaining = n;
        for successes in 0.. {
            let gap = (rng.random().log2() / log_q) as usize;
            if gap >= remaining {
                return successes;
            }
            remaining -= gap + 1;
        }
    }

    let sigma = (mean * q).sqrt();
    let width = 1.15 + 2.53 * sigma;
    let tail = 0.0248 * width + 0.01 * p - 0.0873;
    let mode = ((n + 1) as f64 * p) as usize;
    loop {
        let u = rng.random() - 0.5;
        let d = 0.5 - u.abs();
        let proposal = ((2.0 * tail / d + width) * u + (mean + 0.5)).floor();
        if proposal < 0.0 || proposal > n as f64 {
            continue;
        }
        let k = proposal as usize;
        let v = rng.random();
        if d >= 0.07 && v <= 0.92 - 4.2 / width {
            return k;
        }
        // Evaluate P(k) / P(mode) by adjacent PMF ratios, avoiding large factorials.
        let threshold = v * (2.83 + 5.1 / width) * sigma / (tail / (d * d) + width);
        let mut ratio = 1.0;
        for j in mode.min(k)..mode.max(k) {
            let step = (n - j) as f64 * p / ((j + 1) as f64 * q);
            ratio *= if k > mode { step } else { 1.0 / step };
            if ratio < threshold {
                break;
            }
        }
        if ratio >= threshold {
            return k;
        }
    }
}

/// Exact Monte Carlo kernel over compiled recipe stages matching `CraftProfitScanner._simulate_recipe`.
///
/// Stage parameter layout by `stage_kinds[i]`:
/// - `STAGE_MAGIC_ANY (0)`: `p0 = c1`
/// - `STAGE_MAGIC_TARGET (1)`: `p0 = c1, p1 = p1, p2 = use_aug (>0.5), p3 = c2, p4 = p_open, p5 = p2`
/// - `STAGE_FIXED (2)`: `p0 = cost`
/// - `STAGE_FRACTURE (3)`: `p0 = cost, p1 = p`
/// - `STAGE_SWAP (4)`: `p0 = cost, p1 = collat`
/// - `STAGE_DESECRATE (5)`: `p0 = cost, p1 = p, p2 = reset_cost`
/// - `STAGE_CHANCE (6)`: `p0 = cost, p1 = p`
#[allow(clippy::too_many_arguments)]
pub fn simulate_recipe_stages(
    stage_kinds: &[u32],
    p0: &[f64],
    p1: &[f64],
    p2: &[f64],
    p3: &[f64],
    p4: &[f64],
    p5: &[f64],
    unit_base_cost_ex: f64,
    n_sims: usize,
    seed: u64,
) -> RecipeSimResult {
    if n_sims == 0 {
        return RecipeSimResult {
            exp_bases_mean: 0.0,
            exp_craft_mean: 0.0,
            p50: 0.0,
            p80: 0.0,
            p95: 0.0,
        };
    }

    let n_stages = stage_kinds.len();
    let mut rng = PyMt19937::from_u64(seed);
    let mut tot_costs: Vec<f64> = Vec::with_capacity(n_sims);
    let mut sum_bases = 0.0f64;
    let mut sum_craft = 0.0f64;

    for _ in 0..n_sims {
        let mut bases_used = 0.0f64;
        let mut orb_spend = 0.0f64;
        loop {
            bases_used += 1.0;
            let mut restarted = false;
            for i in 0..n_stages {
                match stage_kinds[i] {
                    STAGE_MAGIC_ANY | STAGE_FIXED => {
                        orb_spend += p0[i];
                    }
                    STAGE_MAGIC_TARGET => {
                        let c1 = p0[i];
                        let prob1 = p1[i];
                        let use_aug = p2[i] > 0.5;
                        let c2 = p3[i];
                        let p_open = p4[i];
                        let prob2 = p5[i];
                        let p_comb = prob1 + if use_aug { p_open * prob2 } else { 0.0 };
                        if p_comb < 0.08 {
                            let u = rng.random().max(1e-12);
                            let extra_misses =
                                (u.ln() / (1.0 - p_comb).max(1e-12).ln()).floor();
                            bases_used += extra_misses;
                            orb_spend += extra_misses * c1;
                            if use_aug {
                                let p_aug_miss = p_open * (1.0 - prob2) / (1.0 - p_comb);
                                orb_spend += binomial(&mut rng, extra_misses as usize, p_aug_miss)
                                    as f64 * c2;
                            }
                            let hit_via_aug_prob =
                                if use_aug { (p_open * prob2) / p_comb } else { 0.0 };
                            orb_spend += c1 + if rng.random() < hit_via_aug_prob { c2 } else { 0.0 };
                        } else {
                            orb_spend += c1;
                            let r = rng.random();
                            if r >= prob1 {
                                if use_aug && r < prob1 + p_open {
                                    orb_spend += c2;
                                    if rng.random() >= prob2 {
                                        restarted = true;
                                        break;
                                    }
                                } else {
                                    restarted = true;
                                    break;
                                }
                            }
                        }
                    }
                    STAGE_FRACTURE => {
                        orb_spend += p0[i];
                        if rng.random() >= p1[i] {
                            restarted = true;
                            break;
                        }
                    }
                    STAGE_SWAP => {
                        orb_spend += p0[i];
                        if p1[i] > 0.0 && rng.random() < p1[i] {
                            restarted = true;
                            break;
                        }
                    }
                    STAGE_DESECRATE => {
                        let cost = p0[i];
                        let prob = p1[i];
                        let reset_cost = p2[i];
                        loop {
                            orb_spend += cost;
                            if rng.random() < prob {
                                break;
                            }
                            orb_spend += reset_cost;
                        }
                    }
                    STAGE_CHANCE => {
                        let cost = p0[i];
                        let p_c = p1[i];
                        let u = rng.random().max(1e-12);
                        let extra_m = (u.ln() / (1.0 - p_c).max(1e-12).ln()).floor();
                        bases_used += extra_m;
                        orb_spend += (extra_m + 1.0) * cost;
                    }
                    _ => {}
                }
            }
            if !restarted {
                break;
            }
        }
        let tot_c = bases_used * unit_base_cost_ex + orb_spend;
        tot_costs.push(tot_c);
        sum_craft += orb_spend;
        sum_bases += bases_used;
    }

    tot_costs.sort_unstable_by(f64::total_cmp);
    RecipeSimResult {
        exp_bases_mean: sum_bases / n_sims as f64,
        exp_craft_mean: sum_craft / n_sims as f64,
        p50: percentile_sorted(&tot_costs, 0.50),
        p80: percentile_sorted(&tot_costs, 0.80),
        p95: percentile_sorted(&tot_costs, 0.95),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn odds_trials_matches_python_seed_42() {
        let res = simulate_odds_trials(0.015, 50_000, 42);
        // Verified against Python simulate_odds_trials(0.015, 3.5, 50000, seed=42)
        assert!((res.mean_tries - 66.685).abs() < 0.001, "mean={}", res.mean_tries);
        assert_eq!(res.p50, 47);
        assert_eq!(res.p80, 107);
        assert_eq!(res.p90, 153);
    }

    #[test]
    fn recipe_stages_deterministic_fixed() {
        let res = simulate_recipe_stages(
            &[STAGE_MAGIC_ANY, STAGE_FIXED],
            &[0.5, 10.0],
            &[0.0, 0.0],
            &[0.0, 0.0],
            &[0.0, 0.0],
            &[0.0, 0.0],
            &[0.0, 0.0],
            2.0,
            500,
            42,
        );
        assert!((res.exp_bases_mean - 1.0).abs() < 1e-12);
        assert!((res.exp_craft_mean - 10.5).abs() < 1e-12);
        assert!((res.p50 - 12.5).abs() < 1e-12);
        assert!((res.p95 - 12.5).abs() < 1e-12);
    }
}
