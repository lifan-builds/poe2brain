# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import (
    GameRealm,
    get_preferred_language,
    set_game_realm,
    set_preferred_language,
)
from poe2brain.i18n import resolve_entity
from poe2brain.mcp import common, knowledge_tools

NAMES = [
    ("ru", "Искра", "Астраментис", "Звёздный амулет", "Иммунитет к хаосу"),
    ("ko", "전기불꽃", "별의 보석", "별의 목걸이", "카오스 면역"),
    ("ja", "スパーク", "アストラメンティス", "星のアミュレット", "カオスイノキュレイション"),
]


@pytest.fixture(autouse=True)
def isolated_locale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    set_game_realm(GameRealm.INTERNATIONAL)


@pytest.mark.parametrize("lang,gem,unique,base,keystone", NAMES)
def test_official_names_round_trip_and_query(
    lang: str, gem: str, unique: str, base: str, keystone: str
) -> None:
    entities = [
        ("gem", "Spark", gem),
        ("unique", "Astramentis", unique),
        ("base_item", "Stellar Amulet", base),
        ("keystone", "Chaos Inoculation", keystone),
    ]
    for kind, en, name in entities:
        assert resolve_entity(en, category=kind, target_locale=lang) == name
        assert resolve_entity(name, category=kind) == en

    assert get_preferred_language() == "en"
    batch = knowledge_tools.poe2_search_knowledge(queries=[x[2] for x in entities], limit=1)
    assert [q["results"][0]["title"] for q in batch["queries"]] == [x[1] for x in entities]
    assert "names_i18n" not in batch

    set_preferred_language(lang)
    search = knowledge_tools.poe2_search_knowledge(keystone, category="keystone", limit=1)
    assert search["names_i18n"]["keystone"]["Chaos Inoculation"] == keystone
    assert "names_zh" not in search


def test_language_switch_and_cli_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    for lang, gem, _, _, _ in NAMES:
        result = runner.invoke(app, ["lang", lang, "--json"])
        assert result.exit_code == 0, result.output
        assert lang in json.loads(result.stdout)["supported"]
        assert get_preferred_language() == lang
        display = runner.invoke(app, ["wiki", "gem", "Spark"])
        assert display.exit_code == 0, display.output
        assert gem in display.stdout and "English" in display.stdout
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    assert get_preferred_language() == "en"
    translation = runner.invoke(app, ["translate", "Spark", "--to", "ru,ko,ja", "--json"])
    assert json.loads(translation.stdout)["translations"] == {r[0]: r[1] for r in NAMES}
    assert resolve_entity("Unknown Entity", target_locale="ru") is None


def test_safe_tool_call_localized_override() -> None:
    set_preferred_language("ko")
    report = common._safe_tool_call(
        lambda: {"main_skill": "Spark", "keystones": ["Chaos Inoculation"]},
        lang="ja",
    )
    assert report["names_locale"] == "ja"
    assert report["names_i18n"]["skill"]["Spark"] == "スパーク"
    assert report["names_i18n"]["keystone"]["Chaos Inoculation"] == NAMES[2][-1]
    assert get_preferred_language() == "ko"
    zh = common._safe_tool_call(lambda: {"main_skill": "Spark"}, lang="zh-CN")
    assert zh["names_zh"]["skill"]["Spark"] == "电球"
    assert "names_i18n" not in zh


def test_shared_han_label_respects_language_preference() -> None:
    set_preferred_language("zh-TW")
    assert resolve_entity("切除", category="gem") == "Excise"
    set_preferred_language("ja")
    assert resolve_entity("切除", category="gem") == "Excision"
