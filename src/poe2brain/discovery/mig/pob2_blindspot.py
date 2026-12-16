# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2 blind-spot scanner -> `bypasses_pob2_stat_id` edges.

Generic signals from a PoB2 checkout:
1. `Data/ModCache.lua` lines `c["<mod>"]={nil,"<mod>"}` (unparsed) or with a non-empty residual
   string (partially parsed) mean PoB2 does not model that modifier text. A normalized form that
   also parses cleanly elsewhere in the cache counts as modeled.
2. A cached runtime `modLib.parseMod` coverage file (`pob2_parse_coverage.json`, built by
   `run_parse_coverage`) covers new text that `ModCache.lua` has never seen; it overrides (1).
3. Mechanically meaningful stat ids absent from `Data/SkillStatMap.lua`, every `Modules/*.lua`
   and every per-skill `statMap = {...}` block in `Data/Skills/*.lua` are never applied by PoB2.

Without a PoB2 checkout the scanner degrades to no edges and reports `available=False`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from poe2brain._subprocess import windows_no_window_kwargs
from poe2brain.config import Pob2RuntimePaths, get_cache_dir, get_pob2_paths
from poe2brain.discovery.mig.extract_statid import statid_edges
from poe2brain.discovery.mig.extract_text import entity_lines
from poe2brain.discovery.mig.graph import MigEdge

_MODCACHE_RE = re.compile(
    r'^c\["(?P<key>(?:[^"\\]|\\.)*)"\]=\{(?P<body>.*),"(?P<rest>(?:[^"\\]|\\.)*)"\}\s*$'
)
_PARSED_RE = re.compile(r'^c\["(?P<key>(?:[^"\\]|\\.)*)"\]=\{(?P<body>.*),nil\}\s*$')
_NIL_RE = re.compile(r'^c\["(?P<key>(?:[^"\\]|\\.)*)"\]=\{nil,')
_QUOTED_ID_RE = re.compile(r'"([a-z][A-Za-z0-9_%+]*_[A-Za-z0-9_%+]+)"')
_STATMAP_KEY_RE = re.compile(r'\["([A-Za-z0-9_%+\-]+)"\]\s*=')
_NUMBER_RE = re.compile(r"[+-]?\(?\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?\)?")
COVERAGE_FILE = "pob2_parse_coverage.json"
PARSE_LUA = Path(__file__).resolve().parent / "lua" / "parse_coverage.lua"
_STATUS_RANK = {"ok": 0, "partial": 1, "nil": 2, "error": 2}


def normalize_mod(text: str) -> str:
    return " ".join(_NUMBER_RE.sub("#", text.lower()).split())


@dataclass(frozen=True)
class Pob2Blindspots:
    available: bool
    src_dir: str | None
    unparsed_mods: frozenset[str] = frozenset()
    partial_mods: frozenset[str] = frozenset()
    handled_stat_ids: frozenset[str] = frozenset()
    reason: str | None = None
    coverage: dict[str, str] = field(default_factory=dict)
    coverage_source: str | None = None

    def mod_status(self, line: str) -> str | None:
        """`nil` / `partial` when PoB2 does not fully model `line`, else None."""
        norm = normalize_mod(line)
        status = self.coverage.get(norm)
        if status is not None:
            return None if status == "ok" else ("partial" if status == "partial" else "nil")
        if norm in self.unparsed_mods:
            return "nil"
        return "partial" if norm in self.partial_mods else None


def find_pob2_src(explicit: Path | None = None) -> Path | None:
    src = Path(explicit) if explicit is not None else get_pob2_paths().src_dir
    return src if (src / "Data" / "ModCache.lua").is_file() else None


def _balanced_block(text: str, start: int) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


def skill_statmap_keys(text: str) -> set[str]:
    """Stat ids keyed in every per-skill `statMap = { ["stat"] = {...}, ... }` block."""
    keys: set[str] = set()
    for m in re.finditer(r"\bstatMap\s*=\s*\{", text):
        keys.update(_STATMAP_KEY_RE.findall(_balanced_block(text, m.end() - 1)))
    return keys


