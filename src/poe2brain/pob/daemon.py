# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import atexit
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from poe2brain.config import get_cache_dir
from poe2brain.pob.bridge import (
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_SUMMARY_CACHE_ENTRIES,
    MAX_UNDO_HISTORY,
    Pob2Bridge,
    Pob2BridgeError,
    SlotHistoryStore,
    SlotSummaryCache,
)

POB_AUTO_DAEMON_ENV_VAR: str = "POE2BRAIN_POB_AUTO_DAEMON"
DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS: float = 300.0

_READ_ONLY_RPC_METHODS: frozenset[str] = frozenset(
    {
        "ping",
        "list_slots",
        "get_build_summary",
        "export_build_xml",
        "export_build_code",
        "export_ggg_build",
        "list_classes",
        "search_nodes",
        "list_valid_supports",
        "calc_breakdown",
        "diff_item",
        "diff_items_batch",
        "diff_passive_nodes",
        "rank_passive_notables",
        "rank_anoint_candidates",
        "probe_spirit_impacts",
        "slot_resistance_floors",
        "slot_stat_weights",
        "rank_radius_jewel_sockets",
        "search_passive_tree",
        "measure_budget_combination",
        "validate_config_keys",
        "get_weapon_set_cap",
        "snapshot_all_slots",
        "switch_slot",
        "simulate_what_if_fast",
        "ablate_slots_batch",
        "dewater_export_snapshot",
        "dewater_export_pair",
        "eval_xml_snapshots_batch",
    }
)


def default_daemon_socket_path() -> Path:
    cache_dir = get_cache_dir()
    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        return cache_dir / "pob2_daemon.tcp.json"
    cand = cache_dir / "pob2_daemon.sock"
    # macOS caps AF_UNIX paths at 104 bytes; fall back to a deterministic /tmp path when long.
    if len(str(cand).encode("utf-8")) > 96 and Path("/tmp").is_dir():
        tag = hashlib.sha256(str(cache_dir).encode("utf-8")).hexdigest()[:12]
        return Path("/tmp") / f"p2b-{tag}.sock"
    return cand


def default_daemon_pid_path(socket_path: Path | None = None) -> Path:
    sock = socket_path or default_daemon_socket_path()
    return sock.with_suffix(".pid")


def _pid_is_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def is_daemon_alive(socket_path: Path | None = None, *, timeout: float = 0.25) -> bool:
    sock_path = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    if not sock_path.exists():
        return False
    use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
    try:
        if use_tcp:
            meta = json.loads(sock_path.read_text(encoding="utf-8"))
            host = str(meta.get("host") or "127.0.0.1")
            port = int(meta["port"])
            with socket.create_connection((host, port), timeout=timeout):
                return True
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(sock_path))
            return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def daemon_status(socket_path: Path | None = None) -> dict[str, Any]:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    pid_path = default_daemon_pid_path(sock)
    pid: int | None = None
    if pid_path.is_file():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None
    running = is_daemon_alive(sock)
    return {
        "running": running,
        "socket_path": str(sock),
        "pid": pid,
        "pid_alive": _pid_is_alive(pid),
    }


def ensure_background_daemon(
    socket_path: Path | None = None,
    *,
    idle_timeout_seconds: float = DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS,
    wait_seconds: float = 5.0,
) -> Path | None:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    if is_daemon_alive(sock):
        return sock
    sock.parent.mkdir(parents=True, exist_ok=True)
    pid_path = default_daemon_pid_path(sock)
    cmd = [
        sys.executable,
        "-m",
        "poe2brain.pob.daemon",
        "--socket",
        str(sock),
        "--pid-file",
        str(pid_path),
        "--idle-timeout",
        str(idle_timeout_seconds),
    ]
    env = os.environ.copy()
    env.pop("POE2BRAIN_POB_SOCKET", None)
    env[POB_AUTO_DAEMON_ENV_VAR] = "0"
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        return None
    deadline = time.monotonic() + max(0.5, wait_seconds)
    while time.monotonic() < deadline:
        if is_daemon_alive(sock):
            return sock
        time.sleep(0.015)
    return sock if is_daemon_alive(sock) else None


def stop_background_daemon(socket_path: Path | None = None) -> dict[str, Any]:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    pid_path = default_daemon_pid_path(sock)
    st = daemon_status(sock)
    pid = st["pid"]
    stopped = False
    if pid is not None and _pid_is_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and _pid_is_alive(pid):
                time.sleep(0.05)
            stopped = not _pid_is_alive(pid)
        except OSError:
            stopped = False
    if not is_daemon_alive(sock):
        sock.unlink(missing_ok=True)
        pid_path.unlink(missing_ok=True)
    return {
        "stopped": stopped or (not is_daemon_alive(sock)),
        "was_running": st["running"],
        "pid": pid,
        "socket_path": str(sock),
    }


def _daemon_coerce_str_list(val: Any, *, split_delimiters: bool = False) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        parts = [p.strip() for p in val.split(",")] if split_delimiters else [val.strip()]
    else:
        parts = []
        for item in val:
            s = str(item).strip()
            if split_delimiters:
                parts.extend(p.strip() for p in s.split(","))
            else:
                parts.append(s)
    cleaned = [p for p in parts if p]
    return list(dict.fromkeys(cleaned)) if split_delimiters else cleaned


def _daemon_parse_config_kv_pairs(pairs: Any) -> dict[str, Any]:
    if pairs is None:
        return {}
    if isinstance(pairs, Mapping):
        return {str(k): v for k, v in pairs.items()}
    items = [pairs] if isinstance(pairs, str) else list(pairs)
    out: dict[str, Any] = {}
    for pair in items:
        if "=" not in pair:
            raise ValueError(f"Expected key=value config override, got {pair!r}")
        k, raw_v = pair.split("=", 1)
        low_v = raw_v.strip().lower()
        if low_v == "true":
            out[k.strip()] = True
        elif low_v == "false":
            out[k.strip()] = False
        else:
            try:
                out[k.strip()] = int(raw_v.strip()) if "." not in raw_v else float(raw_v.strip())
            except ValueError:
                out[k.strip()] = raw_v.strip()
    return out


