# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from poe2brain.config import get_gamedata_patch
from poe2brain.setup.mcp_clients import _merge_codex_toml_file


def test_replace_codex_entry_with_unicode_paths(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.poe2brain]\ncommand = "old"\n', encoding="utf-8")
    entry = {"command": "/Users/测试/uv", "args": ["--directory", "/Users/测试"]}
    _merge_codex_toml_file(path, entry)
    assert tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]["poe2brain"] == entry


def test_relative_gamedata_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POE2BRAIN_PATCH", raising=False)
    db = Path("data/poe2.sqlite")
    assert get_gamedata_patch(db) == get_gamedata_patch(db.resolve()) != "unknown"