@lru_cache(maxsize=4)
def _load(src_dir: str, mtime_ns: int) -> Pob2Blindspots:
    _ = mtime_ns
    src = Path(src_dir)
    unparsed: set[str] = set()
    partial: set[str] = set()
    parsed: set[str] = set()
    with (src / "Data" / "ModCache.lua").open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.startswith('c["'):
                continue
            nil = _NIL_RE.match(line)
            if nil:
                unparsed.add(normalize_mod(nil["key"]))
                continue
            m = _MODCACHE_RE.match(line)
            if m and m["rest"].strip():
                partial.add(normalize_mod(m["key"]))
                continue
            ok = _PARSED_RE.match(line)
            if ok:
                parsed.add(normalize_mod(ok["key"]))
    handled: set[str] = set()
    sources = [src / "Data" / "SkillStatMap.lua", *sorted((src / "Modules").glob("*.lua"))]
    for path in sources:
        if path.is_file():
            handled.update(
                _QUOTED_ID_RE.findall(path.read_text(encoding="utf-8", errors="replace"))
            )
        if path.name == "SkillStatMap.lua":
            text = path.read_text(encoding="utf-8", errors="replace")
            handled.update(re.findall(r'\["([A-Za-z0-9_%+]+)"\]', text))
    for path in sorted((src / "Data" / "Skills").glob("*.lua")):
        handled.update(skill_statmap_keys(path.read_text(encoding="utf-8", errors="replace")))
    return Pob2Blindspots(
        True,
        str(src),
        frozenset(unparsed - parsed),
        frozenset(partial - parsed),
        frozenset(handled),
    )


@lru_cache(maxsize=8)
def _fingerprint(src_dir: str, stamp: tuple[int, ...]) -> str:
    _ = stamp
    h = hashlib.sha256()
    for rel in ("Modules/ModParser.lua", "Data/ModCache.lua"):
        path = Path(src_dir) / rel
        h.update(rel.encode())
        h.update(path.read_bytes() if path.is_file() else b"")
    return h.hexdigest()


def checkout_fingerprint(src: Path) -> str:
    """Content fingerprint of the PoB2 parser + ModCache that a parseMod coverage run used."""
    stamp = tuple(
        x
        for rel in ("Modules/ModParser.lua", "Data/ModCache.lua")
        for st in [(src / rel).stat() if (src / rel).is_file() else None]
        for x in ((st.st_mtime_ns, st.st_size) if st else (0, 0))
    )
    return _fingerprint(str(src.resolve()), stamp)


def default_coverage_path() -> Path:
    return get_cache_dir() / COVERAGE_FILE


def load_parse_coverage(path: Path | None = None, fingerprint: str | None = None) -> dict[str, str]:
    """Normalized line -> status from a cached `parseMod` run; a clean parse wins ties.

    With `fingerprint`, coverage produced by a different PoB2 parser/ModCache is rejected.
    """
    path = Path(path) if path is not None else default_coverage_path()
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}  # unreadable or half-written cache: fall back to ModCache
    if not isinstance(doc, dict) or not isinstance(doc.get("lines", {}), dict):
        return {}
    if fingerprint is not None and doc.get("pob2_fingerprint") != fingerprint:
        return {}
    raw = doc.get("lines", {})
    out: dict[str, str] = {}
    for line, status in raw.items():
        norm = normalize_mod(line)
        if norm not in out or _STATUS_RANK.get(status, 2) < _STATUS_RANK.get(out[norm], 2):
            out[norm] = status
    return out


def load_blindspots(
    src_dir: Path | None = None, coverage_path: Path | None = None
) -> Pob2Blindspots:
    src = find_pob2_src(src_dir)
    if src is None:
        return Pob2Blindspots(False, None, reason="pob2_checkout_not_found")
    modcache = src / "Data" / "ModCache.lua"
    base = _load(str(src.resolve()), modcache.stat().st_mtime_ns)
    cov_path = Path(coverage_path) if coverage_path is not None else default_coverage_path()
    coverage = load_parse_coverage(cov_path, checkout_fingerprint(src))
    if not coverage:
        return base
    return Pob2Blindspots(
        base.available,
        base.src_dir,
        base.unparsed_mods,
        base.partial_mods,
        base.handled_stat_ids,
        coverage=coverage,
        coverage_source=str(cov_path),
    )


