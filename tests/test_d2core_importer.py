# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline d2core.com planner importer and zero-engine notes reader tests."""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.http import Poe2HttpClient
from poe2brain.pob import d2core
from poe2brain.pob.d2core import (
    APP_ACCESS_KEY_ENV,
    D2CORE_API_URL,
    build_d2core_notes,
    d2core_plan_to_pob2_xml,
    d2core_plan_to_spec,
    html_to_markdown,
    import_d2core_planner,
    parse_d2core_planner_url,
    read_d2core_notes,
    redact_secrets,
    safe_markdown_url,
)
from poe2brain.pob.guide_importers import import_guide_url, is_supported_guide_url
from poe2brain.pob.tree_urls import GuideImportError, match_guide_url

FIXTURES = Path(__file__).parent / "fixtures" / "d2core"
URL = "https://www.d2core.com/poe2/planner?bd=Fx10"


def _plan() -> dict[str, Any]:
    return json.loads((FIXTURES / "plan_poe2_1_0.json").read_text(encoding="utf-8"))["data"]


def _comments() -> dict[str, Any]:
    return json.loads((FIXTURES / "comments.json").read_text(encoding="utf-8"))


def _envelope(payload: Any) -> dict[str, Any]:
    return {"requestId": "fixture", "data": {"response_data": json.dumps(payload)}}


def _client(
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    seen: list[httpx.Request] | None = None,
) -> Poe2HttpClient:
    def default(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        body = json.loads(request.content)
        if body["function_name"] == "function-planner-queryplandetail":
            return httpx.Response(200, json=_envelope({"data": _plan()}))
        if body["function_name"] == "function-comment-querycomment":
            return httpx.Response(200, json=_envelope(_comments()))
        return httpx.Response(404)

    return Poe2HttpClient(sync_transport=httpx.MockTransport(handler or default))


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (URL, ("Fx10", None)),
        ("http://d2core.com/poe2/planner/?bd=26nr&var=2", ("26nr", 2)),
        ("https://www.d2core.com/poe2/planner?bd=1C6Z&var=1&from=share", ("1C6Z", 1)),
        ("https://d2core.com/poe2/planner//?bd=x9", ("x9", None)),
    ],
)
def test_parse_accepts_poe2_planner_urls(url: str, expected: tuple[str, int | None]) -> None:
    ref = parse_d2core_planner_url(url)
    assert (ref.build_id, ref.variant) == expected
    assert match_guide_url(url)[0] == "d2core_planner"
    assert is_supported_guide_url(url)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://www.d2core.com/d4/planner?bd=abcd", "cross_game"),
        ("https://www.d2core.com/lastepoch/planner?bd=abcd", "cross_game"),
        ("https://www.d2core.com/poe2/builds?bd=abcd", "unsupported_url"),
        ("https://www.d2core.com/poe2/planner?bd=../../etc", "invalid_build_id"),
        ("https://www.d2core.com/poe2/planner?bd=a&bd=b", "invalid_build_id"),
        ("https://www.d2core.com/poe2/planner", "invalid_build_id"),
        ("https://www.d2core.com/poe2/planner?bd=abcd&var=0", "invalid_variant"),
        ("https://www.d2core.com/poe2/planner?bd=abcd&var=x", "invalid_variant"),
        ("https://evil.example/poe2/planner?bd=abcd", "unsupported_url"),
        ("https://d2core.com.evil.example/poe2/planner?bd=abcd", "unsupported_url"),
        ("https://user@www.d2core.com/poe2/planner?bd=abcd", "unsupported_url"),
        ("https://www.d2core.com:8443/poe2/planner?bd=abcd", "unsupported_url"),
        ("ftp://www.d2core.com/poe2/planner?bd=abcd", "unsupported_url"),
    ],
)
def test_parse_rejects_cross_game_malformed_and_foreign_hosts(url: str, reason: str) -> None:
    with pytest.raises(GuideImportError) as exc:
        parse_d2core_planner_url(url)
    assert exc.value.reason == reason


def test_non_planner_hosts_never_route_to_d2core() -> None:
    assert match_guide_url("https://d2core.com.evil.example/poe2/planner?bd=abcd") is None
    assert match_guide_url("https://www.d2core.com/poe2/builds") is None


