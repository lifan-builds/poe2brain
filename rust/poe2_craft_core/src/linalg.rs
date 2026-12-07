// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
//! Shared iterative Tarjan SCC and sparse multi-RHS linear solver kernels.

/// Single-elimination sparse/dense linear solver for multiple RHS vectors simultaneously.
///
/// `row_ptr` has length `n + 1`, `col_idx` and `vals` have length `row_ptr[n]`.
/// `rhs_flat` and `out_flat` have length `n_rhs * n` (row-major: RHS `k` at `[k * n..(k + 1) * n]`).
pub fn solve_multi_rhs_linear(
    n: usize,
    row_ptr: &[u32],
    col_idx: &[u32],
    vals: &[f64],
    n_rhs: usize,
    rhs_flat: &[f64],
    out_flat: &mut [f64],
) -> bool {
    if n == 0 || n_rhs == 0 {
        return true;
    }
    if row_ptr.len() < n + 1 || rhs_flat.len() < n_rhs * n || out_flat.len() < n_rhs * n {
        return false;
    }
    let nnz = row_ptr[n] as usize;
    if col_idx.len() < nnz || vals.len() < nnz {
        return false;
    }

    if n == 1 {
        let mut d = 0.0;
        let start = row_ptr[0] as usize;
        let end = row_ptr[1] as usize;
        for idx in start..end {
            if col_idx[idx] == 0 {
                d += vals[idx];
            }
        }
        if d.abs() > 1e-15 {
            let inv_d = 1.0 / d;
            for k in 0..n_rhs {
                out_flat[k] = rhs_flat[k] * inv_d;
            }
        } else {
            out_flat[..n_rhs].fill(0.0);
        }
        return true;
    }

    if n == 2 {
        let mut a00 = 0.0;
        let mut a01 = 0.0;
        let mut a10 = 0.0;
        let mut a11 = 0.0;
        for idx in (row_ptr[0] as usize)..(row_ptr[1] as usize) {
            if col_idx[idx] == 0 {
                a00 += vals[idx];
            } else {
                a01 += vals[idx];
            }
        }
        for idx in (row_ptr[1] as usize)..(row_ptr[2] as usize) {
            if col_idx[idx] == 0 {
                a10 += vals[idx];
            } else {
                a11 += vals[idx];
            }
        }
        let det = a00 * a11 - a01 * a10;
        if det.abs() > 1e-15 {
            let inv_det = 1.0 / det;
            for k in 0..n_rhs {
                let b0 = rhs_flat[k * 2];
                let b1 = rhs_flat[k * 2 + 1];
                out_flat[k * 2] = (a11 * b0 - a01 * b1) * inv_det;
                out_flat[k * 2 + 1] = (-a10 * b0 + a00 * b1) * inv_det;
            }
            return true;
        }
    }

    if n > 10 && solve_sparse_m_matrix(n, row_ptr, col_idx, vals, n_rhs, rhs_flat, out_flat) {
        return true;
    }

    solve_dense_pivoted(n, row_ptr, col_idx, vals, n_rhs, rhs_flat, out_flat);
    true
}

