# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from poe2brain.config import REPO_ROOT, GameRealm
from poe2brain.setup import doctor, mcp_clients


def test_distribution_manifests_agree() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["scripts"]["poe2brain"] == project["scripts"]["poe2"]
    server = json.loads((REPO_ROOT / "server.json").read_text("utf-8"))
    package = server["packages"][0]
    assert package["version"] == server["version"] == project["version"]
    assert package["runtimeHint"] == "uvx" and package["transport"]["type"] == "stdio"
    assert package["runtimeArguments"] == [
        {"type": "named", "name": "--from", "value": f"poe2brain=={project['version']}"},
        {"type": "positional", "value": "poe2brain-mcp"},
    ]
    scoop = json.loads((REPO_ROOT / "bucket/poe2brain.json").read_text("utf-8"))
    brew = (REPO_ROOT / "Formula/poe2brain.rb").read_text("utf-8")
    assert scoop["url"].endswith(f"/poe2brain-{scoop['version']}-py3-none-any.whl")
    assert scoop["url"].startswith("https://files.pythonhosted.org/packages/")
    assert re.fullmatch("[0-9a-f]{64}", scoop["hash"])
    for key, field in (("url", "url"), ("version", "version"), ("sha256", "hash")):
        assert f'{key} "{scoop[field]}"' in brew
    assert scoop["license"] == project["license"]
    assert scoop["depends"] == "main/uv"


def test_native_client_previews_and_install(tmp_path: Path) -> None:
    clients = ["claude-desktop", "cursor", "opencode", "codex", "antigravity"]
    preview = mcp_clients.setup_mcp_clients(clients, home=tmp_path, dry_run=True)
    assert not list(tmp_path.iterdir())
    assert Path(preview["clients"]["antigravity"]["path"]) == (
        tmp_path.resolve() / ".gemini/config/mcp_config.json"
    )
    desktop = Path(preview["clients"]["claude-desktop"]["path"])
    assert desktop.name == "claude_desktop_config.json"
    assert desktop.is_relative_to(tmp_path.resolve())
    opencode = tmp_path / ".config/opencode/opencode.json"
    opencode.parent.mkdir(parents=True)
    initial = {"mcp": {"other": {"type": "remote"}}, "theme": "system"}
    opencode.write_text(json.dumps(initial), encoding="utf-8")
    result = mcp_clients.setup_mcp_clients(clients, home=tmp_path)
    for client, info in result["clients"].items():
        content = Path(info["path"]).read_text("utf-8")
        snippet = preview["clients"][client]["snippet"]
        if client == "codex":
            assert tomllib.loads(content) == tomllib.loads(snippet)
        elif client == "opencode":
            server = json.loads(content)["mcp"]["poe2brain"]
            assert server == json.loads(snippet)["mcp"]["poe2brain"]
            entry = result["entry"]
            assert server == {"type": "local", "command": [entry["command"], *entry["args"]]}
        else:
            assert json.loads(content) == json.loads(snippet)
    assert not (tmp_path / ".claude.json").exists()


def test_uvx_entry_and_doctor(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mcp_clients, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.prefix", str(tmp_path / "custom" / "archive-v0" / "build"))
    report = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    assert report["tool_count"] == 14
    assert report["companion_of"] == "Path-of-Agents/pob4agents"
    entry = mcp_clients.build_mcp_server_entry(profile="core")
    assert entry["args"] == [
        "tool",
        "run",
        "--from",
        "poe2brain",
        "poe2brain-mcp",
        "--profile",
        "core",
    ]


@pytest.mark.parametrize("cn", [False, True])
def test_offline_doctor_reports_uv_offline(monkeypatch, tmp_path: Path, cn: bool) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setattr(doctor, "get_game_realm", lambda: GameRealm.CN if cn else None)
    monkeypatch.setattr(doctor, "_probe_url", lambda *_: pytest.fail("offline probe"))
    report = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    issues = {i["code"]: i for i in report["issues"]}
    assert "UV_OFFLINE" in issues["uv_offline"]["fix"]


def test_doctor_network_fix(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(doctor, "_probe_url", lambda *_: {"ok": False, "status": 403})
    report = doctor.run_doctor(home=tmp_path, check_network=True)
    fixes = {i["code"]: i["fix"] for i in report["issues"]}
    assert "HTTPS_PROXY" in fixes["github_unreachable"]
    assert "UV_INDEX_URL" in fixes["github_unreachable"]