def _daemon_normalize_pob_objective(objective: str) -> str:
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "FullDPS"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "TotalEHP"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


def _daemon_normalize_item_text(raw_text: str) -> str:
    from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

    cn_norm = normalize_cn_item_text(raw_text)
    stripped = cn_norm.strip().replace("\r\n", "\n")
    if not stripped:
        raise ValueError("Item text cannot be empty.")
    if "\n--------\n" in stripped or stripped.startswith("Item Class:"):
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        return parsed_item_to_pob2_text(parse_clipboard_item(stripped))
    return stripped


def _daemon_resolve_equip_items(
    equip_items: Any = None,
    *,
    equip_slot: str | None = None,
    item_file: str | None = None,
    item_text: str | None = None,
) -> dict[str, str]:
    resolved: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved[str(eq_s)] = _daemon_normalize_item_text(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved[eq_s.strip()] = _daemon_normalize_item_text(rhs_str.replace("\\n", "\n"))
    if equip_slot:
        raw_single: str | None = None
        if item_file is not None:
            p = Path(item_file).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Item file not found: {p}")
            raw_single = p.read_text(encoding="utf-8")
        elif item_text is not None and item_text.strip():
            raw_single = item_text
        if not raw_single:
            raise ValueError(
                "Pass --item-file <path> or --item-text <text> when --equip-slot is provided."
            )
        resolved[equip_slot.strip()] = _daemon_normalize_item_text(raw_single)
    elif item_file is not None or (item_text is not None and item_text.strip()):
        raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")
    return resolved


def _daemon_decode_pob2_xml(code_or_xml: str) -> str:
    """Zero-dep PoB2 XML / URL-safe base64 zlib share-code decoder (avoids importing `ninja`)."""
    import base64
    import zlib

    trimmed = code_or_xml.strip()
    if not trimmed:
        raise ValueError("Empty PoB2 build input")
    if trimmed.startswith("<") or "<PathOfBuilding" in trimmed[:500]:
        return trimmed
    compact = "".join(trimmed.split())
    padded = compact + "=" * ((4 - len(compact) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode(padded)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid base64 PoB2 share code: {exc}") from exc
    try:
        xml_bytes = zlib.decompress(compressed, zlib.MAX_WBITS | 32)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(compressed, -zlib.MAX_WBITS)
        except zlib.error as exc:
            raise ValueError(f"Invalid zlib/gzip stream in PoB2 share code: {exc}") from exc
    return xml_bytes.decode("utf-8")


def _daemon_format_error(exc: Exception) -> dict[str, Any]:
    from poe2brain.output_guard import classify_error_code

    err_type = type(exc).__name__
    msg = str(exc)
    if isinstance(exc, Pob2BridgeError):
        hint = (
            "Check build share code or item base name (avoid PoE1 or 0.1 'Expert ' bases) "
            "or run './scripts/bootstrap_pob2.sh' if the PoB2 runtime is missing."
        )
    elif isinstance(exc, LookupError) and not isinstance(exc, KeyError):
        msg_low = msg.lower()
        hint = (
            "Use 'poe2 ninja search' / poe2_ninja_search() or "
            "'poe2 ninja snapshots' / poe2_ninja_snapshots() to verify account tag "
            "(Account-1234), character name, and overview snapshot."
            if ("poe.ninja" in msg_low or "overview" in msg_low)
            else (
                "Run 'poe2 wiki ascendancy' / poe2_inspect_ascendancy() with no arguments to list "
                "all playable PoE2 classes and Ascendancies."
            )
        )
    else:
        hint = "Verify input parameters against 'poe2 wiki' or SKILL.md."
    return {
        "ok": False,
        "error": msg,
        "error_type": err_type,
        "error_code": classify_error_code(exc, error_type=err_type, message=msg),
        "hint": hint,
    }


class _DaemonBridgeProxy(Pob2Bridge):
    """In-daemon Pob2Bridge facade routing calls through daemon's cache and undo history."""

    def __init__(self, daemon: Pob2SocketDaemon) -> None:
        self._daemon = daemon

    @property
    def state_epoch(self) -> int:
        return self._daemon._bridge.state_epoch

    @property
    def socket_path(self) -> Path | None:
        return None

    @property
    def is_running(self) -> bool:
        return self._daemon._bridge.is_running

    @property
    def request_timeout(self) -> float:
        return self._daemon._bridge.request_timeout

    def __getattr__(self, name: str) -> Any:
        return getattr(self._daemon._bridge, name)

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
        retry_on_crash: bool = True,
    ) -> Any:
        _ = retry_on_crash
        return self._daemon._call_bridge_with_cache(
            method, dict(params) if params is not None else {}, timeout=timeout
        )

    def ping(self) -> dict[str, Any]:
        res = self.call("ping")
        return dict(res) if isinstance(res, Mapping) else {"ok": False}

    def call_batch(self, calls: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        payload_calls = [
            {"method": str(c["method"]), "params": dict(c.get("params") or {})} for c in calls
        ]
        res = self.call("call_batch", {"calls": payload_calls})
        if isinstance(res, Mapping) and isinstance(res.get("results"), list):
            return list(res["results"])
        return []

    def push_undo_snapshot(self, slot: str = "main", *, xml: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"slot": slot}
        if xml is not None:
            params["xml"] = xml
        return self._daemon._handle_history_push(params)

    def undo_slot(self, slot: str = "main") -> dict[str, Any]:
        return self._daemon._handle_history_undo({"slot": slot})

    def redo_slot(self, slot: str = "main") -> dict[str, Any]:
        return self._daemon._handle_history_redo({"slot": slot})

    def history_status(self, slot: str = "main") -> dict[str, Any]:
        return {"slot": slot, **self._daemon._history.status(slot)}

    def clear_slot_history(self, slot: str) -> None:
        self._daemon._history.clear_slot(slot)

    def close(self) -> None:
        return None

    def __del__(self) -> None:
        return None


class _DaemonBuildService:
    """Warm in-daemon BuildService facade reused across `cli_pob_exec` RPC calls."""

    def __init__(self, bridge: _DaemonBridgeProxy) -> None:
        self.bridge = bridge
        self._full_svc: Any = None
        self._scoped_dewatered_stats: dict[str, Any] | None = None

    def _full(self) -> Any:
        if self._full_svc is None:
            from poe2brain.pob.service import BuildService

            self._full_svc = BuildService(bridge=self.bridge, owns_bridge=False)
        return self._full_svc

    def close(self) -> None:
        if self._full_svc is not None:
            try:
                self._full_svc.close()
            except (OSError, RuntimeError):
                pass
            self._full_svc = None

    def get_stats(self, slot: str = "main") -> Any:
        from poe2brain.pob.stats import _to_build_stats

        summary = self.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
        return _to_build_stats(
            summary.get("stats") or {},
            character=summary.get("character"),
            skills=summary.get("skills"),
            tree=summary.get("tree"),
            config=summary.get("config"),
            items=summary.get("items"),
        )

    def inspect_build(
        self, slot: str = "main", *, include_item_raw: bool = False
    ) -> dict[str, Any]:
        from poe2brain.pob.stats import _to_build_stats

        raw = self.bridge.call(
            "get_build_summary",
            {"slot": slot, "includeItemRaw": include_item_raw},
        )
        typed_stats = _to_build_stats(
            raw.get("stats") or {},
            character=raw.get("character"),
            skills=raw.get("skills"),
            tree=raw.get("tree"),
            config=raw.get("config"),
            items=raw.get("items"),
        )
        return {
            "slot": raw.get("slot", slot),
            "rev": raw.get("rev", 1),
            "character": raw.get("character") or {},
            "stats": typed_stats,
            "raw_pob_stats": raw.get("stats") or {},
            "skills": raw.get("skills") or {},
            "tree": raw.get("tree") or {},
            "items": raw.get("items") or [],
            "config": raw.get("config") or {},
        }

    def export_build(
        self,
        slot: str = "main",
        *,
        fmt: str = "code",
        name: str | None = None,
        author: str | None = None,
    ) -> str:
        if fmt == "xml":
            return str(self.bridge.call("export_build_xml", {"slot": slot})["xml"])
        if fmt == "code":
            return str(self.bridge.call("export_build_code", {"slot": slot})["code"])
        return str(self._full().export_build(slot=slot, fmt=fmt, name=name, author=author))

    def diff_item(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.upgrades import diff_item as _diff_item

        return _diff_item(self, *args, **kwargs)

    def explain_calc(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import explain_calc as _explain_calc

        return _explain_calc(self, *args, **kwargs)

    def optimize_rune_sockets(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import optimize_rune_sockets as _opt_runes

        return _opt_runes(self, *args, **kwargs)

    def rank_radius_jewels(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_radius_jewels as _rank_rj

        return _rank_rj(self, *args, **kwargs)

    def rank_passive_upgrades(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_passive_upgrades as _rank_nodes

        return _rank_nodes(self, *args, **kwargs)

    def search_passive_tree(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import search_passive_tree as _search_tree

        return _search_tree(self, *args, **kwargs)

    def diff_passive_nodes(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import diff_passive_nodes as _diff_nodes

        return _diff_nodes(self, *args, **kwargs)

    def optimize_spirit(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations as _opt_spirit

        return _opt_spirit(self, *args, **kwargs)

    def ablate_build(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.ablate import ablate_build as _ablate

        return _ablate(self, *args, **kwargs)

    def what_if(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import what_if as _what_if

        return _what_if(self, *args, **kwargs)

    def _verify_expectation(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import verify_expectation as _verify

        return _verify(self, *args, **kwargs)

    def _undo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = self.bridge.undo_slot(slot)
        return {
            "slot": slot,
            "action": "undo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }

    def _redo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = self.bridge.redo_slot(slot)
        return {
            "slot": slot,
            "action": "redo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }

    def __getattr__(self, name: str) -> Any:
        return getattr(self._full(), name)


class Pob2SocketDaemon:
    """Thread-safe local JSON-RPC proxy sharing one warm LuaJIT Pob2Bridge.

    Uses AF_UNIX on POSIX and token-authenticated 127.0.0.1 TCP loopback
    (descriptor written to `socket_path`) on Windows.
    """

    def __init__(
        self,
        *,
        socket_path: Path | str | None = None,
        pob2_dir: Path | None = None,
        auto_bootstrap: bool = True,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        lazy: bool = True,
        idle_shutdown_seconds: float | None = None,
    ) -> None:
        self._owns_temp_dir = socket_path is None
        if socket_path is None:
            base_tmp = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
            tmp_dir = Path(tempfile.mkdtemp(prefix="p2b_", dir=base_tmp))
            self._temp_dir: Path | None = tmp_dir
            self.socket_path = tmp_dir / ("pob.tcp.json" if os.name == "nt" else "pob.sock")
        else:
            self._temp_dir = None
            self.socket_path = Path(socket_path)

        self._use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
        self._auth_token: str | None = None
        self._socket_identity: tuple[int, int] | None = None

        self._bridge = Pob2Bridge(
            pob2_dir=pob2_dir,
            auto_bootstrap=auto_bootstrap,
            request_timeout=request_timeout,
            use_daemon=False,
        )
        self._lazy = lazy
        self._idle_shutdown_seconds = idle_shutdown_seconds
        self._last_activity_ts = time.monotonic()
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_threads: set[threading.Thread] = set()
        self._clients_lock = threading.Lock()
        self._exec_lock = threading.RLock()
        self._history = SlotHistoryStore(max_depth=MAX_UNDO_HISTORY)
        self._summary_cache = SlotSummaryCache(maxsize=MAX_SUMMARY_CACHE_ENTRIES)
        self._disk_tag_cache: dict[str, tuple[int, int, int, str]] = {}
        self._cli_svc: _DaemonBuildService | None = None
        _LIVE_DAEMONS.add(self)

    @property
    def bridge(self) -> Pob2Bridge:
        return self._bridge

    @property
    def is_running(self) -> bool:
        return self._server_sock is not None and not self._stop_event.is_set()

    def _publish_tcp_descriptor(self, port: int, token: str) -> None:
        fd, tmp_name = tempfile.mkstemp(dir=self.socket_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.chmod(tmp_name, 0o600)
                json.dump(
                    {"transport": "tcp", "host": "127.0.0.1", "port": port, "token": token},
                    handle,
                )
            os.replace(tmp_name, self.socket_path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    def _capture_socket_identity(self) -> tuple[int, int] | None:
        try:
            st = os.lstat(self.socket_path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

    def _unlink_owned_socket(self) -> None:
        identity = self._socket_identity
        token = self._auth_token
        self._socket_identity = None
        if identity is None:
            return
        try:
            st = os.lstat(self.socket_path)
        except OSError:
            return
        if (st.st_dev, st.st_ino) != identity:
            return
        if self._use_tcp and token is not None:
            try:
                parsed = json.loads(self.socket_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(parsed, dict) or parsed.get("token") != token:
                return
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass

    def start(self) -> Path:
        if self._server_sock is not None:
            return self.socket_path

        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        family = socket.AF_INET if self._use_tcp else socket.AF_UNIX
        token = None
        with ExitStack() as rollback:
            srv = socket.socket(family, socket.SOCK_STREAM)
            rollback.callback(srv.close)
            if self._use_tcp:
                srv.bind(("127.0.0.1", 0))
            else:
                self.socket_path.unlink(missing_ok=True)
                srv.bind(str(self.socket_path))
                self._socket_identity = self._capture_socket_identity()
                rollback.callback(self._unlink_owned_socket)
                self.socket_path.chmod(0o600)
            srv.listen(32)
            srv.settimeout(0.5)
            if self._use_tcp:
                import secrets

                token = secrets.token_hex(24)
                self._auth_token = token
                rollback.callback(setattr, self, "_auth_token", None)
                self._publish_tcp_descriptor(srv.getsockname()[1], token)
                self._socket_identity = self._capture_socket_identity()
                rollback.callback(self._unlink_owned_socket)
            if not self._lazy:
                self._bridge.ensure_started()
            rollback.pop_all()

        self._auth_token = token
        self._last_activity_ts = time.monotonic()
        self._stop_event.clear()
        self._server_sock = srv
        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            name="poe2brain-pob-daemon",
            daemon=True,
        )
        self._accept_thread.start()
        if not self._lazy:
            threading.Thread(
                target=self._prewarm_cli_modules,
                name="poe2brain-pob-prewarm",
                daemon=True,
            ).start()
        return self.socket_path

    def _prewarm_cli_modules(self) -> None:
        """Import hot PoB2 solver modules in parallel while LuaJIT boots on another core."""
        if self._stop_event.wait(timeout=0.05):
            return
        import importlib

        for mod_name in (
            "poe2brain.output_guard",
            "poe2brain.pob.stats",
            "poe2brain.pob.cn",
            "poe2brain.pob.what_if",
            "poe2brain.pob.spirit.optimizer",
            "poe2brain.pob.optimizer",
            "poe2brain.pob.ablate",
            "poe2brain.pob.tree_ops",
            "poe2brain.pob.upgrades",
            "poe2brain.trade.item_parser",
        ):
            if self._stop_event.is_set():
                return
            try:
                importlib.import_module(mod_name)
            except (ImportError, OSError, RuntimeError):
                return

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except TimeoutError:
                if (
                    self._idle_shutdown_seconds is not None
                    and self._idle_shutdown_seconds > 0
                    and (time.monotonic() - self._last_activity_ts) >= self._idle_shutdown_seconds
                ):
                    with self._clients_lock:
                        has_clients = bool(self._client_threads)
                    if not has_clients:
                        self._stop_event.set()
                        break
                continue
            except OSError:
                break
            self._last_activity_ts = time.monotonic()
            t = threading.Thread(
                target=self._handle_client,
                args=(conn,),
                name="poe2brain-pob-client",
                daemon=True,
            )
            with self._clients_lock:
                self._client_threads.add(t)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            with conn:
                rfile = conn.makefile("r", encoding="utf-8", errors="replace")
                try:
                    if self._auth_token is not None:
                        auth_line = rfile.readline()
                        if not auth_line:
                            return
                        try:
                            auth_obj = json.loads(auth_line)
                        except json.JSONDecodeError:
                            return
                        if (
                            not isinstance(auth_obj, dict)
                            or auth_obj.get("auth") != self._auth_token
                        ):
                            return
                    for raw_line in rfile:
                        if self._stop_event.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        resp = self._dispatch_line(line)
                        payload = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
                        conn.sendall(payload)
                finally:
                    try:
                        rfile.close()
                    except OSError:
                        pass
        except OSError:
            pass
        finally:
            cur = threading.current_thread()
            with self._clients_lock:
                self._client_threads.discard(cur)

    def _dispatch_line(self, line: str) -> dict[str, Any]:
        self._last_activity_ts = time.monotonic()
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }

        if not isinstance(req, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }

        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params")

        if not isinstance(method, str) or not method:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method!r}"},
            }

        if method == "shutdown":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": "Remote shutdown is disabled on shared daemon",
                },
            }

        call_params = params if isinstance(params, dict) else {}

        try:
            if method == "history_push":
                result = self._handle_history_push(call_params)
            elif method == "history_undo":
                result = self._handle_history_undo(call_params)
            elif method == "history_redo":
                result = self._handle_history_redo(call_params)
            elif method == "history_status":
                slot_name = str(call_params.get("slot") or "main")
                result = {"slot": slot_name, **self._history.status(slot_name)}
            elif method == "summary_cache_stats":
                result = self._summary_cache.stats()
            elif method == "cli_pob_exec":
                result = self._handle_cli_pob_exec(call_params)
            else:
                result = self._call_bridge_with_cache(method, call_params)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Pob2BridgeError as exc:
            err_obj: dict[str, Any] = {"message": str(exc)}
            if exc.code is not None:
                err_obj["code"] = exc.code
            return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def _call_bridge_with_cache(
        self,
        method: str,
        call_params: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        def _bcall(m: str, p: dict[str, Any]) -> Any:
            if timeout is None:
                return self._bridge.call(m, p)
            return self._bridge.call(m, p, timeout=timeout)

        if method == "get_build_summary":
            slot_name = str(call_params.get("slot") or "main")
            epoch = self._bridge.state_epoch
            cached = self._summary_cache.get(slot_name, call_params, epoch=epoch)
            if cached is not None:
                return cached
            gen = self._summary_cache.slot_generation(slot_name, epoch=epoch)
            result = _bcall(method, call_params)
            if isinstance(result, dict):
                self._summary_cache.put(
                    slot_name,
                    call_params,
                    result,
                    epoch=self._bridge.state_epoch,
                    expected_gen=gen,
                )
            return result

        if method == "slot_sync_tag":
            slot_name = str(call_params.get("slot") or "main")
            set_tag = call_params.get("setTag")
            result = _bcall(method, call_params)
            if isinstance(result, dict):
                if not result.get("exists"):
                    self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
                else:
                    raw_tag = result.get("syncTag")
                    if isinstance(raw_tag, str) and raw_tag:
                        self._summary_cache.bind_slot_tag(
                            slot_name,
                            raw_tag,
                            rekey_existing=bool(set_tag),
                        )
            return result

        if method == "load_build_xml":
            slot_name = str(call_params.get("slot") or "main")
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = _bcall(method, call_params)
            explicit_tag = call_params.get("syncTag")
            if isinstance(explicit_tag, str) and explicit_tag:
                xml_tag = explicit_tag
            else:
                raw_xml = str(call_params.get("xml") or "")
                xml_tag = hashlib.sha256(raw_xml.encode("utf-8")).hexdigest()
            self._summary_cache.invalidate_slot(slot_name, new_tag=xml_tag)
            return result

        if method in ("clone_slot", "copy_main_skill_from_slot"):
            target_slot = str(call_params.get("target") or "main")
            self._summary_cache.invalidate_slot(target_slot, clear_tag=True)
            result = _bcall(method, call_params)
            self._summary_cache.invalidate_slot(target_slot, clear_tag=True)
            return result

        if method == "delete_slot":
            slot_name = str(call_params.get("slot") or "")
            if slot_name:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = _bcall(method, call_params)
            if slot_name:
                self._history.clear_slot(slot_name)
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            return result

        if method == "audit_build":
            is_mutating = bool(call_params.get("apply"))
            slot_name = str(call_params.get("slot") or "main")
            if is_mutating:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = _bcall(method, call_params)
            if is_mutating:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            return result

        if method == "restore_all_slots":
            self._summary_cache.clear_all()
            result = _bcall(method, call_params)
            self._summary_cache.clear_all()
            return result

        if method == "call_batch":
            sub_calls = call_params.get("calls")
            has_mutation = True
            if isinstance(sub_calls, list):
                has_mutation = any(
                    not isinstance(c, dict)
                    or str(c.get("method") or "") not in _READ_ONLY_RPC_METHODS
                    for c in sub_calls
                )
            if has_mutation:
                self._summary_cache.clear_all()
            result = _bcall(method, call_params)
            if has_mutation:
                self._summary_cache.clear_all()
            return result

        if method in _READ_ONLY_RPC_METHODS:
            return _bcall(method, call_params)

        slot_name = str(call_params.get("slot") or "main")
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        result = _bcall(method, call_params)
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        return result

    def _handle_history_push(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        xml_text = params.get("xml")
        if not isinstance(xml_text, str) or not xml_text:
            exported = self._bridge.call("export_build_xml", {"slot": slot_name})
            xml_text = str(exported.get("xml") or "")
        u_depth, r_depth = self._history.push(slot_name, xml_text)
        return {
            "ok": True,
            "slot": slot_name,
            "undoDepth": u_depth,
            "redoDepth": r_depth,
            "maxDepth": self._history.max_depth,
        }

    def _handle_history_undo(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        if not self._history.has_undo(slot_name):
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res = dict(self._bridge.call("undo", {"slot": slot_name}))
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res.setdefault("ok", True)
            res["action"] = "undo"
            res["maxDepth"] = self._history.max_depth
            return res
        cur_xml = str(self._bridge.call("export_build_xml", {"slot": slot_name}).get("xml") or "")
        popped = self._history.pop_undo(slot_name, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to undo in slot '{slot_name}'")
        prev_xml, u_depth, r_depth = popped
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        try:
            loaded = dict(
                self._bridge.call(
                    "load_build_xml",
                    {"slot": slot_name, "xml": prev_xml, "name": slot_name},
                )
            )
        except Exception:
            self._history.pop_redo(slot_name, prev_xml)
            raise
        self._summary_cache.invalidate_slot(
            slot_name,
            new_tag=hashlib.sha256(prev_xml.encode("utf-8")).hexdigest(),
        )
        loaded.update(
            {
                "ok": True,
                "slot": slot_name,
                "action": "undo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._history.max_depth,
            }
        )
        return loaded

    def _handle_history_redo(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        if not self._history.has_redo(slot_name):
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res = dict(self._bridge.call("redo", {"slot": slot_name}))
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res.setdefault("ok", True)
            res["action"] = "redo"
            res["maxDepth"] = self._history.max_depth
            return res
        cur_xml = str(self._bridge.call("export_build_xml", {"slot": slot_name}).get("xml") or "")
        popped = self._history.pop_redo(slot_name, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to redo in slot '{slot_name}'")
        next_xml, u_depth, r_depth = popped
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        try:
            loaded = dict(
                self._bridge.call(
                    "load_build_xml",
                    {"slot": slot_name, "xml": next_xml, "name": slot_name},
                )
            )
        except Exception:
            self._history.pop_undo(slot_name, next_xml)
            raise
        self._summary_cache.invalidate_slot(
            slot_name,
            new_tag=hashlib.sha256(next_xml.encode("utf-8")).hexdigest(),
        )
        loaded.update(
            {
                "ok": True,
                "slot": slot_name,
                "action": "redo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._history.max_depth,
            }
        )
        return loaded

    def _get_cli_service(self) -> _DaemonBuildService:
        if self._cli_svc is None:
            self._cli_svc = _DaemonBuildService(_DaemonBridgeProxy(self))
        return self._cli_svc

    def _resolve_slots_dir(self, slots_dir: Any) -> Path:
        if isinstance(slots_dir, str) and slots_dir.strip():
            return Path(slots_dir)
        from poe2brain.config import get_pob_slots_dir

        return get_pob_slots_dir()

    def _ensure_slot_loaded(
        self,
        slot: str,
        slots_dir: Path,
        *,
        require_existing: bool = True,
    ) -> bool:
        snap_path = slots_dir / f"{slot}.xml"
        try:
            st = os.stat(snap_path)
        except OSError:
            if require_existing:
                raise ValueError(
                    f"No PoB2 build loaded in slot {slot!r}. "
                    f"Load one first via poe2_pob_load / "
                    f"'poe2 pob load <code_url_or_file> --slot {slot}'."
                ) from None
            return False

        key = str(snap_path)
        cached = self._disk_tag_cache.get(key)
        xml_text: str | None = None
        if cached is not None and cached[:3] == (st.st_ino, st.st_mtime_ns, st.st_size):
            tag = cached[3]
        else:
            xml_text = snap_path.read_text(encoding="utf-8")
            tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
            self._disk_tag_cache[key] = (st.st_ino, st.st_mtime_ns, st.st_size, tag)

        if self._summary_cache.get_slot_tag(slot, epoch=self._bridge.state_epoch) == tag:
            return True

        state = self._call_bridge_with_cache("slot_sync_tag", {"slot": slot})
        if isinstance(state, Mapping) and state.get("exists") and state.get("syncTag") == tag:
            return True

        if xml_text is None:
            xml_text = snap_path.read_text(encoding="utf-8")
            tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
            self._disk_tag_cache[key] = (st.st_ino, st.st_mtime_ns, st.st_size, tag)
        self._call_bridge_with_cache(
            "load_build_xml",
            {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag},
        )
        return True

    def _save_slot_snapshot(
        self,
        svc: _DaemonBuildService,
        slot: str,
        slots_dir: Path,
    ) -> Path:
        xml_text = svc.export_build(slot=slot, fmt="xml")
        tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
        snap_path = slots_dir / f"{slot}.xml"
        snap_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=snap_path.parent, prefix=".tmp_slot_", suffix=".xml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(xml_text)
            os.replace(tmp_name, snap_path)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        try:
            st = os.stat(snap_path)
            self._disk_tag_cache[str(snap_path)] = (st.st_ino, st.st_mtime_ns, st.st_size, tag)
        except OSError:
            self._disk_tag_cache.pop(str(snap_path), None)
        self._call_bridge_with_cache("slot_sync_tag", {"slot": slot, "setTag": tag})
        return snap_path

    def _exec_cli_pob_command(
        self,
        command: str,
        args: Mapping[str, Any],
        slots_dir: Path,
    ) -> dict[str, Any]:
        svc = self._get_cli_service()

        if command == "what-if":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            borrow_from = args.get("borrow_from")
            if isinstance(borrow_from, str) and borrow_from:
                self._ensure_slot_loaded(borrow_from, slots_dir, require_existing=True)
            resolved_equips = _daemon_resolve_equip_items(
                args.get("equip"),
                equip_slot=args.get("equip_slot"),
                item_file=args.get("item_file"),
                item_text=args.get("item_text"),
            )
            apply_flag = bool(args.get("apply", False))
            report = svc.what_if(
                slot=slot,
                equip_items=resolved_equips or None,
                edit_slot=args.get("edit_slot"),
                add_mod_lines=_daemon_coerce_str_list(args.get("add_mod")) or None,
                remove_mod_substrings=_daemon_coerce_str_list(args.get("remove_mod")) or None,
                set_quality=args.get("set_quality"),
                alloc_node_ids=list(args["alloc_node"]) if args.get("alloc_node") else None,
                dealloc_node_ids=(
                    list(args["dealloc_node"]) if args.get("dealloc_node") else None
                ),
                set_config=_daemon_parse_config_kv_pairs(args.get("config_kv")) or None,
                level=args.get("level"),
                borrow_from_slot=borrow_from,
                borrow_slots=(
                    _daemon_coerce_str_list(args.get("borrow_slot"), split_delimiters=True) or None
                ),
                borrow_main_skill=bool(args.get("borrow_main_skill", False)),
                include_scenario_matrix=bool(args.get("scenario_matrix", False)),
                apply=apply_flag,
            )
            if apply_flag and report.applied:
                self._save_slot_snapshot(svc, slot, slots_dir)
            return dict(report.model_dump(mode="json"))

        if command == "verify":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            resolved_equips = _daemon_resolve_equip_items(
                args.get("equip"),
                equip_slot=args.get("equip_slot"),
                item_file=args.get("item_file"),
                item_text=args.get("item_text"),
            )
            report = svc._verify_expectation(
                expect=str(args["expect"]),
                metric=str(args.get("metric") or "dps"),
                slot=slot,
                tolerance_pct=float(args.get("tolerance", 0.05)),
                equip_items=resolved_equips or None,
                edit_slot=args.get("edit_slot"),
                add_mod_lines=_daemon_coerce_str_list(args.get("add_mod")) or None,
                remove_mod_substrings=_daemon_coerce_str_list(args.get("remove_mod")) or None,
                set_quality=args.get("set_quality"),
                alloc_node_ids=list(args["alloc_node"]) if args.get("alloc_node") else None,
                dealloc_node_ids=(
                    list(args["dealloc_node"]) if args.get("dealloc_node") else None
                ),
                set_config=_daemon_parse_config_kv_pairs(args.get("config_kv")) or None,
                level=args.get("level"),
            )
            return dict(report.model_dump(mode="json"))

        if command == "spirit":
            slot = str(args.get("slot") or "main")
            norm = _daemon_normalize_pob_objective(str(args.get("objective") or "balanced"))
            obj = "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            apply_flag = bool(args.get("apply", False))
            report = svc.optimize_spirit(
                slot=slot,
                weapon_set=args.get("weapon_set"),
                extra_spirit=int(args.get("extra_spirit", 0)),
                include_skills=(
                    _daemon_coerce_str_list(args.get("include"), split_delimiters=True) or None
                ),
                exclude_skills=(
                    _daemon_coerce_str_list(args.get("exclude"), split_delimiters=True) or None
                ),
                candidate_skills=(
                    _daemon_coerce_str_list(args.get("candidates"), split_delimiters=True) or None
                ),
                objective=obj,
                apply=apply_flag,
            )
            if apply_flag and report.applied:
                self._save_slot_snapshot(svc, slot, slots_dir)
            return dict(report.model_dump(mode="json"))

        if command == "nodes":
            mode = str(args.get("mode") or "perPoint")
            slot = str(args.get("slot") or "main")
            top = int(args.get("top", 10))
            stat = str(args.get("stat") or "FullDPS")
            max_dist = int(args.get("max_dist", 8))
            include_keystones = bool(args.get("include_keystones", False))
            query = args.get("query")
            budget_points = int(args.get("budget_points", 0))
            if mode not in ("perPoint", "total", "anoint", "search"):
                raise ValueError(
                    f"Invalid --mode {mode!r}; expected perPoint, total, anoint, "
                    "megalomaniac, or search."
                )
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            if mode == "search" or query:
                if not query:
                    raise ValueError(
                        "Pass --query (e.g. 'Chaos Resistance' or '格挡') with --mode search."
                    )
                rep = svc.search_passive_tree(
                    str(query),
                    slot=slot,
                    max_path_dist=max(max_dist, 30),
                    top_n=top,
                    budget_points=budget_points,
                )
                out = dict(rep.model_dump(mode="json"))
                out["mode"] = "search"
                return out
            nodes = svc.rank_passive_upgrades(
                slot=slot,
                mode=mode,
                stat=stat,
                max_path_dist=max_dist,
                top_n=top,
                include_keystones=include_keystones,
            )
            return {
                "slot": slot,
                "mode": mode,
                "stat": stat,
                "count": len(nodes),
                "upgrades": [n.model_dump(mode="json") for n in nodes],
            }

        if command == "runes":
            from poe2brain.config import DEFAULT_LEAGUE

            slot = str(args.get("slot") or "main")
            objective = str(args.get("objective") or "balanced")
            if objective not in ("balanced", "dps", "ehp", "spirit", "rarity"):
                raise ValueError(
                    f"Invalid --objective {objective!r}; "
                    "expected balanced, dps, ehp, spirit, or rarity."
                )
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            return dict(
                svc.optimize_rune_sockets(
                    slot=slot,
                    objective=objective,
                    max_budget_exalted=args.get("max_budget"),
                    league=str(args.get("league") or DEFAULT_LEAGUE),
                    offline_prices=bool(args.get("offline_prices", False)),
                    equip_slot=args.get("equip_slot"),
                ).model_dump(mode="json")
            )

        if command == "radius-jewels":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            return dict(
                svc.rank_radius_jewels(
                    jewel_name=str(args.get("jewel_name") or "Controlled Metamorphosis"),
                    slot=slot,
                    stat=str(args.get("stat") or "FullDPS"),
                    max_path_dist=int(args.get("max_dist", 10)),
                    top_n=int(args.get("top", 10)),
                ).model_dump(mode="json")
            )

        if command == "tree":
            from poe2brain.pob.tree_ops import run_tree_tool

            slot = str(args.get("slot") or "main")
            mode = str(args.get("mode") or "rank-wheels").strip().lower()
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            return dict(
                run_tree_tool(
                    svc,
                    mode=mode,  # type: ignore[arg-type]
                    slot=slot,
                    stat=str(args.get("stat") or "FullDPS"),
                    max_path_dist=int(args.get("max_dist", 10)),
                    top_n=int(args.get("top", 8)),
                    max_evals=int(args.get("max_evals", 25)),
                    targets=args.get("targets"),
                ).model_dump(mode="json")
            )

        if command == "ablate":
            slot = str(args.get("slot") or "main")
            kind = str(args.get("kind") or "all").strip().lower()
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            return dict(
                svc.ablate_build(
                    slot=slot,
                    kind=kind,
                    top_k=int(args.get("top", 12)),
                    max_candidates_per_kind=int(args.get("max_per_kind", 10)),
                    equip_slot=args.get("equip_slot"),
                    pairs=int(args.get("pairs", 0)),
                ).model_dump(mode="json")
            )

        if command == "eval-item":
            slot = str(args.get("slot") or "main")
            equip_slot = str(args.get("equip_slot") or "")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            file_path = args.get("file_path")
            item_text = args.get("item_text")
            if isinstance(file_path, str) and file_path:
                p = Path(file_path).expanduser()
                if not p.is_file():
                    raise FileNotFoundError(f"Item file not found: {p}")
                raw_txt = p.read_text(encoding="utf-8")
            elif isinstance(item_text, str) and item_text.strip():
                raw_txt = item_text
            else:
                raise ValueError('Provide item text via --text "<ctrl_c>" or --file <path>.')
            pob_txt = _daemon_normalize_item_text(raw_txt)
            diff = svc.diff_item(
                pob_txt,
                target_slot=equip_slot,
                slot=slot,
                price_exalted=args.get("price_exalted"),
            )
            return dict(diff.model_dump(mode="json"))

        if command == "calc-breakdown":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            return dict(
                svc.explain_calc(
                    str(args.get("query") or "FullDPS"),
                    slot=slot,
                    skill_group=args.get("skill_group"),
                    max_mods=int(args.get("max_mods", 40)),
                ).model_dump(mode="json")
            )

        if command == "undo":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            res = svc._undo_with_history(slot=slot)
            self._save_slot_snapshot(svc, slot, slots_dir)
            stats_obj = res.pop("stats")
            res["stats"] = stats_obj.model_dump(mode="json")
            return res

        if command == "redo":
            slot = str(args.get("slot") or "main")
            self._ensure_slot_loaded(slot, slots_dir, require_existing=True)
            res = svc._redo_with_history(slot=slot)
            self._save_slot_snapshot(svc, slot, slots_dir)
            stats_obj = res.pop("stats")
            res["stats"] = stats_obj.model_dump(mode="json")
            return res

        if command == "load":
            from poe2brain.pob.poe2db_export import normalize_export_item_modifiers

            slot = str(args.get("slot") or "main")
            source = str(args.get("source") or "").strip()
            inferred_name: str | None = args.get("name")
            if not source:
                raise ValueError("Build source cannot be empty")
            cand = Path(source).expanduser()
            if "\n" not in source and len(source) < 512 and cand.is_file():
                raw_text = cand.read_text(encoding="utf-8").strip()
                inferred_name = inferred_name or cand.stem
            else:
                raw_text = source
            xml = normalize_export_item_modifiers(_daemon_decode_pob2_xml(raw_text))
            load_params: dict[str, Any] = {
                "slot": slot,
                "xml": xml,
                "name": inferred_name,
            }
            if args.get("skill_group") is not None:
                load_params["skillGroup"] = int(args["skill_group"])
            self._call_bridge_with_cache("load_build_xml", load_params)
            stats_out = svc.get_stats(slot=slot).model_dump(mode="json")
            snap = self._save_slot_snapshot(svc, slot, slots_dir)
            stats_out["slot"] = slot
            stats_out["snapshot_path"] = str(snap)
            return stats_out

        raise Pob2BridgeError(f"Unknown cli_pob_exec command: {command!r}", code=-32601)

    def _handle_cli_pob_exec(self, params: dict[str, Any]) -> dict[str, Any]:
        command = str(params.get("command") or "").strip()
        raw_args = params.get("args")
        args: Mapping[str, Any] = raw_args if isinstance(raw_args, Mapping) else {}
        slots_dir = self._resolve_slots_dir(params.get("slotsDir"))

        with self._exec_lock:
            try:
                payload = self._exec_cli_pob_command(command, args, slots_dir)
                return {"status": "ok", "payload": payload}
            except Pob2BridgeError as exc:
                if exc.code == -32601:
                    raise
                return {"status": "error", "error_payload": _daemon_format_error(exc)}
            except (
                ValueError,
                FileNotFoundError,
                LookupError,
                RuntimeError,
                OSError,
                TypeError,
            ) as exc:
                return {"status": "error", "error_payload": _daemon_format_error(exc)}

    def close(self) -> None:
        self._stop_event.set()
        srv = self._server_sock
        self._server_sock = None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None

        if self._cli_svc is not None:
            self._cli_svc.close()
            self._cli_svc = None
        self._disk_tag_cache.clear()
        self._bridge.close()
        self._summary_cache.clear_all()

        if srv is not None:
            self._unlink_owned_socket()
        self._auth_token = None
        if self._owns_temp_dir and self._temp_dir is not None and self._temp_dir.exists():
            import shutil

            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None

    def __enter__(self) -> Pob2SocketDaemon:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


_LIVE_DAEMONS: weakref.WeakSet[Pob2SocketDaemon] = weakref.WeakSet()


def _close_live_daemons() -> None:
    for daemon in list(_LIVE_DAEMONS):
        try:
            daemon.close()
        except Exception:
            pass


atexit.register(_close_live_daemons)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="poe2brain headless PoB2 warm socket daemon")
    parser.add_argument("--socket", type=Path, default=default_daemon_socket_path())
    parser.add_argument("--pid-file", type=Path, default=None)
    parser.add_argument(
        "--idle-timeout", type=float, default=DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS
    )
    parser.add_argument("--lazy", action="store_true")
    args = parser.parse_args()

    pid_file = args.pid_file or default_daemon_pid_path(args.socket)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    daemon = Pob2SocketDaemon(
        socket_path=args.socket,
        lazy=args.lazy,
        idle_shutdown_seconds=args.idle_timeout,
    )

    def _handle_signal(signum: int, _frame: Any) -> None:
        daemon._stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    daemon.start()
    try:
        pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
        while not daemon._stop_event.is_set():
            daemon._stop_event.wait(timeout=0.5)
    finally:
        daemon.close()
        pid_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