fn solve_sparse_m_matrix(
    n: usize,
    row_ptr: &[u32],
    col_idx: &[u32],
    vals: &[f64],
    n_rhs: usize,
    rhs_flat: &[f64],
    out_flat: &mut [f64],
) -> bool {
    let mut row_entries: Vec<Vec<(usize, f64)>> = Vec::with_capacity(n);
    let mut col_rows: Vec<Vec<usize>> = vec![Vec::new(); n];

    // Stamp-based scatter workspace for O(nnz_row) merging & elimination without HashMap overhead
    let mut work = vec![0.0f64; n];
    let mut stamp = vec![0u32; n];
    let mut touched: Vec<usize> = Vec::with_capacity(32);
    let mut cur_stamp = 1u32;

    for i in 0..n {
        touched.clear();
        let s = row_ptr[i] as usize;
        let e = row_ptr[i + 1] as usize;
        for idx in s..e {
            let j = col_idx[idx] as usize;
            if j >= n {
                return false;
            }
            if stamp[j] != cur_stamp {
                stamp[j] = cur_stamp;
                work[j] = vals[idx];
                touched.push(j);
            } else {
                work[j] += vals[idx];
            }
        }
        let mut entries = Vec::with_capacity(touched.len());
        for &j in &touched {
            let v = work[j];
            if v != 0.0 {
                entries.push((j, v));
                if j < i {
                    col_rows[j].push(i);
                }
            }
        }
        row_entries.push(entries);
        cur_stamp = cur_stamp.wrapping_add(1);
        if cur_stamp == 0 {
            stamp.fill(0);
            cur_stamp = 1;
        }
    }

    let mut rhs_sp = rhs_flat[..n_rhs * n].to_vec();
    let mut upper_rows: Vec<Vec<(usize, f64)>> = vec![Vec::new(); n];
    let mut diags = vec![0.0f64; n];
    let mut seen_r = vec![0u32; n];
    let mut seen_stamp = 1u32;
    let mut rc_vals = vec![0.0f64; n_rhs];

    for col in 0..n {
        let mut diag = 0.0;
        let mut nz_c: Vec<(usize, f64)> = Vec::new();
        for &(c, v) in &row_entries[col] {
            if c == col {
                diag = v;
            } else if c > col && v != 0.0 {
                nz_c.push((c, v));
            }
        }
        if diag.abs() <= 1e-12 {
            return false;
        }
        diags[col] = diag;
        let inv_d = 1.0 / diag;
        for (k, rcv) in rc_vals.iter_mut().enumerate() {
            *rcv = rhs_sp[k * n + col];
        }

        let lower_list = std::mem::take(&mut col_rows[col]);
        for r in lower_list {
            if r <= col || seen_r[r] == seen_stamp {
                continue;
            }
            seen_r[r] = seen_stamp;

            // Scatter row `r`, extract `v_rc` at `col`, and apply elimination in O(nnz)
            let mut v_rc = 0.0;
            touched.clear();
            for &(c, v) in &row_entries[r] {
                if c == col {
                    v_rc = v;
                } else {
                    stamp[c] = cur_stamp;
                    work[c] = v;
                    touched.push(c);
                }
            }
            if v_rc == 0.0 {
                cur_stamp = cur_stamp.wrapping_add(1);
                if cur_stamp == 0 {
                    stamp.fill(0);
                    cur_stamp = 1;
                }
                continue;
            }

            let factor = v_rc * inv_d;
            for &(c, vc) in &nz_c {
                if stamp[c] == cur_stamp {
                    work[c] -= factor * vc;
                } else {
                    stamp[c] = cur_stamp;
                    work[c] = -factor * vc;
                    touched.push(c);
                    if c < r {
                        col_rows[c].push(r);
                    }
                }
            }

            let row_r = &mut row_entries[r];
            row_r.clear();
            for &c in &touched {
                let nv = work[c];
                if nv != 0.0 {
                    row_r.push((c, nv));
                }
            }

            for (k, &rcv) in rc_vals.iter().enumerate() {
                rhs_sp[k * n + r] -= factor * rcv;
            }

            cur_stamp = cur_stamp.wrapping_add(1);
            if cur_stamp == 0 {
                stamp.fill(0);
                cur_stamp = 1;
            }
        }

        upper_rows[col] = nz_c;
        seen_stamp = seen_stamp.wrapping_add(1);
        if seen_stamp == 0 {
            seen_r.fill(0);
            seen_stamp = 1;
        }
    }

    out_flat[..n_rhs * n].fill(0.0);
    for r in (0..n).rev() {
        let inv_d = 1.0 / diags[r];
        let nz_tail = &upper_rows[r];
        for k in 0..n_rhs {
            let base = k * n;
            let mut acc = rhs_sp[base + r];
            for &(c, v) in nz_tail {
                acc -= v * out_flat[base + c];
            }
            out_flat[base + r] = acc * inv_d;
        }
    }
    true
}

