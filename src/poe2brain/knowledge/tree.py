# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified version-agnostic PoE2 PassiveTree model, graph queries, and Lua parsers."""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path, get_gamedata_tree_archive, get_pob2_paths
from poe2brain.i18n.slang import ASCENDANCY_ZH_ALIASES

_GGG_TAG_BRACE_RE = re.compile(r"<[A-Za-z0-9_]+>\{([^}]*)\}")
_GGG_LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
_GGG_SINGLE_RE = re.compile(r"\[([A-Za-z0-9_'\s-]+)\]")
_GGG_HTML_RE = re.compile(r"<[^>]+>")


def _clean_tree_text(text: str) -> str:
    if not text:
        return ""
    if "<" not in text and "[" not in text and "\r" not in text:
        return text.strip()
    s = _GGG_TAG_BRACE_RE.sub(r"\1", text)
    s = _GGG_LINK_RE.sub(r"\2", s)
    s = _GGG_SINGLE_RE.sub(r"\1", s)
    s = _GGG_HTML_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", s).strip()


def _normalize_tree_stats(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = [str(item) for item in raw]
    else:
        return ()
    out: list[str] = []
    for item in items:
        cleaned = _clean_tree_text(item)
        if not cleaned:
            continue
        if "\n" in cleaned:
            for part in cleaned.split("\n"):
                p = part.strip()
                if p:
                    out.append(p)
        else:
            out.append(cleaned)
    return tuple(out)


_LUA_TOKEN_RE = re.compile(
    r"""
    \s*(?:
        --\[\[.*?\]\]                                  | # block comment
        --[^\n]*                                       | # line comment
        (?P<lstr>\[\[.*?\]\])                          | # long bracket string
        (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')   | # quoted string
        (?P<num>-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)) |
        (?P<ident>[A-Za-z_][A-Za-z0-9_]*)              |
        (?P<sym>~=|<=|>=|==|\.\.|[{}\[\]()=,.+\-*/:^#;<%>])
    )
    """,
    re.VERBOSE | re.DOTALL,
)

_VER_DIR_RE = re.compile(r"^\d+(?:_\d+)+$")


def _unescape_lua_str(raw: str) -> str:
    inner = raw[1:-1]
    if "\\" not in inner:
        return inner
    return (
        inner.replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\\\", "\\")
    )


def _tokenize_lua(lua_text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(lua_text)
    while pos < n:
        m = _LUA_TOKEN_RE.match(lua_text, pos)
        if not m:
            if lua_text[pos:].strip() == "":
                break
            snippet = lua_text[pos : pos + 40]
            raise ValueError(f"Unexpected Lua token at offset {pos}: {snippet!r}")
        pos = m.end()
        if m.lastgroup:
            tokens.append((m.lastgroup, m.group(m.lastgroup)))
    return tokens


class _LuaParser:
    """Recursive-descent parser for deterministic PoB2 Lua data tables and skill entries."""

    __slots__ = ("_allow_exprs", "_idx", "_tokens", "_total")

    def __init__(self, tokens: list[tuple[str, str]], *, allow_exprs: bool = False) -> None:
        self._tokens = tokens
        self._total = len(tokens)
        self._idx = 0
        self._allow_exprs = allow_exprs

    def parse_root_table(self) -> Any:
        if self._idx < self._total and self._tokens[self._idx] == ("ident", "return"):
            self._idx += 1
        return self._parse_val()

    def parse_indexed_assignments(self, table_var: str) -> dict[str, Any]:
        """Parse top-level `<table_var>["key"] = { ... }` assignments from a PoB2 Lua file."""
        out: dict[str, Any] = {}
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if (
                kind == "ident"
                and tok == table_var
                and self._idx + 4 < self._total
                and self._tokens[self._idx + 1] == ("sym", "[")
                and self._tokens[self._idx + 3] == ("sym", "]")
                and self._tokens[self._idx + 4] == ("sym", "=")
            ):
                self._idx += 2  # skip `<table_var>` and `[`
                key = self._parse_val()
                self._idx += 2  # skip `]` and `=`
                val = self._parse_val()
                if isinstance(key, str) and isinstance(val, dict):
                    out[key] = val
                continue
            self._idx += 1
        return out

    def _parse_val(self) -> Any:
        val = self._parse_primary()
        if not self._allow_exprs:
            return val
        # Handle simple binary arithmetic/concat expressions (e.g. `1 / 2`, `a .. b`)
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if kind == "sym" and tok in {"+", "-", "*", "/", "^", "%"}:
                op = tok
                self._idx += 1
                rhs = self._parse_primary()
                if isinstance(val, (int, float)) and isinstance(rhs, (int, float)):
                    if op == "+":
                        val = val + rhs
                    elif op == "-":
                        val = val - rhs
                    elif op == "*":
                        val = val * rhs
                    elif op == "/" and rhs != 0:
                        val = val / rhs
                    elif op == "^":
                        val = val**rhs
                    elif op == "%" and rhs != 0:
                        val = val % rhs
                else:
                    val = f"{val}{op}{rhs}"
            elif kind == "sym" and tok == "..":
                self._idx += 1
                rhs = self._parse_primary()
                val = f"{val}{rhs}"
            else:
                break
        return val

    def _skip_lua_function_body(self) -> str:
        """Skip a Lua `function(...) ... end` closure expression cleanly via block depth."""
        depth = 1
        while self._idx < self._total and depth > 0:
            kind, tok = self._tokens[self._idx]
            self._idx += 1
            if kind == "ident":
                if tok in {"function", "if", "do"}:
                    depth += 1
                elif tok == "end":
                    depth -= 1
        return "<lua_function>"

    def _parse_primary(self) -> Any:
        if self._idx >= self._total:
            raise ValueError("Unexpected EOF while parsing Lua table")
        kind, tok = self._tokens[self._idx]
        if kind == "sym" and tok == "{":
            return self._parse_tbl()
        if self._allow_exprs and kind == "sym" and tok == "(":
            self._idx += 1
            inner = self._parse_val()
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ")"):
                self._idx += 1
            return inner
        if self._allow_exprs and kind == "sym" and tok == "-":
            self._idx += 1
            rhs = self._parse_primary()
            return -rhs if isinstance(rhs, (int, float)) else f"-{rhs}"
        self._idx += 1
        if kind == "str":
            return _unescape_lua_str(tok)
        if kind == "lstr":
            body = tok[2:-2]
            return body[1:] if body.startswith("\n") else body
        if kind == "num":
            if tok.startswith(("0x", "-0x")):
                return int(tok, 16)
            return float(tok) if ("." in tok or "e" in tok or "E" in tok) else int(tok)
        if kind == "ident":
            if tok == "true":
                return True
            if tok == "false":
                return False
            if tok == "nil":
                return None
            if self._allow_exprs and tok == "function":
                return self._skip_lua_function_body()
            # Consume dotted path (e.g. `SkillType.Buff`, `ModFlag.Attack`)
            ident_val = tok
            while (
                self._idx + 1 < self._total
                and self._tokens[self._idx] == ("sym", ".")
                and self._tokens[self._idx + 1][0] == "ident"
            ):
                ident_val = f"{ident_val}.{self._tokens[self._idx + 1][1]}"
                self._idx += 2
            # In expression mode, consume calls such as `mod(...)`, `flag(...)`, `skill(...)`
            if self._allow_exprs and self._idx < self._total:
                if self._tokens[self._idx] == ("sym", "("):
                    args = self._parse_call_args()
                    return {"_call": ident_val, "args": args}
                if self._tokens[self._idx] == ("sym", "{"):
                    arg_tbl = self._parse_tbl()
                    return {"_call": ident_val, "args": [arg_tbl]}
            return ident_val
        raise ValueError(f"Unexpected Lua value token {(kind, tok)!r}")

    def _parse_call_args(self) -> list[Any]:
        self._idx += 1  # consume '('
        args: list[Any] = []
        while self._idx < self._total:
            if self._tokens[self._idx] == ("sym", ")"):
                self._idx += 1
                break
            args.append(self._parse_val())
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ","):
                self._idx += 1
        return args

    def _parse_tbl(self) -> Any:
        self._idx += 1  # consume '{'
        entries: dict[Any, Any] = {}
        auto_i = 1
        while self._idx < self._total:
            kind, tok = self._tokens[self._idx]
            if kind == "sym" and tok == "}":
                self._idx += 1
                break
            if kind == "sym" and tok == "[":
                # Bracketed key `[expr] = val` (supports dotted keys like `[SkillType.Buff] = true`)
                save_idx = self._idx
                self._idx += 1
                key = self._parse_val()
                if (
                    self._idx + 1 < self._total
                    and self._tokens[self._idx] == ("sym", "]")
                    and self._tokens[self._idx + 1] == ("sym", "=")
                ):
                    self._idx += 2
                    val = self._parse_val()
                    entries[key] = val
                else:
                    self._idx = save_idx
                    val = self._parse_val()
                    entries[auto_i] = val
                    auto_i += 1
            elif (
                kind == "ident"
                and self._idx + 1 < self._total
                and self._tokens[self._idx + 1] == ("sym", "=")
            ):
                key = tok
                self._idx += 2
                val = self._parse_val()
                entries[key] = val
            else:
                val = self._parse_val()
                entries[auto_i] = val
                auto_i += 1
            if self._idx < self._total and self._tokens[self._idx] == ("sym", ","):
                self._idx += 1

        if not entries:
            return {}
        if all(isinstance(k, int) for k in entries):
            int_keys = sorted(entries.keys())
            if int_keys == list(range(1, len(int_keys) + 1)):
                return [entries[k] for k in int_keys]
            return {str(k): v for k, v in entries.items()}
        return {str(k): v for k, v in entries.items()}


