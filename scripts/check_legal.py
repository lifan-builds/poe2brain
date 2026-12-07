# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Verify required legal files, SPDX GPL-3.0-only headers, and manifest version alignment."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

REQUIRED_LEGAL_FILES = (
    "LICENSE",
    "CLA.md",
    "ATTRIBUTION.md",
    "TRADEMARKS.md",
    "NOTICE",
    ".agents/skills/poe2brain/LICENSE",
    "server.json",
    "glama.json",
    "smithery.yaml",
    "Dockerfile",
)

EXPECTED_SPDX = "SPDX-License-Identifier: GPL-3.0-only"


def _tracked_source_py_files() -> list[Path]:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "src/", "poe2brain/"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [REPO_ROOT / line for line in result.stdout.splitlines() if line.endswith(".py")]


def main() -> int:
    errors: list[str] = []

    for rel in REQUIRED_LEGAL_FILES:
        if not (REPO_ROOT / rel).is_file():
            errors.append(f"Missing required file: {rel}")

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    py_ver = project["version"]
    if project.get("license") != "GPL-3.0-only":
        errors.append(
            f"pyproject.toml license must be 'GPL-3.0-only', got {project.get('license')!r}"
        )

    license_files = set(project.get("license-files", []))
    for req in ("LICENSE", "ATTRIBUTION.md", "TRADEMARKS.md", "NOTICE"):
        if req not in license_files:
            errors.append(f"pyproject.toml license-files missing {req!r}")

    skill_md = (REPO_ROOT / ".agents/skills/poe2brain/SKILL.md").read_text(encoding="utf-8")
    if not re.search(r"^license:\s*MIT\s*$", skill_md, re.MULTILINE):
        errors.append(".agents/skills/poe2brain/SKILL.md missing 'license: MIT' frontmatter")

    server_path = REPO_ROOT / "server.json"
    if server_path.is_file():
        server = json.loads(server_path.read_text(encoding="utf-8"))
        srv_ver = server.get("version")
        pkg_ver = (server.get("packages") or [{}])[0].get("version")
        if srv_ver != py_ver or pkg_ver != py_ver:
            errors.append(
                f"Version mismatch: pyproject.toml={py_ver!r}, "
                f"server.json={srv_ver!r}, server.json packages[0]={pkg_ver!r}"
            )
        if server.get("name") != "io.github.lifan-builds/poe2brain":
            errors.append(f"Unexpected server.json name: {server.get('name')!r}")
        marker = f"mcp-name: {server['name']}"
        if marker not in (REPO_ROOT / "README.md").read_text(encoding="utf-8"):
            errors.append(f"README.md missing {marker!r}")

    tracked_src = _tracked_source_py_files()
    if not tracked_src:
        errors.append("No tracked Python source files found under src/ or poe2brain/")
    for path in tracked_src:
        head = path.read_text(encoding="utf-8")[:320]
        rel = path.relative_to(REPO_ROOT).as_posix()
        if EXPECTED_SPDX not in head:
            errors.append(f"Missing '{EXPECTED_SPDX}' header: {rel}")
        if "ATTRIBUTION.md" not in head:
            errors.append(f"Missing Section 7 ATTRIBUTION.md notice: {rel}")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(
        f"Legal check passed: {len(REQUIRED_LEGAL_FILES)} required files present, "
        f"{len(tracked_src)} tracked source Python files verified ({EXPECTED_SPDX}), "
        f"pyproject.toml and server.json aligned at {py_ver}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