fn solve_dense_pivoted(
    n: usize,
    row_ptr: &[u32],
    col_idx: &[u32],
    vals: &[f64],
    n_rhs: usize,
    rhs_flat: &[f64],
    out_flat: &mut [f64],
) {
    let mut mat = vec![0.0f64; n * n];
    for i in 0..n {
        let s = row_ptr[i] as usize;
        let e = row_ptr[i + 1] as usize;
        let row_off = i * n;
        for idx in s..e {
            let j = col_idx[idx] as usize;
            if j < n {
                mat[row_off + j] += vals[idx];
            }
        }
    }
    let mut rhs = rhs_flat[..n_rhs * n].to_vec();
    let mut nz_cols: Vec<usize> = Vec::with_capacity(n);
    let mut rc_vals = vec![0.0f64; n_rhs];

    for col in 0..n {
        let mut piv = col;
        let mut max_v = mat[col * n + col].abs();
        for r in (col + 1)..n {
            let av = mat[r * n + col].abs();
            if av > max_v {
                max_v = av;
                piv = r;
            }
        }
        if max_v <= 1e-15 {
            continue;
        }
        if piv != col {
            let c_off = col * n;
            let p_off = piv * n;
            for j in col..n {
                mat.swap(c_off + j, p_off + j);
            }
            for k in 0..n_rhs {
                rhs.swap(k * n + col, k * n + piv);
            }
        }
        let c_off = col * n;
        let inv_d = 1.0 / mat[c_off + col];
        nz_cols.clear();
        for c in (col + 1)..n {
            if mat[c_off + c] != 0.0 {
                nz_cols.push(c);
            }
        }
        for (k, rcv) in rc_vals.iter_mut().enumerate() {
            *rcv = rhs[k * n + col];
        }
        for r in (col + 1)..n {
            let r_off = r * n;
            let v_rc = mat[r_off + col];
            if v_rc == 0.0 {
                continue;
            }
            let factor = v_rc * inv_d;
            mat[r_off + col] = 0.0;
            for &c in &nz_cols {
                mat[r_off + c] -= factor * mat[c_off + c];
            }
            for (k, &rcv) in rc_vals.iter().enumerate() {
                rhs[k * n + r] -= factor * rcv;
            }
        }
    }

    out_flat[..n_rhs * n].fill(0.0);
    for r in (0..n).rev() {
        let r_off = r * n;
        let diag = mat[r_off + r];
        if diag.abs() <= 1e-15 {
            continue;
        }
        let inv_d = 1.0 / diag;
        for k in 0..n_rhs {
            let base = k * n;
            let mut acc = rhs[base + r];
            for c in (r + 1)..n {
                let v = mat[r_off + c];
                if v != 0.0 {
                    acc -= v * out_flat[base + c];
                }
            }
            out_flat[base + r] = acc * inv_d;
        }
    }
}

