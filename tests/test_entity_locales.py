# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_common import _fast_preferred_lang
from poe2brain.config import GameRealm, get_preferred_language
from poe2brain.i18n import resolve_entity
from poe2brain.mcp import common, core_tools, knowledge_tools, pob_tools, trade_tools
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item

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
    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL)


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

    # Input recognition is independent of the selected output language.
    assert get_preferred_language() == "en"
    batch = core_tools.poe2_search_knowledge(queries=[x[2] for x in entities], limit=1)
    assert [q["results"][0]["title"] for q in batch["queries"]] == [x[1] for x in entities]
    assert "names_i18n" not in batch
    assert knowledge_tools.poe2_inspect_gem(gem)["name"] == "Spark"
    assert knowledge_tools.poe2_inspect_unique(unique)["name"] == "Astramentis"
    assert knowledge_tools.poe2_inspect_base(base)["name"] == "Stellar Amulet"
    english = knowledge_tools.poe2_explain_mechanic("Chaos Inoculation")

    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL, lang=lang)
    card = knowledge_tools.poe2_explain_mechanic(keystone)
    assert card["topic"] == card["entity"]["name"] == "Chaos Inoculation"
    assert card["facts"] == english["facts"]
    assert card["names_i18n"]["keystone"]["Chaos Inoculation"] == keystone
    assert "English" in card["language_notice"]
    assert knowledge_tools.poe2_inspect_gem("Spark")["names_i18n"]["gem"]["Spark"] == gem
    item = knowledge_tools.poe2_inspect_unique(unique)
    assert item["names_i18n"]["unique"]["Astramentis"] == unique
    assert item["names_i18n"]["base_item"]["Stellar Amulet"] == base
    assert "names_zh" not in item
    search = core_tools.poe2_search_knowledge(keystone, category="keystone", limit=1)
    assert search["names_i18n"]["keystone"]["Chaos Inoculation"] == keystone


@pytest.mark.parametrize("gem,unique,base", [row[1:4] for row in NAMES])
def test_trade_nameplates(gem: str, unique: str, base: str) -> None:
    text = f"Rarity: Unique\n{unique}\n{base}\n--------\nItem Level: 82"
    parsed = trade_tools.poe2_parse_item(text)
    assert parsed["name"] == "Astramentis"
    assert parsed["base_type"] == "Stellar Amulet"
    assert "Astramentis\nStellar Amulet" in parsed["pob_item_text"]
    item = parse_clipboard_item(text, bundle=get_default_bundle())
    assert (item.name, item.base_type) == ("Astramentis", "Stellar Amulet")
    assert trade_tools.poe2_parse_item(f"Rarity: Gem\n{gem}")["name"] == "Spark"
    rare = trade_tools.poe2_parse_item(f"Rarity: Rare\n{unique}\n{base}")
    assert (rare["name"], rare["base_type"]) == (unique, "Stellar Amulet")


def test_language_switch_and_cli_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    for lang, gem, _, _, _ in NAMES:
        result = runner.invoke(app, ["lang", lang, "--json"])
        assert result.exit_code == 0, result.output
        assert lang in json.loads(result.stdout)["supported"]
        assert get_preferred_language() == _fast_preferred_lang() == lang
        assert knowledge_tools.poe2_inspect_gem("Spark")["names_locale"] == lang
        display = runner.invoke(app, ["wiki", "gem", "Spark"])
        assert display.exit_code == 0, display.output
        assert gem in display.stdout and "English" in display.stdout
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    assert get_preferred_language() == _fast_preferred_lang() == "en"
    assert "names_i18n" not in knowledge_tools.poe2_inspect_gem("Искра")
    translation = runner.invoke(app, ["translate", "Spark", "--to", "ru,ko,ja", "--json"])
    assert json.loads(translation.stdout)["translations"] == {r[0]: r[1] for r in NAMES}
    assert resolve_entity("Unknown Entity", target_locale="ru") is None


async def test_mcp_lang_override_and_typed_names(monkeypatch: pytest.MonkeyPatch) -> None:
    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL, lang="ko")
    service = Mock()
    stats = {
        "character_name": "Spark",
        "main_skill": "Spark",
        "keystones": ["Chaos Inoculation"],
        "skill_groups": {"1": "Fireball"},
    }
    service.get_stats.return_value.model_dump.return_value = stats
    monkeypatch.setattr(common, "get_build_service", lambda: service)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", Mock())
    server = common.get_mcp_server("full")
    result = await server.call_tool("poe2_pob_stats", {"lang": "ja"})
    report = json.loads(result[0].text)
    assert report["names_locale"] == "ja"
    assert report["main_skill"] == report["character_name"] == "Spark"
    assert report["names_i18n"]["skill"] == {"Spark": "スパーク", "Fireball": "ファイヤーボール"}
    assert report["names_i18n"]["keystone"]["Chaos Inoculation"] == NAMES[2][-1]
    assert get_preferred_language() == "ko"
    zh = pob_tools.poe2_pob_stats(lang="zh-CN")
    assert zh["names_zh"]["skill"]["Spark"] == "电球"
    assert "names_i18n" not in zh


def test_shared_han_label_respects_language_preference() -> None:
    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL, lang="zh-TW")
    assert resolve_entity("切除", category="gem") == "Excise"
    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL, lang="ja")
    assert resolve_entity("切除", category="gem") == "Excision"
    assert knowledge_tools.poe2_inspect_gem("切除")["name"] == "Excision"
    assert knowledge_tools.poe2_inspect_unique("贖罪")["name"] == "Redemption"
