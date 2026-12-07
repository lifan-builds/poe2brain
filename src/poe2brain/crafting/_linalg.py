# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared Tarjan SCC, sparse multi-RHS linear solver, and optional Rust `cdylib` kernels."""

from __future__ import annotations

import array
import ctypes
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "NativeHypergraph",
    "has_native_craft_core",
    "native_simulate_odds_trials",
    "native_simulate_recipe_stages",
    "solve_multi_rhs_linear",
    "tarjan_sccs_active",
]

_c_u8_p = ctypes.POINTER(ctypes.c_uint8)
_c_u32_p = ctypes.POINTER(ctypes.c_uint32)
_c_i32_p = ctypes.POINTER(ctypes.c_int32)
_c_f64_p = ctypes.POINTER(ctypes.c_double)

_NATIVE_LIB: ctypes.CDLL | None = None
_NATIVE_CHECKED: bool = False


def _platform_lib_name() -> str:
    if sys.platform == "darwin":
        return "libpoe2_craft_core.dylib"
    if sys.platform == "win32":
        return "poe2_craft_core.dll"
    return "libpoe2_craft_core.so"


def _load_native_lib() -> ctypes.CDLL | None:
    """Lazily load the local compiled `poe2_craft_core` shared library if present."""
    global _NATIVE_LIB, _NATIVE_CHECKED
    if _NATIVE_CHECKED:
        return _NATIVE_LIB
    _NATIVE_CHECKED = True

    lib_name = _platform_lib_name()
    repo_root = Path(__file__).resolve().parents[3]
    candidate = repo_root / "rust" / "poe2_craft_core" / "target" / "release" / lib_name
    if not candidate.is_file():
        return None

    try:
        lib = ctypes.CDLL(str(candidate))
    except OSError:
        return None

    lib.poe2_solve_multi_rhs_linear.argtypes = [
        ctypes.c_uint32,
        _c_u32_p,
        _c_u32_p,
        _c_f64_p,
        ctypes.c_uint32,
        _c_f64_p,
        _c_f64_p,
    ]
    lib.poe2_solve_multi_rhs_linear.restype = ctypes.c_int32

    lib.poe2_tarjan_sccs_active.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        _c_u32_p,
        _c_u32_p,
        _c_u32_p,
        _c_i32_p,
        _c_u32_p,
        _c_u32_p,
    ]
    lib.poe2_tarjan_sccs_active.restype = ctypes.c_int32

    lib.poe2_hg_create.argtypes = [
        ctypes.c_uint32,  # n_states
        ctypes.c_int32,  # normal_id
        ctypes.c_uint32,  # can_restart
        ctypes.c_double,  # base_cost_ex
        ctypes.c_uint32,  # n_jackpots
        _c_f64_p,  # jackpot_resales
        _c_i32_p,  # state_jp_idx
        ctypes.c_uint32,  # n_state_order
        _c_u32_p,  # state_order
        _c_u32_p,  # tr_offsets
        _c_f64_p,  # tr_base_cost
        _c_f64_p,  # tr_raw_cost
        _c_u8_p,  # tr_is_click
        _c_f64_p,  # tr_col_prob
        _c_i32_p,  # tr_chaos_floor
        _c_u32_p,  # out_offsets
        ctypes.c_uint32,  # n_out_edges
        _c_u32_p,  # out_nid
        _c_f64_p,  # out_prob
        _c_u32_p,  # rem_offsets
        ctypes.c_uint32,  # n_rem_edges
        _c_u32_p,  # rem_rid
        _c_f64_p,  # rem_prob
        ctypes.c_uint32,  # n_chaos_floors
        ctypes.c_uint32,  # n_rem_max
        _c_u32_p,  # add_offsets
        ctypes.c_uint32,  # n_add_edges
        _c_u32_p,  # add_nid
        _c_f64_p,  # add_prob
    ]
    lib.poe2_hg_create.restype = ctypes.c_void_p

    lib.poe2_hg_free.argtypes = [ctypes.c_void_p]
    lib.poe2_hg_free.restype = None

    lib.poe2_hg_solve_pi.argtypes = [
        ctypes.c_void_p,
        _c_i32_p,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_double,
        _c_i32_p,
    ]
    lib.poe2_hg_solve_pi.restype = ctypes.c_int32

    lib.poe2_hg_eval_policy.argtypes = [
        ctypes.c_void_p,
        _c_i32_p,
        ctypes.c_uint32,
        _c_u32_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
    ]
    lib.poe2_hg_eval_policy.restype = ctypes.c_int32

    lib.poe2_hg_simulate_percentiles.argtypes = [
        ctypes.c_void_p,
        _c_i32_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint64,
        _c_f64_p,
    ]
    lib.poe2_hg_simulate_percentiles.restype = ctypes.c_int32

    lib.poe2_simulate_odds_trials.argtypes = [
        ctypes.c_double,
        ctypes.c_uint32,
        ctypes.c_uint64,
        _c_f64_p,
        _c_u32_p,
    ]
    lib.poe2_simulate_odds_trials.restype = ctypes.c_int32

    lib.poe2_simulate_recipe_stages.argtypes = [
        ctypes.c_uint32,
        _c_u32_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        _c_f64_p,
        ctypes.c_double,
        ctypes.c_uint32,
        ctypes.c_uint64,
        _c_f64_p,
    ]
    lib.poe2_simulate_recipe_stages.restype = ctypes.c_int32

    _NATIVE_LIB = lib
    return lib


