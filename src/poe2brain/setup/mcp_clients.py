# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-JSON MCP client config discovery, entry builders, and installers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from poe2brain._subprocess import windows_no_window_kwargs
from poe2brain.config import REPO_ROOT

CORE_MCP_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "poe2_filter_presets",
        "poe2_filter_generate",
        "poe2_filter_restyle",
        "poe2_filter_validate",
        "poe2_ninja_snapshots",
        "poe2_ninja_search",
        "poe2_ninja_character",
        "poe2_market_economy",
        "poe2_evaluate_upgrades",
        "poe2_scan_arbitrage",
        "poe2_farming_strategy",
        "poe2_search_knowledge",
        "poe2_meta_ladder",
        "poe2_discover_combos",
        "poe2_status",
    }
)

POB4AGENTS_MCP_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "poe2_import_build",
        "poe2_diagnose_build",
        "poe2_inspect_build",
        "poe2_what_if",
        "poe2_export_build",
        "poe2_ground",
        "poe2_craft_and_item",
        "poe2_trade_and_regex",
        "poe2_get_guide",
        "poe2_submit_cookbook",
    }
)

SUPPORTED_MCP_CLIENTS: tuple[str, ...] = (
    "cursor",
    "trae",
    "claude",
    "claude-desktop",
    "opencode",
    "codex",
    "antigravity",
    "windsurf",
    "cherry",
    "generic",
)
SUPPORTED_MCP_PROFILES: tuple[str, ...] = ("full", "core")

_CODEX_SECTION_RE = re.compile(r"(?ms)^\[mcp_servers\.poe2brain\]\r?\n(?:^(?!\[).*?(?:\r?\n|\Z))*")


def check_dual_stack_tool_collisions() -> dict[str, Any]:
    """Verify zero MCP tool-name collisions between `poe2brain` and `pob4agents`."""
    from poe2brain.mcp.catalog import TOOL_MODULES

    poe2brain_names = frozenset(TOOL_MODULES)
    collisions = sorted(poe2brain_names & POB4AGENTS_MCP_TOOL_NAMES)
    return {
        "poe2brain_tool_count": len(poe2brain_names),
        "pob4agents_tool_count": len(POB4AGENTS_MCP_TOOL_NAMES),
        "combined_tool_count": len(poe2brain_names | POB4AGENTS_MCP_TOOL_NAMES),
        "collisions": collisions,
        "collision_count": len(collisions),
        "collision_free": len(collisions) == 0,
    }


