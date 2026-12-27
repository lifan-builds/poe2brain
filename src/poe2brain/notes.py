# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Player notes: plain Markdown files the player and every AI client share.

The folder (default `Documents/PoE2 Notes`, `POE2BRAIN_NOTES_DIR` moves it) holds
`rules.md` (how the player wants the AI to work), `notes.md` (lasting facts the AI learned)
and one file per character in `characters/`. A character file starts with a few labelled
lines (trade account, league, stage, PoB2 build, budget, guide) that tools can read.

poe2brain does not upload these files; the AI client that calls the tool sees what it returns.
"""

from __future__ import annotations

import os
import random
import re
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Literal

NOTES_DIR_ENV = "POE2BRAIN_NOTES_DIR"
NOTES_DIR_NAME = "PoE2 Notes"
CHARACTERS_DIR = "characters"
BACKUP_DIR = ".backups"
MAX_FILE_BYTES = 64_000
MAX_BACKUPS_PER_FILE = 20
LOCK_SECONDS = 10
_STAMP = "%Y%m%d-%H%M%S-%f"  # the end of a backup's name
_STAMP_EXAMPLE = "20260101-000000-000000"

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

_TEMPLATES = {"rules.md": RULES_TEMPLATE, "notes.md": NOTES_TEMPLATE}
_FIELD_LINE = re.compile(r"^\s*[-*]\s*\**([A-Za-z][A-Za-z ]*?)\**\s*[:：]\**\s*(.*?)\s*$")
_FIELD_KEYS = {label.lower(): key for key, label in CHARACTER_FIELDS.items()}
_WINDOWS_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)", re.IGNORECASE)


def _documents_dir() -> Path:
    home = Path.home()
    if sys.platform == "win32":
        import winreg

        shell_folders = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, shell_folders) as key:
                documents, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(documents))
        except OSError:
            return home / "Documents"
    if sys.platform == "darwin":
        return home / "Documents"
    xdg = os.environ.get("XDG_DOCUMENTS_DIR", "").strip()
    if xdg:
        return Path(os.path.expandvars(xdg)).expanduser()
    documents = home / "Documents"
    return documents if documents.is_dir() else home


def notes_dir() -> Path:
    """The notes folder: `POE2BRAIN_NOTES_DIR`, else `<Documents>/PoE2 Notes`."""
    raw = os.environ.get(NOTES_DIR_ENV, "").strip()
    if raw:
        return Path(os.path.expandvars(raw)).expanduser()
    return _documents_dir() / NOTES_DIR_NAME


def _briefly(check: Callable[[], bool]) -> bool:
    """Windows: a file being swapped can look missing or elsewhere. Ask again before a no."""
    for wait in (0.05, 0.15):
        with suppress(PermissionError):
            if check():
                return True
        time.sleep(wait)
    return check()


def _real(path: Path) -> Path:
    """`resolve()`, for comparing only: without the `\\\\?\\` prefix Windows leaves on when another
    program swaps the file at that very moment."""
    text = str(path.resolve())
    if text.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + text[8:])
    return Path(text.removeprefix("\\\\?\\"))


def _is_inside(root: Path, path: Path) -> bool:
    return _briefly(lambda: _real(path).is_relative_to(_real(root)))


def _check_inside(root: Path, path: Path) -> None:
    if not _is_inside(root, path):
        raise ValueError(f"{path.name} is a link to a place outside the notes folder; refused.")


def ensure_notes(folder: Path | None = None) -> Path:
    """Create the folder and any missing template file. Existing files are never touched."""
    root = folder or notes_dir()
    for name in (*_TEMPLATES, CHARACTERS_DIR, BACKUP_DIR, f"{BACKUP_DIR}/.lock"):
        _check_inside(root, root / name)
    (root / CHARACTERS_DIR).mkdir(parents=True, exist_ok=True)
    # os.path: unlike Path.exists(), it does not raise when a file being swapped is denied.
    if not all(os.path.exists(root / name) for name in _TEMPLATES):
        with _write_lock(root):
            for name, template in _TEMPLATES.items():
                if not (root / name).exists():
                    _replace_file(root / name, template.encode("utf-8"), b"")
    return root


@contextmanager
def _write_lock(root: Path) -> Iterator[None]:
    """One writer at a time, across all AI clients on this computer."""
    backups = root / BACKUP_DIR
    backups.mkdir(exist_ok=True)
    with (backups / ".lock").open("a+b") as lock:
        try:
            import fcntl
        except ImportError:
            import msvcrt

            lock.seek(0)
            # LK_LOCK asks only once a second, so a busy client could keep the others out.
            deadline = time.monotonic() + LOCK_SECONDS
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() > deadline:
                        raise BlockingIOError(
                            "Another AI client is saving notes right now; nothing was changed. "
                            "Try again."
                        ) from exc
                time.sleep(random.uniform(0.001, 0.02))
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _patiently[T](action: Callable[[], T], name: str) -> T:
    """Windows: a virus scanner, a sync or an editor may hold a file. Wait up to a second."""
    for wait in (0.1, 0.3, 0.6):
        try:
            return action()
        except (PermissionError, FileNotFoundError):  # missing: just being swapped
            time.sleep(wait)
    try:
        return action()
    except PermissionError as exc:
        raise PermissionError(
            f"{name} is open in another program or access is denied; nothing was changed. "
            "Close it there and try again."
        ) from exc


def _copy_access(source: Path, tmp: str) -> None:
    """Give a private temporary file the permissions of `source`, for the same group only."""
    info = source.stat()
    mode = info.st_mode & 0o777
    if os.stat(tmp).st_gid != info.st_gid:
        try:
            os.chown(tmp, -1, info.st_gid)
        except OSError:
            mode &= 0o707  # another group must not read what was shared with the old one
    os.chmod(tmp, mode)


def _fill(fd: int, data: bytes) -> None:
    """Write a temporary file down to the disk, so a power cut after the swap loses nothing."""
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def _replace_file(path: Path, data: bytes, read_before: bytes) -> None:
    """Swap in the whole new file at once, so a failed write leaves the old one intact."""
    path = Path(os.path.realpath(path))

    def swap() -> None:
        # An editor does not take our lock. Text saved there since we read the file must survive.
        if (_read_bytes(path) if path.exists() else b"") != read_before:
            raise ValueError(
                f"{path.name} was changed in another program at the same moment; nothing was "
                "saved. Read it again and repeat the change."
            )
        os.replace(tmp, path)

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        _fill(fd, data)
        if path.exists():
            _copy_access(path, tmp)  # a new file stays private to its owner
        _patiently(swap, path.name)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def _labelled_lines(text: str) -> dict[str, str]:
    """Every labelled line above the first `## ` heading, empty ones included."""
    labels: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("## "):
            break
        match = _FIELD_LINE.match(line)
        key = _FIELD_KEYS.get(match.group(1).lower()) if match else None
        if match and key and not labels.get(key):
            labels[key] = match.group(2)
    return labels


def character_fields(text: str) -> dict[str, str]:
    """Read the labelled lines (`- Stage: Act 3`) from a character file; empty ones are left out."""
    return {key: value for key, value in _labelled_lines(text).items() if value}


def set_character_fields(text: str, fields: dict[str, str], name: str) -> str:
    """Set labelled lines (`- Stage: Maps`) in a character file's header, adding missing ones.

    Keys are those of CHARACTER_FIELDS; an empty value clears the line's value. Text below the
    first `## ` heading is never touched.
    """
    unknown = sorted(set(fields) - set(CHARACTER_FIELDS))
    if unknown:
        raise ValueError(f"Unknown character fields {unknown}; use {sorted(CHARACTER_FIELDS)}.")
    fields = {key: " ".join(value.split()) for key, value in fields.items()}  # one line each
    if not text.strip():
        text = CHARACTER_TEMPLATE.format(name=name)
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    seen: set[str] = set()
    last_field = None
    for i in range(end):
        match = _FIELD_LINE.match(lines[i])
        key = _FIELD_KEYS.get(match.group(1).lower()) if match else None
        if key:
            last_field = i
            if key in fields:
                lines[i] = f"- {CHARACTER_FIELDS[key]}: {fields[key]}".rstrip()
                seen.add(key)
    missing = [
        f"- {CHARACTER_FIELDS[k]}: {fields[k]}".rstrip()
        for k in CHARACTER_FIELDS
        if k in fields and k not in seen
    ]
    if missing:
        at = (last_field + 1) if last_field is not None else min(1, end)
        if last_field is None:
            missing = ["", *missing]
        lines[at:at] = missing
    return "\n".join(lines).rstrip() + "\n"


def _decode(data: bytes, *, errors: str = "replace") -> str:
    return data.decode("utf-8-sig", errors=errors).replace("\r\n", "\n")


def _read_bytes(path: Path) -> bytes:
    """The file, but never more than one byte over the limit."""
    with path.open("rb") as file:
        return file.read(MAX_FILE_BYTES + 1)


def _read(path: Path) -> str:
    return _decode(_read_bytes(path)[:MAX_FILE_BYTES])


def _character_files(root: Path) -> list[Path]:
    folder = root / CHARACTERS_DIR
    # Windows: a listing can leave out a file that is being swapped at that very moment.
    listed = set(folder.glob("*.md"))
    time.sleep(0.02)
    listed.update(folder.glob("*.md"))
    files = (p for p in listed if _briefly(p.is_file) and _is_inside(root, p))
    return sorted(files, key=lambda p: (p.stem.lower(), p.stem))


def _same_name(a: str, b: str) -> bool:
    return unicodedata.normalize("NFC", a).lower() == unicodedata.normalize("NFC", b).lower()


def _character_path(root: Path, name: str) -> Path:
    """The character's file. An existing one is found by its exact name, else in any case; the
    naming rules only apply to new files."""
    clean = unicodedata.normalize("NFC", name.strip())
    if clean.lower().endswith(".md"):
        clean = clean[:-3].rstrip()
    same = [path for path in _character_files(root) if _same_name(path.stem, clean)]
    if same:
        return next((path for path in same if path.stem == clean), same[0])
    valid = all(c.isalnum() or c in " _-" or unicodedata.category(c)[0] == "M" for c in clean)
    if not valid or not 1 <= len(clean) <= 48 or clean[0] == "-":
        raise ValueError(
            f"Character name {name!r} must be 1-48 letters, digits, spaces, '_' or '-'."
        )
    if _WINDOWS_RESERVED.fullmatch(clean):
        raise ValueError(f"{name!r} is a reserved file name on Windows; add a letter to it.")
    return root / CHARACTERS_DIR / f"{clean}.md"


def _target(root: Path, file: str) -> Path:
    if file in _TEMPLATES:
        return root / file
    prefix = f"{CHARACTERS_DIR}/"
    if file.replace("\\", "/").startswith(prefix):
        return _character_path(root, file.replace("\\", "/")[len(prefix) :])
    raise ValueError("file must be 'rules.md', 'notes.md' or 'characters/<name>.md'.")


def read_notes(character: str | None = None, *, folder: Path | None = None) -> dict[str, Any]:
    """Return the rules, the notes and the characters.

    A character's text is included when it is the one named or the only one; otherwise the list
    has the names and labelled fields."""
    root = ensure_notes(folder)
    paths = _character_files(root)
    missing = None
    if character:
        wanted = _character_path(root, character)
        _check_inside(root, wanted)
        paths = [wanted] if _briefly(wanted.is_file) else []
        missing = None if paths else wanted.stem
    characters = []
    for path in paths:
        text = _patiently(partial(_read, path), path.name)
        entry: dict[str, Any] = {
            "name": path.stem,
            "file": f"{CHARACTERS_DIR}/{path.name}",
            "fields": character_fields(text),
        }
        if len(paths) == 1:
            entry["text"] = text
        characters.append(entry)
    result: dict[str, Any] = {
        "folder": str(root),
        "rules": _patiently(partial(_read, root / "rules.md"), "rules.md"),
        "notes": _patiently(partial(_read, root / "notes.md"), "notes.md"),
        "characters": characters,
    }
    shown = [root / name for name in _TEMPLATES] + (paths if len(paths) == 1 else [])
    cut = [p.name for p in shown if _patiently(p.stat, p.name).st_size > MAX_FILE_BYTES]
    if cut:
        result["truncated"] = cut
    if missing:
        result["missing_character"] = missing
        result["character_template"] = CHARACTER_TEMPLATE.format(name=missing)
    return result


def _back_up(root: Path, target: Path, data: bytes) -> Path:
    in_root = target.parent == root
    stem = target.stem if in_root else f"{target.parent.name}-{target.stem}"
    stamp = datetime.now()
    # The clock may have been set back: the newest version still sorts last.
    with suppress(OSError, ValueError, OverflowError):
        for last in _backups(root / BACKUP_DIR, stem)[-1:]:
            taken = datetime.strptime(last.stem[-len(_STAMP_EXAMPLE) :], _STAMP)
            stamp = max(stamp, taken + timedelta(microseconds=1))
    backup = root / BACKUP_DIR / f"{stem}-{stamp.strftime(_STAMP)}.md"
    # Private from the first byte, and under its final name only when it is complete.
    fd, tmp = tempfile.mkstemp(dir=backup.parent, prefix=".", suffix=".tmp")
    try:
        _fill(fd, data)
        _copy_access(target, tmp)
        _patiently(partial(os.replace, tmp, backup), target.name)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
    return backup


def _backups(folder: Path, stem: str) -> list[Path]:
    """The backups of one file, oldest first."""
    own = re.compile(re.escape(stem) + r"-\d{8}-\d{6}-\d{6}\.md")
    return sorted(p for p in folder.iterdir() if own.fullmatch(p.name))


def _prune_backups(newest: Path) -> None:
    """Keep the last versions of the file `newest` belongs to."""
    stem = newest.stem[: -len(f"-{_STAMP_EXAMPLE}")]
    others = [p for p in _backups(newest.parent, stem) if p != newest]
    for path in others[: -(MAX_BACKUPS_PER_FILE - 1)]:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def write_notes(
    file: str,
    content: str | None,
    *,
    mode: Literal["append", "replace"] = "append",
    fields: dict[str, str] | None = None,
    folder: Path | None = None,
) -> dict[str, Any]:
    """Append to or replace one notes file. Text that goes away is backed up first.

    For character files, `fields` sets the labelled lines, and a replace keeps the ones the new
    text leaves out. Replacing with empty content resets the file to its template."""
    if mode not in ("append", "replace"):
        raise ValueError("mode must be 'append' or 'replace'.")
    root = ensure_notes(folder)
    with _write_lock(root):
        target = _target(root, file)
        _check_inside(root, target)
        is_character = target.parent == root / CHARACTERS_DIR
        if fields and not is_character:
            raise ValueError("fields only apply to characters/<name>.md.")
        template = (
            CHARACTER_TEMPLATE.format(name=target.stem) if is_character else _TEMPLATES[target.name]
        )
        raw = _patiently(partial(_read_bytes, target), target.name) if target.is_file() else b""
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(
                f"{target.name} is over {MAX_FILE_BYTES // 1000} KB, more than this tool reads. "
                "Ask the player to shorten it in a text editor; nothing was changed."
            )
        body = (content or "").replace("\r\n", "\n").strip()
        reset = mode == "replace" and content is not None and not body
        if not body and not fields and not reset:
            raise ValueError("Nothing to write: give content or fields.")
        readable = True
        try:
            old = _decode(raw, errors="strict") or template
        except UnicodeDecodeError:
            if mode != "replace" or content is None:
                raise ValueError(
                    f"{target.name} is not saved as UTF-8. Ask the player to save it as UTF-8 "
                    "in a text editor; nothing was changed."
                ) from None
            old, readable = _decode(raw), False
        if reset:
            new = template
        elif not body:
            new = old
        elif mode == "append":
            new = f"{old.rstrip()}\n\n{body}\n"
        else:
            new = f"{body}\n"
            if is_character:
                named = _labelled_lines(new)
                kept = {k: v for k, v in character_fields(old).items() if k not in named}
                if kept:
                    new = set_character_fields(new, kept, target.stem)
        if fields:
            new = set_character_fields(new, fields, target.stem)
        newline = "\r\n" if b"\r\n" in raw else "\n"
        data = new.replace("\n", newline).encode("utf-8")
        size = len(data)
        if size > MAX_FILE_BYTES:
            raise ValueError(
                f"{target.name} would exceed {MAX_FILE_BYTES // 1000} KB; "
                "shorten it with mode='replace'."
            )
        result: dict[str, Any] = {
            "ok": True,
            "file": target.relative_to(root).as_posix(),
            "mode": mode,
            "bytes": size,
        }
        if target.exists() and not os.access(target, os.W_OK):
            raise PermissionError(f"{target.name} is write-protected; nothing was changed.")
        kept_all = readable and new.startswith(old.rstrip())
        backup = _back_up(root, target, raw) if raw and not kept_all else None
        try:
            _replace_file(target, data, raw)
        except BaseException:
            if backup:
                with suppress(OSError):
                    backup.unlink()
            raise
        if backup:
            with suppress(OSError):  # the text is saved; old backups can wait
                _prune_backups(backup)
            result["backup"] = f"{BACKUP_DIR}/{backup.name}"
    if is_character:
        result["fields"] = character_fields(new)
    return result


def _existing_characters(folder: Path | None = None) -> list[tuple[str, dict[str, str]]]:
    """Name and fields of each character file, without creating anything."""
    out = []
    # An unreadable folder must not break a price check or an import.
    with suppress(OSError, RuntimeError):
        for path in _character_files(folder or notes_dir()):
            with suppress(OSError):
                text = _patiently(partial(_read, path), path.name)
                out.append((path.stem, character_fields(text)))
    return out


def trade_accounts(folder: Path | None = None) -> list[str]:
    """Trade accounts named in the character files (`- Trade account: Name#1234`)."""
    seen: dict[str, None] = {}
    for _name, fields in _existing_characters(folder):
        for account in fields.get("trade_account", "").split(","):
            if account.strip() and account.strip().lower() != "none":
                seen.setdefault(account.strip(), None)
    return list(seen)


def character_for_build(build_name: str, folder: Path | None = None) -> dict[str, Any] | None:
    """The character whose `PoB build` line, or else whose file name, matches a PoB2 build name.
    Several with the same `PoB build` count as no match."""
    wanted = build_name.strip().removesuffix(".xml")
    known = _existing_characters(folder)
    by_line = [
        c for c in known if _same_name(c[1].get("pob_build", "").removesuffix(".xml"), wanted)
    ]
    matches = by_line or [c for c in known if _same_name(c[0], wanted)]
    if not wanted or len(matches) != 1:
        return None
    return {"name": matches[0][0], "fields": matches[0][1]}