def has_native_craft_core() -> bool:
    """Return True when the local compiled Rust `poe2_craft_core` library is loaded."""
    return _load_native_lib() is not None


def _ptr_u8(buf: array.array[int]) -> Any:
    return ctypes.cast(buf.buffer_info()[0], _c_u8_p) if buf else _c_u8_p()


def _ptr_u32(buf: array.array[int]) -> Any:
    return ctypes.cast(buf.buffer_info()[0], _c_u32_p) if buf else _c_u32_p()


def _ptr_i32(buf: array.array[int]) -> Any:
    return ctypes.cast(buf.buffer_info()[0], _c_i32_p) if buf else _c_i32_p()


def _ptr_f64(buf: array.array[float]) -> Any:
    return ctypes.cast(buf.buffer_info()[0], _c_f64_p) if buf else _c_f64_p()


def _solve_multi_rhs_linear_py(
    n: int,
    rows: list[list[tuple[int, float]]],
    rhs_list: list[list[float]],
) -> list[list[float]]:
    """Pure-Python single-elimination sparse linear solver for multiple RHS vectors."""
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


def _solve_multi_rhs_linear_native(
    lib: ctypes.CDLL,
    n: int,
    rows: list[list[tuple[int, float]]],
    rhs_list: list[list[float]],
) -> list[list[float]]:
    n_rhs = len(rhs_list)
    if n == 0 or n_rhs == 0:
        return [[0.0] * n for _ in range(n_rhs)]

    row_ptr = array.array("I", [0])
    col_idx = array.array("I")
    vals = array.array("d")
    append_rp = row_ptr.append
    append_ci = col_idx.append
    append_v = vals.append
    for entries in rows:
        for j, v in entries:
            append_ci(j)
            append_v(v)
        append_rp(len(col_idx))

    rhs_flat = array.array("d")
    for vec in rhs_list:
        rhs_flat.extend(vec)
    out_flat = array.array("d", [0.0]) * (n_rhs * n)

    rc = lib.poe2_solve_multi_rhs_linear(
        n,
        _ptr_u32(row_ptr),
        _ptr_u32(col_idx),
        _ptr_f64(vals),
        n_rhs,
        _ptr_f64(rhs_flat),
        _ptr_f64(out_flat),
    )
    if rc != 0:
        return _solve_multi_rhs_linear_py(n, rows, rhs_list)

    return [out_flat[k * n : (k + 1) * n].tolist() for k in range(n_rhs)]


