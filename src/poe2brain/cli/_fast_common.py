# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import sys
from typing import Any

# Ultra-lean pure-stdlib fast-paths (<45ms wall clock).
# Top-level imports ONLY `os` and `sys`.

_LARGE_PAYLOAD_THRESHOLD_BYTES = 16_384
_DEFAULT_LEAGUE_FALLBACK = "Conquerors of Wraeclast"
_COMPANION_TOOL_COUNT = 15


def _fast_repo_root() -> str:
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    )


def _fast_bundled_data_dir() -> str:
    pkg_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    packaged = os.path.join(pkg_dir, "_data")
    return packaged if os.path.isdir(packaged) else os.path.join(_fast_repo_root(), "data")


def _fast_gamedata_db_path() -> str:
    data_dir = _fast_bundled_data_dir()
    unversioned = os.path.join(data_dir, "poe2.sqlite")
    if os.path.isfile(unversioned):
        return unversioned
    env_patch = os.environ.get("POE2BRAIN_PATCH", "").strip()
    if env_patch:
        exact = os.path.join(data_dir, f"poe2_{env_patch}.sqlite")
        if os.path.isfile(exact):
            return exact
    try:
        names = [
            n
            for n in os.listdir(data_dir)
            if n.startswith("poe2_")
            and n.endswith(".sqlite")
            and os.path.isfile(os.path.join(data_dir, n))
        ]
    except OSError:
        return unversioned
    if not names:
        return unversioned

    def _ver_key(name: str) -> tuple[int, tuple[int, ...], str]:
        mid = name[5:-7]
        parts = mid.split(".")
        if parts and all(p.isdigit() for p in parts):
            return (1, tuple(int(p) for p in parts), name)
        return (0, (), name)

    names.sort(key=_ver_key, reverse=True)
    return os.path.join(data_dir, names[0])


def _fast_patch() -> str:
    override = os.environ.get("POE2BRAIN_PATCH", "").strip()
    if override:
        return override
    db_path = _fast_gamedata_db_path()
    if os.path.isfile(db_path):
        import sqlite3

        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                row = con.execute("SELECT value FROM meta WHERE key = 'patch'").fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
            finally:
                con.close()
        except (sqlite3.Error, OSError):
            pass
    return "unknown"


def _fast_default_league() -> str:
    return os.environ.get("POE2BRAIN_LEAGUE", _DEFAULT_LEAGUE_FALLBACK)


def _fast_cache_dir() -> str:
    override = os.environ.get("POE2BRAIN_CACHE_DIR")
    if override:
        return os.path.realpath(os.path.expanduser(override))
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".cache", "poe2brain"))


def _fast_game_realm() -> str | None:
    if value := os.environ.get("POE2_REALM", "").strip():
        return value.lower()
    path = os.path.join(_fast_cache_dir(), "realm")
    try:
        with open(path, encoding="utf-8") as fh:
            val = fh.read().strip()
        return val if val in ("international", "cn") else None
    except OSError:
        return None


def _fast_impersonation_enabled() -> bool:
    raw = os.environ.get("POE2BRAIN_BROWSER_IMPERSONATION", "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    import importlib.util

    return importlib.util.find_spec("curl_cffi") is not None


def _extract_fast_controls_raw(
    args: list[str],
) -> tuple[bool, bool, list[str], str | None, int | None, list[str]] | None:
    """Zero-import universal output flag extractor. Returns None to fall back to Typer."""
    compact = False
    full = False
    fields_raw: list[str] = []
    json_out: str | None = None
    max_bytes: int | None = None
    cleaned: list[str] = []

    i = 0
    n = len(args)
    while i < n:
        tok = args[i]
        if tok in ("--", "--help", "-h", "--open-browser"):
            return None
        if tok == "--compact":
            compact = True
            i += 1
            continue
        if tok == "--full":
            full = True
            i += 1
            continue
        if tok == "--fields":
            if i + 1 >= n or args[i + 1].startswith("--"):
                return None
            fields_raw.append(args[i + 1])
            i += 2
            continue
        if tok.startswith("--fields="):
            fields_raw.append(tok.split("=", 1)[1])
            i += 1
            continue
        if tok == "--json-out":
            if i + 1 >= n or args[i + 1].startswith("--"):
                return None
            json_out = args[i + 1]
            i += 2
            continue
        if tok.startswith("--json-out="):
            json_out = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--max-bytes":
            if i + 1 >= n or args[i + 1].startswith("--"):
                return None
            try:
                parsed = int(args[i + 1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 2
            continue
        if tok.startswith("--max-bytes="):
            try:
                parsed = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            if parsed <= 0:
                return None
            max_bytes = parsed
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    return compact, full, fields_raw, json_out, max_bytes, cleaned


def _emit_fast_json_raw(
    payload: Any,
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> bool:
    import json

    env_limit = "" if full else os.environ.get("POE2BRAIN_MAX_JSON_BYTES", "").strip()
    needs_guard = bool(
        compact or fields_raw or json_out is not None or max_bytes is not None or env_limit
    )
    if needs_guard:
        from pathlib import Path

        from poe2brain.output_guard import (
            OutputControls,
            parse_fields_spec,
            serialize_json_payload,
        )

        controls = OutputControls(
            compact=compact,
            fields=parse_fields_spec(fields_raw),
            json_out=Path(json_out) if json_out is not None else None,
            max_bytes=max_bytes,
            full=full,
        )
        serialized = serialize_json_payload(payload, controls)
    elif full:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    sys.stdout.write(serialized + "\n")
    sys.stdout.flush()
    if not full and len(serialized.encode("utf-8")) > _LARGE_PAYLOAD_THRESHOLD_BYTES:
        kb = len(serialized.encode("utf-8")) / 1024.0
        sys.stderr.write(
            f"[poe2-hint] JSON output is {kb:.1f} KB — "
            "narrow with --fields, --compact, --json-out <file>, or pass --full to silence.\n"
        )
        sys.stderr.flush()
    return True


def _fast_version_json(
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    from poe2brain import ATTRIBUTION, LICENSE_SPDX, __version__
    from poe2brain.setup.pob4agents import detect_pob4agents

    db_path = _fast_gamedata_db_path()
    db_ready = os.path.isfile(db_path)
    realm = _fast_game_realm()
    pob4agents = detect_pob4agents()
    payload: dict[str, Any] = {
        "version": __version__,
        "attribution": ATTRIBUTION,
        "license": LICENSE_SPDX,
        "patch": _fast_patch(),
        "default_league": None if realm == "cn" else _fast_default_league(),
        "game_realm": realm,
        "cache_dir": _fast_cache_dir(),
        "bundled_data_dir": _fast_bundled_data_dir(),
        "gamedata_db_ready": db_ready,
        "browser_impersonation": _fast_impersonation_enabled(),
        "companion_of": "Path-of-Agents/pob4agents",
        "tool_count": _COMPANION_TOOL_COUNT,
        "pob4agents": pob4agents,
        "dual_stack_ready": bool(db_ready and pob4agents["detected"]),
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
    ):
        return None
    return 0
