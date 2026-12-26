# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exercise the studio dispatcher against a warm, direct PoB2 process without network sockets."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.config import get_pob2_dir, get_pob_slot_snapshot_path
from poe2brain.http import Poe2HttpClient
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.upgrade_auditor import get_example_build
from poe2brain.web_app import AuditWebEngine, create_audit_http_server
from poe2brain.web_workbench import _summary

HEADERS = {"Content-Type": "application/json"}


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[BuildService]:
    def fetch(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://pobb.in/fixture/raw"
        return httpx.Response(200, text=get_example_build("amazon").pob_code)

    client = Poe2HttpClient(sync_transport=httpx.MockTransport(fetch))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
        patch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path_factory.mktemp("workbench")))
        with BuildService(
            bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False),
            owns_bridge=True,
            http_client=client,
        ) as svc:
            yield svc
        client.close()


@pytest.fixture
def engine(service: BuildService) -> AuditWebEngine:
    return AuditWebEngine(service=service, default_live_trade=False)


def post(engine: AuditWebEngine, action: str, status: int = 200, **params: Any) -> dict:
    response = engine.handle_request(
        "POST", "/api/workbench/" + action, HEADERS, json.dumps(params).encode()
    )
    data = response.json()
    assert response.status == status, data.get("error")
    assert data["ok"] == (status == 200)
    return data


def test_load_build_claims_only_fully_unselected_fixed_rewards(
    service: BuildService, unclaimed_campaign_code: str
) -> None:
    loaded = service.load_build(unclaimed_campaign_code)
    assert loaded.spirit_total == loaded.spirit_unreserved == 100
    assert any("level >= 65" in w for w in loaded.import_warnings)
    rewards = service.inspect_build()["config"]["questRewards"]
    assert all(q["selected"] == (q["kind"] == "fixed") for q in rewards)

    saved = service.export_build()
    reloaded = service.load_build(saved)
    assert reloaded.spirit_total == loaded.spirit_total
    assert not any("fixed campaign" in w for w in reloaded.import_warnings)

    xml = decode_pob2_code_to_xml(unclaimed_campaign_code)
    early = service.load_build(xml.replace('level="90"', 'level="64"'))
    assert not any("fixed campaign" in w for w in early.import_warnings)
    assert not any(q["selected"] for q in service.inspect_build()["config"]["questRewards"])

    beira = 'name="questAct 1ClearfellBeira" boolean="false"'
    partial = service.load_build(xml.replace(beira, beira.replace("false", "true")))
    assert not any("fixed campaign" in w for w in partial.import_warnings)
    assert sum(q["selected"] for q in service.inspect_build()["config"]["questRewards"]) == 1
    assert partial.life < loaded.life
    assert partial.fire_resist < loaded.fire_resist


def test_load_build_preserves_choice_at_campaign_threshold(
    service: BuildService, unclaimed_campaign_code: str
) -> None:
    xml = decode_pob2_code_to_xml(unclaimed_campaign_code).replace('level="90"', 'level="65"')
    key = "questAct 3Venom CryptsVenom Draught"
    choice = "25% increased Mana Regeneration Rate"
    selected = f'<Input name="{key}" string="{choice}"/>'
    loaded = service.load_build(xml.replace("</ConfigSet>", selected + "</ConfigSet>"))
    assert loaded.spirit_total == 100
    rewards = service.inspect_build()["config"]["questRewards"]
    chosen = [q for q in rewards if q["kind"] == "choice" and q["selected"]]
    assert [(q["key"], q["reward"]) for q in chosen] == [(key, choice)]


def test_workbench_load_restores_campaign_spirit(
    engine: AuditWebEngine, unclaimed_campaign_code: str
) -> None:
    loaded = post(engine, "load", pob_code=unclaimed_campaign_code)
    assert loaded["summary"]["spirit_total"] == loaded["summary"]["spirit_unreserved"] == 100
    assert any("fixed campaign" in w for w in loaded["import_warnings"])
    saved = post(engine, "load", pob_code=loaded["pob_code"])
    assert saved["summary"] == loaded["summary"]
    assert not any("fixed campaign" in w for w in saved["import_warnings"])


