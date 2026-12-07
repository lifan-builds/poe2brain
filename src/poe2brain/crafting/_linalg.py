# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared Tarjan SCC and sparse multi-RHS linear solver kernels for crafting MDPs/SSPs."""

from __future__ import annotations

from collections.abc import Sequence

__all__ = [
    "solve_multi_rhs_linear",
    "tarjan_sccs_active",
]


def solve_multi_rhs_linear(
    n: int,
    rows: list[list[tuple[int, float]]],
    rhs_list: list[list[float]],
) -> list[list[float]]:
    """Single-elimination sparse linear solver for multiple RHS vectors simultaneously."""
    if n == 2:
        a00 = a01 = a10 = a11 = 0.0
        for j, val in rows[0]:
            if j == 0:
                a00 += val
            else:
                a01 += val
        for j, val in rows[1]:
            if j == 0:
                a10 += val
            else:
                a11 += val
        det = a00 * a11 - a01 * a10
        if abs(det) > 1e-15:
            inv_det = 1.0 / det
            return [
                [
                    (a11 * vec[0] - a01 * vec[1]) * inv_det,
                    (-a10 * vec[0] + a00 * vec[1]) * inv_det,
                ]
                for vec in rhs_list
            ]

    # For larger sparse Markov M-matrices (n > 10), sparse-dict elimination avoids O(n^2) zero scans
    if n > 10:
        row_dicts: list[dict[int, float]] = []
        col_rows: list[list[int]] = [[] for _ in range(n)]
        for i, entries in enumerate(rows):
            rd: dict[int, float] = {}
            for j, val in entries:
                rd[j] = rd.get(j, 0.0) + val
            row_dicts.append(rd)
            for j, val in rd.items():
                if j < i and val != 0.0:
                    col_rows[j].append(i)

        rhs_sp = [vec[:] for vec in rhs_list]
        n_rhs = len(rhs_sp)
        sparse_ok = True
        upper_rows: list[list[tuple[int, float]]] = [[] for _ in range(n)]
        diags = [0.0] * n

        for col in range(n):
            rd_c = row_dicts[col]
            diag = rd_c.get(col, 0.0)
            if abs(diag) <= 1e-12:
                sparse_ok = False
                break
            diags[col] = diag
            inv_d = 1.0 / diag
            nz_c = [(c, v) for c, v in rd_c.items() if c > col and v != 0.0]
            upper_rows[col] = nz_c
            rc_vals = [rhs_sp[k][col] for k in range(n_rhs)]

            # Eliminate col from all lower rows that have a nonzero entry in col
            seen_r: set[int] = set()
            for r in col_rows[col]:
                if r <= col or r in seen_r:
                    continue
                seen_r.add(r)
                rd_r = row_dicts[r]
                v_rc = rd_r.pop(col, 0.0)
                if v_rc == 0.0:
                    continue
                factor = v_rc * inv_d
                for c, vc in nz_c:
                    prev = rd_r.get(c)
                    nv = (prev if prev is not None else 0.0) - factor * vc
                    if nv == 0.0:
                        if prev is not None:
                            del rd_r[c]
                    else:
                        rd_r[c] = nv
                        if prev is None and c < r:
                            col_rows[c].append(r)
                for k in range(n_rhs):
                    rhs_sp[k][r] -= factor * rc_vals[k]

        if sparse_ok:
            sols_sp = [[0.0] * n for _ in range(n_rhs)]
            for r in range(n - 1, -1, -1):
                inv_d = 1.0 / diags[r]
                nz_tail = upper_rows[r]
                for k in range(n_rhs):
                    acc = rhs_sp[k][r]
                    sk = sols_sp[k]
                    for c, v in nz_tail:
                        acc -= v * sk[c]
                    sk[r] = acc * inv_d
            return sols_sp

    mat: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i, entries in enumerate(rows):
        row_i = mat[i]
        for j, val in entries:
            row_i[j] += val
    rhs = [vec[:] for vec in rhs_list]
    n_rhs = len(rhs)

    for col in range(n):
        piv = col
        max_v = abs(mat[col][col])
        for r in range(col + 1, n):
            av = abs(mat[r][col])
            if av > max_v:
                max_v = av
                piv = r
        if max_v <= 1e-15:
            continue
        if piv != col:
            mat[col], mat[piv] = mat[piv], mat[col]
            for vec in rhs:
                vec[col], vec[piv] = vec[piv], vec[col]
        row_c = mat[col]
        inv_d = 1.0 / row_c[col]
        nz_cols = [c for c in range(col + 1, n) if row_c[c] != 0.0]
        rc_vals = [rhs[k][col] for k in range(n_rhs)]
        for r in range(col + 1, n):
            row_r = mat[r]
            v_rc = row_r[col]
            if v_rc == 0.0:
                continue
            factor = v_rc * inv_d
            row_r[col] = 0.0
            for c in nz_cols:
                row_r[c] -= factor * row_c[c]
            for k in range(n_rhs):
                rhs[k][r] -= factor * rc_vals[k]

    sols = [[0.0] * n for _ in range(n_rhs)]
    for r in range(n - 1, -1, -1):
        row_r = mat[r]
        diag = row_r[r]
        if abs(diag) <= 1e-15:
            continue
        inv_d = 1.0 / diag
        nz_tail = [(c, row_r[c]) for c in range(r + 1, n) if row_r[c] != 0.0]
        for k in range(n_rhs):
            acc = rhs[k][r]
            sk = sols[k]
            for c, v in nz_tail:
                acc -= v * sk[c]
            sk[r] = acc * inv_d
    return sols