def solve_multi_rhs_linear(
    n: int,
    rows: list[list[tuple[int, float]]],
    rhs_list: list[list[float]],
) -> list[list[float]]:
    """Single-elimination sparse linear solver for multiple RHS vectors simultaneously."""
    if n >= 6:
        lib = _load_native_lib()
        if lib is not None:
            return _solve_multi_rhs_linear_native(lib, n, rows, rhs_list)
    return _solve_multi_rhs_linear_py(n, rows, rhs_list)


def _tarjan_sccs_active_py(
    n_nodes: int,
    active_nodes: Sequence[int],
    active_outs: Sequence[Sequence[tuple[int, float]] | None],
    indices: list[int],
) -> list[list[int]]:
    """Pure-Python iterative Tarjan SCC over `active_nodes`."""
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


def _tarjan_sccs_active_native(
    lib: ctypes.CDLL,
    n_nodes: int,
    active_nodes: Sequence[int],
    active_outs: Sequence[Sequence[tuple[int, float]] | None],
    indices: list[int],
) -> list[list[int]]:
    n_active = len(active_nodes)
    if n_nodes == 0 or n_active == 0:
        return []

    act_arr = array.array("I", active_nodes)
    out_ptr = array.array("I", [0])
    out_dst = array.array("I")
    append_op = out_ptr.append
    append_od = out_dst.append
    for outs in active_outs:
        if outs:
            for nid, _ in outs:
                append_od(nid)
        append_op(len(out_dst))

    idx_arr = array.array("i", indices)
    scc_nodes = array.array("I", [0]) * n_active
    scc_offsets = array.array("I", [0]) * (n_active + 1)

    n_sccs = lib.poe2_tarjan_sccs_active(
        n_nodes,
        n_active,
        _ptr_u32(act_arr),
        _ptr_u32(out_ptr),
        _ptr_u32(out_dst),
        _ptr_i32(idx_arr),
        _ptr_u32(scc_nodes),
        _ptr_u32(scc_offsets),
    )
    if n_sccs < 0:
        return _tarjan_sccs_active_py(n_nodes, active_nodes, active_outs, indices)

    indices[:] = idx_arr.tolist()
    return [
        scc_nodes[scc_offsets[i] : scc_offsets[i + 1]].tolist() for i in range(n_sccs)
    ]


def tarjan_sccs_active(
    n_nodes: int,
    active_nodes: Sequence[int],
    active_outs: Sequence[Sequence[tuple[int, float]] | None],
    indices: list[int],
) -> list[list[int]]:
    """Iterative Tarjan SCC over `active_nodes` (sink nodes pre-marked `indices[s] == -2`).

    Returns SCCs in reverse topological order (dependencies before dependents).
    """
    if len(active_nodes) >= 256:
        lib = _load_native_lib()
        if lib is not None:
            return _tarjan_sccs_active_native(lib, n_nodes, active_nodes, active_outs, indices)
    return _tarjan_sccs_active_py(n_nodes, active_nodes, active_outs, indices)