def test_workbench_edits_export_and_restore_snapshots(
    engine: AuditWebEngine, service: BuildService
) -> None:
    saved = get_pob_slot_snapshot_path("candidate")
    saved.parent.mkdir(parents=True, exist_ok=True)
    original = decode_pob2_code_to_xml(get_example_build("amazon").pob_code)
    saved.write_text(original, encoding="utf-8")
    service.create_character("Warrior", "Titan", level=55, slot="caller")
    caller = service.get_stats("caller")
    start = post(engine, "load", slot="candidate")
    assert start["main_skill"] == "Ice Shot"
    assert start["summary"]["main_skill_dps"] > 0
    assert start["summary"]["spirit_total"] >= start["summary"]["spirit_unreserved"]
    assert len(start["summary"]) == 10

    def edit(state: dict, **change: Any) -> dict:
        result = post(engine, "edit", pob_code=state["pob_code"], edit=change)
        assert result["before"] == pytest.approx(state["summary"])
        for key, value in result["summary"].items():
            assert result["delta"][key] == pytest.approx(value - state["summary"][key])
        return result

    route = post(engine, "path", pob_code=start["pob_code"], path_to="Clean Shot")["path"]
    assert route["point_cost"] > 0 and route["path_node_ids"][-1] == route["node_id"]
    allocated = edit(start, op="toggle_passive", path_to=route["node_id"])
    assert allocated["path"] == route
    assert allocated["delta"]["main_skill_dps"] != 0
    removed = edit(allocated, op="toggle_passive", path_to="Clean Shot")
    assert removed["path"]["path_node_ids"] == [] and removed["path"]["point_cost"] == 0

    # Removing the target leaves its travel nodes allocated even if DPS stays flat.
    remaining = post(engine, "path", pob_code=removed["pob_code"], path_to=route["node_id"])
    assert remaining["path"]["path_node_ids"] == [route["node_id"]]

    equipped = edit(
        allocated,
        op="equip",
        equip_slot="Ring 1",
        item_text=(
            "Item Class: Rings\nRarity: Rare\nTest Loop\nIron Ring\n--------\n"
            "Item Level: 80\n--------\nAdds 1 to 4 Physical Damage to Attacks (implicit)\n"
            "--------\n+100 to maximum Life\n+30% to Fire Resistance"
        ),
    )
    assert "Test Loop" in equipped["items"]["Ring 1"]
    assert equipped["delta"]["life"] != 0
    swapped = edit(equipped, op="replace_support", gem="Ice Bite II", support="Rapid Attacks I")
    assert any(g["name"] == "Rapid Attacks I" and g["isSupport"] for g in swapped["gems"])
    assert not any(g["name"] == "Ice Bite II" for g in swapped["gems"])
    changed = edit(swapped, op="set", gem="Ice Shot", level=19, quality=0)
    assert changed["delta"]["main_skill_dps"] != 0
    exported = post(engine, "load", pob_code=changed["pob_code"])
    assert exported["summary"] == pytest.approx(changed["summary"])
    assert exported["items"] == equipped["items"]
    gem = next(g for g in exported["gems"] if g["name"] == "Ice Shot")
    assert (gem["level"], gem["quality"]) == (19, 0)
    assert post(engine, "load", pob_code=equipped["pob_code"])["gems"] == start["gems"]
    slots = service.list_slots()
    assert slots["activeSlot"] == "caller"
    assert all(not entry["slot"].startswith("__") for entry in slots["slots"])
    assert service.get_stats("caller") == caller
    assert saved.read_text(encoding="utf-8") == original


def test_url_import_and_failed_edit_leave_no_scratch(engine: AuditWebEngine, service: BuildService):
    loaded = post(engine, "load", pob_code="https://pobb.in/fixture")
    assert loaded["main_skill"] == "Ice Shot"
    before = service.list_slots()
    post(
        engine,
        "edit",
        422,
        pob_code=loaded["pob_code"],
        edit={"op": "replace_support", "gem": "Ice Bite II", "support": "Rapid Casting I"},
    )
    post(engine, "path", 422, pob_code=loaded["pob_code"], path_to="Projectile Damage")
    assert service.list_slots() == before


