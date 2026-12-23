# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Player notes: one folder of Markdown files every AI client reads and writes."""

from __future__ import annotations

from pathlib import Path

import pytest

from poe2brain import notes
from poe2brain.mcp.knowledge_tools import poe2_notes


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "PoE2 Notes"
    monkeypatch.setenv(notes.NOTES_DIR_ENV, str(target))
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


def test_append_keeps_a_backup(folder: Path) -> None:
    poe2_notes(action="write", file="notes.md", content="Likes cheap flips.")
    poe2_notes(action="write", file="notes.md", content="Hates whisper trades.")
    text = (folder / "notes.md").read_text(encoding="utf-8")
    assert "Likes cheap flips." in text and text.rstrip().endswith("Hates whisper trades.")
    assert len(list((folder / ".backups").glob("notes-*.md"))) == 2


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


def test_default_folder_is_in_documents(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(notes.NOTES_DIR_ENV, raising=False)
    monkeypatch.delenv("XDG_DOCUMENTS_DIR", raising=False)
    for plat in ("win32", "darwin", "linux"):
        (tmp_path / "Documents").mkdir(exist_ok=True)
        assert notes.notes_dir(platform_override=plat, home_dir=tmp_path) == (
            tmp_path / "Documents" / "PoE2 Notes"
        )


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
    both = poe2_notes(
        action="write", character="TestWitch", fields={"stage": "Maps", "budget": "5 Divine"}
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


def test_stage_check() -> None:
    assert notes.stage_check("Act 3", -60)
    assert notes.stage_check("Act 3", -20) is None
    assert notes.stage_check("Maps", -60) is None
    assert notes.stage_check("Act 3", None) is None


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
