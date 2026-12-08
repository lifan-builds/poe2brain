# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression & AST invariant tests preventing Windows CMD popups (issue #7)."""

from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from poe2brain import _subprocess as subprocess_helper
from poe2brain._subprocess import windows_no_window_kwargs

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "poe2brain"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008


class _OsProxy:
    def __init__(self, name: str) -> None:
        self.name = name

    def __getattr__(self, attr: str) -> Any:
        return getattr(os, attr)


def test_windows_no_window_kwargs_on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_helper, "os", _OsProxy("posix"))
    assert windows_no_window_kwargs() == {}
    assert windows_no_window_kwargs(detached=True) == {}


def test_windows_no_window_kwargs_on_nt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_helper, "os", _OsProxy("nt"))
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False)
    monkeypatch.setattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP, raising=False
    )

    attached = windows_no_window_kwargs()
    assert attached == {"creationflags": CREATE_NO_WINDOW}
    assert attached["creationflags"] & CREATE_NO_WINDOW
    assert not (attached["creationflags"] & DETACHED_PROCESS)
    assert not (attached["creationflags"] & CREATE_NEW_PROCESS_GROUP)

    detached = windows_no_window_kwargs(detached=True)
    assert detached == {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    assert detached["creationflags"] & CREATE_NO_WINDOW
    assert detached["creationflags"] & CREATE_NEW_PROCESS_GROUP
    assert not (detached["creationflags"] & DETACHED_PROCESS)


def test_detached_spawners_never_use_detached_process_on_nt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.models.common import UpdateStatus
    from poe2brain.pob import daemon as daemon_mod
    from poe2brain.setup import updater as updater_mod

    nt_os = _OsProxy("nt")
    monkeypatch.setattr(subprocess_helper, "os", nt_os)
    monkeypatch.setattr(daemon_mod, "os", nt_os)
    monkeypatch.setattr(updater_mod, "os", nt_os)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW, raising=False)
    monkeypatch.setattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP, raising=False
    )

    captured: list[dict[str, Any]] = []

    def _fake_popen(cmd: Any, **kwargs: Any) -> object:
        captured.append(dict(kwargs))
        return object()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(daemon_mod, "is_daemon_alive", lambda _sock: False)

    daemon_mod.ensure_background_daemon(
        socket_path=tmp_path / "pob.sock",
        wait_seconds=0.01,
    )
    assert len(captured) == 1
    flags = captured[0]["creationflags"]
    assert flags == (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
    assert not (flags & DETACHED_PROCESS)
    assert "start_new_session" not in captured[0]

    captured.clear()
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    for var in (
        "POE2BRAIN_NO_UPDATE_CHECK",
        "NO_UPDATE_NOTIFIER",
        "CI",
        "POE2BRAIN_NO_AUTO_UPDATE",
        "DISABLE_AUTOUPDATER",
    ):
        monkeypatch.delenv(var, raising=False)
    status = UpdateStatus(
        latest_version="9.9.9",
        update_available=True,
        install_kind="package",
        upgrade_command="uvx --refresh poe2brain@latest status",
        mcp_reload_hint="Reload MCP",
    )
    ok = updater_mod.maybe_trigger_auto_update(
        status,
        repo_dir=pkg_dir,
        allow_in_tests=True,
        executable=r"C:\Users\me\AppData\Local\uv\cache\archive-v0\xyz\Scripts\python.exe",
        prefix=r"C:\Users\me\AppData\Local\uv\cache\archive-v0\xyz",
        now_fn=lambda: 1_700_000_000.0,
    )
    assert ok is True
    assert len(captured) == 1
    upd_flags = captured[0]["creationflags"]
    assert upd_flags == (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
    assert not (upd_flags & DETACHED_PROCESS)
    assert "start_new_session" not in captured[0]


def _call_uses_no_window(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg is None and isinstance(kw.value, ast.Call):
            fn = kw.value.func
            if isinstance(fn, ast.Name) and fn.id == "windows_no_window_kwargs":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "windows_no_window_kwargs":
                return True
        if kw.arg == "creationflags":
            if "CREATE_NO_WINDOW" in ast.unparse(kw.value):
                return True
    return False


def test_all_src_subprocess_calls_suppress_windows_console() -> None:
    """AST invariant: every subprocess.run / Popen in src/poe2brain/ suppresses CMD popups."""
    subprocess_methods = {"run", "Popen", "call", "check_call", "check_output"}
    violations: list[str] = []
    detached_mentions: list[str] = []
    checked_calls = 0

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "DETACHED_PROCESS":
                detached_mentions.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.Attribute) and node.attr == "DETACHED_PROCESS":
                detached_mentions.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.Name) and node.id == "DETACHED_PROCESS":
                detached_mentions.append(f"{rel}:{node.lineno}")

            if isinstance(node, ast.Call):
                func = node.func
                is_subproc = (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "subprocess"
                    and func.attr in subprocess_methods
                ) or (isinstance(func, ast.Name) and func.id == "Popen")
                if not is_subproc:
                    continue
                checked_calls += 1
                if not _call_uses_no_window(node):
                    violations.append(
                        f"{rel}:{node.lineno}: subprocess.{getattr(func, 'attr', 'Popen')} "
                        "missing windows_no_window_kwargs()"
                    )

    assert checked_calls >= 20, f"Expected >=20 subprocess call sites, scanned {checked_calls}"
    assert not detached_mentions, (
        "DETACHED_PROCESS flashes CMD windows on Windows 11; use "
        "windows_no_window_kwargs(detached=True):\n" + "\n".join(detached_mentions)
    )
    assert not violations, (
        "Unprotected subprocess calls (will flash CMD popups on Windows):\n"
        + "\n".join(violations)
    )