def test_workbench_local_only_and_request_contract(engine: AuditWebEngine, tmp_path: Path):
    with pytest.raises(ValueError, match="localhost"):
        create_audit_http_server("0.0.0.0", 0)
    page = engine.handle_request("GET", "/?lang=zh", {}).text()
    assert "构筑工作台" in page and "Build workbench" in page and "wb-undo" in page
    for action in ("load", "edit", "path"):
        path = "/api/workbench/" + action
        assert engine.handle_request("GET", path, {}).status == 405
        assert engine.handle_request("POST", path, {}, b"{}").status == 415
        assert engine.handle_request("POST", path, HEADERS, b"{").status == 400
        assert engine.handle_request("POST", path, HEADERS, b"x" * 524289).status == 413
    file = tmp_path / "build.xml"
    file.write_text(decode_pob2_code_to_xml(get_example_build("amazon").pob_code))
    post(engine, "load", 422, pob_code=str(file))
    post(engine, "load", 422, slot="../build")
    post(engine, "load", 422, slot="main", pob_code="example:amazon")
    post(engine, "load", 422, pob_code="http://127.0.0.1/private")
    post(engine, "edit", 422, pob_code="example:amazon", edit={"op": "delete_slot"})
    post(
        engine,
        "edit",
        422,
        pob_code="example:amazon",
        edit={"op": "set", "gem": "Ice Shot", "skill_group": 2, "level": 19},
    )


def test_workbench_preserves_gaps_and_selected_skill_dps():
    from poe2brain.models.builds import BuildStats

    summary = _summary(
        {
            "stats": BuildStats(main_skill="Spark"),
            "raw_pob_stats": {
                "FullDPS": 1000,
                "PlayerSkillDPS": 200,
                "SpiritCalculated": False,
                "Spirit": 0,
                "FireResist": 0,
            },
        }
    )
    assert summary["main_skill_dps"] == 200
    assert summary["fire_resist"] == 0
    assert summary["life"] is summary["total_ehp"] is summary["spirit_total"] is None


def test_quick_start_without_chat(engine, monkeypatch, tmp_path):
    from poe2brain.setup.doctor import run_doctor

    monkeypatch.setenv("POE2_REALM", "cn")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    page = engine.handle_request("GET", "/?lang=zh", {}).text()
    assert page.index('id="try-sample"') < page.index('id="audit-view"')
    assert "试自带样例" in page and "贴自己的 PoB / WeGame" in page and "待验证" in page
    assert "poe2 bootstrap pob2" in page
    health = engine.handle_request("GET", "/api/health", {}).json()
    assert health["delta_patch"] == "1.0.1" and health["game_realm"] == "cn"
    doctor = run_doctor()
    for field in (
        "game_realm",
        "patch",
        "gamedata_db_ready",
        "pob2_runtime_ready",
        "pob2_commit",
        "pob2_commit_matches_pinned",
        "pob2_tree_version",
    ):
        assert health[field] == doctor[field]
    assert not health.keys() & {"cache_dir", "repo_dir", "clients", "cwd"}
    sample = post(engine, "load", pob_code="example:amazon")
    direct = post(engine, "load", pob_code=get_example_build("amazon").pob_code)
    assert sample["summary"] == direct["summary"]
    first = sample["diagnosis"]["sets"][0]
    assert first["main_skill_dps"] == sample["summary"]["main_skill_dps"] > 0
    assert first["total_ehp"] == sample["summary"]["total_ehp"]
    dex = next(f for f in first["findings"] if f["kind"] == "Dex")
    assert (dex["value"], dex["target"], dex["source"]) == (73, 163, "Dex / ReqDex")
    assert sample["diagnosis"]["unmodeled"]
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "missing"))
    assert not engine.handle_request("GET", "/api/health", {}).json()["pob2_runtime_ready"]


def test_wegame_link_with_unparsed_mod(engine, monkeypatch):
    from poe2brain.pob import cn

    def fetch(code, **kw):
        assert code == "a" * 20
        return {
            "roleInfo": {"role": {"name": "测试角色", "level": 91, "class_name": "亚马逊"}},
            "talentTree": {"talent_tree": {"hashes": []}},
            "equipments": {
                "equipments": [
                    {
                        "inventoryId": "Weapon",
                        "name": "测试弓",
                        "baseType": "Crude Bow",
                        "typeLine": "Crude Bow",
                        "frameType": 2,
                        "explicitMods": ["+20 to Strength", "未识别的测试词缀"],
                    }
                ]
            },
            "skills": {"skills": []},
        }

    monkeypatch.setattr(cn, "fetch_wegame_bundle", fetch)
    data = post(
        engine, "load", pob_code="https://www.wegame.com.cn/helper/poe2/#/share/" + "a" * 20
    )
    assert "Weapon 1" in data["items"]
    assert any("未识别的测试词缀" in row["detail"] for row in data["diagnosis"]["unmodeled"])