def tarjan_sccs_active(
    n_nodes: int,
    active_nodes: Sequence[int],
    active_outs: Sequence[Sequence[tuple[int, float]] | None],
    indices: list[int],
) -> list[list[int]]:
    """Iterative Tarjan SCC over `active_nodes` (sink nodes pre-marked `indices[s] == -2`).

    Returns SCCs in reverse topological order (dependencies before dependents).
    """
    index_counter = 0
    lowlink = [0] * n_nodes
    on_stack = [False] * n_nodes
    stack: list[int] = []
    sccs: list[list[int]] = []

    for start in active_nodes:
        if indices[start] != -1:
            continue
        outs_start = active_outs[start]
        indices[start] = lowlink[start] = index_counter
        index_counter += 1
        stack.append(start)
        on_stack[start] = True
        call_stack: list[tuple[int, int, Sequence[tuple[int, float]]]] = [
            (start, 0, outs_start if outs_start is not None else ())
        ]

        while call_stack:
            v, edge_i, nbrs = call_stack[-1]
            n_nbrs = len(nbrs)
            advanced = False
            while edge_i < n_nbrs:
                w = nbrs[edge_i][0]
                edge_i += 1
                if w == 0:
                    continue
                iw = indices[w]
                if iw == -2:
                    continue
                if iw == -1:
                    call_stack[-1] = (v, edge_i, nbrs)
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack[w] = True
                    outs_w = active_outs[w]
                    call_stack.append((w, 0, outs_w if outs_w is not None else ()))
                    advanced = True
                    break
                if on_stack[w] and iw < lowlink[v]:
                    lowlink[v] = iw
            if not advanced:
                call_stack.pop()
                if lowlink[v] == indices[v]:
                    w = stack.pop()
                    on_stack[w] = False
                    if w == v:
                        sccs.append([v])
                    else:
                        comp = [w]
                        while True:
                            w = stack.pop()
                            on_stack[w] = False
                            comp.append(w)
                            if w == v:
                                break
                        sccs.append(comp)
                if call_stack:
                    parent = call_stack[-1][0]
                    lv = lowlink[v]
                    if lv < lowlink[parent]:
                        lowlink[parent] = lv
    return sccs