def test_import_synthesizes_valid_pob2_xml_with_items_runes_tree_and_notes() -> None:
    seen: list[httpx.Request] = []
    res = import_guide_url(URL, http_client=_client(seen=seen))
    assert res.source_kind == "d2core_planner"
    assert res.resolved_url == URL
    assert len(seen) == 1, "import must issue exactly one plan query"
    req = seen[0]
    assert str(req.url) == D2CORE_API_URL
    assert req.headers["origin"] == "https://www.d2core.com"
    assert "x-tcb-app-source" not in req.headers
    body = json.loads(req.content)
    assert json.loads(body["request_data"]) == {"bd": "Fx10", "enableVariant": True}

    root = ET.fromstring(res.pob_xml)
    build = root.find("Build")
    assert build is not None
    assert build.get("className") == "Mercenary"
    assert build.get("ascendClassName") == "Gemling Legionnaire"
    assert build.get("level") == "93"
    slots = {s.get("name"): s.get("itemId") for s in root.iter("Slot")}
    assert {"Weapon 1", "Weapon 2", "Weapon 1 Swap", "Helmet", "Charm 3", "Ring 2"} <= set(slots)
    items = {i.get("id"): i.text or "" for i in root.iter("Item")}
    helm = items[slots["Helmet"]]
    assert "The Bringer of Rain" in helm
    assert "Rune: Soul Core of Jiquani" in helm
    assert "Rune: Rune of Foundations" in helm
    assert "Allocates Coagulation" in items[slots["Amulet"]]
    assert "{fractured}" in items[slots["Boots"]]
    assert items[slots["Boots"]].rstrip().endswith("Corrupted")
    assert "{crafted}" in items[slots["Ring 1"]]
    assert "{desecrated}" in items[slots["Weapon 1 Swap"]]
    assert "Rune: Ox Idol" in items[slots["Weapon 2"]]

    spec = root.find("Tree/Spec")
    assert spec is not None
    assert len(spec.get("nodes", "").split(",")) >= 100
    assert spec.get("weaponSet1Nodes") and spec.get("weaponSet2Nodes")
    sockets = spec.findall("Sockets/Socket")
    assert len(sockets) == 3
    assert all(s.get("itemId") in items for s in sockets)
    attr = spec.find("Overrides/AttributeOverride")
    assert attr is not None and attr.get("strNodes") and attr.get("intNodes")

    gems = [g.get("nameSpec") for g in root.iter("Gem")]
    assert {"Mace Strike", "Rage I", "Incendiary Shot", "Ignite III"} <= set(gems)
    notes = root.find("Notes")
    assert notes is not None and "Core idea" in (notes.text or "")
    assert any("variant 1/2" in n for n in res.notes)


def test_variant_selection_and_zh_unique_and_augment_gaps() -> None:
    plan = _plan()
    first = d2core_plan_to_spec(plan)
    second = d2core_plan_to_spec(plan, variant=2)
    assert first.spec.level == 93 and second.spec.level == 95
    assert first.spec.title.endswith("(Leveling)")
    assert second.spec.title.endswith("(Endgame)")
    shield = next(i for i in second.spec.items if i.slot == "Weapon 2")
    assert shield.name == "Svalinn"
    assert "augment:Metadata/Items/SoulCores/NotARealCore" in second.gaps
    assert not first.gaps
    with pytest.raises(GuideImportError) as exc:
        d2core_plan_to_spec(plan, variant=3)
    assert exc.value.reason == "invalid_variant"

    res = import_d2core_planner(URL + "&var=2", http_client=_client())
    assert res.resolved_url.endswith("&var=2")
    assert "Endgame" in res.build_name
    assert any("NotARealCore" in n for n in res.notes)


def test_skill_groups_keep_planner_weapon_set() -> None:
    from poe2brain.pob.guide_xml import skill_xml

    groups = d2core_plan_to_spec(_plan()).spec.skill_groups
    by_skill = {g.gems[0].name: g.weapon_set for g in groups}
    assert by_skill["Mace Strike"] == 1
    assert by_skill["Incendiary Shot"] == 2
    assert by_skill["Tornado"] is None
    xml, _name, _notes = d2core_plan_to_pob2_xml(_plan())
    rows = {s.find("Gem").get("nameSpec"): s.attrib for s in ET.fromstring(xml).iter("Skill")}
    assert (rows["Mace Strike"]["set1"], rows["Mace Strike"]["set2"]) == ("true", "false")
    assert rows["Mace Strike"]["set3"] == "false"
    assert (rows["Incendiary Shot"]["set1"], rows["Incendiary Shot"]["set2"]) == ("false", "true")
    assert not {"set1", "set2", "set3"} & set(rows["Tornado"])
    gem = '        <Gem nameSpec="Arc"/>'
    assert "set" not in skill_xml([gem]).split(">", 1)[0].replace("Skill", "")
    assert 'set3="true"' in skill_xml([gem], weapon_set=3)
    granted = skill_xml([gem], slot="Weapon 1 Swap", source="Item:1", weapon_set=None)
    assert 'set2="true"' in granted and 'set1="false"' in granted


