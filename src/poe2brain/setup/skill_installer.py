# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Install the `poe2brain` agent skill into Claude, Codex, Antigravity, OpenCode & Cursor."""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SKILL_NAME = "poe2brain"
SUPPORTED_SKILL_HOSTS: tuple[str, ...] = (
    "claude",
    "codex",
    "antigravity",
    "opencode",
    "cursor",
)


def find_bundled_skill_dir() -> Path:
    """Locate the canonical `.agents/skills/poe2brain` directory from repo or package tree."""
    pkg_dir = Path(__file__).resolve().parents[1]
    candidates = [
        pkg_dir.parents[1] / ".agents" / "skills" / SKILL_NAME,
        pkg_dir / "data" / "skills" / SKILL_NAME,
        Path.cwd() / ".agents" / "skills" / SKILL_NAME,
    ]
    for cand in candidates:
        if (cand / "SKILL.md").is_file():
            return cand.resolve()
    raise FileNotFoundError(
        "Could not locate bundled poe2brain SKILL.md under `.agents/skills/poe2brain`."
    )


def resolve_host_skill_dir(
    host: str,
    *,
    global_install: bool = True,
    home_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> Path:
    """Resolve target skill installation directory for a supported AI agent host."""
    h = host.strip().lower()
    if h not in SUPPORTED_SKILL_HOSTS:
        raise ValueError(
            f"Unsupported skill host {host!r}; "
            f"expected one of {', '.join(SUPPORTED_SKILL_HOSTS)} or 'all'."
        )
    home = (home_dir or Path.home()).expanduser().resolve()
    ws = (workspace_dir or Path.cwd()).expanduser().resolve()
    if global_install:
        if h == "claude":
            return home / ".claude" / "skills" / SKILL_NAME
        if h == "codex":
            return home / ".codex" / "skills" / SKILL_NAME
        if h == "antigravity":
            return home / ".agents" / "skills" / SKILL_NAME
        if h == "opencode":
            return home / ".config" / "opencode" / "skills" / SKILL_NAME
        return home / ".cursor" / "skills" / SKILL_NAME
    if h == "claude":
        return ws / ".claude" / "skills" / SKILL_NAME
    if h in ("codex", "antigravity"):
        return ws / ".agents" / "skills" / SKILL_NAME
    if h == "opencode":
        return ws / ".opencode" / "skills" / SKILL_NAME
    return ws / ".cursor" / "skills" / SKILL_NAME


def _dir_digest(root: Path) -> str:
    h = hashlib.sha256()
    if not root.is_dir():
        return ""
    for fp in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = fp.relative_to(root).as_posix()
        if "/__pycache__/" in f"/{rel}/" or fp.name.endswith(".pyc") or fp.name == ".DS_Store":
            continue
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def _copy_skill_tree(src: Path, dst: Path) -> list[str]:
    copied: list[str] = []
    dst.mkdir(parents=True, exist_ok=True)
    for fp in sorted(p for p in src.rglob("*") if p.is_file()):
        rel = fp.relative_to(src)
        rel_posix = rel.as_posix()
        if (
            "/__pycache__/" in f"/{rel_posix}/"
            or fp.name.endswith(".pyc")
            or fp.name == ".DS_Store"
        ):
            continue
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fp, out)
        copied.append(rel_posix)
    return copied


def setup_skill_hosts(
    hosts: Sequence[str] | None = None,
    *,
    global_install: bool = True,
    dry_run: bool = False,
    source_dir: Path | None = None,
    home_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Install the canonical `poe2brain` skill into one or more AI agent hosts.

    Preserves symlinks already pointing at the source, skips identical up-to-date copies,
    and backs up modified existing copies to `<target>.bak.<ts>` before replacing.
    """
    src = (source_dir or find_bundled_skill_dir()).resolve()
    if not (src / "SKILL.md").is_file():
        raise FileNotFoundError(f"Skill source missing SKILL.md: {src}")

    raw_hosts = list(hosts) if hosts else ["claude", "codex", "antigravity"]
    expanded: list[str] = []
    for item in raw_hosts:
        tok = item.strip().lower()
        if tok == "all":
            for h in SUPPORTED_SKILL_HOSTS:
                if h not in expanded:
                    expanded.append(h)
        else:
            if tok not in SUPPORTED_SKILL_HOSTS:
                raise ValueError(
                    f"Unsupported skill host {item!r}; "
                    f"expected {', '.join(SUPPORTED_SKILL_HOSTS)}, or 'all'."
                )
            if tok not in expanded:
                expanded.append(tok)

    src_digest = _dir_digest(src)
    results: dict[str, dict[str, Any]] = {}
    seen_targets: set[Path] = set()

    for host in expanded:
        target = resolve_host_skill_dir(
            host,
            global_install=global_install,
            home_dir=home_dir,
            workspace_dir=workspace_dir,
        )
        # Deduplicate shared project paths (e.g. codex & antigravity both -> ./.agents/skills/)
        if target in seen_targets:
            results[host] = {
                "path": str(target),
                "status": "shared_target",
                "written": False,
                "backed_up_to": None,
            }
            continue
        seen_targets.add(target)

        # Never clobber an existing symlink or the canonical source directory itself
        if target == src or (target.is_symlink() and target.resolve() == src):
            results[host] = {
                "path": str(target),
                "status": "already_linked",
                "written": False,
                "backed_up_to": None,
            }
            continue

        if target.exists() and not target.is_symlink() and _dir_digest(target) == src_digest:
            results[host] = {
                "path": str(target),
                "status": "up_to_date",
                "written": False,
                "backed_up_to": None,
            }
            continue

        backup_path: Path | None = None
        if target.exists() or target.is_symlink():
            stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
            backup_path = target.with_name(f"{target.name}.bak.{stamp}")
            n = 1
            while backup_path.exists():
                backup_path = target.with_name(f"{target.name}.bak.{stamp}_{n}")
                n += 1

        if dry_run:
            results[host] = {
                "path": str(target),
                "status": "would_update" if backup_path else "would_install",
                "written": False,
                "backed_up_to": str(backup_path) if backup_path else None,
            }
            continue

        if backup_path is not None:
            if target.is_symlink():
                target.unlink()
                backup_path = None
            else:
                shutil.move(str(target), str(backup_path))

        files_copied = _copy_skill_tree(src, target)
        results[host] = {
            "path": str(target),
            "status": "updated" if backup_path else "installed",
            "written": True,
            "files_copied": len(files_copied),
            "backed_up_to": str(backup_path) if backup_path else None,
        }

    return {
        "skill": SKILL_NAME,
        "source": str(src),
        "scope": "global" if global_install else "project",
        "dry_run": dry_run,
        "hosts": results,
    }
