# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Atomic snapshots shared by local CLI and MCP processes."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

SNAPSHOT_TTL_SECONDS = 120.0


def snapshot_path(root: Path, league: str, *scope: object) -> Path:
    key = json.dumps((league, *scope), separators=(",", ":")).encode()
    return root / "snapshots" / (hashlib.sha256(key).hexdigest() + ".json")


def fresh(cached_at: float, now: float, ttl: float) -> bool:
    return 0 <= now - cached_at < ttl


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
