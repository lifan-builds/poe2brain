# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Player notes: one folder of Markdown files every AI client reads and writes."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from poe2brain import notes
from poe2brain.cli import app
from poe2brain.mcp import common
from poe2brain.mcp.knowledge_tools import poe2_notes
from poe2brain.web_assistant import assistant_catalog


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "PoE2 Notes"
    monkeypatch.setenv(notes.NOTES_DIR_ENV, str(target))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    return target


def test_first_read_creates_the_folder_and_templates(folder: Path) -> None:
    result = poe2_notes()
    assert result["folder"] == str(folder)
    assert (folder / "rules.md").read_text(encoding="utf-8") == notes.RULES_TEMPLATE
    assert (folder / "notes.md").is_file() and (folder / "characters").is_dir()
    assert result["rules"].startswith("# My rules") and result["characters"] == []


def test_existing_files_are_never_overwritten(folder: Path) -> None:
    folder.mkdir()
    (folder / "rules.md").write_text("# Mine\nShort answers.\n", encoding="utf-8")
    assert poe2_notes()["rules"] == "# Mine\nShort answers.\n"


def test_character_file_fields_are_parsed(folder: Path) -> None:
    written = poe2_notes(
        action="write",
        file="characters/TestWitch.md",
        content="Prefers minions.",
    )
    assert written["ok"] and written["file"] == "characters/TestWitch.md"
    text = (folder / "characters" / "TestWitch.md").read_text(encoding="utf-8")
    assert text.startswith("# TestWitch") and text.rstrip().endswith("Prefers minions.")
    filled = text.replace("- Stage:", "- Stage: Act 3").replace(
        "- Trade account:", "- Trade account: Example#1234"
    )
    poe2_notes(action="write", file="characters/TestWitch.md", content=filled, mode="replace")
    char = poe2_notes(character="TestWitch")["characters"][0]
    assert char["fields"] == {"trade_account": "Example#1234", "stage": "Act 3"}


def test_fields_below_the_notes_heading_are_ignored() -> None:
    text = "# A\n- Stage: Maps\n\n## Notes\n- Stage: Act 1\n- Budget: 5 Div\n"
    assert notes.character_fields(text) == {"stage": "Maps"}


def test_unknown_character_returns_a_template(folder: Path) -> None:
    result = poe2_notes(character="Nobody")
    assert result["characters"] == [] and result["missing_character"] == "Nobody"
    assert result["character_template"].startswith("# Nobody")


def _backups(folder: Path, stem: str) -> list[Path]:
    return sorted((folder / ".backups").glob(f"{stem}-2*.md"))


def test_only_lost_text_is_backed_up(folder: Path) -> None:
    poe2_notes(action="write", file="notes.md", content="Likes cheap flips.")
    poe2_notes(action="write", file="notes.md", content="Hates whisper trades.")
    text = (folder / "notes.md").read_text(encoding="utf-8")
    assert "Likes cheap flips." in text and text.rstrip().endswith("Hates whisper trades.")
    assert _backups(folder, "notes") == []
    written = poe2_notes(action="write", file="notes.md", content="Short.", mode="replace")
    assert (folder / written["backup"]).read_text(encoding="utf-8") == text


def test_backup_limit_leaves_similar_names_alone(folder: Path) -> None:
    poe2_notes(action="write", character="Foo-Bar", content="keep me")
    poe2_notes(action="write", character="Foo-Bar", content="new", mode="replace")
    for i in range(notes.MAX_BACKUPS_PER_FILE + 3):
        poe2_notes(action="write", character="Foo", content=f"text {i}", mode="replace")
    assert len(_backups(folder, "characters-Foo")) == notes.MAX_BACKUPS_PER_FILE
    assert len(_backups(folder, "characters-Foo-Bar")) == 1


