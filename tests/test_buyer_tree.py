# SPDX-License-Identifier: GPL-3.0-only
"""Passive tree picture, passives from the game log, gear per character, gem icons."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from poe2brain.buyer import guide
from poe2brain.buyer.passive_log import PassiveLog

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"
L = "2026/12/09 11:0{} 1 a [INFO Client 1] "


def test_passive_log_follows_character_and_refunds(tmp_path: Path) -> None:
    pl = PassiveLog(tmp_path / "p.json")
    text = "\n".join(
        [
            L.format(0) + "Connected to login.pathofexile2.tw in 16ms.",
            L.format(1) + ": OOPPQQ（傭兵）目前等級： 2",
            L.format(2) + "Successfully allocated passive skill id: projectiles18, name: 投射",
            L.format(2) + "Successfully allocated passive skill id: projectiles18, name: 投射",
            L.format(3) + "Successfully allocated passive skill id: spells18, name: 法術傷害",
            L.format(4) + "Successfully unallocated passive skill id: spells18, name: 法術傷害",
            # Another login: lines wait until the next level-up says whose they are.
            L.format(5) + "Connected to login.pathofexile2.tw in 16ms.",
            L.format(6) + "Successfully allocated passive skill id: fire1, name: x",
            L.format(7) + ": JJCCAA（武聖）目前等級： 93",
            L.format(8) + "Successfully allocated passive skill id: cold2, name: y",
        ]
    )
    assert pl.feed("log", text + "\n")
    assert pl.chars["OOPPQQ"]["nodes"] == ["projectiles18"]
    assert pl.chars["OOPPQQ"]["complete"] is True
    assert pl.chars["JJCCAA"]["nodes"] == ["fire1", "cold2"]
    assert pl.chars["JJCCAA"]["complete"] is False  # seen first at 93: history unknown
    assert pl.nodes("JJCCAA", {"fire1": 1}) is None
    assert pl.nodes("OOPPQQ", {"projectiles18": 59915}) == {59915}


def test_passive_log_catch_up_resumes(tmp_path: Path) -> None:
    log = tmp_path / "Client.txt"
    log.write_text(L.format(1) + ": AA（傭兵）目前等級： 2\n", "utf-8")
    pl = PassiveLog(tmp_path / "p.json")
    pl.catch_up(log)
    with log.open("a", encoding="utf-8") as f:
        f.write(L.format(2) + "Successfully allocated passive skill id: a1, name: x\n")
        f.write(L.format(3) + "Successfully allocated passive skill id: a2, name: y")  # no \n yet
    pl.catch_up(log)
    assert pl.chars["AA"]["nodes"] == ["a1"]
    with log.open("a", encoding="utf-8") as f:
        f.write("\n")
    PassiveLog(tmp_path / "p.json").catch_up(log)  # saved state picks up where it stopped
    assert PassiveLog(tmp_path / "p.json").chars["AA"]["nodes"] == ["a1", "a2"]


def test_gear_is_kept_per_character(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    from poe2brain.buyer.stores import GearStore

    g = GearStore()
    g.set("weapon", {"name": "old"})
    g.claim("JJCCAA")
    assert g.switch("OOPPQQ") and g.slots == {}
    g.set("weapon", {"name": "new"})
    assert g.switch("JJCCAA") and g.slots["weapon"]["name"] == "old"
    again = GearStore()
    assert again.owner == "JJCCAA" and again.others["OOPPQQ"]["weapon"]["name"] == "new"


def test_sweep_positions_mirror_and_dedupe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    from poe2brain.buyer.stores import SlotPositions

    sp = SlotPositions()
    sp.pos = {
        "body": [1744, 338],
        "weapon": [1506, 282],
        "ring1": [1808, 314],
        "ring2": [1808, 314],
    }
    got = sp.for_sweep()
    assert got["offhand"] == [1982, 282]
    assert sorted([got["ring1"], got["ring2"]]) == [[1680, 314], [1808, 314]]
    sp.set("ring2", [1680, 315])  # learning a spot takes it away from any other slot
    assert sp.pos.get("ring1") == [1808, 314] and sp.pos["ring2"] == [1680, 315]


def test_tree_layout_edges_are_short_and_plan_has_ids() -> None:
    from poe2brain.buyer.tree_layout import layout

    t = guide._tree("")
    if t is None or not getattr(t, "source_path", None):
        pytest.skip("no passive tree data")
    lay = layout(str(t.source_path))
    n = lay["nodes"]
    d = sorted(math.dist(n[a][:2], n[b][:2]) for a, b, _ in lay["edges"])
    assert d[len(d) // 2] < 600  # neighbours sit next to each other
    assert lay["string_ids"]
    xml = FIXTURE.read_text(encoding="utf-8")
    g = guide.Guide.__new__(guide.Guide)
    g._parsed, g.data, g._stage = guide.parse_build(xml), {"xml": xml}, None
    sid = next(s for s, i in lay["string_ids"].items() if i in t.nodes and i in n)
    p = g.plan(None, {}, 2, log_passives=[sid])["passives"]
    assert p["from_log"] and p["have_ids"] == [lay["string_ids"][sid]]
    assert p["want_ids"] and p["next"]["id"] in n


def test_gem_icons() -> None:
    from poe2brain.buyer.skill_icons import icon_for

    assert icon_for("Fireball").startswith("Art/2DArt/SkillIcons/")
    v = guide._gem_view({"name": "Controlled Destruction", "support": True})
    assert v["icon"].startswith("Art/2DItems/Gems/") or v["icon"] == ""


def test_old_build_and_gear_go_to_the_right_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Monk build read before names were kept, then a new Mercenary shows up: the build and
    its gear stay with the Monk."""
    import asyncio

    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    from poe2brain.buyer.server import App

    async def run() -> None:
        app = App()
        app.emit = lambda *a, **k: asyncio.sleep(0)  # type: ignore[method-assign]
        app.build.info = {"mode": "import", "class_name": "Monk", "ascendancy": "Martial Artist"}
        app.gear.slots = {"weapon": {"name": "monk staff"}}
        app.passive_log.feed(
            "log",
            "\n".join(
                [
                    L.format(1) + ": JJCCAA（武聖）目前等級： 92",
                    L.format(2) + ": OOPPQQ（傭兵）目前等級： 2",
                ]
            )
            + "\n",
        )
        assert app.owner_of_build("OOPPQQ", "Mercenary") == "JJCCAA"
        await app.set_live_character("OOPPQQ", "Mercenary")
        assert app.gear.owner == "OOPPQQ" and app.gear.slots == {}
        assert app.gear.others["JJCCAA"]["weapon"]["name"] == "monk staff"

    asyncio.run(run())