/// Iterative Tarjan SCC over `active_nodes` (sink nodes pre-marked `indices[s] == -2`).
///
/// Writes SCC node IDs in reverse topological order into `scc_nodes` and component boundary
/// offsets into `scc_offsets` (length `n_sccs + 1`).
pub fn tarjan_sccs_active_csr(
    n_nodes: usize,
    active_nodes: &[u32],
    out_ptr: &[u32],
    out_dst: &[u32],
    indices: &mut [i32],
    scc_nodes: &mut Vec<u32>,
    scc_offsets: &mut Vec<u32>,
) {
    scc_nodes.clear();
    scc_offsets.clear();
    scc_offsets.push(0);

    let mut index_counter: i32 = 0;
    let mut lowlink = vec![0i32; n_nodes];
    let mut on_stack = vec![false; n_nodes];
    let mut stack: Vec<u32> = Vec::with_capacity(active_nodes.len().min(256));
    let mut call_stack: Vec<(u32, usize, usize)> = Vec::with_capacity(64);

    for &start_u32 in active_nodes {
        let start = start_u32 as usize;
        if start >= n_nodes || indices[start] != -1 {
            continue;
        }
        indices[start] = index_counter;
        lowlink[start] = index_counter;
        index_counter += 1;
        stack.push(start_u32);
        on_stack[start] = true;
        call_stack.push((start_u32, out_ptr[start] as usize, out_ptr[start + 1] as usize));

        while let Some(&mut (v_u32, ref mut edge_pos, edge_end)) = call_stack.last_mut() {
            let v = v_u32 as usize;
            let mut descended = None;
            while *edge_pos < edge_end {
                let w_u32 = out_dst[*edge_pos];
                *edge_pos += 1;
                let w = w_u32 as usize;
                if w == 0 || w >= n_nodes {
                    continue;
                }
                let iw = indices[w];
                if iw == -2 {
                    continue;
                }
                if iw == -1 {
                    indices[w] = index_counter;
                    lowlink[w] = index_counter;
                    index_counter += 1;
                    stack.push(w_u32);
                    on_stack[w] = true;
                    descended = Some((w_u32, out_ptr[w] as usize, out_ptr[w + 1] as usize));
                    break;
                }
                if on_stack[w] && iw < lowlink[v] {
                    lowlink[v] = iw;
                }
            }
            if let Some(frame) = descended {
                call_stack.push(frame);
            } else {
                call_stack.pop();
                if lowlink[v] == indices[v] {
                    loop {
                        let w_u32 = stack.pop().unwrap();
                        on_stack[w_u32 as usize] = false;
                        scc_nodes.push(w_u32);
                        if w_u32 == v_u32 {
                            break;
                        }
                    }
                    scc_offsets.push(scc_nodes.len() as u32);
                }
                if let Some(&(parent_u32, _, _)) = call_stack.last() {
                    let parent = parent_u32 as usize;
                    let lv = lowlink[v];
                    if lv < lowlink[parent] {
                        lowlink[parent] = lv;
                    }
                }
            }
        }
    }
}

/// Reusable workspace variant of Tarjan SCC operating over arbitrary slice-per-node adjacency.
pub struct TarjanWorkspace {
    lowlink: Vec<i32>,
    on_stack: Vec<bool>,
    stack: Vec<u32>,
    call_stack: Vec<(u32, usize)>,
}

impl TarjanWorkspace {
    pub fn new(n_nodes: usize) -> Self {
        Self {
            lowlink: vec![0; n_nodes],
            on_stack: vec![false; n_nodes],
            stack: Vec::with_capacity(n_nodes.min(256)),
            call_stack: Vec::with_capacity(64),
        }
    }