def test_the_newest_backup_survives_a_clock_set_back(folder: Path) -> None:
    poe2_notes(action="write", file="notes.md", content="first", mode="replace")
    for i in range(notes.MAX_BACKUPS_PER_FILE):
        (folder / ".backups" / f"notes-20990101-000000-{i:06}.md").write_text(f"later {i}")
    for old in ("first", "second", "third"):
        assert (folder / "notes.md").read_text(encoding="utf-8") == f"{old}\n"
        new = {"first": "second", "second": "third", "third": "fourth"}[old]
        written = poe2_notes(action="write", file="notes.md", content=new, mode="replace")
        assert (folder / written["backup"]).read_text(encoding="utf-8") == f"{old}\n"
        assert _backups(folder, "notes")[-1] == folder / written["backup"]
        assert len(_backups(folder, "notes")) == notes.MAX_BACKUPS_PER_FILE
    # A made-up name that is no date, or the last possible one, must not stop a save.
    for stamp in ("99991231-235959-999999", "99999999-999999-999999"):
        (folder / ".backups" / f"notes-{stamp}.md").write_text("odd")
        written = poe2_notes(action="write", file="notes.md", content=stamp, mode="replace")
        assert (folder / written["backup"]).is_file()


def test_empty_replace_resets_the_file(folder: Path) -> None:
    poe2_notes(action="write", file="notes.md", content="Secret.")
    result = poe2_notes(action="write", file="notes.md", content="", mode="replace")
    assert result["ok"] and result["backup"]
    assert (folder / "notes.md").read_text(encoding="utf-8") == notes.NOTES_TEMPLATE
    assert "error" in poe2_notes(action="write", file="notes.md", content="")


def test_writing_without_the_write_action_is_an_error(folder: Path) -> None:
    result = poe2_notes(file="notes.md", content="remember me")
    assert "action='write'" in str(result["error"])
    both = poe2_notes(action="write", file="notes.md", character="A", content="x")
    assert "error" in both and "error" in poe2_notes(action="write", file="", content="x")


@pytest.mark.parametrize("name", ["女巫", "Jürgen", "Ведьма", "_Under"])
def test_names_in_any_script(folder: Path, name: str) -> None:
    assert poe2_notes(action="write", character=name, content="hello")["ok"]
    assert "hello" in poe2_notes(character=name)["characters"][0]["text"]


def test_names_ignore_case_and_refuse_windows_devices(folder: Path) -> None:
    poe2_notes(action="write", character="Witchy", content="one")
    written = poe2_notes(action="write", character="witchy", content="two")
    assert written["file"] == "characters/Witchy.md"
    assert "error" in poe2_notes(action="write", character="NUL", content="x")


def test_hand_made_files_are_found_whatever_their_name(folder: Path) -> None:
    poe2_notes()
    for name in ("Witch (HC)", "Spark v2.1"):
        (folder / "characters" / f"{name}.md").write_text(f"text of {name}", encoding="utf-8")
        assert poe2_notes(character=name)["characters"][0]["text"] == f"text of {name}"
        assert poe2_notes(action="write", file=f"characters/{name}.md", content="more")["ok"]


def test_write_protected_and_non_utf8_files(folder: Path) -> None:
    poe2_notes()
    path = folder / "notes.md"
    path.write_bytes("Für später".encode("cp1252"))
    assert "UTF-8" in str(poe2_notes(action="write", file="notes.md", content="x")["error"])
    written = poe2_notes(action="write", file="notes.md", content="new", mode="replace")
    assert (folder / written["backup"]).read_bytes() == "Für später".encode("cp1252")
    # The unreadable letters are lost even when the new text starts with what could be read.
    path.write_bytes("Für später".encode("cp1252"))
    longer = "F\ufffdr sp\ufffdter, more"
    written = poe2_notes(action="write", file="notes.md", content=longer, mode="replace")
    assert (folder / written["backup"]).read_bytes() == "Für später".encode("cp1252")
    poe2_notes(action="write", file="notes.md", content="new", mode="replace")
    path.chmod(0o444)
    try:
        assert "error" in poe2_notes(action="write", file="notes.md", content="x")
        assert path.read_text(encoding="utf-8") == "new\n"
    finally:
        path.chmod(0o644)


