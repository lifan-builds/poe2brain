# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Player notes: plain Markdown files the player and every AI client share.

The folder (default `Documents/PoE2 Notes`, `POE2BRAIN_NOTES_DIR` moves it) holds
`rules.md` (how the player wants the AI to work), `notes.md` (lasting facts the AI learned)
and one file per character in `characters/`. A character file starts with a few labelled
lines (trade account, league, stage, PoB2 build, budget, guide) that tools can read.

The files stay on this computer. Nothing here sends them anywhere.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

NOTES_DIR_ENV = "POE2BRAIN_NOTES_DIR"
NOTES_DIR_NAME = "PoE2 Notes"
CHARACTERS_DIR = "characters"
BACKUP_DIR = ".backups"
MAX_FILE_BYTES = 64_000
MAX_BACKUPS_PER_FILE = 20

# Labelled lines at the top of a character file, in template order.
CHARACTER_FIELDS: dict[str, str] = {
    "trade_account": "Trade account",
    "league": "League",
    "stage": "Stage",
    "pob_build": "PoB build",
    "budget": "Budget",
    "guide": "Guide",
}

RULES_TEMPLATE = """# My rules

How I want the AI to work for me. Write in your own words; the AI reads this first.

## Advice

## Trading

## Crafting
"""

NOTES_TEMPLATE = """# Notes

Lasting things the AI learned about me and my game. The AI adds to this file and tells me
when it does; I can change or delete anything.
"""

CHARACTER_TEMPLATE = """# {name}

<!-- Tools read the labelled lines below. Keep the labels; fill in what applies. -->
- Trade account:
- League:
- Stage:
- PoB build:
- Budget:
- Guide:

## Notes
"""

_CHARACTER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-]{0,47}$")
_FIELD_LINE = re.compile(r"^\s*[-*]\s*([A-Za-z][A-Za-z ]*?)\s*:\s*(.*?)\s*$")


def _documents_dir(*, platform_override: str | None = None, home_dir: Path | None = None) -> Path:
    plat = (platform_override or sys.platform).lower()
    home = home_dir or Path.home()
    if plat.startswith("win") and sys.platform == "win32" and home_dir is None:
        import winreg

        shell_folders = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, shell_folders) as key:
                documents, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(documents))
        except OSError:
            pass
    if plat.startswith("win") or plat.startswith("darwin") or plat == "macos":
        return home / "Documents"
    xdg = os.environ.get("XDG_DOCUMENTS_DIR", "").strip()
    if xdg:
        return Path(os.path.expandvars(xdg)).expanduser()
    documents = home / "Documents"
    return documents if documents.is_dir() else home


def notes_dir(*, platform_override: str | None = None, home_dir: Path | None = None) -> Path:
    """The notes folder: `POE2BRAIN_NOTES_DIR`, else `<Documents>/PoE2 Notes`."""
    raw = os.environ.get(NOTES_DIR_ENV, "").strip()
    if raw:
        return Path(os.path.expandvars(raw)).expanduser()
    return _documents_dir(platform_override=platform_override, home_dir=home_dir) / NOTES_DIR_NAME


def ensure_notes(folder: Path | None = None) -> Path:
    """Create the folder and any missing template file. Existing files are never touched."""
    root = folder or notes_dir()
    (root / CHARACTERS_DIR).mkdir(parents=True, exist_ok=True)
    for name, template in (("rules.md", RULES_TEMPLATE), ("notes.md", NOTES_TEMPLATE)):
        path = root / name
        if not path.exists():
            path.write_text(template, encoding="utf-8")
    return root


def character_fields(text: str) -> dict[str, str]:
    """Read the labelled lines (`- Stage: Act 3`) from a character file; empty ones are left out."""
    by_label = {label.lower(): key for key, label in CHARACTER_FIELDS.items()}
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("## "):
            break
        match = _FIELD_LINE.match(line)
        if not match:
            continue
        key = by_label.get(match.group(1).lower())
        if key and match.group(2) and key not in fields:
            fields[key] = match.group(2)
    return fields