def test_requirements_use_calculated_weapon_set_and_keep_unknowns():
    from poe2brain.models.builds import BuildStats
    from poe2brain.web_workbench import Requirements, _diagnose

    base = {
        "CalculatedWeaponSet": 1,
        "CalculatedSkillName": "Spark",
        "ReqInt": 100,
        "Int": 70,
        "SpiritCalculated": True,
        "SpiritUnreserved": -15,
        "LifeLeechRateTotal": 0,
        "TriggeredBy": "Cast on Critical Hit",
        "SkillTriggerRate": 0,
        "ColdResist": 50,
        "MissingColdResist": 25,
        "EnergyShieldProtectsMana": True,
        "ManaUnreserved": 12,
        "EnergyShield": 8,
        "ManaCost": 25,
    }
    other = {
        "CalculatedWeaponSet": 2,
        "LifeLeechRateTotal": 2,
        "SkillTriggerRate": 3,
        "CalculatedSkillName": "Fireball",
        "PlayerSkillDPS": 0,
        "TotalEHP": 500,
    }
    result = _diagnose(
        {
            "stats": BuildStats(),
            "raw_pob_stats": base,
            "weapon_swap": {"alternateSets": [{"set": 2, "stats": other}], "unavailableSets": [3]},
            "unparsed": [{"source": "Helmet", "line": "未知词缀"}],
            "unmodeled_1_0_elements": [],
            "items": [
                {"slot": "Weapon 1 Swap", "active": False, "activeModLines": ["+10 to Strength"]},
                {"slot": "Flask 1", "active": False, "activeModLines": ["+10 to Strength"]},
            ],
        },
        Requirements(affixes=["+10 to Strength"], life_leech=True, flask=True),
    )
    first, second = result["sets"]
    assert first["main_skill_dps"] is first["total_ehp"] is None
    assert second["main_skill_dps"] == 0
    assert {f["kind"] for f in first["findings"]} == {
        "Int",
        "spirit",
        "trigger",
        "ColdResist",
        "leech",
        "flask",
        "affix",
        "mana",
    }
    assert next(f for f in first["findings"] if f["kind"] == "mana")["value"] == 20
    assert [f["kind"] for f in second["findings"]] == ["flask"]
    assert result["unmodeled"][0] == {"source": "Helmet", "detail": "未知词缀"}
    assert any(v["detail"] == "Weapon set 3" for v in result["unmodeled"])


def test_combo_swap_is_atomic_and_baseline_reloads(engine, service):
    state = post(engine, "load", pob_code="example:amazon")

    def session():
        slots = service.list_slots()
        # Compression sizes can vary when PoB serializes unordered XML attributes.
        for info in slots["slots"]:
            del info["xmlBytes"]
        return slots, service.get_stats(slots["activeSlot"])

    before = session()
    rings = [
        {
            "equip_slot": f"Ring {i}",
            "item_text": (
                f"Item Class: Rings\nRarity: Rare\nTest Loop {i}\nIron Ring\n--------\n"
                f"Item Level: 80\n--------\n+{i * 50} to maximum Life\n+30% to Cold Resistance"
            ),
        }
        for i in (1, 2)
    ]
    code = state["pob_code"]
    for count in (1, 2):
        result = post(
            engine,
            "edit",
            pob_code=code,
            edit={"op": "swap", "items": rings[:count], "cost_divine": 2.5},
        )
        assert result["swap"] == {
            "slots": [r["equip_slot"] for r in rings[:count]],
            "source": "clipboard",
            "cost_divine": 2.5,
        }
        for i in range(1, count + 1):
            assert f"Test Loop {i}" in result["items"][f"Ring {i}"]
        for key in ("main_skill_dps", "total_ehp"):
            assert result["before"][key] == pytest.approx(state["summary"][key])
            assert result["delta"][key] == pytest.approx(
                result["summary"][key] - result["before"][key]
            )
        assert result["previous_diagnosis"]["sets"][0]["weapon_set"] == 1
    misplaced = dict(rings[1], item_text="Item Class: Bows\nRarity: Normal\nCrude Bow")
    for change in ({"op": "equip", **misplaced}, {"op": "swap", "items": [rings[0], misplaced]}):
        error = post(engine, "edit", 422, pob_code=code, edit=change)
        assert "Ring 2" in error["error"]
    for invalid in (rings[0], dict(rings[1], item_text="Invalid item")):
        post(engine, "edit", 422, pob_code=code, edit={"op": "swap", "items": [rings[0], invalid]})
    assert before == session()
    restored = post(engine, "load", pob_code=code)
    assert restored["summary"] == pytest.approx(state["summary"])
    assert restored["items"] == state["items"]