def test_a_failed_write_keeps_the_old_file(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    poe2_notes(action="write", file="notes.md", content="Important.")
    before = (folder / "notes.md").read_bytes()

    def full_disk(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(notes.os, "replace", full_disk)
    assert "error" in poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert (folder / "notes.md").read_bytes() == before
    assert not list(folder.glob("*.tmp")) and not list(folder.glob(".*.tmp"))


@pytest.mark.parametrize("left_out_of", [1, 2])
def test_a_character_left_out_of_one_listing_is_still_found(
    folder: Path, monkeypatch: pytest.MonkeyPatch, left_out_of: int
) -> None:
    for name in ("Anna", "Witch"):
        poe2_notes(action="write", character=name, content="x")
    real, calls = Path.glob, []

    def glob(self: Path, pattern: str) -> list[Path]:
        calls.append(pattern)
        return [p for p in real(self, pattern) if len(calls) != left_out_of or p.stem != "Witch"]

    waits: list[int] = []
    monkeypatch.setattr(notes.time, "sleep", lambda _seconds: waits.append(len(calls)))
    monkeypatch.setattr(Path, "glob", glob)
    assert [c["name"] for c in poe2_notes()["characters"]] == ["Anna", "Witch"]
    assert waits == [1]  # a pause between the two, so both cannot fall into the same gap


def test_a_file_denied_for_a_moment_does_not_stop_a_read(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before Python 3.14 these two raise when Windows denies access to a file being swapped."""
    poe2_notes(action="write", character="Witch", content="x", fields={"trade_account": "Me#1"})

    def denied(real: Callable[..., bool]) -> Callable[..., bool]:
        def check(self: Path) -> bool:
            if self.suffix == ".md":
                raise PermissionError(13, "Access is denied", str(self))
            return real(self)

        return check

    monkeypatch.setattr(Path, "exists", denied(Path.exists))
    monkeypatch.setattr(Path, "is_dir", denied(Path.is_dir))
    assert [c["name"] for c in poe2_notes()["characters"]] == ["Witch"]
    assert notes.trade_accounts() == ["Me#1"]


def test_names_that_differ_only_in_case_keep_their_order(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder.mkdir()
    names = ["WITCH", "WITch", "Witch", "witch"]
    paths = [folder / "characters" / f"{name}.md" for name in names]
    for order in (paths, paths[::-1]):
        monkeypatch.setattr(Path, "glob", lambda _self, _pattern, order=order: order)
        monkeypatch.setattr(Path, "is_file", lambda _self: True)
        found = [p.stem for p in notes._character_files(folder)]
        # Windows takes all four for the same file.
        assert found == names if sys.platform != "win32" else len(found) == 1


def test_a_file_being_swapped_is_not_taken_for_missing(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows can say "not found" for a moment while another client saves the file."""
    poe2_notes(action="write", character="Witch", content="x", fields={"trade_account": "Me#1"})
    poe2_notes(action="write", character="Monk", content="x")
    monkeypatch.setattr(notes.time, "sleep", lambda _seconds: None)
    real_read, real_is_file, seen = notes._read_bytes, Path.is_file, set()

    def first_time(what: str, path: Path) -> bool:
        new = path.suffix == ".md" and (what, path) not in seen
        seen.add((what, path))
        return new

    def read(path: Path) -> bytes:
        if first_time("read", path):
            raise FileNotFoundError("[WinError 2]")
        return real_read(path)

    monkeypatch.setattr(notes, "_read_bytes", read)
    monkeypatch.setattr(
        Path, "is_file", lambda self: not first_time("is_file", self) and real_is_file(self)
    )
    assert [c["name"] for c in poe2_notes()["characters"]] == ["Monk", "Witch"]
    seen.clear()
    assert "text" in poe2_notes(character="Witch")["characters"][0]
    seen.clear()
    assert notes.trade_accounts() == ["Me#1"]
    # Found in the list, but gone for a moment right after it.
    calls = iter([True, True, False])
    witch = folder / "characters" / "Witch.md"
    monkeypatch.setattr(
        Path, "is_file", lambda self: next(calls, True) if self == witch else real_is_file(self)
    )
    assert "missing_character" not in poe2_notes(character="Witch")


def test_a_busy_lock_is_asked_often_and_explained_in_the_end(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' own waiting asks once a second and loses against a client that saves a lot."""
    poe2_notes()
    clock = [0.0]
    free_after = [1.0]
    asked: list[float] = []

    def locking(_fd: int, mode: int, _bytes: int) -> None:
        assert mode == 2  # the kind that does not wait
        asked.append(clock[0])
        if clock[0] < free_after[0]:
            raise OSError(13, "Permission denied")

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setitem(sys.modules, "fcntl", None)
    fake = SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking)
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(notes, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: clock[0]))
    assert poe2_notes(action="write", file="notes.md", content="waited")["ok"]
    assert 50 <= len(asked) and 1.0 <= asked[-1] < 1.1
    free_after[0] = float("inf")
    failed = poe2_notes(action="write", file="notes.md", content="lost")
    assert "Another AI client is saving" in str(failed["error"])
    assert "HTTP" not in failed["error_code"]
    assert clock[0] - 1.1 < notes.LOCK_SECONDS + 1
    assert "lost" not in (folder / "notes.md").read_text(encoding="utf-8")


def test_text_is_on_the_disk_before_a_file_gets_its_name(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes()
    steps: list[str] = []
    real_sync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(notes.os, "fsync", lambda fd: (steps.append("disk"), real_sync(fd))[1])
    monkeypatch.setattr(
        notes.os, "replace", lambda a, b: (steps.append("name"), real_replace(a, b))[1]
    )
    assert "backup" in poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert steps == ["disk", "name", "disk", "name"]


@pytest.mark.parametrize("step", ["read", "replace"])
def test_a_file_held_by_another_program(
    folder: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Windows refuses both while an editor or a scanner holds the file."""
    poe2_notes(action="write", file="notes.md", content="Important.")
    real = notes._read_bytes if step == "read" else notes.os.replace
    # A save reads twice: once to edit, once to compare right before the swap.
    refusals = iter([True, True, False] + [False] * (step == "read"))

    def held(*args: object) -> object:
        if next(refusals, True):
            raise PermissionError("[WinError 32]")
        return real(*args)

    where, name = (notes, "_read_bytes") if step == "read" else (notes.os, "replace")
    monkeypatch.setattr(notes.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(where, name, held)
    assert poe2_notes(action="write", file="notes.md", content="Saved.")["ok"]
    failed = poe2_notes(action="write", file="notes.md", content="Lost.")
    assert "open in another program" in str(failed["error"])
    monkeypatch.undo()
    text = (folder / "notes.md").read_text(encoding="utf-8")
    assert "Important." in text and "Saved." in text and "Lost." not in text


def test_a_new_backup_held_by_a_scanner_is_waited_for(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes(action="write", file="notes.md", content="Old.", mode="replace")
    real_replace, refusals = os.replace, iter([True, True, True])

    def held(tmp: str, path: Path) -> None:
        if path.parent.name == ".backups" and next(refusals, False):
            raise PermissionError("[WinError 32]")
        real_replace(tmp, path)

    monkeypatch.setattr(notes.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(notes.os, "replace", held)
    saved = poe2_notes(action="write", file="notes.md", content="New.", mode="replace")
    assert (folder / saved["backup"]).read_text(encoding="utf-8") == "Old.\n"


def test_two_clients_writing_at_once_lose_nothing(folder: Path) -> None:
    code = (
        "import sys; from poe2brain.notes import write_notes\n"
        "for i in range(25): write_notes('notes.md', f'{sys.argv[1]}-{i}.')"
    )
    clients = [subprocess.Popen([sys.executable, "-c", code, name]) for name in ("a", "b")]
    assert [c.wait(timeout=60) for c in clients] == [0, 0]
    text = (folder / "notes.md").read_text(encoding="utf-8")
    assert all(f"{name}-{i}." in text for name in ("a", "b") for i in range(25))


def test_a_file_too_long_to_read_is_marked_and_not_replaced(folder: Path) -> None:
    poe2_notes()
    long = "x" * notes.MAX_FILE_BYTES + "\nlast line\n"
    (folder / "notes.md").write_text(long, encoding="utf-8")
    assert poe2_notes()["truncated"] == ["notes.md"]
    assert "error" in poe2_notes(action="write", file="notes.md", content="y", mode="replace")
    assert (folder / "notes.md").read_text(encoding="utf-8") == long


def test_windows_line_endings_and_bom(folder: Path) -> None:
    poe2_notes()
    path = folder / "characters" / "A.md"
    path.write_bytes(b"\xef\xbb\xbf- **Stage:** Maps\r\n- League\xef\xbc\x9aHC\r\n")
    written = poe2_notes(action="write", character="A", content="more\r\nlines")
    assert written["fields"] == {"stage": "Maps", "league": "HC"}
    data = path.read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n") == data.count(b"\r")
    assert written["bytes"] == len(data)
    poe2_notes(action="write", file="notes.md", content="two\r\nlines")
    assert b"\r" not in (folder / "notes.md").read_bytes()


def test_several_characters_are_listed_without_their_text(folder: Path) -> None:
    poe2_notes(action="write", character="A", content="alpha", fields={"stage": "Maps"})
    assert "text" in poe2_notes()["characters"][0]
    poe2_notes(action="write", character="B", content="beta")
    listed = poe2_notes()["characters"]
    assert [c["name"] for c in listed] == ["A", "B"] and not any("text" in c for c in listed)
    assert listed[0]["fields"] == {"stage": "Maps"}
    assert "beta" in poe2_notes(character="B")["characters"][0]["text"]


@pytest.mark.parametrize(
    "bad",
    ["../evil.md", "characters/../rules.md", "characters/a/b.md", "secrets.txt", "C:/x.md"],
)
def test_writes_stay_inside_the_folder(folder: Path, bad: str) -> None:
    result = poe2_notes(action="write", file=bad, content="x")
    assert "error" in result
    assert not (folder.parent / "evil.md").exists()


def test_size_limit(folder: Path) -> None:
    result = poe2_notes(
        action="write", file="notes.md", content="x" * (notes.MAX_FILE_BYTES + 1), mode="replace"
    )
    assert "error" in result


def test_write_needs_file_and_content(folder: Path) -> None:
    assert "error" in poe2_notes(action="write", file="notes.md")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows asks the registry")
def test_default_folder_is_in_documents(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(notes.NOTES_DIR_ENV, raising=False)
    monkeypatch.delenv("XDG_DOCUMENTS_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Documents").mkdir()
    assert notes.notes_dir() == tmp_path / "Documents" / "PoE2 Notes"


def test_write_with_character_instead_of_file(folder: Path) -> None:
    written = poe2_notes(action="write", character="TestWitch", content="Likes minions.")
    assert written["ok"] and written["file"] == "characters/TestWitch.md"
    assert written["fields"] == {}


def test_fields_set_labelled_lines_and_survive_a_replace(folder: Path) -> None:
    res = poe2_notes(
        action="write", character="TestWitch", fields={"trade_account": "Example#1234"}
    )
    assert res["ok"] and res["fields"] == {"trade_account": "Example#1234"}
    # Rewriting the file as free text keeps the labelled lines tools read.
    poe2_notes(
        action="write",
        character="TestWitch",
        content="# TestWitch\nLevel 88 Infernalist, spectres.",
        mode="replace",
    )
    text = (folder / "characters" / "TestWitch.md").read_text(encoding="utf-8")
    assert "- Trade account: Example#1234" in text and "Level 88 Infernalist" in text
    # Naming one label keeps the others; a line break cannot add a line of its own.
    poe2_notes(action="write", character="TestWitch", content="- Stage: Act 3", mode="replace")
    both = poe2_notes(
        action="write", character="TestWitch", fields={"stage": "Maps\n", "budget": "5\nDivine"}
    )
    assert both["fields"] == {
        "trade_account": "Example#1234",
        "stage": "Maps",
        "budget": "5 Divine",
    }


def test_unknown_field_and_fields_outside_characters_are_refused(folder: Path) -> None:
    assert "error" in poe2_notes(action="write", character="A", fields={"account": "x"})
    assert "error" in poe2_notes(action="write", file="notes.md", fields={"stage": "x"})


def test_set_character_fields_on_a_file_without_labels() -> None:
    out = notes.set_character_fields("# A\nfree text\n\n## Notes\nkeep", {"league": "L"}, "A")
    assert out.splitlines()[:4] == ["# A", "", "- League: L", "free text"]
    assert out.rstrip().endswith("keep")


def test_trade_accounts_and_build_lookup(folder: Path) -> None:
    (folder / "characters").mkdir(parents=True)
    (folder / "characters" / "TestWitch.md").write_text(
        "# TestWitch\n- Trade account: Example#1234\n- Stage: Act 3\n- PoB build: Witch Minions\n",
        encoding="utf-8",
    )
    assert notes.trade_accounts() == ["Example#1234"]
    found = notes.character_for_build("witch minions")
    assert found and found["name"] == "TestWitch" and found["fields"]["stage"] == "Act 3"
    assert notes.character_for_build("TestWitch") == found
    assert notes.character_for_build("Other") is None


def test_lookup_is_unambiguous_and_survives_an_unreadable_folder(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes(
        action="write", character="A", fields={"pob_build": "Spark", "trade_account": "none"}
    )
    poe2_notes(action="write", character="Spark", fields={"pob_build": "Other"})
    found = notes.character_for_build("Spark.xml")
    assert found and found["name"] == "A"
    poe2_notes(action="write", character="B", fields={"pob_build": "Spark"})
    assert notes.character_for_build("Spark") is None
    assert notes.trade_accounts() == []

    def denied(*_args: object) -> None:
        raise PermissionError

    monkeypatch.setattr(notes, "_character_files", denied)
    assert notes.trade_accounts() == [] and notes.character_for_build("A") is None


def test_price_check_takes_the_trade_account_from_the_notes(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    market_fit = pytest.importorskip("poe2brain.trade.market_fit")
    monkeypatch.delenv(market_fit.OWN_ACCOUNT_ENV, raising=False)
    assert market_fit.resolve_own_accounts(None) == []
    assert not folder.exists(), "a price check must not create the notes folder"
    (folder / "characters").mkdir(parents=True)
    (folder / "characters" / "A.md").write_text("# A\n- Trade account: Me#1\n", encoding="utf-8")
    assert market_fit.resolve_own_accounts(None) == ["Me#1"]
    monkeypatch.setenv(market_fit.OWN_ACCOUNT_ENV, "Env#2")
    assert market_fit.resolve_own_accounts(None) == ["Env#2"]


def test_the_core_profile_says_how_to_reach_the_notes() -> None:
    """Called directly, the tool does not exist there; small models then gave up on it."""
    core = common.get_mcp_server("core").instructions or ""
    assert "Call poe2_notes (through poe2_module)" in core
    assert "poe2_module" not in (common.get_mcp_server("full").instructions or "")


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        if sys.platform != "win32" or not target.is_dir():
            pytest.skip("this user may not create links")
        import _winapi  # a junction needs no special rights

        _winapi.CreateJunction(str(target), str(link))


@pytest.mark.parametrize("name", ["notes.md", "characters", ".backups"])
def test_links_out_of_the_folder_are_refused(folder: Path, name: str) -> None:
    outside = folder.parent / "outside"
    outside.mkdir()
    (outside / "private.md").write_text("private", encoding="utf-8")
    folder.mkdir()
    _link(folder / name, outside / "private.md" if name == "notes.md" else outside)
    for result in (poe2_notes(), poe2_notes(action="write", file="notes.md", content="x")):
        assert "outside the notes folder" in str(result["error"])
    assert [p.name for p in outside.iterdir()] == ["private.md"]
    assert (outside / "private.md").read_text(encoding="utf-8") == "private"


def test_a_linked_character_is_neither_read_nor_written(folder: Path) -> None:
    poe2_notes()
    private = folder.parent / "private.md"
    private.write_text("- Trade account: Private#1", encoding="utf-8")
    _link(folder / "characters" / "Linked.md", private)
    assert poe2_notes()["characters"] == [] and notes.trade_accounts() == []
    assert "error" in poe2_notes(action="write", character="Linked", content="x", mode="replace")
    assert "Private" not in str(poe2_notes(character="Linked"))
    assert private.read_text(encoding="utf-8") == "- Trade account: Private#1"


@pytest.mark.parametrize("prefixed", ["file", "folder"])
def test_the_long_path_prefix_of_windows_is_no_link(
    folder: Path, monkeypatch: pytest.MonkeyPatch, prefixed: str
) -> None:
    """Windows returns `\\\\?\\C:\\...` when another client swaps the file at that moment."""
    poe2_notes(action="write", character="Witch", content="old", fields={"stage": "Maps"})
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        path = real_resolve(self, strict)
        return Path(f"\\\\?\\{path}") if (path == folder) == (prefixed == "folder") else path

    monkeypatch.setattr(Path, "resolve", resolve)
    assert poe2_notes(action="write", file="notes.md", content="saved")["ok"]
    assert poe2_notes(action="write", character="Witch", content="saved too")["ok"]
    result = poe2_notes()
    assert "saved" in result["notes"]
    assert result["characters"][0]["fields"] == {"stage": "Maps"}
    assert "saved too" in result["characters"][0]["text"]


@pytest.mark.parametrize(
    ("resolved", "expected"),
    [
        ("\\\\?\\C:\\Notes\\rules.md", "C:\\Notes\\rules.md"),
        ("\\\\?\\UNC\\nas\\share\\rules.md", "\\\\nas\\share\\rules.md"),
        ("C:\\Notes\\rules.md", "C:\\Notes\\rules.md"),
    ],
)
def test_the_prefix_is_taken_off_local_and_network_paths(
    monkeypatch: pytest.MonkeyPatch, resolved: str, expected: str
) -> None:
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Path(resolved))
    assert str(notes._real(Path("x"))) == expected


def test_the_whole_folder_may_be_a_link(folder: Path) -> None:
    synced = folder.parent / "synced"
    synced.mkdir()
    _link(folder, synced)
    assert poe2_notes(action="write", file="notes.md", content="hello")["ok"]
    assert "hello" in (synced / "notes.md").read_text(encoding="utf-8")


def test_an_edit_saved_meanwhile_is_not_overwritten(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes()
    path = folder / "notes.md"
    make = notes.tempfile.mkstemp

    def editor_saves_now(**kwargs: object) -> tuple[int, str]:
        path.write_text("typed by hand", encoding="utf-8")
        return make(**kwargs)

    monkeypatch.setattr(notes.tempfile, "mkstemp", editor_saves_now)
    result = poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert "changed in another program" in str(result["error"])
    assert path.read_text(encoding="utf-8") == "typed by hand"
    assert _backups(folder, "notes") == []


def test_failed_writes_do_not_use_up_the_backups(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(notes.MAX_BACKUPS_PER_FILE + 1):
        poe2_notes(action="write", file="notes.md", content=f"text {i}", mode="replace")
    before = _backups(folder, "notes")

    def full_disk(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(notes.os, "replace", full_disk)
    assert "error" in poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert _backups(folder, "notes") == before


def test_a_folder_called_characters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(notes.NOTES_DIR_ENV, str(tmp_path / "characters"))
    poe2_notes(action="write", file="notes.md", content="x")
    assert poe2_notes(action="write", file="notes.md", content="", mode="replace")["ok"]
    text = (tmp_path / "characters" / "notes.md").read_text(encoding="utf-8")
    assert text == notes.NOTES_TEMPLATE
    assert "error" in poe2_notes(action="write", file="notes.md", fields={"stage": "Maps"})


def test_a_save_does_not_need_the_game_database(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.i18n import resolver

    def broken(*_args: object) -> None:
        raise OSError("no database")

    monkeypatch.setenv("POE2BRAIN_LANG", "ko")
    monkeypatch.setattr(resolver, "localize_report", broken)
    assert poe2_notes(action="write", file="notes.md", content="hello")["ok"]
    for args in (["notes", "path"], ["notes", "path", "--json"]):
        shown = CliRunner().invoke(app, args)
        assert shown.exit_code == 0
        assert len(shown.output.splitlines()) == 1, "no notice about translated names"


def test_the_command_line_says_when_a_file_is_cut(folder: Path) -> None:
    poe2_notes()
    (folder / "notes.md").write_text("x" * (notes.MAX_FILE_BYTES + 1), encoding="utf-8")
    shown = CliRunner().invoke(app, ["notes", "show"])
    assert shown.exit_code == 0 and "only the first 64 KB are shown: notes.md" in shown.output


def test_the_web_page_assistant_cannot_reach_the_notes(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_MCP_PROFILE", "full")
    assert "poe2_notes" not in str(assistant_catalog())


def test_a_linked_lock_file_is_refused(folder: Path) -> None:
    (folder / ".backups").mkdir(parents=True)
    _link(folder / ".backups" / ".lock", folder.parent / "elsewhere")
    assert "error" in poe2_notes(action="write", file="notes.md", content="x")
    assert not (folder.parent / "elsewhere").exists()


def test_clients_starting_together_the_first_time_all_save(folder: Path) -> None:
    code = (
        "import sys; from poe2brain.notes import write_notes; write_notes('notes.md', sys.argv[1])"
    )
    for attempt in range(5):
        env = {**os.environ, notes.NOTES_DIR_ENV: str(folder / str(attempt))}
        clients = [
            subprocess.Popen([sys.executable, "-c", code, f"from-{i}."], env=env) for i in range(6)
        ]
        assert [c.wait(timeout=60) for c in clients] == [0] * 6
        text = (folder / str(attempt) / "notes.md").read_text(encoding="utf-8")
        assert text.startswith("# Notes") and all(f"from-{i}." in text for i in range(6))


def test_a_template_is_never_seen_half_written(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bytes] = []
    swap = notes.os.replace

    def look_first(source: str, target: Path) -> None:
        seen.append(target.read_bytes() if target.exists() else b"missing")
        swap(source, target)

    monkeypatch.setattr(notes.os, "replace", look_first)
    poe2_notes()
    assert seen == [b"missing", b"missing"]


def test_trouble_with_backups_keeps_saves_and_reports_right(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes()

    def no_listing(_newest: Path) -> None:
        raise PermissionError("no listing")

    with monkeypatch.context() as patch:
        patch.setattr(notes, "_prune_backups", no_listing)
        saved = poe2_notes(action="write", file="notes.md", content="new", mode="replace")
    assert saved["ok"] and (folder / saved["backup"]).is_file()
    before = _backups(folder, "notes")
    real_open = os.fdopen

    def disk_full(fd: int, mode: str) -> object:
        with real_open(fd, mode) as file:
            file.write(b"par")
        raise OSError("No space left on device")

    monkeypatch.setattr(notes.os, "fdopen", disk_full)
    assert "error" in poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert _backups(folder, "notes") == before
    assert (folder / "notes.md").read_text(encoding="utf-8") == "new\n"
    assert not [p for p in folder.rglob("*.tmp")]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_new_files_and_backups_are_private_to_the_player(folder: Path) -> None:
    poe2_notes(action="write", character="A", content="x")
    poe2_notes(action="write", file="notes.md", content="new", mode="replace")
    files = [p for p in folder.rglob("*.md")]
    assert len(files) == 4
    assert {p.stat().st_mode & 0o777 for p in files} == {0o600}
    # The player's own choice for an existing file is kept, also for its backups.
    (folder / "notes.md").chmod(0o640)
    saved = poe2_notes(action="write", file="notes.md", content="other", mode="replace")
    assert (folder / "notes.md").stat().st_mode & 0o777 == 0o640
    assert (folder / saved["backup"]).stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_backup_is_private_before_it_has_any_text(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    poe2_notes()
    modes: list[int] = []
    real_open = os.fdopen

    def look_first(fd: int, mode: str) -> object:
        modes.append(os.fstat(fd).st_mode & 0o777)
        return real_open(fd, mode)

    monkeypatch.setattr(notes.os, "fdopen", look_first)
    assert "backup" in poe2_notes(action="write", file="notes.md", content="x", mode="replace")
    assert modes == [0o600, 0o600]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
@pytest.mark.parametrize("allowed", [True, False])
def test_a_shared_file_is_not_opened_to_another_group(
    folder: Path, monkeypatch: pytest.MonkeyPatch, allowed: bool
) -> None:
    poe2_notes(action="write", file="notes.md", content="old", mode="replace")
    (folder / "notes.md").chmod(0o640)
    group = (folder / "notes.md").stat().st_gid
    real_stat = os.stat
    asked: list[tuple[int, int]] = []

    def other_group(path: object, **kwargs: object) -> object:
        info = real_stat(path, **kwargs)  # type: ignore[call-overload]
        if not str(path).endswith(".tmp"):
            return info
        return os.stat_result((*info[:5], group + 1, *info[6:]))

    def chown(_path: str, uid: int, gid: int) -> None:
        asked.append((uid, gid))
        if not allowed:
            raise PermissionError("not a member")

    monkeypatch.setattr(notes.os, "stat", other_group)
    monkeypatch.setattr(notes.os, "chown", chown)
    saved = poe2_notes(action="write", file="notes.md", content="new", mode="replace")
    monkeypatch.undo()
    assert asked == [(-1, group), (-1, group)]
    for path in (folder / "notes.md", folder / saved["backup"]):
        assert path.stat().st_mode & 0o777 == (0o640 if allowed else 0o600)