def parse_lua_table(lua_text: str) -> Any:
    """Parse a deterministic PoB2 `return { ... }` Lua data table into Python dicts/lists."""
    return _LuaParser(_tokenize_lua(lua_text), allow_exprs=False).parse_root_table()


def parse_lua_skill_entries(
    lua_text: str, *, table_var: str = "skills"
) -> dict[str, dict[str, Any]]:
    """Parse PoB2 `Data/Skills/*.lua` (`skills["id"] = { ... }`) using the structured Lua parser."""
    return _LuaParser(_tokenize_lua(lua_text), allow_exprs=True).parse_indexed_assignments(
        table_var
    )


def _extract_lua_level_entry(levels: Any, level_num: int) -> Mapping[str, Any] | None:
    if isinstance(levels, Mapping):
        cand = levels.get(str(level_num)) or levels.get(level_num)
        return cand if isinstance(cand, Mapping) else None
    if isinstance(levels, list) and 1 <= level_num <= len(levels):
        cand = levels[level_num - 1]
        return cand if isinstance(cand, Mapping) else None
    return None


def _iter_lua_stat_sets(entry: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = entry.get("statSets")
    if isinstance(raw, list):
        return [s for s in raw if isinstance(s, Mapping)]
    if isinstance(raw, Mapping):
        return [s for s in raw.values() if isinstance(s, Mapping)]
    return []


def _format_const_stat_num(val: Any) -> str:
    if isinstance(val, bool):
        return "1" if val else "0"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return str(int(val)) if val.is_integer() else f"{val:g}"
    return str(val)


def extract_granted_skill_fields(
    skill_id: str,
    entry: Mapping[str, Any],
    source: str,
    *,
    skip_const_stats: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    """Extract normalized granted-skill metadata from a parsed Lua skill table (zero regex)."""
    name = str(entry.get("name") or "").strip()
    if not name or name.startswith("Command:"):
        return None
    desc = str(entry.get("description") or "").strip()

    stat_sets = _iter_lua_stat_sets(entry)
    effs: list[float] = []
    mults: list[float] = []
    cd: float | None = None
    cstats: list[str] = []

    def _check_eff(tbl: Mapping[str, Any]) -> None:
        be = tbl.get("baseEffectiveness")
        if isinstance(be, (int, float)) and not isinstance(be, bool) and float(be) > 0:
            effs.append(round(float(be), 4))

    def _check_level_20(levels: Any) -> None:
        nonlocal cd
        l20 = _extract_lua_level_entry(levels, 20)
        if l20 is None:
            return
        bm = l20.get("baseMultiplier")
        if isinstance(bm, (int, float)) and not isinstance(bm, bool):
            mults.append(round(float(bm), 4))
        if cd is None:
            l_cd = l20.get("cooldown")
            if isinstance(l_cd, (int, float)) and not isinstance(l_cd, bool):
                cd = round(float(l_cd), 4)

    def _check_const_stats(tbl: Mapping[str, Any]) -> None:
        raw_cs = tbl.get("constantStats")
        rows_cs = (
            raw_cs
            if isinstance(raw_cs, list)
            else (list(raw_cs.values()) if isinstance(raw_cs, Mapping) else [])
        )
        for item in rows_cs:
            if not isinstance(item, list) or len(item) < 2:
                continue
            st_k = str(item[0])
            st_v = item[1]
            if st_k in skip_const_stats or not isinstance(st_v, (int, float)):
                continue
            pair = f"{st_k}={_format_const_stat_num(st_v)}"
            if pair not in cstats:
                cstats.append(pair)

    _check_eff(entry)
    _check_level_20(entry.get("levels"))
    _check_const_stats(entry)
    for ss in stat_sets:
        _check_eff(ss)
        _check_level_20(ss.get("levels"))
        _check_const_stats(ss)

    if cd is None:
        top_cd = entry.get("cooldown")
        if isinstance(top_cd, (int, float)) and not isinstance(top_cd, bool):
            cd = round(float(top_cd), 4)
        else:
            l1 = _extract_lua_level_entry(entry.get("levels"), 1)
            if l1 is not None:
                l1_cd = l1.get("cooldown")
                if isinstance(l1_cd, (int, float)) and not isinstance(l1_cd, bool):
                    cd = round(float(l1_cd), 4)

    return {
        "skill_id": skill_id,
        "name": name,
        "source": source,
        "description": desc,
        "base_effectiveness": max(effs) if effs else None,
        "base_multiplier_l20": max(mults) if mults else None,
        "cooldown": cd,
        "constant_stats": cstats[:12],
    }


def _version_sort_key(ver_name: str) -> tuple[int, ...]:
    nums = [int(p) for p in re.findall(r"\d+", ver_name)]
    return tuple(nums) if nums else (0,)


def discover_latest_tree_version(tree_root: Path | None = None) -> str:
    """Auto-discover newest numeric `TreeData/<ver>` dir containing tree.json or tree.lua."""
    root = (
        tree_root if tree_root is not None else (get_pob2_paths().src_dir / "TreeData")
    ).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"PoB2 TreeData directory not found at {root}")
    candidates = [
        d.name
        for d in root.iterdir()
        if d.is_dir()
        and d.name[:1].isdigit()
        and ((d / "tree.json").is_file() or (d / "tree.lua").is_file())
    ]
    if not candidates:
        raise FileNotFoundError(f"No PoB2 TreeData versions found under {root}")
    candidates.sort(key=_version_sort_key)
    return candidates[-1]


def resolve_tree_source(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> tuple[str, Path]:
    """Resolve `(tree_version, file_path)` for `.json` or `.lua` with zero hardcoded versions."""
    root = (
        tree_root if tree_root is not None else (get_pob2_paths().src_dir / "TreeData")
    ).expanduser()

    if tree_path is None:
        ver = version.strip().replace(".", "_") if version else discover_latest_tree_version(root)
        target = root / ver
    else:
        target = Path(tree_path).expanduser()
        if version is not None:
            ver_norm = version.strip().replace(".", "_")
            search_root = (
                target
                if target.is_dir() and not _VER_DIR_RE.match(target.name)
                else (target.parent if target.is_dir() else target.parent.parent)
            )
            target = search_root / ver_norm
            ver = ver_norm
        elif target.is_dir():
            ver = target.name
        elif _VER_DIR_RE.match(target.parent.name):
            ver = target.parent.name
        else:
            ver = target.stem

    if target.is_dir():
        json_file = target / "tree.json"
        lua_file = target / "tree.lua"
        if json_file.is_file():
            return ver, json_file.resolve()
        if lua_file.is_file():
            return ver, lua_file.resolve()
        raise FileNotFoundError(f"Neither tree.json nor tree.lua found in {target}")

    if not target.is_file():
        raise FileNotFoundError(f"PoB2 tree file does not exist: {target}")

    suffix = target.suffix.lower()
    if suffix == ".json":
        return ver, target.resolve()
    if suffix == ".lua":
        sibling_json = target.with_suffix(".json")
        if sibling_json.is_file() and target.name == "tree.lua":
            return ver, sibling_json.resolve()
        return ver, target.resolve()
    raise ValueError(f"Unsupported PoB2 tree file format: {target}")


@dataclass(frozen=True, slots=True)
class TreeNode:
    node_id: int
    raw_key: str
    name: str
    group: int | None
    node_type: str
    is_notable: bool
    is_keystone: bool
    is_jewel_socket: bool
    is_class_start: bool
    classes_start: tuple[str, ...]
    is_ascendancy_start: bool
    is_ascendancy: bool
    is_multiple_choice: bool
    is_multiple_choice_option: bool
    is_only_image: bool
    is_mastery: bool
    ascendancy_name: str | None
    stats: tuple[str, ...]
    flavour_text: tuple[str, ...]
    options: Mapping[str, Mapping[str, Any]]
    is_free_allocate: bool = False
    is_quest_reward: bool = False
    is_only_weapon_set: bool = False

    def for_class(self, class_name: str, ascendancy: str | None = None) -> TreeNode:
        """Apply partial class and ascendancy variants without changing the shared graph."""
        node = self
        for key in (class_name, ascendancy):
            if key and (option := self.options.get(key)):
                node = replace(
                    node,
                    name=option.get("name", node.name),
                    stats=tuple(option.get("stats", node.stats)),
                )
        return node


@dataclass(frozen=True, slots=True)
class AscendancyChoiceView:
    node_id: int
    name: str
    stats: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AscendancyNodeView:
    node_id: int
    effective_id: int
    name: str
    stats: tuple[str, ...]
    flavour_text: tuple[str, ...]
    is_start: bool
    is_notable: bool
    is_multiple_choice: bool
    is_free_entry: bool
    choice_options: tuple[AscendancyChoiceView, ...]
    entry_small_choices: tuple[str, ...]
    exclusive_entry_for: str | None
    prereq_notables: tuple[str, ...]
    min_points: int | None


@dataclass(frozen=True, slots=True)
class TreeAscendancyInfo:
    name: str
    class_name: str
    class_index: int
    class_internal_id: int
    ascendancy_id: int
    internal_id: str | None
    replaces: str | None
    replaced_by: str | None
    start_node_id: int | None
    free_entry_node_ids: frozenset[int]
    nodes: Mapping[int, AscendancyNodeView]
    adjacency: Mapping[int, frozenset[int]]
    notables_by_name: Mapping[str, AscendancyNodeView]
    choice_options_by_notable: Mapping[str, tuple[AscendancyChoiceView, ...]]
    entry_choices_by_notable: Mapping[int, tuple[str, ...]]
    exclusive_entry_by_small: Mapping[int, str]


@dataclass(frozen=True, slots=True)
class TreeClassInfo:
    class_index: int
    class_id: int
    name: str
    base_str: int
    base_dex: int
    base_int: int
    start_node_id: int | None
    ascendancies: tuple[TreeAscendancyInfo, ...]


@dataclass(frozen=True, slots=True)
class LegalAscendancyPath:
    notable_names: tuple[str, ...]
    node_ids: tuple[int, ...]
    points_spent: int
    score: float = 0.0


def _build_ascendancy_info(
    *,
    aname: str,
    cname: str,
    class_index: int,
    class_internal_id: int,
    ascendancy_id: int,
    internal_id: str | None,
    replaces: str | None,
    replaced_by: str | None,
    nodes_by_asc: Mapping[str, list[TreeNode]],
    adjacency_all: Mapping[int, frozenset[int]],
    mc_options_for_parent: Mapping[int, Mapping[int, TreeNode]],
) -> TreeAscendancyInfo:
    raw_asc_nodes = list(nodes_by_asc.get(aname, ()))
    use_override_from = replaces if (not raw_asc_nodes and replaces) else None
    if use_override_from:
        raw_asc_nodes = list(nodes_by_asc.get(use_override_from, ()))

    non_opt_nodes: dict[int, TreeNode] = {
        n.node_id: n for n in raw_asc_nodes if not n.is_multiple_choice_option
    }
    asc_adj_mut: dict[int, set[int]] = {nid: set() for nid in non_opt_nodes}
    eff_name_by_nid: dict[int, str] = {}
    eff_id_by_nid: dict[int, int] = {}
    eff_stats_by_nid: dict[int, tuple[str, ...]] = {}
    asc_starts: list[int] = []

    for nid, bnode in non_opt_nodes.items():
        ov = bnode.options.get(aname) if use_override_from else None
        if not isinstance(ov, Mapping):
            ov = {}
        eff_id_by_nid[nid] = int(ov.get("id") or bnode.node_id)
        eff_name_by_nid[nid] = str(ov.get("name") or bnode.name or "").strip()
        raw_stats = ov["stats"] if "stats" in ov else bnode.stats
        eff_stats_by_nid[nid] = tuple(str(s) for s in raw_stats if str(s).strip())
        if bnode.is_ascendancy_start:
            asc_starts.append(nid)
        for nbr in adjacency_all.get(nid, ()):
            if nbr in non_opt_nodes:
                asc_adj_mut[nid].add(nbr)
                asc_adj_mut[nbr].add(nid)

    # 1. Detect 0-point free entry notables (e.g. Blood Mage's Sanguimancy) and run 0-1 BFS
    #    so explicit `isFree` / `isFreeAllocate` notables (Smith's Masterwork, Sacred Unity,
    #    Master at Arms Weapon Masteries) incur 0 point cost in `min_points`.
    free_entry_nids: set[int] = set()
    bfs_dist: dict[int, int] = {}
    bfs_parent: dict[int, int | None] = {}
    bfs_q: deque[int] = deque()
    for st in sorted(asc_starts):
        bfs_dist[st] = 0
        bfs_parent[st] = None
        if len(asc_adj_mut[st]) == 1:
            sole_nb = next(iter(asc_adj_mut[st]))
            if non_opt_nodes[sole_nb].is_notable:
                free_entry_nids.add(sole_nb)
                bfs_dist[sole_nb] = 0
                bfs_parent[sole_nb] = st
                bfs_q.append(sole_nb)
                continue
        bfs_q.append(st)

    while bfs_q:
        u = bfs_q.popleft()
        u_dist = bfs_dist[u]
        for v in sorted(asc_adj_mut[u]):
            step_cost = 0 if non_opt_nodes[v].is_free_allocate else 1
            cand_dist = u_dist + step_cost
            if v not in bfs_dist or cand_dist < bfs_dist[v]:
                bfs_dist[v] = cand_dist
                bfs_parent[v] = u
                if step_cost == 0:
                    bfs_q.appendleft(v)
                else:
                    bfs_q.append(v)

    # 2. Detect mutually-exclusive parallel small-passive entry bridges into a Notable
    #    (e.g. Ritualist's 3-way penalty bridges into Unfurled Finger: pick 1 of 3).
    entry_choices_by_notable: dict[int, tuple[str, ...]] = {}
    exclusive_entry_by_small: dict[int, str] = {}
    for nid, bnode in non_opt_nodes.items():
        if not bnode.is_notable or nid not in bfs_dist:
            continue
        target_dist = bfs_dist[nid]
        small_preds = [
            p
            for p in sorted(asc_adj_mut[nid])
            if bfs_dist.get(p) == target_dist - 1
            and not non_opt_nodes[p].is_notable
            and not non_opt_nodes[p].is_ascendancy_start
        ]
        if len(small_preds) < 2:
            continue
        pred_stats_sigs = {
            tuple(s.strip() for s in eff_stats_by_nid[p] if s.strip()) for p in small_preds
        }
        if len(pred_stats_sigs) < 2:
            continue
        n_label = eff_name_by_nid.get(nid, "")
        labels: list[str] = []
        for p in small_preds:
            p_stats = [s.strip() for s in eff_stats_by_nid[p] if s.strip()]
            p_nm = eff_name_by_nid.get(p, "")
            labels.append(f"{p_nm} ({'; '.join(p_stats)})" if p_stats else p_nm)
            if n_label:
                exclusive_entry_by_small[p] = n_label
        entry_choices_by_notable[nid] = tuple(sorted(labels))

    resolved_nodes: dict[int, AscendancyNodeView] = {}
    notables_by_name: dict[str, AscendancyNodeView] = {}
    choice_options_by_notable: dict[str, tuple[AscendancyChoiceView, ...]] = {}

    for nid, bnode in non_opt_nodes.items():
        eff_name = eff_name_by_nid[nid]
        eff_stats = eff_stats_by_nid[nid]
        choice_opts: tuple[AscendancyChoiceView, ...] = ()
        prereqs: tuple[str, ...] = ()

        if bnode.is_notable:
            raw_opts = sorted(
                mc_options_for_parent.get(nid, {}).values(),
                key=lambda o: (o.name, o.node_id),
            )
            choice_opts = tuple(
                AscendancyChoiceView(node_id=o.node_id, name=o.name, stats=o.stats)
                for o in raw_opts
            )
            if not eff_stats and choice_opts:
                opt_labels = ", ".join(o.name for o in choice_opts)
                eff_stats = (f"Choose one: {opt_labels}",)

            prereq_list: list[str] = []
            cur_p = bfs_parent.get(nid)
            while cur_p is not None:
                pnode = non_opt_nodes.get(cur_p)
                if pnode is not None and pnode.is_notable:
                    pname = eff_name_by_nid.get(cur_p, "")
                    if pname:
                        prereq_list.append(pname)
                cur_p = bfs_parent.get(cur_p)
            prereq_list.reverse()
            prereqs = tuple(prereq_list)

        view = AscendancyNodeView(
            node_id=nid,
            effective_id=eff_id_by_nid[nid],
            name=eff_name,
            stats=eff_stats,
            flavour_text=bnode.flavour_text,
            is_start=bnode.is_ascendancy_start,
            is_notable=bnode.is_notable,
            is_multiple_choice=bool(bnode.is_multiple_choice or choice_opts),
            is_free_entry=nid in free_entry_nids,
            choice_options=choice_opts,
            entry_small_choices=entry_choices_by_notable.get(nid, ()),
            exclusive_entry_for=exclusive_entry_by_small.get(nid),
            prereq_notables=prereqs,
            min_points=bfs_dist.get(nid),
        )
        resolved_nodes[nid] = view
        if bnode.is_notable and eff_name:
            notables_by_name[eff_name] = view
            if choice_opts:
                choice_options_by_notable[eff_name] = choice_opts

    return TreeAscendancyInfo(
        name=aname,
        class_name=cname,
        class_index=class_index,
        class_internal_id=class_internal_id,
        ascendancy_id=ascendancy_id,
        internal_id=internal_id,
        replaces=replaces,
        replaced_by=replaced_by,
        start_node_id=asc_starts[0] if asc_starts else None,
        free_entry_node_ids=frozenset(free_entry_nids),
        nodes=resolved_nodes,
        adjacency={nid: frozenset(nbrs) for nid, nbrs in asc_adj_mut.items()},
        notables_by_name=notables_by_name,
        choice_options_by_notable=choice_options_by_notable,
        entry_choices_by_notable=entry_choices_by_notable,
        exclusive_entry_by_small=exclusive_entry_by_small,
    )


def _bfs_shortest_paths(
    sources: set[int],
    allowed: Set[int],
    adjacency: Mapping[int, frozenset[int]],
    max_steps: int | None = None,
) -> tuple[dict[int, int], dict[int, int | None]]:
    dist: dict[int, int] = {}
    parent: dict[int, int | None] = {}
    q: deque[int] = deque()
    for src in sorted(sources):
        if src in allowed:
            dist[src] = 0
            parent[src] = None
            q.append(src)
    while q:
        u = q.popleft()
        du = dist[u]
        if max_steps is not None and du >= max_steps:
            break
        for v in sorted(adjacency.get(u, ())):
            if v in allowed and v not in dist:
                dist[v] = du + 1
                parent[v] = u
                q.append(v)
    return dist, parent


def _reconstruct_bfs_path(target: int, parent: Mapping[int, int | None]) -> list[int]:
    chain: list[int] = []
    cur: int | None = target
    while cur is not None:
        chain.append(cur)
        cur = parent.get(cur)
    chain.reverse()
    return chain


def _bundled_groups(database: Path) -> list[dict[str, Any]] | None:
    # SQLite preserves the 1_0 group IDs but omits their map coordinates.
    archive = get_gamedata_tree_archive(database)
    if not archive.is_file():
        return None
    with gzip.open(archive, "rt", encoding="utf-8") as src:
        # The compact bundle stores groups before the much larger node table.
        # Parse just that field, preserving the Lua parser's numeric keys.
        text = src.read()
        start = text.index(",groups={") + len(",groups=")
        end = text.index(",nodes={[", start)
        return parse_lua_table(text[start:end])


def _class_regions(
    nodes: Mapping[int, TreeNode],
    adjacency: Mapping[int, frozenset[int]],
    starts: Mapping[str, int],
    passive_ids: frozenset[int],
    groups: Any,
) -> dict[int, tuple[str, ...]]:
    """Graph Voronoi cells. Shared starts share a cell, ties go to the lowest start ID."""
    main = {i for i, node in nodes.items() if not node.is_ascendancy}
    roots = set(starts.values())
    _, parents = _bfs_shortest_paths(roots, passive_ids | roots, adjacency)
    regions = {i: tuple(c for c, start in starts.items() if start == i) for i in roots}
    for i, parent in parents.items():
        if parent is not None:
            regions[i] = regions[parent]

    # Anoint-only passives and quest rewards have positions but no route from a start.
    if groups and roots:
        coords = {
            int(k): (g["x"], g["y"])
            for k, g in (groups.items() if isinstance(groups, Mapping) else enumerate(groups, 1))
            if isinstance(g, Mapping) and "x" in g and "y" in g
        }
        centres = {i: coords[nodes[i].group] for i in roots if nodes[i].group in coords}
        for i in main.difference(regions):
            group = nodes[i].group
            if nodes[i].is_multiple_choice_option:
                group = nodes[next(iter(adjacency[i]))].group
            if group in coords and centres:
                x, y = coords[group]
                nearest = min(
                    centres,
                    key=lambda j: ((x - centres[j][0]) ** 2 + (y - centres[j][1]) ** 2, j),
                )
                regions[i] = regions[nearest]
    return regions


@dataclass(frozen=True, slots=True)
class PassiveTree:
    """Single canonical version-agnostic PoE2 passive tree representation."""

    tree_version: str
    source_path: Path | None
    classes: Mapping[str, TreeClassInfo]
    ascendancies: Mapping[str, TreeAscendancyInfo]
    jewel_slots: tuple[int, ...]
    nodes: Mapping[int, TreeNode]
    adjacency: Mapping[int, frozenset[int]]
    group_notables: Mapping[int, tuple[str, ...]]
    keystones_by_id: Mapping[int, str]
    notables_by_id: Mapping[int, tuple[str, str, Mapping[str, str]]]
    _class_start_by_name: Mapping[str, int]
    class_regions: Mapping[int, tuple[str, ...]]
    passive_ids: frozenset[int]
    tree_source: str = ""

    @classmethod
    def from_raw_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        tree_version: str = "unknown",
        source_path: Path | None = None,
        tree_source: str = "",
    ) -> PassiveTree:
        if "nodes" not in raw:
            for wrapper_key in ("passiveSkillTreeData", "treeData", "data", "tree"):
                nested = raw.get(wrapper_key)
                if isinstance(nested, Mapping) and "nodes" in nested:
                    raw = nested
                    break

        raw_nodes = raw.get("nodes")
        if isinstance(raw_nodes, (list, tuple)):
            raw_nodes = {str(idx): v for idx, v in enumerate(raw_nodes, start=1)}
        elif not isinstance(raw_nodes, Mapping):
            raw_nodes = {}

        raw_classes = raw.get("classes") or []
        if isinstance(raw_classes, Mapping):
            raw_classes = list(raw_classes.values())
        elif not isinstance(raw_classes, list):
            raw_classes = []

        skill_overrides = raw.get("skillOverrides")
        so_map: Mapping[str, Any] = skill_overrides if isinstance(skill_overrides, Mapping) else {}

        def _get_override(oid: Any) -> Mapping[str, Any] | None:
            cand = so_map.get(str(oid))
            if isinstance(cand, list) and cand:
                cand = cand[0]
            return cand if isinstance(cand, Mapping) else None

        def _granted_name(obj: Mapping[str, Any]) -> str | None:
            gs = obj.get("grantedSkill")
            if isinstance(gs, Mapping):
                nm = _clean_tree_text(str(gs.get("baseType") or gs.get("typeLine") or "")).strip()
                return nm or None
            return None

        any_class_has_asc = any(
            isinstance(c, Mapping) and bool(c.get("ascendancies")) for c in raw_classes
        )
        class_by_index: dict[int, str] = {}
        released_classes: set[str] = set()
        asc_id_to_name: dict[str, str] = {}
        unreleased_asc_ids: set[str] = set()

        for idx, c_entry in enumerate(raw_classes):
            if not isinstance(c_entry, Mapping):
                continue
            cname = str(c_entry.get("name") or "").strip()
            if not cname:
                continue
            raw_ascs = c_entry.get("ascendancies") or []
            named_ascs = [
                a for a in raw_ascs if isinstance(a, Mapping) and str(a.get("name") or "").strip()
            ]
            if any_class_has_asc and not named_ascs:
                continue
            released_classes.add(cname)
            class_by_index[idx] = cname
            if isinstance(c_entry.get("integerId"), int):
                class_by_index[int(c_entry["integerId"])] = cname
            for a_entry in raw_ascs:
                if not isinstance(a_entry, Mapping):
                    continue
                aid_raw = str(a_entry.get("internalId") or a_entry.get("id") or "").strip()
                aname = str(a_entry.get("name") or "").strip()
                if not aname:
                    if aid_raw:
                        unreleased_asc_ids.add(aid_raw)
                    continue
                if aid_raw:
                    asc_id_to_name[aid_raw] = aname

        # Resolve GGG 1.0 `overridePairs` into `options` + automatic `replaces`/`replaced_by`
        derived_options: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
        inferred_replaces: dict[str, str] = {}
        inferred_replaced_by: dict[str, str] = {}
        for c_entry in raw_classes:
            if not isinstance(c_entry, Mapping):
                continue
            cname = str(c_entry.get("name") or "").strip()
            if not cname or cname not in released_classes:
                continue
            cls_ov = c_entry.get("overridePairs")
            if isinstance(cls_ov, Mapping) and so_map:
                for base_k, ov_id in cls_ov.items():
                    ov = _get_override(ov_id)
                    if ov is None or not str(base_k).isdigit():
                        continue
                    derived_options[int(base_k)][cname] = {
                        "id": int(ov.get("skill") or ov_id) if str(ov_id).isdigit() else ov_id,
                        "name": _clean_tree_text(str(ov.get("name") or "")).strip(),
                        "stats": list(_normalize_tree_stats(ov.get("stats"))),
                    }
            for a_entry in c_entry.get("ascendancies") or ():
                if not isinstance(a_entry, Mapping):
                    continue
                aname = str(a_entry.get("name") or "").strip()
                if not aname:
                    continue
                asc_ov = a_entry.get("overridePairs")
                if isinstance(asc_ov, Mapping) and so_map:
                    target_ascs: set[str] = set()
                    for base_k, ov_id in asc_ov.items():
                        base_raw = raw_nodes.get(str(base_k))
                        if isinstance(base_raw, Mapping):
                            b_aid = str(base_raw.get("ascendancyId") or "").strip()
                            b_aname = str(
                                base_raw.get("ascendancyName") or ""
                            ).strip() or asc_id_to_name.get(b_aid, "")
                            if b_aname and b_aname != aname:
                                target_ascs.add(b_aname)
                        ov = _get_override(ov_id)
                        if ov is None or not str(base_k).isdigit():
                            continue
                        ov_stats = list(_normalize_tree_stats(ov.get("stats")))
                        gname = _granted_name(ov)
                        if gname and not any(gname.lower() in s.lower() for s in ov_stats):
                            ov_stats.append(f"Grants Skill: {gname}")
                        derived_options[int(base_k)][aname] = {
                            "id": int(ov.get("skill") or ov_id) if str(ov_id).isdigit() else ov_id,
                            "name": _clean_tree_text(str(ov.get("name") or "")).strip(),
                            "ascendancyName": aname,
                            "stats": ov_stats,
                        }
                    if len(target_ascs) == 1:
                        base_asc = next(iter(target_ascs))
                        inferred_replaces.setdefault(aname, base_asc)
                        inferred_replaced_by.setdefault(base_asc, aname)

        nodes: dict[int, TreeNode] = {}
        raw_key_to_nid: dict[str, int] = {}
        adj_mut: dict[int, set[int]] = {}
        grp_notables_mut: dict[int, list[str]] = {}
        keystones_by_id: dict[int, str] = {}
        notables_by_id: dict[int, tuple[str, str, dict[str, str]]] = {}
        class_start_by_name: dict[str, int] = {}
        nodes_by_asc: dict[str, list[TreeNode]] = defaultdict(list)
        mc_options_for_parent: dict[int, dict[int, TreeNode]] = defaultdict(dict)

        parsed_raw_items: list[tuple[str, int, Mapping[str, Any]]] = []
        for raw_k, raw_v in raw_nodes.items():
            if not isinstance(raw_v, Mapping):
                continue
            raw_k_str = str(raw_k)
            if raw_k_str == "root" or raw_v.get("isAscendancyOverride"):
                continue
            skill_val = raw_v.get("skill")
            try:
                nid = int(skill_val) if skill_val is not None else int(raw_k_str)
            except (TypeError, ValueError):
                continue
            raw_key_to_nid[raw_k_str] = nid
            parsed_raw_items.append((raw_k_str, nid, raw_v))

        for raw_k_str, nid, raw_v in parsed_raw_items:
            asc_id_raw = str(raw_v.get("ascendancyId") or "").strip()
            asc_name_raw = raw_v.get("ascendancyName")
            if asc_id_raw:
                if asc_id_raw in unreleased_asc_ids:
                    continue
                mapped_asc = asc_id_to_name.get(asc_id_raw)
                if mapped_asc is None and asc_id_to_name and not asc_name_raw:
                    continue
                asc_name = str(asc_name_raw).strip() if asc_name_raw else (mapped_asc or None)
            else:
                asc_name = str(asc_name_raw).strip() if asc_name_raw else None

            is_notable = bool(raw_v.get("isNotable"))
            is_keystone = bool(raw_v.get("isKeystone"))
            is_socket = bool(raw_v.get("isJewelSocket"))
            classes_start_list = [str(c) for c in (raw_v.get("classesStart") or ()) if c]
            csi = raw_v.get("classStartIndex")
            if not classes_start_list and csi is not None:
                csi_items = list(csi) if isinstance(csi, (list, tuple)) else [csi]
                for item in csi_items:
                    try:
                        resolved_c = class_by_index.get(int(item))
                    except (TypeError, ValueError):
                        resolved_c = None
                    if resolved_c and resolved_c not in classes_start_list:
                        classes_start_list.append(resolved_c)
            classes_start = tuple(
                c for c in classes_start_list if not released_classes or c in released_classes
            )
            is_class_start = bool(classes_start or csi is not None or raw_v.get("isClassStart"))
            is_asc_start = bool(raw_v.get("isAscendancyStart"))
            is_asc = bool(asc_name or is_asc_start)
            variant_effects = raw_v.get("variantEffects")
            has_variants = isinstance(variant_effects, list) and len(variant_effects) > 0
            is_mc = bool(
                raw_v.get("isMultipleChoice")
                or raw_v.get("isMultipleChoiceVariant")
                or has_variants
            )
            is_mc_opt = bool(raw_v.get("isMultipleChoiceOption"))
            is_free_alloc = bool(raw_v.get("isFree") or raw_v.get("isFreeAllocate"))
            stats_list = list(_normalize_tree_stats(raw_v.get("stats")))
            gname = _granted_name(raw_v)
            if gname and not any(gname.lower() in s.lower() for s in stats_list):
                stats_list.append(f"Grants Skill: {gname}")
            stats_tuple = tuple(stats_list)
            is_mastery = bool(raw_v.get("isMastery"))
            is_only_image = bool(raw_v.get("isOnlyImage") or (is_mastery and not stats_tuple))
            grp_raw = raw_v.get("group")
            grp_id = int(grp_raw) if isinstance(grp_raw, int) else None

            if is_class_start:
                ntype = "ClassStart"
            elif is_asc_start:
                ntype = "AscendClassStart"
            elif is_keystone:
                ntype = "Keystone"
            elif is_notable:
                ntype = "Notable"
            elif is_socket:
                ntype = "Socket"
            elif is_mc_opt:
                ntype = "MultipleChoiceOption"
            else:
                ntype = "Normal"

            name = _clean_tree_text(str(raw_v.get("name") or "")).strip()
            flav_tuple = _normalize_tree_stats(raw_v.get("flavourText"))
            raw_opts = raw_v.get("options")
            opts_map: dict[str, Mapping[str, Any]] = (
                {str(ok): ov for ok, ov in raw_opts.items() if isinstance(ov, Mapping)}
                if isinstance(raw_opts, Mapping)
                else {}
            )
            if nid in derived_options:
                opts_map.update(derived_options[nid])

            tnode = TreeNode(
                node_id=nid,
                raw_key=raw_k_str,
                name=name,
                group=grp_id,
                node_type=ntype,
                is_notable=is_notable,
                is_keystone=is_keystone,
                is_jewel_socket=is_socket,
                is_class_start=is_class_start,
                classes_start=classes_start,
                is_ascendancy_start=is_asc_start,
                is_ascendancy=is_asc,
                is_multiple_choice=is_mc,
                is_multiple_choice_option=is_mc_opt,
                is_only_image=is_only_image,
                is_mastery=is_mastery,
                ascendancy_name=asc_name,
                stats=stats_tuple,
                flavour_text=flav_tuple,
                options=opts_map,
                is_free_allocate=is_free_alloc,
                is_quest_reward=bool(
                    raw_v.get("isQuestReward")
                    or str(raw_v.get("stringId") or raw_v.get("id")).startswith(
                        "QuestFlagRewardPassive"
                    )
                ),
                is_only_weapon_set=bool(raw_v.get("isOnlyWeaponSet")),
            )
            nodes[nid] = tnode
            adj_mut.setdefault(nid, set())

            for cs in classes_start:
                class_start_by_name.setdefault(cs, nid)
            if asc_name:
                nodes_by_asc[asc_name].append(tnode)
            if is_notable and not is_asc and grp_id is not None and name:
                grp_notables_mut.setdefault(grp_id, []).append(name)

            if is_keystone and name:
                keystones_by_id[nid] = name
                if raw_k_str.isdigit():
                    keystones_by_id[int(raw_k_str)] = name
            elif not is_asc_start and (is_notable or is_mc_opt):
                if asc_name:
                    category = "ascendancy"
                elif opts_map:
                    category = "class"
                else:
                    category = ""
                if category:
                    variants: dict[str, str] = {}
                    for owner, variant in opts_map.items():
                        v_name = str(variant.get("name") or name).strip()
                        variants[owner] = v_name
                        if isinstance(variant.get("id"), int):
                            notables_by_id[variant["id"]] = (category, v_name, {})
                    entry = (category, name, variants)
                    notables_by_id[nid] = entry
                    if raw_k_str.isdigit():
                        notables_by_id[int(raw_k_str)] = entry

            # Synthesize GGG 1.0 `variantEffects` choice options directly onto parent notable.
            if has_variants:
                for ve in variant_effects:
                    if not isinstance(ve, Mapping) or ve.get("effect") is None:
                        continue
                    try:
                        eff_nid = int(ve["effect"])
                    except (TypeError, ValueError):
                        continue
                    ov = _get_override(eff_nid)
                    opt_name = _clean_tree_text(str((ov or {}).get("name") or "")).strip()
                    opt_stats_list = list(
                        _normalize_tree_stats((ov or {}).get("stats") or ve.get("stats"))
                    )
                    opt_gname = _granted_name(ov or {}) or _granted_name(ve)
                    if opt_gname and not any(
                        opt_gname.lower() in s.lower() for s in opt_stats_list
                    ):
                        opt_stats_list.append(f"Grants Skill: {opt_gname}")
                    if not opt_name:
                        opt_name = opt_gname or f"Option {eff_nid}"
                    opt_node = TreeNode(
                        node_id=eff_nid,
                        raw_key=str(eff_nid),
                        name=opt_name,
                        group=grp_id,
                        node_type="MultipleChoiceOption",
                        is_notable=False,
                        is_keystone=False,
                        is_jewel_socket=False,
                        is_class_start=False,
                        classes_start=(),
                        is_ascendancy_start=False,
                        is_ascendancy=is_asc,
                        is_multiple_choice=False,
                        is_multiple_choice_option=True,
                        is_only_image=False,
                        is_mastery=False,
                        ascendancy_name=asc_name,
                        stats=tuple(opt_stats_list),
                        flavour_text=_normalize_tree_stats((ov or {}).get("flavourText")),
                        options={},
                    )
                    nodes.setdefault(eff_nid, opt_node)
                    mc_options_for_parent[nid][eff_nid] = opt_node
                    if asc_name:
                        notables_by_id.setdefault(eff_nid, ("ascendancy", opt_name, {}))

        for _raw_k_str, nid, raw_v in parsed_raw_items:
            if nid not in nodes:
                continue
            for conn_key in ("connections", "out", "in"):
                for entry in raw_v.get(conn_key) or ():
                    if isinstance(entry, Mapping):
                        raw_cid = entry.get("id")
                        if raw_cid is None:
                            raw_cid = entry.get("to")
                    else:
                        raw_cid = entry
                    if raw_cid is None or str(raw_cid) == "root":
                        continue
                    cid = raw_key_to_nid.get(str(raw_cid))
                    if cid is None:
                        try:
                            cid = int(raw_cid)
                        except (TypeError, ValueError):
                            continue
                    if cid == nid or cid not in nodes:
                        continue
                    adj_mut.setdefault(nid, set()).add(cid)
                    adj_mut.setdefault(cid, set()).add(nid)

        adjacency = {nid: frozenset(nbrs) for nid, nbrs in adj_mut.items()}

        for nid, tnode in nodes.items():
            if not tnode.is_multiple_choice_option:
                continue
            for nbr in adjacency.get(nid, ()):
                parent = nodes.get(nbr)
                if parent is not None and not parent.is_multiple_choice_option:
                    mc_options_for_parent[nbr][nid] = tnode

        classes_out: dict[str, TreeClassInfo] = {}
        ascendancies_out: dict[str, TreeAscendancyInfo] = {}

        out_cls_idx = 0
        for idx, c_entry in enumerate(raw_classes):
            if not isinstance(c_entry, Mapping):
                continue
            cname = str(c_entry.get("name") or "").strip()
            if not cname or (released_classes and cname not in released_classes):
                continue
            cid = int(c_entry.get("integerId", idx))
            b_str = int(c_entry.get("base_str", 7))
            b_dex = int(c_entry.get("base_dex", 7))
            b_int = int(c_entry.get("base_int", 7))

            asc_list: list[TreeAscendancyInfo] = []
            for a_idx, a_entry in enumerate(c_entry.get("ascendancies") or (), start=1):
                if not isinstance(a_entry, Mapping):
                    continue
                aname = str(a_entry.get("name") or "").strip()
                if not aname:
                    continue
                internal_id = str(a_entry.get("internalId") or a_entry.get("id") or "") or None
                replaces = (
                    str(a_entry["replace"])
                    if a_entry.get("replace")
                    else inferred_replaces.get(aname)
                )
                replaced_by = (
                    str(a_entry["replaceBy"])
                    if a_entry.get("replaceBy")
                    else inferred_replaced_by.get(aname)
                )
                asc_info = _build_ascendancy_info(
                    aname=aname,
                    cname=cname,
                    class_index=out_cls_idx,
                    class_internal_id=cid,
                    ascendancy_id=a_idx,
                    internal_id=internal_id,
                    replaces=replaces,
                    replaced_by=replaced_by,
                    nodes_by_asc=nodes_by_asc,
                    adjacency_all=adjacency,
                    mc_options_for_parent=mc_options_for_parent,
                )
                asc_list.append(asc_info)
                ascendancies_out[aname] = asc_info

            classes_out[cname] = TreeClassInfo(
                class_index=out_cls_idx,
                class_id=cid,
                name=cname,
                base_str=b_str,
                base_dex=b_dex,
                base_int=b_int,
                start_node_id=class_start_by_name.get(cname),
                ascendancies=tuple(asc_list),
            )
            out_cls_idx += 1

        raw_jewels = raw.get("jewelSlots") or ()
        jewel_slots = tuple(
            int(j) for j in raw_jewels if isinstance(j, (int, float)) or str(j).isdigit()
        )
        if not jewel_slots:
            jewel_slots = tuple(sorted(nid for nid, n in nodes.items() if n.is_jewel_socket))

        passive_ids = frozenset(
            i
            for i, node in nodes.items()
            if not (
                node.is_class_start
                or node.is_quest_reward
                or node.is_ascendancy
                or node.is_only_image
                or node.is_mastery
                or node.is_multiple_choice_option
            )
        )
        return cls(
            tree_version=tree_version,
            source_path=source_path,
            classes=classes_out,
            ascendancies=ascendancies_out,
            jewel_slots=jewel_slots,
            nodes=nodes,
            adjacency=adjacency,
            group_notables={
                gid: tuple(dict.fromkeys(names)) for gid, names in grp_notables_mut.items()
            },
            keystones_by_id=keystones_by_id,
            notables_by_id=notables_by_id,
            _class_start_by_name=class_start_by_name,
            class_regions=_class_regions(
                nodes, adjacency, class_start_by_name, passive_ids, raw.get("groups")
            ),
            passive_ids=passive_ids,
            tree_source=tree_source,
        )

    def search(self, query: str = "", *, class_region: str | None = None) -> list[TreeNode]:
        """Match passive names or stats within an optional class start region."""
        needle = query.strip().casefold()
        region = class_region.strip().title() if class_region else None
        matches = []
        for i, node in self.nodes.items():
            if i not in self.passive_ids:
                continue
            if region:
                if region not in self.class_regions.get(i, ()):
                    continue
                # Shared starts can have different stats at the same graph vertex.
                node = node.for_class(region)
            if needle in node.name.casefold() or any(needle in s.casefold() for s in node.stats):
                matches.append(node)
        return matches

    def _passive_paths(
        self, allocated_ids: Iterable[int], max_steps: int | None = None
    ) -> tuple[dict[int, int], dict[int, int | None]]:
        sources = set(allocated_ids)
        allowed = self.passive_ids.union(sources.intersection(self._class_start_by_name.values()))
        return _bfs_shortest_paths(sources, allowed, self.adjacency, max_steps)

    def shortest_path_between_nodes(self, start_id: int, end_id: int) -> list[int] | None:
        """Return an inclusive shortest main-tree path, or None when disconnected."""
        endpoints = {start_id, end_id}.intersection(self._class_start_by_name.values())
        _, parents = _bfs_shortest_paths(
            {start_id}, self.passive_ids.union(endpoints), self.adjacency
        )
        if end_id not in parents:
            return None
        return _reconstruct_bfs_path(end_id, parents)

    def reachable_within(self, allocated_ids: Iterable[int], max_steps: int) -> dict[int, int]:
        """Map unallocated passives to minimum steps from any allocated main-tree node."""
        distances, _ = self._passive_paths(allocated_ids, max_steps)
        return {i: d for i, d in distances.items() if d}

    def path_to_node(self, allocated_ids: Iterable[int], target_id: int) -> list[int] | None:
        """Return only the nodes to allocate, in order. An allocated target costs no steps."""
        _, parents = self._passive_paths(allocated_ids)
        if target_id not in parents:
            return None
        return _reconstruct_bfs_path(target_id, parents)[1:]

    def get_class(self, class_name: str) -> TreeClassInfo | None:
        return self.classes.get(class_name)

    def get_ascendancy(self, ascendancy_name: str) -> TreeAscendancyInfo | None:
        name = ASCENDANCY_ZH_ALIASES.get(ascendancy_name, ascendancy_name)
        return self.ascendancies.get(name)

    def free_entry_nodes(self, ascendancy_name: str) -> frozenset[int]:
        """Return 0-pt free entry notables for `ascendancy_name` (e.g. Blood Mage Sanguimancy)."""
        asc = self.get_ascendancy(ascendancy_name)
        return asc.free_entry_node_ids if asc is not None else frozenset()

    def parallel_entry_bridges(
        self, ascendancy_name: str
    ) -> tuple[dict[int, list[str]], dict[int, str]]:
        """Return `(entry_choices_by_notable_id, exclusive_entry_notable_by_small_id)`."""
        asc = self.get_ascendancy(ascendancy_name)
        if asc is None:
            return {}, {}
        return (
            {nid: list(labels) for nid, labels in asc.entry_choices_by_notable.items()},
            dict(asc.exclusive_entry_by_small),
        )

    def all_shortest_paths(
        self, ascendancy_name: str, *, max_paths: int = 6
    ) -> dict[str, list[list[int]]]:
        """Enumerate all shortest paths from start to each notable (up to `max_paths`)."""
        asc = self.get_ascendancy(ascendancy_name)
        if asc is None or asc.start_node_id is None:
            return {}
        start_nid = asc.start_node_id
        dist: dict[int, int] = {start_nid: 0}
        parents: dict[int, list[int]] = {start_nid: []}
        q: deque[int] = deque([start_nid])
        while q:
            u = q.popleft()
            for v in sorted(asc.adjacency.get(u, ())):
                if v not in dist:
                    dist[v] = dist[u] + 1
                    parents[v] = [u]
                    q.append(v)
                elif dist[v] == dist[u] + 1:
                    parents[v].append(u)

        def _chains(nid: int) -> list[list[int]]:
            if nid == start_nid:
                return [[start_nid]]
            out: list[list[int]] = []
            for p in parents.get(nid, ()):
                for prefix in _chains(p):
                    out.append([*prefix, nid])
                    if len(out) >= max_paths:
                        return out
            return out

        result: dict[str, list[list[int]]] = {}
        for nid, view in asc.nodes.items():
            if view.is_notable and nid in dist:
                result[view.name] = _chains(nid)
        return result

    def enumerate_legal_ascendancy_paths(
        self,
        ascendancy_name: str,
        *,
        max_points: int = 8,
        exact_points: bool = False,
        notable_scores: Mapping[str, float] | None = None,
        top_k: int | None = None,
        require_maximal: bool = True,
    ) -> list[LegalAscendancyPath]:
        """Exact branch-and-bound enumeration of legal connected `<= max_points` ascendancy paths.

        Enforces:
        - Connectedness to `isAscendancyStart`
        - 0-point cost for `isAscendancyStart` and `free_entry_nodes` (e.g. Blood Mage Sanguimancy)
        - Zero wasted small passives: every paid small passive in an emitted allocation must be an
          articulation point of the allocated subgraph (automatically rejects both dangling small
          passives and redundant dual parallel bridges like two Ritualist penalty bridges).
        - Admissible branch-and-bound pruning when `notable_scores` and `top_k` are provided.
        """
        asc = self.get_ascendancy(ascendancy_name)
        if asc is None or asc.start_node_id is None or max_points < 0:
            return []

        node_ids = sorted(asc.nodes.keys())
        n = len(node_ids)
        idx_of = {nid: i for i, nid in enumerate(node_ids)}
        start_idx = idx_of[asc.start_node_id]

        adj_mask = [0] * n
        for i, nid in enumerate(node_ids):
            m = 0
            for nbr in asc.adjacency.get(nid, ()):
                if nbr in idx_of:
                    m |= 1 << idx_of[nbr]
            adj_mask[i] = m

        free_mask = 1 << start_idx
        for fnid in asc.free_entry_node_ids:
            if fnid in idx_of:
                free_mask |= 1 << idx_of[fnid]

        is_notable = [asc.nodes[nid].is_notable for nid in node_ids]
        notable_mask_all = 0
        for i in range(n):
            if is_notable[i]:
                notable_mask_all |= 1 << i

        cost = [0 if ((free_mask >> i) & 1) else 1 for i in range(n)]
        scores = [
            float(notable_scores.get(asc.nodes[nid].name, 0.0))
            if (notable_scores and is_notable[i])
            else 0.0
            for i, nid in enumerate(node_ids)
        ]

        # Precompute positive notable score entries descending for branch-and-bound upper bound
        pos_scored_notables: list[tuple[float, int]] = sorted(
            ((scores[i], i) for i in range(n) if is_notable[i] and scores[i] > 0.0),
            key=lambda x: (-x[0], x[1]),
        )

        # Verify every paid small passive is an articulation point of `mask` (zero wasted smalls!)
        def _has_no_redundant_small(mask: int) -> bool:
            paid_smalls = mask & ~(free_mask | notable_mask_all)
            if paid_smalls == 0:
                return True
            target_cnt = mask.bit_count() - 1
            rem_s = paid_smalls
            while rem_s:
                sb = rem_s & -rem_s
                rem_s ^= sb
                sub = mask ^ sb
                seen = 1 << start_idx
                q_mask = seen
                while q_mask:
                    cur_b = q_mask & -q_mask
                    q_mask ^= cur_b
                    nbrs = adj_mask[cur_b.bit_length() - 1] & sub & ~seen
                    seen |= nbrs
                    q_mask |= nbrs
                if seen.bit_count() == target_cnt:
                    # Removing this paid small passive left `mask` connected -> redundant!
                    return False
            return True

        # Initial frontier: neighbors of start_mask (start + free entry notables)
        init_frontier = 0
        tmp = free_mask
        while tmp:
            b = tmp & -tmp
            tmp ^= b
            init_frontier |= adj_mask[b.bit_length() - 1]
        init_frontier &= ~free_mask

        init_score = 0.0
        tmp = free_mask
        while tmp:
            b = tmp & -tmp
            tmp ^= b
            init_score += scores[b.bit_length() - 1]

        # Verify whether no additional unpicked notable is reachable within remaining points
        def _is_maximal(mask: int, paid: int) -> bool:
            rem = max_points - paid
            if rem <= 0:
                return True
            unpicked_notables = notable_mask_all & ~mask
            if unpicked_notables == 0:
                return True
            reached = mask
            wave = mask
            for _ in range(rem):
                nxt = 0
                w = wave
                while w:
                    b = w & -w
                    w ^= b
                    nxt |= adj_mask[b.bit_length() - 1]
                nxt &= ~reached
                if nxt == 0:
                    return True
                if nxt & unpicked_notables:
                    return False
                reached |= nxt
                wave = nxt
            return True

        # Track valid allocations: mask -> (paid_pts, score)
        valid_masks: dict[int, tuple[int, float]] = {}
        # Threshold for branch-and-bound pruning when `notable_scores` and `top_k` are provided
        use_bnb = notable_scores is not None and top_k is not None and top_k > 0
        best_scores: list[float] = []

        def _record_valid(mask: int, paid: int, sc: float) -> None:
            if exact_points and paid != max_points:
                return
            if not _has_no_redundant_small(mask):
                return
            if require_maximal and not exact_points and not _is_maximal(mask, paid):
                return
            valid_masks[mask] = (paid, sc)
            if use_bnb and top_k is not None:
                best_scores.append(sc)
                if len(best_scores) > top_k:
                    best_scores.sort(reverse=True)
                    del best_scores[top_k:]

        def _upper_bound(included: int, excluded: int, rem_pts: int, cur_sc: float) -> float:
            if rem_pts <= 0 or not pos_scored_notables:
                return cur_sc
            # Admissible upper bound: at most `rem_pts` unpicked non-excluded notables can be added
            bound = cur_sc
            taken = 0
            blocked = included | excluded
            for sc_v, idx_v in pos_scored_notables:
                if not ((blocked >> idx_v) & 1):
                    bound += sc_v
                    taken += 1
                    if taken >= rem_pts:
                        break
            return bound

        def _dfs(included: int, excluded: int, frontier: int, paid: int, cur_sc: float) -> None:
            if use_bnb and top_k is not None and len(best_scores) >= top_k:
                min_kept = best_scores[-1]
                if _upper_bound(included, excluded, max_points - paid, cur_sc) < min_kept - 1e-12:
                    return

            _record_valid(included, paid, cur_sc)
            if paid >= max_points or frontier == 0:
                return

            f = frontier
            ex = excluded
            while f:
                v_bit = f & -f
                f ^= v_bit
                v_idx = v_bit.bit_length() - 1
                new_paid = paid + cost[v_idx]
                if new_paid <= max_points:
                    new_inc = included | v_bit
                    new_front = f | (adj_mask[v_idx] & ~(new_inc | ex))
                    _dfs(new_inc, ex, new_front, new_paid, cur_sc + scores[v_idx])
                ex |= v_bit

        _dfs(free_mask, 0, init_frontier, 0, init_score)

        selected_items = list(valid_masks.items())

        results: list[LegalAscendancyPath] = []
        for mask, (paid, sc) in selected_items:
            inc_nids = tuple(node_ids[i] for i in range(n) if (mask >> i) & 1)
            inc_notables = tuple(
                sorted(
                    asc.nodes[node_ids[i]].name
                    for i in range(n)
                    if ((mask >> i) & 1) and is_notable[i]
                )
            )
            results.append(
                LegalAscendancyPath(
                    notable_names=inc_notables,
                    node_ids=inc_nids,
                    points_spent=paid,
                    score=round(sc, 6),
                )
            )

        if notable_scores is not None:
            results.sort(
                key=lambda r: (-r.score, -len(r.notable_names), r.points_spent, r.notable_names)
            )
        else:
            results.sort(
                key=lambda r: (
                    -len(r.notable_names),
                    -r.points_spent,
                    r.notable_names,
                    r.node_ids,
                )
            )

        if top_k is not None and top_k > 0:
            return results[:top_k]
        return results

    def connected_small_nodes(self, class_name: str, count: int = 25) -> list[int]:
        """BFS `count` connected generic non-keystone/non-ascendancy tree nodes from class start."""
        start_nid = self._class_start_by_name.get(class_name)
        if start_nid is None:
            return []

        visited: list[int] = []
        seen: set[int] = {start_nid}
        q: deque[int] = deque([start_nid])
        while q and len(visited) < count:
            u = q.popleft()
            visited.append(u)
            for v in sorted(self.adjacency.get(u, ())):
                if v in seen:
                    continue
                vnd = self.nodes.get(v)
                if vnd is None:
                    continue
                if (
                    vnd.is_ascendancy
                    or vnd.is_keystone
                    or vnd.is_jewel_socket
                    or vnd.is_only_image
                    or vnd.is_mastery
                ):
                    continue
                seen.add(v)
                q.append(v)
        return visited

    def safe_removable_nodes(
        self,
        main_alloc: set[int],
        class_start_ids: set[int] | None = None,
    ) -> tuple[list[tuple[int, bool, int]], int]:
        """Return `(safe_nodes[(nid, is_leaf, degree)], articulation_count)` on `G[main_alloc]`."""
        protected = (
            class_start_ids
            if class_start_ids is not None
            else {nid for nid in main_alloc if nid in self.nodes and self.nodes[nid].is_class_start}
        )
        induced: dict[int, set[int]] = {
            u: {v for v in self.adjacency.get(u, ()) if v in main_alloc and v != u}
            for u in main_alloc
        }

        comp_id_by_node: dict[int, int] = {}
        components: list[set[int]] = []
        for u in sorted(main_alloc):
            if u in comp_id_by_node:
                continue
            cid = len(components)
            comp: set[int] = set()
            q: deque[int] = deque([u])
            comp_id_by_node[u] = cid
            while q:
                cur = q.popleft()
                comp.add(cur)
                for nbr in induced[cur]:
                    if nbr not in comp_id_by_node:
                        comp_id_by_node[nbr] = cid
                        q.append(nbr)
            components.append(comp)

        safe: list[tuple[int, bool, int]] = []
        articulation_count = 0

        for nid in sorted(main_alloc):
            if nid in protected:
                continue
            comp = components[comp_id_by_node[nid]]
            deg = len(induced[nid])
            if len(comp) <= 1 or deg <= 1:
                safe.append((nid, True, deg))
                continue

            start_v = next(v for v in comp if v != nid)
            visited: set[int] = {start_v}
            q = deque([start_v])
            while q:
                cur = q.popleft()
                for nbr in induced[cur]:
                    if nbr != nid and nbr not in visited:
                        visited.add(nbr)
                        q.append(nbr)

            if len(visited) == len(comp) - 1:
                safe.append((nid, False, deg))
            else:
                articulation_count += 1

        return safe, articulation_count


_PASSIVE_TREE_CACHE: dict[tuple[Path, int, int], PassiveTree] = {}
_SQLITE_TREE_CACHE: dict[tuple[Path, int, int], PassiveTree] = {}


def load_passive_tree(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> PassiveTree:
    """Load and mtime-cache the canonical `PassiveTree` (auto-discovering latest version)."""
    ver, resolved = resolve_tree_source(tree_path, version=version, tree_root=tree_root)
    st = resolved.stat()
    ck = (resolved, st.st_mtime_ns, st.st_size)
    cached = _PASSIVE_TREE_CACHE.get(ck)
    if cached is not None:
        return cached

    if resolved.suffix.lower() == ".json":
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    elif resolved.suffix.lower() == ".lua":
        raw = parse_lua_table(resolved.read_text(encoding="utf-8"))
    else:
        raise ValueError(f"Unsupported PoB2 tree file format: {resolved}")

    if not isinstance(raw, Mapping):
        raise ValueError(f"Expected mapping root in PoB2 tree file: {resolved}")

    tree = PassiveTree.from_raw_dict(
        raw,
        tree_version=ver,
        source_path=resolved,
        tree_source=f"pob2:TreeData/{ver}",
    )
    _PASSIVE_TREE_CACHE[ck] = tree
    return tree


def try_load_passive_tree(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
    tree_root: Path | None = None,
) -> PassiveTree | None:
    """Load `PassiveTree`, returning `None` if PoB2 TreeData is absent or unreadable."""
    try:
        return load_passive_tree(tree_path, version=version, tree_root=tree_root)
    except (FileNotFoundError, OSError, ValueError):
        return None


def load_passive_tree_from_sqlite(db_path: Path | str | None = None) -> PassiveTree:
    """Reconstruct and mtime-cache a complete `PassiveTree` from bundled `poe2.sqlite`."""
    resolved = (
        Path(db_path).expanduser().resolve()
        if db_path is not None
        else get_gamedata_db_path().resolve()
    )
    if not resolved.is_file():
        raise FileNotFoundError(f"PoE2 gamedata SQLite DB not found: {resolved}")

    st = resolved.stat()
    ck = (resolved, st.st_mtime_ns, st.st_size)
    cached = _SQLITE_TREE_CACHE.get(ck)
    if cached is not None:
        return cached

    conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "passive_nodes" not in tables or "passive_tree_classes" not in tables:
            raise FileNotFoundError(
                f"SQLite DB {resolved} lacks passive_tree_classes / passive_nodes tables"
            )

        meta = {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM meta")}
        tree_ver = meta.get("tree_version") or "unknown"
        tree_src = meta.get("tree_source") or "sqlite:poe2.sqlite"

        cls_rows = conn.execute(
            "SELECT class_index, class_id, name, base_str, base_dex, base_int, "
            "start_node_id, ascendancies_json FROM passive_tree_classes ORDER BY class_index ASC"
        ).fetchall()
        if not cls_rows:
            raise FileNotFoundError(f"SQLite DB {resolved} has empty passive_tree_classes table")

        raw_classes: list[dict[str, Any]] = []
        start_classes: dict[int, list[str]] = defaultdict(list)
        for r in cls_rows:
            if r["start_node_id"] is not None:
                start_classes[int(r["start_node_id"])].append(str(r["name"]))
            raw_classes.append(
                {
                    "integerId": int(r["class_id"]),
                    "name": str(r["name"]),
                    "base_str": int(r["base_str"]),
                    "base_dex": int(r["base_dex"]),
                    "base_int": int(r["base_int"]),
                    "ascendancies": json.loads(str(r["ascendancies_json"] or "[]")),
                }
            )

        node_cols = {
            str(r["name"]) for r in conn.execute("PRAGMA table_info(passive_nodes)").fetchall()
        }
        has_extra = {
            "is_free_allocate",
            "is_multiple_choice",
            "options_json",
        }.issubset(node_cols)
        select_extra = ", is_free_allocate, is_multiple_choice, options_json" if has_extra else ""
        if "is_only_weapon_set" in node_cols:
            select_extra += ", is_only_weapon_set"
        if "string_id" in node_cols:
            select_extra += ", string_id"
        node_rows = conn.execute(
            "SELECT node_id, name, node_type, is_keystone, is_notable, is_ascendancy, "
            "is_jewel_socket, is_class_start, class_name, ascendancy_name, group_id, "
            f"stats_json, flavour_text, connections_json{select_extra} "
            "FROM passive_nodes WHERE node_type != 'ascendancy_override'"
        ).fetchall()
        if not node_rows:
            raise FileNotFoundError(f"SQLite DB {resolved} has empty passive_nodes table")

        raw_nodes: dict[str, dict[str, Any]] = {}
        for r in node_rows:
            nid_str = str(r["node_id"])
            if not nid_str.isdigit():
                continue
            nid_int = int(nid_str)
            ntype = str(r["node_type"])
            is_class_start = bool(r["is_class_start"])
            classes_start = start_classes.get(nid_int, [])
            if is_class_start and not classes_start and r["class_name"]:
                classes_start = [c.strip() for c in str(r["class_name"]).split(",") if c.strip()]
            raw_flavour = r["flavour_text"]
            flavour_list = [str(raw_flavour)] if raw_flavour else []
            opts = (
                json.loads(str(r["options_json"] or "{}"))
                if has_extra and r["options_json"]
                else {}
            )
            raw_nodes[nid_str] = {
                "skill": nid_int,
                "stringId": r["string_id"] if "string_id" in node_cols else None,
                "name": str(r["name"]),
                "group": r["group_id"],
                "isKeystone": bool(r["is_keystone"]),
                "isNotable": bool(r["is_notable"]),
                "isJewelSocket": bool(r["is_jewel_socket"]),
                "isClassStart": is_class_start,
                "classesStart": classes_start,
                "isAscendancyStart": ntype == "ascendancy_start",
                "isMultipleChoice": bool(r["is_multiple_choice"]) if has_extra else False,
                "isMultipleChoiceOption": ntype == "multiple_choice_option",
                "isFreeAllocate": bool(r["is_free_allocate"]) if has_extra else False,
                "isOnlyWeaponSet": "is_only_weapon_set" in node_cols
                and bool(r["is_only_weapon_set"]),
                "ascendancyName": r["ascendancy_name"],
                "stats": json.loads(str(r["stats_json"] or "[]")),
                "flavourText": flavour_list,
                "out": json.loads(str(r["connections_json"] or "[]")),
                "options": opts,
            }
    finally:
        conn.close()

    tree = PassiveTree.from_raw_dict(
        {
            "classes": raw_classes,
            "nodes": raw_nodes,
            "groups": _bundled_groups(resolved) if tree_ver == "1_0" else None,
        },
        tree_version=tree_ver,
        source_path=resolved,
        tree_source=tree_src,
    )
    _SQLITE_TREE_CACHE[ck] = tree
    return tree


def try_load_passive_tree_from_sqlite(db_path: Path | str | None = None) -> PassiveTree | None:
    """Load `PassiveTree` from SQLite gamedata, returning `None` if absent or incompatible."""
    try:
        return load_passive_tree_from_sqlite(db_path)
    except (FileNotFoundError, OSError, ValueError, sqlite3.Error):
        return None


def load_knowledge_passive_tree(
    tree_path: Path | str | None = None,
    *,
    db_path: Path | str | None = None,
) -> PassiveTree:
    """Load newest `PassiveTree` for knowledge/meta queries (preferring 1.0 SQLite on ties).

    When `tree_path` is explicitly provided (e.g. `--diff-from 0_5` or test fixtures),
    always load that exact path. Otherwise, pick the newest tree version between local
    PoB2 `TreeData` and bundled `poe2.sqlite`, preferring bundled SQLite on equal versions
    so official GGG 1.0 `variantEffects` choice options and granted-skill enrichments stay intact.
    """
    if tree_path is not None:
        return load_passive_tree(tree_path)

    sqlite_tree = try_load_passive_tree_from_sqlite(db_path)
    if sqlite_tree is None:
        return load_passive_tree()
    try:
        version = discover_latest_tree_version()
        if _version_sort_key(version) > _version_sort_key(sqlite_tree.tree_version):
            return load_passive_tree(version=version)
    except (OSError, ValueError):
        pass
    return sqlite_tree


__all__ = [
    "AscendancyChoiceView",
    "AscendancyNodeView",
    "LegalAscendancyPath",
    "PassiveTree",
    "TreeAscendancyInfo",
    "TreeClassInfo",
    "TreeNode",
    "discover_latest_tree_version",
    "extract_granted_skill_fields",
    "load_knowledge_passive_tree",
    "load_passive_tree",
    "load_passive_tree_from_sqlite",
    "parse_lua_skill_entries",
    "parse_lua_table",
    "resolve_tree_source",
    "try_load_passive_tree",
    "try_load_passive_tree_from_sqlite",
]