def sqlite_mod_lines(db_path: Path) -> list[str]:
    """Every live unique implicit/explicit and passive-node stat line in `poe2.sqlite`."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    lines: set[str] = set()
    try:
        for imp, exp in con.execute(
            "SELECT implicits_json, explicits_json FROM uniques WHERE is_live_poe2 = 1"
        ):
            for blob in (imp, exp):
                lines.update(str(x).strip() for x in json.loads(blob or "[]"))
        for (stats,) in con.execute("SELECT stats_json FROM passive_nodes"):
            lines.update(str(x).strip() for x in json.loads(stats or "[]"))
    finally:
        con.close()
    return sorted(ln for ln in lines if ln and "\n" not in ln)


def _lua_runtime(
    src: Path, paths: Pob2RuntimePaths | None = None
) -> tuple[list[str], dict[str, str]]:
    """Command prefix + env for the platform's Lua runtime (LuaJIT binary or Windows DLL host).

    Mirrors `Pob2Bridge`: DLL-only Windows installs run `lua51.dll` through
    `poe2brain.pob.win_luajit`, with the runtime and bin directories on the C module path.
    """
    paths = paths or get_pob2_paths()
    env = os.environ.copy()
    lua_dir = src.parent / "runtime" / "lua"
    env["LUA_PATH"] = f"{lua_dir / '?.lua'};{lua_dir / '?' / 'init.lua'};;"
    if paths.uses_windows_dll_host:
        env["LUA_CPATH"] = f"{paths.runtime_dir}\\?.dll;{paths.bin_dir}\\?.dll;;"
        env["POB2_RUNTIME_DIR"] = str(paths.runtime_dir)
        return [sys.executable, "-m", "poe2brain.pob.win_luajit"], env
    if os.name == "nt":
        env["LUA_CPATH"] = f"{paths.runtime_dir}\\?.dll;{paths.bin_dir}\\?.dll;;"
    else:
        env["LUA_CPATH"] = f"{paths.bin_dir}/?.so;;"
    return [str(paths.luajit_bin)], env


def _luajit_parse(lines: list[str], src: Path) -> list[str]:
    cmd, env = _lua_runtime(src)
    with tempfile.TemporaryDirectory() as td:
        inp, out = Path(td) / "in.txt", Path(td) / "out.tsv"
        inp.write_text("".join(f"{ln}\n" for ln in lines), encoding="utf-8")
        subprocess.run(
            [*cmd, str(PARSE_LUA), str(inp), str(out)],
            cwd=src,
            env=env,
            capture_output=True,
            check=True,
            timeout=600,
            **windows_no_window_kwargs(),
        )
        rows = out.read_text(encoding="utf-8").splitlines()
    return [r.partition("\t")[0] for r in rows]


def run_parse_coverage(
    lines: Iterable[str],
    *,
    src_dir: Path | None = None,
    out_path: Path | None = None,
    parser: Callable[[list[str], Path], list[str]] | None = None,
) -> dict:
    """Run PoB2 `modLib.parseMod` over `lines` and cache the statuses for `load_blindspots`."""
    src = find_pob2_src(src_dir)
    if src is None:
        return {"available": False, "reason": "pob2_checkout_not_found", "path": None}
    todo = sorted({ln for ln in lines if ln.strip()})
    statuses = (parser or _luajit_parse)(todo, src) if todo else []
    if len(statuses) != len(todo):
        raise RuntimeError(f"parseMod returned {len(statuses)} rows for {len(todo)} lines")
    doc = {
        "schema_version": "pob2-parse-coverage/1",
        "pob2_src": str(src),
        "pob2_fingerprint": checkout_fingerprint(src),
        "lines": dict(zip(todo, statuses, strict=True)),
    }
    path = Path(out_path) if out_path is not None else default_coverage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # publish atomically: readers see either the previous cache or the complete new one
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=0)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    counts = {s: statuses.count(s) for s in sorted(set(statuses))}
    return {"available": True, "path": str(path), "lines": len(todo), "counts": counts}


def blindspot_edges(
    snapshot: dict, spots: Pob2Blindspots, mask: Callable[[str], str] | None = None
) -> list[MigEdge]:
    """Lines naming another snapshot entity are skipped (their wording is entity-specific)."""
    if not spots.available:
        return []
    out: list[MigEdge] = []
    for ent in snapshot["entities"]:
        eid = ent["eid"]
        for line in entity_lines(ent):
            if mask is not None and mask(line) != line:
                continue
            status = spots.mod_status(line)
            if status is not None:
                out.append(
                    MigEdge(
                        eid,
                        "q:pob2_unmodeled_mod",
                        "bypasses_pob2_stat_id",
                        "pob2_modcache_nil",
                        (line,),
                        condition=status,
                        confidence=0.9,
                    )
                )
        for sid in ent.get("stat_ids", []):
            if sid not in spots.handled_stat_ids and statid_edges(eid, sid):
                out.append(
                    MigEdge(
                        eid,
                        "q:pob2_unmapped_stat",
                        "bypasses_pob2_stat_id",
                        "pob2_statmap_missing",
                        (sid,),
                        condition="unmapped",
                        confidence=0.7,
                    )
                )
    return out