class NativeHypergraph:
    """Native Rust handle for compiled Hypergraph SSP policy iteration, evaluation, and MC."""

    __slots__ = ("_lib", "_ptr", "n_states", "n_jackpots")

    def __init__(
        self,
        *,
        n_states: int,
        normal_id: int | None,
        can_restart: bool,
        base_cost_ex: float,
        jackpot_resales: Sequence[float],
        state_jp_idx: array.array[int],
        state_order: array.array[int],
        tr_offsets: array.array[int],
        tr_base_cost: array.array[float],
        tr_raw_cost: array.array[float],
        tr_is_click: array.array[int],
        tr_col_prob: array.array[float],
        tr_chaos_floor: array.array[int],
        out_offsets: array.array[int],
        out_nid: array.array[int],
        out_prob: array.array[float],
        rem_offsets: array.array[int],
        rem_rid: array.array[int],
        rem_prob: array.array[float],
        n_chaos_floors: int,
        n_rem_max: int,
        add_offsets: array.array[int],
        add_nid: array.array[int],
        add_prob: array.array[float],
    ) -> None:
        lib = _load_native_lib()
        if lib is None:
            raise RuntimeError("Native poe2_craft_core library is not loaded.")
        jp_arr = array.array("d", jackpot_resales)
        ptr = lib.poe2_hg_create(
            n_states,
            -1 if normal_id is None else normal_id,
            1 if can_restart else 0,
            base_cost_ex,
            len(jp_arr),
            _ptr_f64(jp_arr),
            _ptr_i32(state_jp_idx),
            len(state_order),
            _ptr_u32(state_order),
            _ptr_u32(tr_offsets),
            _ptr_f64(tr_base_cost),
            _ptr_f64(tr_raw_cost),
            _ptr_u8(tr_is_click),
            _ptr_f64(tr_col_prob),
            _ptr_i32(tr_chaos_floor),
            _ptr_u32(out_offsets),
            len(out_nid),
            _ptr_u32(out_nid),
            _ptr_f64(out_prob),
            _ptr_u32(rem_offsets),
            len(rem_rid),
            _ptr_u32(rem_rid),
            _ptr_f64(rem_prob),
            n_chaos_floors,
            n_rem_max,
            _ptr_u32(add_offsets),
            len(add_nid),
            _ptr_u32(add_nid),
            _ptr_f64(add_prob),
        )
        if not ptr:
            raise RuntimeError("poe2_hg_create returned null handle.")
        self._lib = lib
        self._ptr: int | None = int(ptr)
        self.n_states = n_states
        self.n_jackpots = len(jp_arr)

    def close(self) -> None:
        ptr = self._ptr
        if ptr:
            self._ptr = None
            self._lib.poe2_hg_free(ptr)

    def __del__(self) -> None:
        self.close()

    def solve_policy_iteration(
        self,
        initial_policy: Sequence[int],
        *,
        click_penalty_ex: float = 0.0,
        restart_penalty_ex: float = 0.0,
        collateral_penalty_ex: float = 0.0,
    ) -> list[int]:
        assert self._ptr is not None
        init_arr = array.array("i", initial_policy)
        out_arr = array.array("i", [0]) * self.n_states
        rc = self._lib.poe2_hg_solve_pi(
            self._ptr,
            _ptr_i32(init_arr),
            click_penalty_ex,
            restart_penalty_ex,
            collateral_penalty_ex,
            _ptr_i32(out_arr),
        )
        if rc != 0:
            raise RuntimeError(f"poe2_hg_solve_pi failed with code {rc}")
        return out_arr.tolist()

    def evaluate_policy_exact(
        self,
        policy_local: Sequence[int],
        *,
        roots: Sequence[int] | None = None,
    ) -> tuple[
        list[float],
        list[float],
        list[float],
        list[float],
        list[float],
        list[list[float]],
        float,
        float,
        float,
        float,
        float,
        float,
        tuple[float, ...],
        tuple[float, ...],
    ]:
        assert self._ptr is not None
        ns = self.n_states
        n_jp = self.n_jackpots
        pol_arr = array.array("i", policy_local)
        root_arr = (
            array.array("I", [r for r in roots if r is not None and 0 < r < ns])
            if roots is not None
            else array.array("I")
        )
        vals_net = array.array("d", [0.0]) * ns
        al_gross = array.array("d", [0.0]) * ns
        al_credit = array.array("d", [0.0]) * ns
        al_clicks = array.array("d", [0.0]) * ns
        betas = array.array("d", [0.0]) * ns
        gammas_flat = array.array("d", [0.0]) * (n_jp * ns)
        summary = array.array("d", [0.0]) * 6
        jp_probs = array.array("d", [0.0]) * n_jp
        jp_credits = array.array("d", [0.0]) * n_jp

        rc = self._lib.poe2_hg_eval_policy(
            self._ptr,
            _ptr_i32(pol_arr),
            len(root_arr),
            _ptr_u32(root_arr),
            _ptr_f64(vals_net),
            _ptr_f64(al_gross),
            _ptr_f64(al_credit),
            _ptr_f64(al_clicks),
            _ptr_f64(betas),
            _ptr_f64(gammas_flat),
            _ptr_f64(summary),
            _ptr_f64(jp_probs),
            _ptr_f64(jp_credits),
        )
        if rc != 0:
            raise RuntimeError(f"poe2_hg_eval_policy failed with code {rc}")

        gammas = [gammas_flat[j * ns : (j + 1) * ns].tolist() for j in range(n_jp)]
        return (
            vals_net.tolist(),
            al_gross.tolist(),
            al_credit.tolist(),
            al_clicks.tolist(),
            betas.tolist(),
            gammas,
            summary[0],
            summary[1],
            summary[2],
            summary[3],
            summary[4],
            summary[5],
            tuple(jp_probs.tolist()),
            tuple(jp_credits.tolist()),
        )

    def simulate_policy_percentiles(
        self,
        policy_local: Sequence[int],
        betas: Sequence[float],
        alphas_gross: Sequence[float],
        alphas_credit: Sequence[float],
        values_net: Sequence[float],
        restart_net_ex: float,
        p_goal_normal: float,
        start_id: int,
        include_initial_base_cost: bool,
        n_sims: int,
        seed: int,
    ) -> tuple[float, float, float]:
        assert self._ptr is not None
        pol_arr = array.array("i", policy_local)
        be_arr = array.array("d", betas)
        ag_arr = array.array("d", alphas_gross)
        ac_arr = array.array("d", alphas_credit)
        vn_arr = array.array("d", values_net)
        out_p = array.array("d", [0.0, 0.0, 0.0])

        rc = self._lib.poe2_hg_simulate_percentiles(
            self._ptr,
            _ptr_i32(pol_arr),
            _ptr_f64(be_arr),
            _ptr_f64(ag_arr),
            _ptr_f64(ac_arr),
            _ptr_f64(vn_arr),
            restart_net_ex,
            p_goal_normal,
            start_id,
            1 if include_initial_base_cost else 0,
            n_sims,
            seed,
            _ptr_f64(out_p),
        )
        if rc != 0:
            raise RuntimeError(f"poe2_hg_simulate_percentiles failed with code {rc}")
        return out_p[0], out_p[1], out_p[2]


