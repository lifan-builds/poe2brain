# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

# Ultra-lean pure-stdlib fast-paths (<45ms wall clock!)
# Top-level imports ONLY `os` and `sys` (already loaded by Python startup).
# Zero typer/click/rich/pydantic/httpx/pathlib/re/socket/sqlite3 at import!

_LARGE_PAYLOAD_THRESHOLD_BYTES = 16_384
_DEFAULT_LEAGUE_FALLBACK = "Conquerors of Wraeclast"
_POB2_PINNED_COMMIT_FALLBACK = "732031fad4a21147c6f15c3d18cb553a32c1d537"
_UPDATE_CHECK_TTL_SECONDS: float = 43200.0
_UPDATE_FAILURE_BACKOFF_SECONDS: float = 1800.0
_UPDATE_NOTIFY_SNOOZE_SECONDS: float = 86400.0
_MCP_RELOAD_HINT: str = (
    "Restart or toggle the poe2brain MCP server in your AI client so the updated version loads."
)
_CN_PYPI_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple/"

_LANGUAGE_ALIASES: dict[str, str] = {
    "en": "en",
    "ru": "ru",
    "ko": "ko",
    "ja": "ja",
    "en-us": "en",
    "us": "en",
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "tw": "zh-TW",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hant": "zh-TW",
}


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _fast_repo_root() -> str:
    # __file__ is <repo>/src/poe2brain/cli/__init__.py -> parents[3] is <repo>
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    )


def _fast_bundled_data_dir() -> str:
    pkg_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    packaged = os.path.join(pkg_dir, "_data")
    return packaged if os.path.isdir(packaged) else os.path.join(_fast_repo_root(), "data")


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


def _fast_preferred_lang() -> str:
    env_lang = os.environ.get("POE2BRAIN_LANG", "").strip().lower()
    if env_lang in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[env_lang]
    path = os.path.join(_fast_cache_dir(), "lang")
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read().strip().lower()
        if raw in _LANGUAGE_ALIASES:
            return _LANGUAGE_ALIASES[raw]
    except OSError:
        pass
    if _fast_game_realm() == "cn":
        return "zh-CN"
    return "en"


def _fast_pob2_root_dir() -> str:
    override = os.environ.get("POE2BRAIN_POB2_DIR")
    if override:
        return os.path.realpath(os.path.expanduser(override))
    return os.path.join(_fast_cache_dir(), "pob2")


def _fast_slots_dir() -> str:
    base = os.path.join(_fast_cache_dir(), "pob_slots")
    return os.path.join(base, "cn") if _fast_game_realm() == "cn" else base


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


def _fast_is_valid_slot_name(slot: str) -> bool:
    if not slot:
        return False
    for ch in slot:
        code = ord(ch)
        if code >= 0x80:
            continue
        if ch.isalnum() or ch in "._-":
            continue
        return False
    return True


def _fast_has_cjk(text: str) -> bool:
    return any(0x3400 <= ord(ch) <= 0x9FFF for ch in text)


def _parse_version_tuple_fast(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0, 0, 0)
    nums: list[int] = []
    cur = ""
    for ch in raw:
        if ch.isdigit():
            cur += ch
        elif cur:
            nums.append(int(cur))
            cur = ""
    if cur:
        nums.append(int(cur))
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _read_json_commit_fast_str(path: str) -> str | None:
    if not os.path.isfile(path):
        return None
    import json

    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = str(data.get("pob2_commit") or data.get("commit") or data.get("pob2_ref") or "").strip()
    return raw or None


def _read_commit_marker_fast_str(marker_path: str) -> str | None:
    if not os.path.isfile(marker_path):
        return None
    try:
        with open(marker_path, encoding="utf-8") as fh:
            raw = fh.read().strip()
    except OSError:
        return None
    if not raw:
        return None
    if raw.startswith("{"):
        import json

        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if isinstance(data, dict):
            val = str(
                data.get("pob2_commit") or data.get("commit") or data.get("pob2_ref") or ""
            ).strip()
            return val or None
        return None
    return raw.splitlines()[0].strip() or None