def test_weapon_set_history_replay_handles_nested_add_and_remove() -> None:
    history = [
        {"add": [1, {"id": 2, "set": 1}, {"id": 3, "set": 2}]},
        4,
        {"id": 5, "set": 2},
        {"remove": [1, {"id": 3}]},
        {"id": 4, "set": 1},
        True,
    ]
    assert d2core._replay_history(history) == {0: [], 1: [2, 4], 2: [5], 3: []}


def test_old_season_plan_without_gear_still_imports() -> None:
    plan = _plan()
    for var in plan["variants"]:
        var["gear"] = {}
    xml, _name, notes = d2core_plan_to_pob2_xml(plan)
    assert ET.fromstring(xml).find("Items") is not None
    assert "0 item(s)" in notes[0]


def test_html_to_markdown_strips_scripts_and_renders_structure() -> None:
    md = html_to_markdown(_plan()["buildGuide"]["sections"][0]["content"])
    assert "alert" not in md and "color:red" not in md
    assert "## Core idea" in md
    assert "Balance **Str** & *Dex* > 10." in md
    assert "- Level with Mace Strike" in md
    assert "  - Swap at [act 2](https://example.com/a%28b%29)" in md
    assert "javascript" not in md and "- Use bad link" in md
    assert "1. First" in md and "2. Second" in md
    assert "| Slot | Pick |" in md and "| --- | --- |" in md
    assert "The Bringer of Rain \\| Unique" in md
    assert "![tree](https://cdn.example.com/x.png)" in md and "data:image" not in md
    assert "> Quote line" in md


@pytest.mark.parametrize(
    "html",
    [
        "<p>Unclosed <b>bold<div>broken &lt;tags",
        "<table><tr><td>a<td>b<tr><td>c</table>",
        "<ul><li>one<li>two<ul><li>nested</ul></ul></li></ul></ol>",
        "<a href='https://x.example'>",
        "</p></div></li><<<>>>&&&;",
        "<script>never closed",
    ],
)
def test_html_to_markdown_tolerates_malformed_input(html: str) -> None:
    md = html_to_markdown(html)
    assert isinstance(md, str)
    assert "never closed" not in md


@pytest.mark.parametrize(
    "payload",
    [
        "<" * 200_000,
        "<a " * 60_000,
        "<ul>" * 20_000 + "x",
        "&#" * 100_000,
        "<p>" + "a " * 200_000,
        "<!--" * 50_000,
    ],
)
def test_html_to_markdown_is_linear_on_pathological_input(payload: str) -> None:
    start = time.perf_counter()
    html_to_markdown(payload)
    assert time.perf_counter() - start < 3.0


def test_html_to_markdown_bounds_nesting_links_and_output() -> None:
    nested = "<ul>" * 20_000 + "<li>x</li>" * 20_000 + "</ul>" * 20_000
    quotes = "<blockquote>" * 20_000 + "<p>q</p>" * 20_000
    links = "<a href='https://x.example/'>" * 10_000 + "t" + "</a>" * 10_000
    wide = "<p>" + "word " * 100_000 + "</p>" + "<p>tail</p>" * 20_000
    for payload in (nested, quotes, links, wide):
        start = time.perf_counter()
        md = html_to_markdown(payload)
        assert time.perf_counter() - start < 3.0
        assert len(md) <= d2core.MAX_MARKDOWN_CHARS + 64
        widths = [len(line) - len(line.lstrip(" >")) for line in md.splitlines()]
        assert md and max(widths) <= 4 * d2core.MAX_NEST_DEPTH
    assert html_to_markdown(nested).splitlines()[0].strip() == "- x"
    assert html_to_markdown(wide).endswith("… (truncated)")
    assert html_to_markdown(links).count("](https://x.example/)") <= d2core.MAX_LINK_DEPTH