def native_simulate_odds_trials(
    hit_probability: float,
    n_trials: int,
    seed: int,
) -> tuple[float, int, int, int] | None:
    """Run seeded geometric Monte Carlo trials in Rust when available."""
    if seed < 0 or n_trials < 1:
        return None
    lib = _load_native_lib()
    if lib is None:
        return None
    mean_out = array.array("d", [0.0])
    pct_out = array.array("I", [0, 0, 0])
    rc = lib.poe2_simulate_odds_trials(
        hit_probability,
        n_trials,
        seed,
        _ptr_f64(mean_out),
        _ptr_u32(pct_out),
    )
    if rc != 0:
        return None
    return mean_out[0], pct_out[0], pct_out[1], pct_out[2]


def native_simulate_recipe_stages(
    stage_kinds: Sequence[int],
    p0: Sequence[float],
    p1: Sequence[float],
    p2: Sequence[float],
    p3: Sequence[float],
    p4: Sequence[float],
    p5: Sequence[float],
    unit_base_cost_ex: float,
    n_sims: int,
    seed: int,
) -> tuple[float, float, float, float, float] | None:
    """Run compiled-stage profit scanner Monte Carlo in Rust when available."""
    if seed < 0 or n_sims < 1:
        return None
    lib = _load_native_lib()
    if lib is None:
        return None
    sk_arr = array.array("I", stage_kinds)
    a0 = array.array("d", p0)
    a1 = array.array("d", p1)
    a2 = array.array("d", p2)
    a3 = array.array("d", p3)
    a4 = array.array("d", p4)
    a5 = array.array("d", p5)
    out = array.array("d", [0.0, 0.0, 0.0, 0.0, 0.0])
    rc = lib.poe2_simulate_recipe_stages(
        len(sk_arr),
        _ptr_u32(sk_arr),
        _ptr_f64(a0),
        _ptr_f64(a1),
        _ptr_f64(a2),
        _ptr_f64(a3),
        _ptr_f64(a4),
        _ptr_f64(a5),
        unit_base_cost_ex,
        n_sims,
        seed,
        _ptr_f64(out),
    )
    if rc != 0:
        return None
    return out[0], out[1], out[2], out[3], out[4]