def set_character_fields(text: str, fields: dict[str, str], name: str) -> str:
    """Set labelled lines (`- Stage: Maps`) in a character file's header, adding missing ones.

    Keys are those of CHARACTER_FIELDS; an empty value clears the line's value. Text below the
    first `## ` heading is never touched.
    """
    unknown = sorted(set(fields) - set(CHARACTER_FIELDS))
    if unknown:
        raise ValueError(f"Unknown character fields {unknown}; use {sorted(CHARACTER_FIELDS)}.")
    if not text.strip():
        text = CHARACTER_TEMPLATE.format(name=name)
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    by_label = {label.lower(): key for key, label in CHARACTER_FIELDS.items()}
    seen: set[str] = set()
    last_field = None
    for i in range(end):
        match = _FIELD_LINE.match(lines[i])
        key = by_label.get(match.group(1).lower()) if match else None
        if key:
            last_field = i
            if key in fields:
                lines[i] = f"- {CHARACTER_FIELDS[key]}: {fields[key].strip()}".rstrip()
                seen.add(key)
    missing = [
        f"- {CHARACTER_FIELDS[k]}: {fields[k].strip()}".rstrip()
        for k in CHARACTER_FIELDS
        if k in fields and k not in seen
    ]
    if missing:
        at = (last_field + 1) if last_field is not None else min(1, end)
        if last_field is None:
            missing = ["", *missing]
        lines[at:at] = missing
    return "\n".join(lines).rstrip() + "\n"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_BYTES]


def _character_path(root: Path, name: str) -> Path:
    clean = name.strip()
    if clean.lower().endswith(".md"):
        clean = clean[:-3]
    if not _CHARACTER_NAME.match(clean):
        raise ValueError(
            f"Character name {name!r} must be 1-48 letters, digits, spaces, '_' or '-'."
        )
    return root / CHARACTERS_DIR / f"{clean}.md"


def _target(root: Path, file: str) -> Path:
    if file in ("rules.md", "notes.md"):
        return root / file
    prefix = f"{CHARACTERS_DIR}/"
    if file.replace("\\", "/").startswith(prefix):
        return _character_path(root, file.replace("\\", "/")[len(prefix) :])
    raise ValueError("file must be 'rules.md', 'notes.md' or 'characters/<name>.md'.")


def read_notes(character: str | None = None, *, folder: Path | None = None) -> dict[str, Any]:
    """Return the rules, the notes and the character files (all, or the one named)."""
    root = ensure_notes(folder)
    char_paths = sorted((root / CHARACTERS_DIR).glob("*.md"), key=lambda p: p.stem.lower())
    if character:
        wanted = _character_path(root, character)
        char_paths = [p for p in char_paths if p.name.lower() == wanted.name.lower()]
    characters = []
    for path in char_paths:
        text = _read(path)
        characters.append(
            {
                "name": path.stem,
                "file": f"{CHARACTERS_DIR}/{path.name}",
                "fields": character_fields(text),
                "text": text,
            }
        )
    result: dict[str, Any] = {
        "folder": str(root),
        "rules": _read(root / "rules.md"),
        "notes": _read(root / "notes.md"),
        "characters": characters,
    }
    if character and not characters:
        result["missing_character"] = _character_path(root, character).stem
        result["character_template"] = CHARACTER_TEMPLATE.format(name=result["missing_character"])
    return result


def _prune_backups(backups: Path, stem: str) -> None:
    old = sorted(backups.glob(f"{stem}-*.md"))
    for path in old[:-MAX_BACKUPS_PER_FILE]:
        path.unlink(missing_ok=True)