def build_pob4agents_mcp_server_entry(
    *,
    pob2_path: str | None = None,
    pob4agents_url: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a canonical MCP server entry for companion `Path-of-Agents/pob4agents`."""
    from poe2brain.setup.pob4agents import detect_pob4agents

    info = detect_pob4agents()
    if pob4agents_url and pob4agents_url.strip():
        url = pob4agents_url.strip()
        entry: dict[str, Any] = {"type": "http", "url": url}
        meta = {**info, "transport": "streamable_http", "url": url}
        return entry, meta

    if pob2_path and pob2_path.strip():
        raw_cmd = pob2_path.strip()
        resolved_cmd = Path(raw_cmd).expanduser().as_posix() if "\\" in raw_cmd else raw_cmd
    elif info.get("binary_path"):
        resolved_cmd = _posix_path_str(Path(str(info["binary_path"])))
    else:
        resolved_cmd = "pob2"

    entry = {
        "command": resolved_cmd,
        "args": ["mcp"],
    }
    meta = {
        **info,
        "transport": "stdio",
        "configured_command": resolved_cmd,
        "remote_mcp_default_url": "http://127.0.0.1:38420/mcp",
    }
    return entry, meta


def resolve_uv_executable(explicit: str | None = None) -> str:
    """Resolve an absolute `uv` executable path so GUI MCP clients never hit ENOENT."""
    if explicit:
        return explicit
    found = shutil.which("uv")
    if found:
        return Path(found).resolve().as_posix() if os.name != "nt" else str(Path(found).resolve())

    home = Path.home()
    candidates = (
        [
            home / ".local" / "bin" / "uv.exe",
            home / ".cargo" / "bin" / "uv.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "uv.exe",
        ]
        if os.name == "nt"
        else [
            home / ".local" / "bin" / "uv",
            home / ".cargo" / "bin" / "uv",
            Path("/opt/homebrew/bin/uv"),
            Path("/usr/local/bin/uv"),
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve())
    return "uv"


def _posix_path_str(path: Path) -> str:
    """Return forward-slash absolute path (safe inside JSON/TOML on Windows & POSIX)."""
    return path.resolve().as_posix()


def build_mcp_server_entry(
    repo_dir: Path | None = None,
    *,
    profile: str = "core",
    uv_path: str | None = None,
) -> dict[str, Any]:
    """Build a canonical STDIO MCP server definition for `poe2brain`."""
    if profile not in SUPPORTED_MCP_PROFILES:
        raise ValueError(
            f"Unsupported MCP profile {profile!r}; choose from {SUPPORTED_MCP_PROFILES}"
        )
    root = (repo_dir or REPO_ROOT).resolve()
    uv_cmd = resolve_uv_executable(uv_path)
    if os.name == "nt":
        uv_cmd = Path(uv_cmd).as_posix() if "\\" in uv_cmd else uv_cmd
    if repo_dir is not None or (root / "pyproject.toml").is_file():
        args = ["--directory", _posix_path_str(root), "run", "poe2brain-mcp"]
    else:
        server = Path(sys.executable).with_name(
            "poe2brain-mcp.exe" if os.name == "nt" else "poe2brain-mcp"
        )
        if server.is_file() and "archive-v0" not in sys.prefix.lower():
            uv_cmd, args = server.as_posix(), []
        else:
            args = ["tool", "run", "--from", "poe2brain", "poe2brain-mcp"]
    args.extend(["--profile", profile])
    return {
        "command": uv_cmd,
        "args": args,
    }


def _client_config_paths(home: Path | None = None) -> dict[str, list[Path]]:
    """Return known MCP config file paths per AI client on the current OS."""
    h = (home or Path.home()).resolve()
    is_win = os.name == "nt"
    is_mac = sys.platform == "darwin"
    appdata = h / "AppData" / "Roaming"
    if home is None:
        appdata = Path(os.environ.get("APPDATA", appdata))
    support = appdata if is_win else h / ("Library/Application Support" if is_mac else ".config")

    if is_win:
        trae_paths = [
            appdata / "Trae" / "User" / "mcp.json",
            appdata / "Trae CN" / "User" / "mcp.json",
        ]
    elif is_mac:
        app_sup = h / "Library" / "Application Support"
        trae_paths = [
            app_sup / "Trae" / "User" / "mcp.json",
            app_sup / "Trae CN" / "User" / "mcp.json",
        ]
    else:
        trae_paths = [
            h / ".config" / "Trae" / "User" / "mcp.json",
            h / ".config" / "Trae CN" / "User" / "mcp.json",
        ]

    return {
        "cursor": [h / ".cursor" / "mcp.json"],
        "trae": trae_paths,
        "claude": [h / ".claude.json"],
        "claude-desktop": [support / "Claude" / "claude_desktop_config.json"],
        "opencode": [h / ".config" / "opencode" / "opencode.json"],
        "codex": [h / ".codex" / "config.toml"],
        "antigravity": [h / ".gemini" / "config" / "mcp_config.json"],
        "windsurf": [h / ".codeium" / "windsurf" / "mcp_config.json"],
    }


def _merge_json_mcp_file(
    path: Path,
    entry: dict[str, Any],
    *,
    key: str = "mcpServers",
    dry_run: bool = False,
    server_entries: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    existing: dict[str, Any] = {}
    if path.is_file():
        raw = path.read_text(encoding="utf-8").strip()
        if raw:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError(f"{path} is not a JSON object")
            existing = parsed

    servers = existing.setdefault(key, {})
    if not isinstance(servers, dict):
        raise ValueError(f"{path} has a non-object {key} section")
    to_write = server_entries if server_entries is not None else {"poe2brain": entry}
    for name, cfg in to_write.items():
        servers[name] = cfg

    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"path": str(path), "written": not dry_run, "format": "json"}


def _remove_json_mcp_entry(path: Path, *, key: str = "mcpServers", dry_run: bool = False) -> bool:
    if not path.is_file():
        return False
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    servers = data.get(key) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or "poe2brain" not in servers:
        return False
    del servers["poe2brain"]
    if not dry_run:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def _format_codex_toml_block(entry: dict[str, Any], *, server_name: str = "poe2brain") -> str:
    if "url" in entry:
        url = json.dumps(entry["url"])
        return f"[mcp_servers.{server_name}]\nurl = {url}\n"
    cmd = json.dumps(entry["command"])
    args = ", ".join(json.dumps(a) for a in entry["args"])
    return f"[mcp_servers.{server_name}]\ncommand = {cmd}\nargs = [{args}]\n"


def _merge_codex_toml_file(
    path: Path,
    entry: dict[str, Any],
    *,
    dry_run: bool = False,
    server_entries: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    to_write = server_entries if server_entries is not None else {"poe2brain": entry}
    updated = path.read_text(encoding="utf-8") if path.is_file() else ""
    for server_name, cfg in to_write.items():
        block = _format_codex_toml_block(cfg, server_name=server_name)
        pattern = (
            _CODEX_SECTION_RE
            if server_name == "poe2brain"
            else re.compile(
                rf"(?ms)^\[mcp_servers\.{re.escape(server_name)}\]\r?\n(?:^(?!\[).*?(?:\r?\n|\Z))*"
            )
        )
        if pattern.search(updated):
            updated = pattern.sub(lambda _, blk=block: blk, updated, count=1)
        else:
            sep = "\n" if updated and not updated.endswith("\n") else ""
            blank = "\n" if updated.strip() else ""
            updated = f"{updated}{sep}{blank}{block}"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return {"path": str(path), "written": not dry_run, "format": "toml"}


def _remove_codex_toml_entry(path: Path, *, dry_run: bool = False) -> bool:
    if not path.is_file():
        return False
    content = path.read_text(encoding="utf-8")
    if not _CODEX_SECTION_RE.search(content):
        return False
    updated = _CODEX_SECTION_RE.sub("", content).strip()
    if updated:
        updated += "\n"
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return True


def _copy_to_clipboard(text: str) -> bool:
    if os.name == "nt":
        cmd = ["clip"]
    elif sys.platform == "darwin":
        cmd = ["pbcopy"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    else:
        return False
    try:
        proc = subprocess.run(
            cmd, input=text, text=True, check=False, timeout=5, **windows_no_window_kwargs()
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_installed_clients(home: Path | None = None) -> dict[str, dict[str, Any]]:
    """Detect which AI clients have config directories present on this machine."""
    paths_map = _client_config_paths(home)
    out: dict[str, dict[str, Any]] = {}
    for client, paths in paths_map.items():
        matched = [str(p) for p in paths if p.is_file() or p.parent.is_dir()]
        configured = False
        for p in paths:
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if "poe2brain" in text:
                configured = True
                break
        out[client] = {
            "detected": bool(matched),
            "configured": configured,
            "paths": matched or [str(paths[0])],
        }
    return out


def setup_mcp_clients(
    clients: list[str],
    *,
    profile: str = "core",
    repo_dir: Path | None = None,
    uv_path: str | None = None,
    home: Path | None = None,
    dry_run: bool = False,
    copy_clipboard: bool = False,
    with_pob4agents: bool = False,
    pob2_path: str | None = None,
    pob4agents_url: str | None = None,
) -> dict[str, Any]:
    """Configure AI clients for `poe2brain-mcp` (and optionally `pob4agents`)."""
    normalized: list[str] = []
    for raw in clients:
        name = raw.strip().lower()
        if name == "cherry-studio":
            name = "cherry"
        elif name in ("mcp.json", "mcp_json", "json"):
            name = "generic"
        if name == "all":
            normalized.extend(c for c in SUPPORTED_MCP_CLIENTS if c != "generic")
        elif name in SUPPORTED_MCP_CLIENTS:
            normalized.append(name)
        else:
            raise ValueError(
                f"Unknown client {raw!r}. Supported: {', '.join(SUPPORTED_MCP_CLIENTS)}, all"
            )
    deduped = list(dict.fromkeys(normalized))
    if not deduped:
        deduped = ["generic"] if with_pob4agents else ["cursor", "cherry"]

    entry = build_mcp_server_entry(repo_dir=repo_dir, profile=profile, uv_path=uv_path)
    server_entries: dict[str, dict[str, Any]] = {}
    pob4agents_meta: dict[str, Any] | None = None
    collision_report: dict[str, Any] | None = None

    if with_pob4agents:
        p4a_entry, pob4agents_meta = build_pob4agents_mcp_server_entry(
            pob2_path=pob2_path, pob4agents_url=pob4agents_url
        )
        server_entries["pob4agents"] = p4a_entry
        collision_report = check_dual_stack_tool_collisions()
    server_entries["poe2brain"] = entry

    json_snippet = json.dumps({"mcpServers": server_entries}, indent=2, ensure_ascii=False)
    paths_map = _client_config_paths(home)
    results: dict[str, Any] = {}
    snippet = json_snippet

    for client in deduped:
        if client == "generic":
            copied = _copy_to_clipboard(json_snippet) if (copy_clipboard and not dry_run) else False
            results["generic"] = {
                "mode": "paste_mcp_json",
                "copied_to_clipboard": copied,
                "servers": list(server_entries),
                "json": json_snippet,
            }
            continue

        if client == "cherry":
            copied = _copy_to_clipboard(json_snippet) if (copy_clipboard and not dry_run) else False
            results["cherry"] = {
                "mode": "paste_json_import",
                "copied_to_clipboard": copied,
                "steps_zh": [
                    "打开 Cherry Studio → 设置 → MCP 服务器 → 添加服务器 → 从 JSON 导入",
                    "粘贴下方（或已复制的）JSON 并保存开启开关",
                    "回到聊天窗口，点亮输入框下方的「MCP 工具/小锤子」图标并勾选 poe2brain"
                    + (" 与 pob4agents" if with_pob4agents else ""),
                ],
                "assistant_prompt_zh": (
                    "流放之路2机制、连法、配装、做装与市集价格必须先调 poe2brain 核实，"
                    "绝不凭记忆按一代老机制答；中文对话传 lang='zh'，"
                    "并先核对抗性上限、精魂与双武器组。"
                ),
                "json": json_snippet,
            }
            continue

        target_paths = paths_map[client]
        if client == "trae":
            existing_dirs = [p for p in target_paths if p.parent.is_dir() or p.is_file()]
            chosen = existing_dirs or [target_paths[0]]
        else:
            chosen = [target_paths[0]]

        key = "mcp" if client == "opencode" else "mcpServers"
        if client == "opencode":
            client_servers: dict[str, dict[str, Any]] = {}
            for srv_name, srv_cfg in server_entries.items():
                if "url" in srv_cfg:
                    client_servers[srv_name] = {"type": "remote", "url": srv_cfg["url"]}
                else:
                    client_servers[srv_name] = {
                        "type": "local",
                        "command": [srv_cfg["command"], *srv_cfg["args"]],
                    }
        else:
            client_servers = server_entries

        snippet = (
            "\n".join(
                _format_codex_toml_block(srv_cfg, server_name=srv_name).rstrip("\n")
                for srv_name, srv_cfg in server_entries.items()
            )
            + "\n"
            if client == "codex"
            else json.dumps({key: client_servers}, indent=2, ensure_ascii=False)
        )
        if len(deduped) == 1 and client == "opencode":
            json_snippet = snippet
        written_list = []
        for p in chosen:
            if client == "codex":
                written_list.append(
                    _merge_codex_toml_file(
                        p, entry, dry_run=dry_run, server_entries=server_entries
                    )
                )
            else:
                written_list.append(
                    _merge_json_mcp_file(
                        p,
                        client_servers["poe2brain"],
                        key=key,
                        dry_run=dry_run,
                        server_entries=client_servers,
                    )
                )
            if dry_run:
                written_list[-1]["snippet"] = snippet
        results[client] = written_list[0] if len(written_list) == 1 else written_list

    clipboard_ok = False
    if copy_clipboard and not dry_run and "cherry" not in results and "generic" not in results:
        clipboard_ok = _copy_to_clipboard(snippet if len(deduped) == 1 else json_snippet)

    from poe2brain.mcp.catalog import TOOL_MODULES

    out: dict[str, Any] = {
        "ok": True,
        "profile": profile,
        "tool_count": len(CORE_MCP_TOOL_NAMES) if profile == "core" else len(TOOL_MODULES),
        "with_pob4agents": with_pob4agents,
        "dry_run": dry_run,
        "entry": entry,
        "entries": server_entries,
        "json_snippet": json_snippet,
        "copied_to_clipboard": clipboard_ok
        or results.get("cherry", {}).get("copied_to_clipboard", False)
        or results.get("generic", {}).get("copied_to_clipboard", False),
        "clients": results,
    }
    if with_pob4agents:
        out["pob4agents"] = pob4agents_meta
        out["tool_collision_check"] = collision_report
        out["combined_tool_count"] = (
            collision_report["combined_tool_count"] if collision_report else 25
        )
    return out