def _read_git_head_fast_str(repo_dir: str) -> str | None:
    git_dir = os.path.join(repo_dir, ".git")
    if os.path.isfile(git_dir):
        try:
            with open(git_dir, encoding="utf-8", errors="ignore") as fh:
                ptr = fh.read().strip()
            if ptr.lower().startswith("gitdir:"):
                git_dir = os.path.realpath(os.path.join(repo_dir, ptr.split(":", 1)[1].strip()))
        except OSError:
            return None
    head_path = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_path):
        return None
    try:
        with open(head_path, encoding="utf-8", errors="ignore") as fh:
            head_raw = fh.read().strip()
    except OSError:
        return None
    if not head_raw:
        return None
    if head_raw.startswith("ref:"):
        ref_name = head_raw.split(":", 1)[1].strip()
        ref_file = os.path.join(git_dir, ref_name)
        if os.path.isfile(ref_file):
            try:
                with open(ref_file, encoding="utf-8", errors="ignore") as fh:
                    sha = fh.read().strip()
                if sha:
                    return sha
            except OSError:
                pass
        packed = os.path.join(git_dir, "packed-refs")
        if os.path.isfile(packed):
            try:
                with open(packed, encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        s = line.strip()
                        if not s or s.startswith("#") or s.startswith("^"):
                            continue
                        parts = s.split()
                        if len(parts) >= 2 and parts[1] == ref_name:
                            return parts[0]
            except OSError:
                pass
        return None
    return head_raw


def _read_pob2_manifest_commit_fast(root_dir: Path | str) -> str | None:
    root_s = os.fspath(root_dir)
    repo_s = os.path.join(root_s, "PathOfBuilding-PoE2")
    for candidate in (
        _read_json_commit_fast_str(os.path.join(root_s, "manifest.json")),
        _read_commit_marker_fast_str(os.path.join(repo_s, ".pob2_commit")),
        _read_commit_marker_fast_str(os.path.join(root_s, ".pob2_commit")),
        _read_json_commit_fast_str(os.path.join(repo_s, "poe2brain_engine_manifest.json")),
        _read_git_head_fast_str(repo_s),
    ):
        if candidate:
            return candidate
    return None


def _fast_impersonation_enabled() -> bool:
    raw = os.environ.get("POE2BRAIN_BROWSER_IMPERSONATION", "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    import importlib.util

    return importlib.util.find_spec("curl_cffi") is not None


def _fast_default_daemon_socket_path_str() -> str:
    override = os.environ.get("POE2BRAIN_POB_SOCKET", "").strip()
    if override:
        return os.path.expanduser(override)
    cache_dir = _fast_cache_dir()
    if os.name == "nt":
        return os.path.join(cache_dir, "pob2_daemon.tcp.json")
    cand = os.path.join(cache_dir, "pob2_daemon.sock")
    if len(cand.encode("utf-8")) > 96 and os.path.isdir("/tmp"):
        import hashlib

        tag = hashlib.sha256(cache_dir.encode("utf-8")).hexdigest()[:12]
        return f"/tmp/p2b-{tag}.sock"
    return cand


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


def _fast_clean_patch(raw: Any) -> str | None:
    """Return clean numeric PoE2 patch string (ignoring sentinels like 'latest')."""
    s = str(raw or "").strip()
    if s[:1] in {"v", "V"} and len(s) > 1 and s[1].isdigit():
        s = s[1:]
    if not s or "." not in s:
        return None
    parts = s.split(".")
    return s if all(p.isdigit() for p in parts) else None


def _fast_local_pob2_tree_version() -> str | None:
    pob2_dir = os.environ.get("POE2BRAIN_POB2_DIR", "").strip()
    root = os.path.expanduser(pob2_dir) if pob2_dir else os.path.join(_fast_cache_dir(), "pob2")
    tree_root = os.path.join(root, "PathOfBuilding-PoE2", "src", "TreeData")
    if not os.path.isdir(tree_root):
        return None
    try:
        entries = os.listdir(tree_root)
    except OSError:
        return None
    best_key: tuple[int, ...] | None = None
    best_name: str | None = None
    for name in entries:
        parts = name.split("_")
        if len(parts) < 2 or not all(p.isdigit() for p in parts):
            continue
        sub = os.path.join(tree_root, name)
        if not (
            os.path.isfile(os.path.join(sub, "tree.json"))
            or os.path.isfile(os.path.join(sub, "tree.lua"))
        ):
            continue
        key = tuple(int(p) for p in parts)
        if best_key is None or key > best_key:
            best_key = key
            best_name = name
    return best_name


def _fast_upgrade_command(realm: str | None) -> str:
    root = _fast_repo_root()
    if os.path.exists(os.path.join(root, ".git")):
        kind = "git"
    elif os.path.isfile(os.path.join(root, "pyproject.toml")):
        kind = "archive"
    else:
        kind = "package"
    if kind == "package":
        if realm == "cn":
            return f"uvx --index-url {_CN_PYPI_INDEX_URL} --refresh poe2brain@latest status"
        return "uvx --refresh poe2brain@latest status"
    root_str = root.replace("\\", "/")
    cn_flag = " --cn" if realm == "cn" else ""
    return f'uv --directory "{root_str}" run poe2 update{cn_flag}'


def _fast_attach_runtime_notices(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Attach runtime notices via pure stdlib, or return None if patch/update notice needs Typer."""
    from poe2brain import __version__

    local_patch = _fast_patch()
    override = _fast_clean_patch(os.environ.get("POE2BRAIN_LIVE_PATCH"))
    cached_live: str | None = None

    cache_path = os.path.join(_fast_cache_dir(), "update_check.json")
    if os.path.isfile(cache_path):
        import json

        try:
            with open(cache_path, encoding="utf-8") as fh:
                cached = json.load(fh)
        except (OSError, ValueError):
            cached = {}
        if isinstance(cached, dict):
            cached_live = _fast_clean_patch(cached.get("live_poe2_patch")) or _fast_clean_patch(
                cached.get("latest_poe2_patch")
            )
            auto_to = str(cached.get("auto_updated_to") or "").strip()
            if auto_to and _parse_version_tuple_fast(auto_to) > _parse_version_tuple_fast(
                __version__
            ):
                return None

    live = override or cached_live
    if live and _parse_version_tuple_fast(live) > _parse_version_tuple_fast(local_patch):
        return None

    notices: list[dict[str, Any]] = []
    realm = _fast_game_realm()
    if realm is None:
        notices.append(
            {
                "code": "game_realm_unset",
                "message": (
                    "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                    "国际服 (international), then call poe2_init "
                    "(or `poe2 init <cn|international>`)."
                ),
                "action": "poe2_init",
            }
        )
    effective_patch = live or local_patch
    loaded_tree = _fast_local_pob2_tree_version()
    if (
        loaded_tree
        and effective_patch
        and _parse_version_tuple_fast(effective_patch)[:2]
        > _parse_version_tuple_fast(loaded_tree.replace("_", "."))[:2]
    ):
        upgrade_cmd = _fast_upgrade_command(realm)
        notices.append(
            {
                "code": "pob2_tree_lag",
                "message": (
                    f"Local PoB2 engine tree ({loaded_tree}) lags behind PoE2 {effective_patch}; "
                    "poe2brain's built-in Lua 1.0 overlay is active — run "
                    f"`{upgrade_cmd}` (or `poe2 bootstrap pob2 --force`) to sync "
                    "native TreeData/1_0."
                ),
                "loaded_tree_version": loaded_tree,
                "live_patch": effective_patch,
                "upgrade_command": upgrade_cmd,
            }
        )
    if not notices:
        return payload
    return {**payload, "_runtime_notices": notices}


def _build_block_summary(
    *,
    blocked_groups: list[str],
    eval_dicts: list[dict[str, Any]],
    unblocked_eval_dicts: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    primary = eval_dicts[0] if eval_dicts else {}
    blocked_p = float(primary.get("hit_probability") or 0.0)
    # Keep the original probabilities for the ratio. Round only the outgoing rows.
    for row in eval_dicts:
        row["hit_probability"] = round(row["hit_probability"], 6)
    if not blocked_groups or not unblocked_eval_dicts:
        return {
            "blocked_groups": list(blocked_groups),
            "blocked_weight": 0,
            "unblocked_hit_probability": round(blocked_p, 6),
            "blocked_hit_probability": round(blocked_p, 6),
            "probability_gain_pct": 0.0,
        }
    primary_lid = primary.get("lever_id")
    base_ev = next(
        (e for e in unblocked_eval_dicts if e.get("lever_id") == primary_lid),
        unblocked_eval_dicts[0],
    )
    unblocked_p = float(base_ev.get("hit_probability") or 0.0)
    unblocked_w = int(base_ev.get("eligible_pool_weight") or 0)
    blocked_w = int(primary.get("eligible_pool_weight") or 0)
    removed_w = max(0, unblocked_w - blocked_w) if eval_dicts else 0
    gain_pct = (
        round(((blocked_p - unblocked_p) / unblocked_p) * 100.0, 2) if unblocked_p > 0.0 else 0.0
    )
    return {
        "blocked_groups": list(blocked_groups),
        "blocked_weight": removed_w,
        "unblocked_hit_probability": round(unblocked_p, 6),
        "blocked_hit_probability": round(blocked_p, 6),
        "probability_gain_pct": gain_pct,
    }


def _emit_fast_json_raw(
    payload: Any,
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
    include_runtime_notices: bool = True,
) -> bool:
    import json

    if include_runtime_notices and isinstance(payload, dict):
        attached = _fast_attach_runtime_notices(payload)
        if attached is None:
            return False
        payload = attached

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
    else:
        # Clipboard item exports keep their byte-for-byte pretty JSON format.
        if full or (isinstance(payload, dict) and "pob_item_text" in payload):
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


def _emit_fast_error_raw(
    *,
    error_code: str,
    error_type: str,
    message: str,
    hint: str,
    json_output: bool,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int:
    if json_output:
        payload = {
            "ok": False,
            "error": message,
            "error_type": error_type,
            "error_code": error_code,
            "hint": hint,
        }
        _emit_fast_json_raw(
            payload,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
            include_runtime_notices=False,
        )
    else:
        sys.stderr.write(f"Error ({error_type}): {message}\n")
        if hint:
            sys.stderr.write(f"Hint: {hint}\n")
        sys.stderr.flush()
    return 1


def _fast_build_update_status_dict() -> dict[str, Any] | None:
    import json
    import time

    from poe2brain import __version__

    realm = _fast_game_realm()
    patch = _fast_patch()
    now_ts = time.time()
    cache_path = os.path.join(_fast_cache_dir(), "update_check.json")
    cached: dict[str, Any] = {}
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                cached = raw
        except (OSError, ValueError):
            cached = {}

    checked_ts = float(cached.get("checked_ts") or 0.0)
    failed_ts = float(cached.get("failed_ts") or 0.0)
    cached_latest = str(cached.get("latest_version") or "").strip()
    cached_for_ver = str(cached.get("checked_for_version") or "").strip()
    cache_stale_for_upgrade = bool(
        cached_latest
        and _parse_version_tuple_fast(cached_latest) < _parse_version_tuple_fast(__version__)
        and cached_for_ver != __version__
    )
    cache_fresh = (
        checked_ts > 0
        and (now_ts - checked_ts) < _UPDATE_CHECK_TTL_SECONDS
        and not cache_stale_for_upgrade
    )
    in_backoff = failed_ts > 0 and (now_ts - failed_ts) < _UPDATE_FAILURE_BACKOFF_SECONDS
    checks_disabled = (
        _truthy_env("POE2BRAIN_NO_UPDATE_CHECK")
        or _truthy_env("NO_UPDATE_NOTIFIER")
        or _truthy_env("CI")
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )
    if not (checks_disabled or cache_fresh or in_backoff):
        return None

    root = _fast_repo_root()
    if os.path.exists(os.path.join(root, ".git")):
        kind = "git"
    elif os.path.isfile(os.path.join(root, "pyproject.toml")):
        kind = "archive"
    else:
        kind = "package"

    if kind == "package":
        if realm == "cn":
            upgrade_cmd = f"uvx --index-url {_CN_PYPI_INDEX_URL} --refresh poe2brain@latest status"
        else:
            upgrade_cmd = "uvx --refresh poe2brain@latest status"
    else:
        root_str = root.replace("\\", "/")
        cn_flag = " --cn" if realm == "cn" else ""
        upgrade_cmd = f'uv --directory "{root_str}" run poe2 update{cn_flag}'

    latest_ver = str(cached.get("latest_version") or "").strip() or None
    latest_patch = _fast_clean_patch(cached.get("latest_poe2_patch"))
    override_patch = _fast_clean_patch(os.environ.get("POE2BRAIN_LIVE_PATCH"))
    live_patch = (
        override_patch or _fast_clean_patch(cached.get("live_poe2_patch")) or latest_patch
    )
    checked_at = str(cached.get("checked_at") or "").strip() or None

    update_available = bool(
        latest_ver
        and _parse_version_tuple_fast(latest_ver) > _parse_version_tuple_fast(__version__)
    )
    remote_patch = live_patch or latest_patch
    patch_outdated = bool(
        remote_patch
        and _parse_version_tuple_fast(remote_patch) > _parse_version_tuple_fast(patch)
    )

    last_notified_ver = str(cached.get("last_notified_version") or "").strip()
    last_notified_ts = float(cached.get("last_notified_ts") or 0.0)
    if patch_outdated:
        should_notify = True
    elif update_available and latest_ver:
        should_notify = (
            last_notified_ver != latest_ver
            or (now_ts - last_notified_ts) >= _UPDATE_NOTIFY_SNOOZE_SECONDS
        )
    else:
        should_notify = False

    auto_updated_raw = str(cached.get("auto_updated_to") or "").strip() or None
    auto_updated_to = (
        auto_updated_raw
        if auto_updated_raw
        and _parse_version_tuple_fast(auto_updated_raw) > _parse_version_tuple_fast(__version__)
        else None
    )
    synced_setup_version = str(cached.get("synced_setup_version") or "").strip() or None

    auto_disabled = (
        checks_disabled
        or _truthy_env("POE2BRAIN_NO_AUTO_UPDATE")
        or _truthy_env("DISABLE_AUTOUPDATER")
    )
    if auto_disabled or kind == "git":
        auto_update_enabled = False
    elif kind == "archive":
        auto_update_enabled = os.path.isdir(root) and os.access(root, os.W_OK)
    else:
        return None

    return {
        "checked_at": checked_at,
        "latest_version": latest_ver,
        "latest_poe2_patch": latest_patch,
        "live_poe2_patch": live_patch,
        "update_available": update_available,
        "patch_outdated": patch_outdated,
        "should_notify": should_notify,
        "install_kind": kind,
        "upgrade_command": upgrade_cmd,
        "mcp_reload_hint": _MCP_RELOAD_HINT,
        "auto_update_enabled": auto_update_enabled,
        "auto_updated_to": auto_updated_to,
        "synced_setup_version": synced_setup_version,
    }


def _fast_version_json(
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    from poe2brain import ATTRIBUTION, LICENSE_SPDX, __version__

    update_dict = _fast_build_update_status_dict()
    if update_dict is None:
        return None

    pob2_root = _fast_pob2_root_dir()
    bin_dir = os.path.join(pob2_root, "bin")
    repo_dir = os.path.join(pob2_root, "PathOfBuilding-PoE2")
    src_dir = os.path.join(repo_dir, "src")
    runtime_dir = os.path.join(repo_dir, "runtime")
    luajit_bin = os.path.join(bin_dir, "luajit.exe" if os.name == "nt" else "luajit")
    luautf8_lib = os.path.join(bin_dir, "lua-utf8.dll" if os.name == "nt" else "lua-utf8.so")
    win_lua_dll = os.path.join(runtime_dir, "lua51.dll")
    win_luautf8_dll = os.path.join(runtime_dir, "lua-utf8.dll")

    pob_files_ok = os.path.isfile(os.path.join(src_dir, "HeadlessWrapper.lua")) and os.path.isfile(
        os.path.join(runtime_dir, "lua", "dkjson.lua")
    )
    if not pob_files_ok:
        pob_ready = False
    elif os.name == "nt":
        pob_ready = (os.path.isfile(luajit_bin) and os.path.isfile(luautf8_lib)) or (
            os.path.isfile(win_lua_dll) and os.path.isfile(win_luautf8_dll)
        )
    else:
        pob_ready = (
            os.path.isfile(luajit_bin)
            and os.access(luajit_bin, os.X_OK)
            and os.path.isfile(luautf8_lib)
        )

    db_path = _fast_gamedata_db_path()
    realm = _fast_game_realm()
    actual_commit = _read_pob2_manifest_commit_fast(pob2_root)
    expected_ref = (
        os.environ.get("POE2BRAIN_POB2_REF", _POB2_PINNED_COMMIT_FALLBACK).strip()
        or _POB2_PINNED_COMMIT_FALLBACK
    )
    matches_pinned: bool | None = None
    if actual_commit:
        act_low = actual_commit.lower()
        exp_low = expected_ref.lower()
        matches_pinned = act_low.startswith(exp_low) or exp_low.startswith(act_low)

    tree_ver = _fast_local_pob2_tree_version()
    tree_native_1_0 = bool(
        tree_ver and _parse_version_tuple_fast(tree_ver.replace("_", "."))[:2] >= (1, 0)
    )
    payload: dict[str, Any] = {
        "version": __version__,
        "attribution": ATTRIBUTION,
        "license": LICENSE_SPDX,
        "patch": _fast_patch(),
        "default_league": None if realm == "cn" else _fast_default_league(),
        "game_realm": realm,
        "cache_dir": _fast_cache_dir(),
        "bundled_data_dir": _fast_bundled_data_dir(),
        "gamedata_db_ready": os.path.isfile(db_path),
        "pob2_runtime_ready": pob_ready,
        "pob2_luajit_path": (
            luajit_bin
            if os.path.isfile(luajit_bin)
            else (win_lua_dll if os.path.isfile(win_lua_dll) else None)
        ),
        "pob2_src_dir": src_dir if os.path.isdir(src_dir) else None,
        "pob2_commit": actual_commit,
        "pob2_commit_matches_pinned": matches_pinned,
        "pob2_tree_version": tree_ver,
        "pob2_tree_native_1_0": tree_native_1_0,
        "browser_impersonation": _fast_impersonation_enabled(),
        "update": update_dict,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=False,
    ):
        return None
    return 0