    pub fn run<'a, F>(
        &mut self,
        n_nodes: usize,
        active_nodes: &[u32],
        mut neighbors_of: F,
        indices: &mut [i32],
        scc_nodes: &mut Vec<u32>,
        scc_offsets: &mut Vec<u32>,
    ) where
        F: FnMut(usize) -> &'a [u32],
    {
        if self.lowlink.len() < n_nodes {
            self.lowlink.resize(n_nodes, 0);
            self.on_stack.resize(n_nodes, false);
        }
        scc_nodes.clear();
        scc_offsets.clear();
        scc_offsets.push(0);
        self.stack.clear();
        self.call_stack.clear();

        let mut index_counter: i32 = 0;

        for &start_u32 in active_nodes {
            let start = start_u32 as usize;
            if start >= n_nodes || indices[start] != -1 {
                continue;
            }
            indices[start] = index_counter;
            self.lowlink[start] = index_counter;
            index_counter += 1;
            self.stack.push(start_u32);
            self.on_stack[start] = true;
            self.call_stack.push((start_u32, 0));

            while let Some(&mut (v_u32, ref mut edge_i)) = self.call_stack.last_mut() {
                let v = v_u32 as usize;
                let nbrs = neighbors_of(v);
                let mut descended = None;
                while *edge_i < nbrs.len() {
                    let w_u32 = nbrs[*edge_i];
                    *edge_i += 1;
                    let w = w_u32 as usize;
                    if w == 0 || w >= n_nodes {
                        continue;
                    }
                    let iw = indices[w];
                    if iw == -2 {
                        continue;
                    }
                    if iw == -1 {
                        indices[w] = index_counter;
                        self.lowlink[w] = index_counter;
                        index_counter += 1;
                        self.stack.push(w_u32);
                        self.on_stack[w] = true;
                        descended = Some((w_u32, 0));
                        break;
                    }
                    if self.on_stack[w] && iw < self.lowlink[v] {
                        self.lowlink[v] = iw;
                    }
                }
                if let Some(frame) = descended {
                    self.call_stack.push(frame);
                } else {
                    self.call_stack.pop();
                    if self.lowlink[v] == indices[v] {
                        loop {
                            let w_u32 = self.stack.pop().unwrap();
                            self.on_stack[w_u32 as usize] = false;
                            scc_nodes.push(w_u32);
                            if w_u32 == v_u32 {
                                break;
                            }
                        }
                        scc_offsets.push(scc_nodes.len() as u32);
                    }
                    if let Some(&(parent_u32, _)) = self.call_stack.last() {
                        let parent = parent_u32 as usize;
                        let lv = self.lowlink[v];
                        if lv < self.lowlink[parent] {
                            self.lowlink[parent] = lv;
                        }
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sparse_m_matrix_multi_rhs_accuracy() {
        let n = 18usize;
        let mut row_ptr = vec![0u32];
        let mut col_idx = Vec::new();
        let mut vals = Vec::new();
        let mut rhs = vec![0.0f64; 2 * n];
        for i in 0..n {
            rhs[i] = (i + 1) as f64;
            rhs[n + i] = if i % 3 == 0 { 0.25 } else { 0.0 };
            col_idx.push(i as u32);
            vals.push(1.0);
            if i + 1 < n {
                col_idx.push((i + 1) as u32);
                vals.push(-0.35);
            }
            if i > 0 {
                col_idx.push((i - 1) as u32);
                vals.push(-0.25);
            }
            if i + 4 < n {
                col_idx.push((i + 4) as u32);
                vals.push(-0.15);
            }
            row_ptr.push(col_idx.len() as u32);
        }

        let mut out = vec![0.0f64; 2 * n];
        assert!(solve_multi_rhs_linear(
            n, &row_ptr, &col_idx, &vals, 2, &rhs, &mut out
        ));
        for k in 0..2 {
            for i in 0..n {
                let mut lhs = 0.0;
                for idx in (row_ptr[i] as usize)..(row_ptr[i + 1] as usize) {
                    lhs += vals[idx] * out[k * n + col_idx[idx] as usize];
                }
                assert!(
                    (lhs - rhs[k * n + i]).abs() < 1e-12,
                    "k={k} i={i}: lhs={lhs} rhs={}",
                    rhs[k * n + i]
                );
            }
        }
    }

    #[test]
    fn tarjan_reverse_topological_and_cycles() {
        // Nodes: 0 (term), 1 -> 2, 2 -> 3, 3 -> 2 (cycle {2,3}), 2 -> 0, 4 (sink, indices=-2)
        let n = 5usize;
        let out_ptr = [0u32, 0, 1, 3, 4, 4];
        let out_dst = [2u32, 3, 0, 2];
        let active = [1u32, 2, 3];
        let mut indices = [-2i32, -1, -1, -1, -2];
        let mut scc_nodes = Vec::new();
        let mut scc_offsets = Vec::new();
        tarjan_sccs_active_csr(
            n,
            &active,
            &out_ptr,
            &out_dst,
            &mut indices,
            &mut scc_nodes,
            &mut scc_offsets,
        );
        // Should have 2 SCCs: {2, 3} first (dependency), then {1} (dependent)
        assert_eq!(scc_offsets.len(), 3);
        let mut c0 = scc_nodes[scc_offsets[0] as usize..scc_offsets[1] as usize].to_vec();
        c0.sort_unstable();
        let c1 = &scc_nodes[scc_offsets[1] as usize..scc_offsets[2] as usize];
        assert_eq!(c0, vec![2, 3]);
        assert_eq!(c1, &[1]);
    }
}
