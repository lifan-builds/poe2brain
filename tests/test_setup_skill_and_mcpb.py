# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for `poe2 setup-skill` installer and reproducible Claude Desktop `.mcpb` builder."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.setup.skill_installer import setup_skill_hosts

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_mcpb import MCPB_MANIFEST_VERSION, build_mcpb_bundle  # noqa: E402


def test_setup_skill_hosts_install_idempotent_backup_and_dry_run(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_ws = tmp_path / "ws"
    fake_home.mkdir()
    fake_ws.mkdir()

    # 1. Dry run leaves filesystem clean
    dry = setup_skill_hosts(
        ["all"],
        global_install=True,
        dry_run=True,
        home_dir=fake_home,
        workspace_dir=fake_ws,
    )
    assert set(dry["hosts"].keys()) == {"claude", "codex", "antigravity", "opencode", "cursor"}
    assert all(v["status"] == "would_install" for v in dry["hosts"].values())
    assert not (fake_home / ".claude" / "skills" / "poe2brain").exists()

    # 2. Real install copies SKILL.md cleanly to all 5 hosts
    res = setup_skill_hosts(
        ["all"],
        global_install=True,
        dry_run=False,
        home_dir=fake_home,
        workspace_dir=fake_ws,
    )
    assert all(v["status"] == "installed" and v["written"] for v in res["hosts"].values())
    claude_skill = fake_home / ".claude" / "skills" / "poe2brain" / "SKILL.md"
    assert claude_skill.is_file()

    # 3. Re-running is idempotent (`up_to_date`, zero writes)
    again = setup_skill_hosts(
        ["claude", "codex"],
        global_install=True,
        dry_run=False,
        home_dir=fake_home,
    )
    assert again["hosts"]["claude"]["status"] == "up_to_date"
    assert again["hosts"]["claude"]["written"] is False

    # 4. Modifying installed skill triggers timestamped `.bak.` backup before replacing
    claude_skill.write_text("# user customized skill\n", encoding="utf-8")
    upd = setup_skill_hosts(
        ["claude"],
        global_install=True,
        dry_run=False,
        home_dir=fake_home,
    )
    assert upd["hosts"]["claude"]["status"] == "updated"
    bak = Path(upd["hosts"]["claude"]["backed_up_to"])
    assert bak.is_dir()
    assert (bak / "SKILL.md").read_text(encoding="utf-8") == "# user customized skill\n"

    # 5. Project scope deduplicates shared `.agents/skills/poe2brain` target for codex + antigravity
    proj = setup_skill_hosts(
        ["codex", "antigravity"],
        global_install=False,
        dry_run=False,
        home_dir=fake_home,
        workspace_dir=fake_ws,
    )
    assert proj["hosts"]["codex"]["status"] == "installed"
    assert proj["hosts"]["antigravity"]["status"] == "shared_target"


def test_setup_skill_cli_dry_run_json() -> None:
    runner = CliRunner()
    res = runner.invoke(app, ["setup-skill", "--host", "claude", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["skill"] == "poe2brain"
    assert data["dry_run"] is True
    assert "claude" in data["hosts"]


def test_build_mcpb_bundle_deterministic_and_valid(tmp_path: Path) -> None:
    out1 = tmp_path / "poe2brain-1.mcpb"
    out2 = tmp_path / "poe2brain-2.mcpb"
    p1, manifest = build_mcpb_bundle(out1)
    p2, _ = build_mcpb_bundle(out2)

    assert p1.is_file() and p2.is_file()
    # Deterministic zip bytes
    assert p1.read_bytes() == p2.read_bytes()

    assert manifest["manifest_version"] == MCPB_MANIFEST_VERSION
    assert manifest["name"] == "poe2brain"
    assert manifest["license"] == "GPL-3.0-only"
    assert manifest["server"]["mcp_config"]["command"] == "uvx"
    assert "poe2brain-mcp" in manifest["server"]["mcp_config"]["args"]

    with zipfile.ZipFile(p1, "r") as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "README.md", "LICENSE", "ATTRIBUTION.md", "server.json"}.issubset(
            names
        )
        parsed = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert parsed == manifest