def write_notes(
    file: str,
    content: str | None,
    *,
    mode: Literal["append", "replace"] = "append",
    fields: dict[str, str] | None = None,
    folder: Path | None = None,
) -> dict[str, Any]:
    """Append to or replace one notes file, keeping a backup of the previous text.

    For character files, `fields` sets the labelled lines; a replace that drops all labelled
    lines keeps the previous ones, so tools can still read them."""
    if mode not in ("append", "replace"):
        raise ValueError("mode must be 'append' or 'replace'.")
    root = ensure_notes(folder)
    target = _target(root, file)
    old = target.read_text(encoding="utf-8") if target.is_file() else ""
    if not old and target.parent.name == CHARACTERS_DIR:
        old = CHARACTER_TEMPLATE.format(name=target.stem)
    is_character = target.parent.name == CHARACTERS_DIR
    if fields and not is_character:
        raise ValueError("fields only apply to characters/<name>.md.")
    body = (content or "").strip()
    if not body:
        new = old if old.strip() else ""
    elif mode == "append" and old.strip():
        new = f"{old.rstrip()}\n\n{body}\n"
    else:
        new = f"{body}\n"
    if is_character:
        kept = character_fields(old)
        if not character_fields(new) and kept and mode == "replace":
            new = set_character_fields(new, kept, target.stem)
        if fields:
            new = set_character_fields(new, fields, target.stem)
    if not new.strip():
        raise ValueError("Nothing to write: give content or fields.")
    if len(new.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError(
            f"{target.name} would exceed {MAX_FILE_BYTES // 1000} KB; "
            "shorten it with mode='replace'."
        )
    if target.is_file():
        backups = root / BACKUP_DIR
        backups.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        in_root = target.parent == root
        backup_stem = target.stem if in_root else f"{target.parent.name}-{target.stem}"
        (backups / f"{backup_stem}-{stamp}.md").write_text(old, encoding="utf-8")
        _prune_backups(backups, backup_stem)
    target.write_text(new, encoding="utf-8")
    result: dict[str, Any] = {
        "ok": True,
        "file": str(target.relative_to(root)).replace("\\", "/"),
        "mode": mode,
        "bytes": len(new.encode("utf-8")),
    }
    if target.parent.name == CHARACTERS_DIR:
        result["fields"] = character_fields(new)
    return result


def _existing_characters(folder: Path | None = None) -> list[tuple[str, dict[str, str]]]:
    """Name and fields of each character file, without creating anything."""
    chars = (folder or notes_dir()) / CHARACTERS_DIR
    if not chars.is_dir():
        return []
    out = []
    for path in sorted(chars.glob("*.md"), key=lambda p: p.stem.lower()):
        try:
            out.append((path.stem, character_fields(_read(path))))
        except OSError:
            continue
    return out


def trade_accounts(folder: Path | None = None) -> list[str]:
    """Trade accounts named in the character files (`- Trade account: Name#1234`)."""
    seen: dict[str, None] = {}
    for _name, fields in _existing_characters(folder):
        for account in fields.get("trade_account", "").split(","):
            if account.strip():
                seen.setdefault(account.strip(), None)
    return list(seen)


def character_for_build(build_name: str, folder: Path | None = None) -> dict[str, Any] | None:
    """The character file whose `PoB build` line or file name matches a PoB2 build name."""
    wanted = build_name.strip().lower()
    for name, fields in _existing_characters(folder):
        if wanted in (fields.get("pob_build", "").strip().lower(), name.lower()):
            return {"name": name, "fields": fields}
    return None


_CAMPAIGN_STAGE = re.compile(r"\b(act|interlude|campaign)\b", re.IGNORECASE)


def stage_check(stage: str, resistance_penalty: int | None) -> str | None:
    """Warn when the notes put the character in the campaign but PoB2 uses the Endgame
    penalty. PoB2's act labels do not always match the game, so only this clear case warns."""
    if resistance_penalty == -60 and _CAMPAIGN_STAGE.search(stage):
        return (
            f"Notes say stage '{stage}', but PoB2 uses the Endgame (-60%) resistance penalty: "
            "resistances show lower than in game. Set the penalty that matches the in-game "
            "character sheet in PoB2 Configuration."
        )
    return None