def test_emitted_table_rows_release_their_budget() -> None:
    row = "<tr><td>" + "a" * 100_000 + "</td></tr>"
    md = html_to_markdown("<table>" + row + row.replace("a", "b") + "</table>")
    assert not md.endswith("(truncated)")
    assert md.count("| " + "a" * 100_000 + " |") == 1
    assert md.count("| " + "b" * 100_000 + " |") == 1
    unclosed = html_to_markdown("<table><tr><td>" + "c" * 100_000 + "<tr><td>tail</td></tr>")
    assert "| tail |" in unclosed


def test_terminal_escape_sequences_never_reach_output() -> None:
    osc52 = "\x1b]52;c;ZWNobyBwd25lZA==\x07"
    osc_st = "\x1b]8;;https://evil.example\x1b\\"
    csi = "\x1b[2J\x1b[31;1m"
    payloads = (
        osc52,
        osc_st,
        csi,
        "\x9b31m",
        "\x9d0;title\x9c",
        "\x07\x08\r\x7f",
        "&#27;&#155;&#x9d;",
    )
    plan = _plan()
    plan["title"] = "Safe" + osc52 + "Title" + csi
    plan["owner_nick"] = "Au" + osc_st + "thor"
    plan["buildGuide"]["sections"][0]["content"] = "<p>Body" + "".join(payloads) + "</p>"
    comments = _comments()
    comments["data"][0]["content"] = "Hi" + osc52 + csi + "\nthere"
    notes = build_d2core_notes(plan, comments)
    dumped = json.dumps(notes, ensure_ascii=False)
    for text in (notes["markdown"], dumped):
        assert not any(ord(ch) < 32 and ch not in "\n\t" for ch in text)
        assert not any(0x7F <= ord(ch) <= 0x9F for ch in text)
        assert "52;c" not in text and "ZWNob" not in text and "evil.example" not in text
        assert "[2J" not in text and "31;1m" not in text and "0;title" not in text
    assert notes["title"] == "SafeTitle" and notes["author"] == "Author"
    assert notes["sections"][0]["markdown"].startswith("Body")
    assert "- PlayerA: Hi\n  there" in notes["markdown"]
    xml, name, _notes = d2core_plan_to_pob2_xml(plan)
    assert "\x1b" not in xml and name.startswith("SafeTitle")
    ET.fromstring(xml)
    assert d2core.strip_terminal_controls("a\x1b]52;never-terminated") == "a"
    assert (
        d2core.strip_terminal_controls("tab\tok\nline \u00e9\u4e2d") == "tab\tok\nline \u00e9\u4e2d"
    )


def test_safe_markdown_url_rejects_non_http_and_escapes_parens() -> None:
    assert safe_markdown_url("javascript:alert(1)") is None
    assert safe_markdown_url("data:text/html,x") is None
    assert safe_markdown_url("//evil.example/x") is None
    assert safe_markdown_url('https://x.example/"onmouseover') is None
    assert safe_markdown_url("https://x.example/a (b)") == "https://x.example/a%20%28b%29"


def test_notes_reader_includes_sections_and_pinned_author_comments() -> None:
    notes = build_d2core_notes(_plan(), _comments(), variant=2)
    assert notes["variant"] == {"index": 2, "count": 2, "name": "Endgame"}
    ids = [s["id"] for s in notes["sections"]]
    assert ids == ["overview", "variantOverview", "faq"]
    assert "Endgame variant notes." in notes["sections"][1]["markdown"]
    comments = notes["comments"]
    first_words = [c["text"].split(":")[0] for c in comments]
    assert first_words == ["Pinned", "Regular question about spirit?"]
    assert comments[0]["is_pinned"] and comments[0]["is_author"]
    assert comments[1]["replies"][0]["is_author"]
    assert notes["comment_total"] == 3
    md = notes["markdown"]
    assert "- [pinned] [author] FixtureAuthor: Pinned: patch 1.0.1 changes\n  see variant 2" in md
    assert "  - [author] FixtureAuthor: Use the idol in the shield." in md
    assert "deleted" not in md
    assert "fixture-owner-uid" not in json.dumps(notes)