def test_taiwan_item_classes_find_their_slot() -> None:
    """台服 copies 物品種類: 十字弓 etc.; the base type decides when the class isn't known."""
    from poe2brain.buyer.item_view import parse_item, summarize_item

    for cls, base, cat in [
        ("十字弓", "緊繃十字弓", "weapon.crossbow"),
        ("單手錘", "木棍", "weapon.onemace"),
        ("沒見過的種類", "緊繃十字弓", "weapon.crossbow"),
    ]:
        txt = (
            f"物品種類: {cls}\n稀有度: 稀有\n怪 魔\n{base}\n--------\n"
            "物品等級: 80\n--------\n增加36%攻擊速度\n"
        )
        s = summarize_item(parse_item(txt))
        assert s["trade_category"] == cat and "weapon" in s["slots"]


def test_log_beats_a_build_read_at_a_lower_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    monkeypatch.setenv("POE2BUYER_HOME", str(tmp_path))
    from poe2brain.buyer.server import App

    xml = FIXTURE.read_text(encoding="utf-8")
    t = guide._tree("")
    if t is None:
        pytest.skip("no passive tree data")
    from poe2brain.buyer.tree_layout import layout

    sids = list(layout(str(t.source_path))["string_ids"].items())
    real = [s for s, i in sids if i in t.nodes and not t.nodes[i].is_ascendancy][:2]

    async def run() -> None:
        app = App()
        app.guide.set_target(xml, "x")
        app.build.info = {"mode": "import", "character_name": "NEW", "level": 2}

        async def cur() -> str:
            return xml  # a read build exists (its tree is the guide's own)

        app.current_xml = cur  # type: ignore[method-assign]
        app.char_live = {"character": "NEW", "level": 4}
        app.passive_log.chars["NEW"] = {"nodes": real, "complete": True, "level": 4}
        p = (await app.compute_guide())["passives"]
        assert p["from_log"] and len(p["have_ids"]) == 2
        app.char_live["level"] = 2  # build as new as the game: the build wins
        assert not (await app.compute_guide())["passives"]["from_log"]

    asyncio.run(run())
