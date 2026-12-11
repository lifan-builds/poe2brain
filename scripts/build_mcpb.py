#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build a reproducible Claude Desktop `.mcpb` (MCP Bundle) archive for `poe2brain`.

Reads package metadata from `pyproject.toml` and `server.json` so the bundle version,
uvx stdio entrypoint, and environment variables stay strictly synchronized.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MCPB_MANIFEST_VERSION = "0.3"


def build_mcpb_manifest(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Build a spec-compliant MCPB v0.3 `manifest.json` from `pyproject.toml` & `server.json`."""
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject.get("project") or {}
    version = str(project.get("version") or "0.4.2")
    description = str(project.get("description") or "").strip()

    server_json_path = repo_root / "server.json"
    server_doc = (
        json.loads(server_json_path.read_text(encoding="utf-8"))
        if server_json_path.is_file()
        else {}
    )
    repo_url = str((server_doc.get("repository") or {}).get("url") or "https://github.com/lifan-builds/poe2brain")
    website_url = str(server_doc.get("websiteUrl") or "https://poe2brain.clifan.com")

    return {
        "manifest_version": MCPB_MANIFEST_VERSION,
        "name": "poe2brain",
        "display_name": "poe2brain — Path of Exile 2 Intelligence Engine",
        "version": version,
        "description": str(server_doc.get("description") or description),
        "author": {
            "name": "lifan-builds",
            "url": "https://github.com/lifan-builds",
        },
        "repository": {
            "type": "git",
            "url": repo_url,
        },
        "homepage": website_url,
        "license": "GPL-3.0-only",
        "server": {
            "type": "binary",
            "entry_point": "uvx",
            "mcp_config": {
                "command": "uvx",
                "args": ["--from", f"poe2brain=={version}", "poe2brain-mcp"],
                "env": {
                    "POE2BRAIN_MCP_PROFILE": "${user_config.mcp_profile}",
                },
            },
        },
        "user_config": {
            "mcp_profile": {
                "type": "string",
                "title": "MCP Tool Profile",
                "description": "Use 'full' for all tools or 'core' for a compact toolset.",
                "default": "full",
                "required": False,
            }
        },
        "compatibility": {
            "platforms": ["darwin", "linux", "win32"],
        },
        "keywords": [
            "path-of-exile-2",
            "poe2",
            "pob2",
            "path-of-building",
            "gaming",
            "mcp",
        ],
    }


def build_mcpb_bundle(
    out_path: Path | None = None,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[Path, dict[str, Any]]:
    """Write a deterministic `.mcpb` ZIP bundle containing `manifest.json` and license docs."""
    manifest = build_mcpb_manifest(repo_root)
    version = manifest["version"]
    target = out_path or (repo_root / "dist" / f"poe2brain-{version}.mcpb")
    target.parent.mkdir(parents=True, exist_ok=True)

    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=False) + "\n").encode("utf-8")
    fixed_ts = (2026, 12, 10, 0, 0, 0)

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zi = zipfile.ZipInfo("manifest.json", date_time=fixed_ts)
        zf.writestr(zi, manifest_bytes)
        for doc_name in ("README.md", "LICENSE", "ATTRIBUTION.md", "server.json"):
            doc_path = repo_root / doc_name
            if doc_path.is_file():
                di = zipfile.ZipInfo(doc_name, date_time=fixed_ts)
                zf.writestr(di, doc_path.read_bytes())

    return target, manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a reproducible Claude Desktop .mcpb bundle for poe2brain."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output .mcpb path (default: dist/poe2brain-<version>.mcpb).",
    )
    args = parser.parse_args(argv)
    out_path, manifest = build_mcpb_bundle(args.out)
    print(
        f"Built {out_path} ({out_path.stat().st_size:,} bytes, v{manifest['version']})",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