def test_read_notes_is_zero_engine_and_skips_comments(monkeypatch: pytest.MonkeyPatch) -> None:
    import poe2brain.pob.bridge as bridge_mod
    import poe2brain.pob.service as service_mod

    def boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("PoB2/LuaJIT must not start for notes")

    monkeypatch.setattr(bridge_mod.Pob2Bridge, "__init__", boom)
    monkeypatch.setattr(service_mod.BuildService, "__init__", boom)
    seen: list[httpx.Request] = []
    notes = read_d2core_notes(URL, include_comments=False, http_client=_client(seen=seen))
    assert "comments" not in notes
    assert len(seen) == 1
    notes = read_d2core_notes(URL + "&var=2", http_client=_client(seen=seen))
    assert notes["variant"]["index"] == 2 and len(notes["comments"]) == 2
    assert len(seen) == 3


def test_cli_and_mcp_notes_never_instantiate_pob2(monkeypatch: pytest.MonkeyPatch) -> None:
    import poe2brain.pob.bridge as bridge_mod
    from poe2brain.cli import app
    from poe2brain.mcp.pob_tools import poe2_pob_notes

    def boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("PoB2/LuaJIT must not start for notes")

    monkeypatch.setattr(bridge_mod.Pob2Bridge, "__init__", boom)
    monkeypatch.setattr(d2core, "Poe2HttpClient", lambda: _client())
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    res = CliRunner().invoke(app, ["pob", "notes", URL, "--var", "2", "--no-comments", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["variant"]["name"] == "Endgame" and "comments" not in data
    out = poe2_pob_notes(URL)
    assert out["title"].startswith("Fixture Gemling") and len(out["comments"]) == 2
    bad = poe2_pob_notes("https://www.d2core.com/d4/planner?bd=abcd")
    assert "cross_game" in json.dumps(bad)


def test_api_errors_are_structured_and_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "fixture-secret-key-123"
    monkeypatch.setenv(APP_ACCESS_KEY_ENV, secret)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"code": "INVALID_APP_SIGN", "message": f"bad {secret} sign=abc.def.ghi"}
        )

    with pytest.raises(GuideImportError) as exc:
        import_d2core_planner(URL, http_client=_client(handler))
    text = str(exc.value)
    assert exc.value.reason == "api_error"
    assert secret not in text and "abc.def.ghi" not in text and "[redacted]" in text
    header = seen[0].headers["x-tcb-app-source"]
    assert header.startswith("timestamp=")
    assert ";appAccessKeyId=1;appSign=diablocore;sign=" in header
    jwt = header.split("sign=", 1)[1]
    assert jwt.count(".") == 2 and secret not in header
    assert redact_secrets(f"x {header} {secret}").count("[redacted]") == 2


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(302, headers={"location": "http://169.254.169.254/"}), "http_error"),
        (httpx.Response(500), "http_error"),
        (httpx.Response(200, content=b"not json"), "invalid_json"),
        (httpx.Response(200, json=_envelope({"data": None})), "not_found"),
        (httpx.Response(200, json=_envelope({"data": {"_id": "x", "game": "d4"}})), "cross_game"),
        (httpx.Response(200, json=_envelope({"errMsg": "boom"})), "api_error"),
    ],
)
def test_transport_guardrails(response: httpx.Response, reason: str) -> None:
    with pytest.raises(GuideImportError) as exc:
        import_d2core_planner(URL, http_client=_client(lambda _r: response))
    assert exc.value.reason == reason


def test_payload_size_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d2core, "MAX_RESPONSE_BYTES", 1024)
    big = httpx.Response(200, content=b"{" + b" " * 4096 + b"}")
    with pytest.raises(GuideImportError) as exc:
        import_d2core_planner(URL, http_client=_client(lambda _r: big))
    assert exc.value.reason == "payload_too_large"


def test_network_errors_map_to_guide_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(GuideImportError) as exc:
        import_d2core_planner(URL, http_client=_client(handler))
    assert exc.value.reason == "network_error"


def test_synthesized_xml_loads_in_pob2(build_service: Any) -> None:
    xml, _name, _notes = d2core_plan_to_pob2_xml(_plan())
    stats = build_service.load_build(xml, slot="d2core_fixture")
    assert stats.level == 93
    assert stats.class_name == "Mercenary"
    assert stats.ascendancy_name == "Gemling Legionnaire"