def test_native_weapon_set_diagnosis(engine):
    xml = """<PathOfBuilding2>
    <Build level="80" targetVersion="0_1" className="Witch" mainSocketGroup="1"/>
    <Tree activeSpec="1"><Spec treeVersion="1_0" classId="1" classInternalId="1"
       ascendClassId="0" nodes=""/></Tree>
    <Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" mainActiveSkill="1">
      <Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>
    </Skill></SkillSet></Skills>
    <Items activeItemSet="1">
    <Item id="1">
Rarity: NORMAL
Wooden Club
Implicits: 0
    </Item>
    <Item id="2">
Rarity: RARE
Arcane Test Wand
Withered Wand
Implicits: 0
100% increased Spell Damage
    </Item>
    <ItemSet id="1" weaponSet="2">
       <Slot name="Weapon 1" itemId="1"/><Slot name="Weapon 1 Swap" itemId="2"/>
    </ItemSet></Items></PathOfBuilding2>"""
    data = post(
        engine,
        "load",
        pob_code=xml,
        requirements={
            "affixes": ["100% increased Spell Damage"],
            "trigger": True,
            "life_leech": True,
        },
    )
    wand, club = data["diagnosis"]["sets"]
    assert (wand["weapon_set"], club["weapon_set"]) == (2, 1)
    assert wand["main_skill_dps"] > 1.8 * club["main_skill_dps"]
    assert not any(f["kind"] == "affix" for f in wand["findings"])
    assert {f["kind"] for f in club["findings"]} >= {"affix", "leech"}
    assert any("SkillTriggerRate" in f["source"] for f in data["diagnosis"]["unmodeled"])


def test_health_reports_unreadable_catalog(engine, monkeypatch):
    import sqlite3

    from poe2brain.knowledge.db import GamedataDB

    def corrupt(self):
        raise sqlite3.DatabaseError("malformed database")

    monkeypatch.setattr(GamedataDB, "connect", corrupt)
    response = engine.handle_request("GET", "/api/health", {})
    body = response.json()
    assert response.status == 200 and body["ok"] and body["version"]
    assert not body["gamedata_db_ready"] and body["delta_patch"] is None


@pytest.mark.parametrize("missing", ["unparsedModifiers", "validForSlot"])
def test_workbench_reports_older_daemon(service, monkeypatch, missing):
    from poe2brain.pob.bridge import Pob2BridgeError

    call = service.bridge.call

    def old(method, params=None, **kwargs):
        data = call(method, params, **kwargs)
        if method == "get_build_summary":
            if missing == "validForSlot":
                return {**data, "items": [{"slot": "Ring 1"}]}
            return {k: v for k, v in data.items() if k != missing}
        return data

    monkeypatch.setattr(service.bridge, "call", old)
    with pytest.raises(Pob2BridgeError, match="POE2BRAIN_POB_SOCKET"):
        service.inspect_build(diagnose=True)


def test_health_survives_invalid_runtime_marker(engine, monkeypatch, tmp_path):
    from poe2brain.pob.bootstrap import POB2_COMMIT_MARKER_FILENAME

    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path))
    (tmp_path / POB2_COMMIT_MARKER_FILENAME).write_bytes(b"\xff")
    health = engine.handle_request("GET", "/api/health", {}).json()
    assert health["ok"] and not health["pob2_runtime_ready"] and health["pob2_commit"] is None
