# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Consolidated PoB2 import, attribute reload, planner, rune, granted-skill & chakra tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.bridge import BRIDGE_LUA_PATH


def test_named_slots_keep_independent_attribute_choices_after_reload(tmp_path: Path) -> None:
    xml = (
        '<PathOfBuilding2><Build level="90" targetVersion="0_1"/>'
        '<Tree activeSpec="1"><Spec treeVersion="0_5" classInternalId="2" '
        'ascendancyInternalId="Ranger1" nodes="13828,1140"><Overrides>'
        '<AttributeOverride strNodes="" dexNodes="1140" intNodes=""/>'
        "</Overrides></Spec></Tree></PathOfBuilding2>"
    )
    shutil.copytree(BRIDGE_LUA_PATH.parent / "modules", tmp_path / "modules")
    probe = tmp_path / "attribute_template.lua"
    probe.write_text(
        BRIDGE_LUA_PATH.read_text(encoding="utf-8").replace(
            "ctx.runRpcLoop()",
            """ctx.methods.attribute_template_keys = function()
    local keys = {}
    for key in pairs(ctx.build.spec.tree.nodes[1140].modList) do
        keys[#keys + 1] = tostring(key)
    end
    table.sort(keys)
    return { keys = keys }
end
ctx.runRpcLoop()""",
            1,
        ),
        encoding="utf-8",
    )
    bridge = Pob2Bridge(use_daemon=False, bridge_lua_path=probe)
    with BuildService(bridge=bridge, owns_bridge=True) as service:
        original_keys = bridge.call("attribute_template_keys")
        dexterity = service.load_build(xml, slot="dexterity")
        strength = service.load_build(
            xml.replace('strNodes="" dexNodes="1140"', 'strNodes="1140" dexNodes=""'),
            slot="strength",
        )
        assert dexterity.dex_total - strength.dex_total == 5
        assert strength.str_total - dexterity.str_total == 5
        for _ in range(3):
            for slot, key, stats in [
                ("dexterity", "dexNodes", dexterity),
                ("strength", "strNodes", strength),
            ]:
                assert service.get_stats(slot=slot) == stats
                saved = ET.fromstring(service.export_build(slot=slot, fmt="xml"))
                choices = saved.find("Tree/Spec/Overrides/AttributeOverride")
                assert choices is not None
                assert {name: ids for name, ids in choices.attrib.items() if ids} == {key: "1140"}
        assert bridge.call("attribute_template_keys") == original_keys


def test_planner_item_fields_and_unresolved_slots(shared_pob_service: BuildService) -> None:
    boots = {
        "inventory_id": "Boots1",
        "additional_text": (
            "Rarity: RARE\nTest Treads\nStraw Sandals\nImplicits: 0\n+23 to maximum Life"
        ),
    }
    flask = {
        "inventory_id": "Flask1",
        "slot_x": 1,
        "additional_text": "Rarity: NORMAL\nUltimate Mana Flask",
    }
    charm = {
        "inventory_id": "Flask1",
        "slot_x": 7,
        "additional_text": "Rarity: NORMAL\nStone Charm",
    }
    slot = "planner_test"
    for field in ("items", "inventory_slots"):
        doc = {"name": "Planner round trip", field: [boots, flask, charm]}
        expected = shared_pob_service.load_build(json.dumps(doc), level=40, slot=slot)
        assert expected.unresolved_equipment_slots == []
        loaded = shared_pob_service.inspect_build(slot)
        assert {(i["slot"], i["baseName"]) for i in loaded["items"]} == {
            ("Boots", "Straw Sandals"),
            ("Flask 2", "Ultimate Mana Flask"),
            ("Charm 6", "Stone Charm"),
        }
        for hint in (
            {"inventory_id": "Belt1", "additional_text": "Find a belt with more life"},
            {"inventory_id": "Ring1", "unique_name": "Kalandra's Touch"},
            {**charm, "slot_x": 8},
        ):
            partial = shared_pob_service.load_build(
                json.dumps({**doc, field: [boots, hint]}), level=40, slot=slot
            )
            assert partial.unresolved_equipment_slots == [hint["inventory_id"]]
            assert any(hint["inventory_id"] in w for w in partial.import_warnings)
            partial_items = shared_pob_service.inspect_build(slot)["items"]
            assert {(i["slot"], i["baseName"]) for i in partial_items} == {
                ("Boots", "Straw Sandals")
            }
            audit = shared_pob_service.audit_build(slot)
            assert any(hint["inventory_id"] in w for w in audit.warnings)

        before_err = shared_pob_service.load_build(json.dumps(doc), level=40, slot=slot)
        with pytest.raises(RuntimeError, match="cannot be equipped in Charm 6"):
            shared_pob_service.load_build(json.dumps({field: [{**flask, "slot_x": 7}]}), slot=slot)
        with pytest.raises(RuntimeError, match="cannot be equipped in Weapon 2"):
            shared_pob_service.load_build(
                json.dumps({**doc, field: [{**boots, "inventory_id": "Offhand1"}]}), slot=slot
            )
        assert shared_pob_service.get_stats(slot) == before_err


def test_granted_skill_in_socket_list_preserves_named_runes_across_saves(
    shared_pob_service: BuildService,
) -> None:
    def character(sockets: str, rune_lines: str, damage: int) -> str:
        return f"""<PathOfBuilding2>
<Build level="80" targetVersion="0_1" mainSocketGroup="1"/>
<Skills><SkillSet id="1"><Skill enabled="true">
<Gem nameSpec="Spark" level="16" quality="0" enabled="true"/>
</Skill></SkillSet></Skills>
<Items><Item id="1">Rarity: RARE
Test Wand
Attuned Wand
Sockets: {sockets}
{rune_lines}
Implicits: 1
{{enchant}}{{rune}}{damage}% increased Spell Damage
200% increased effect of Socketed Runes</Item>
<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
</PathOfBuilding2>"""

    slot = "rune_import_test"
    runes = "Rune: Perfect Iron Rune\nRune: Perfect Iron Rune\nRune: None"
    expected = shared_pob_service.load_build(character("S S S", runes, 210), slot=slot)
    assert expected.effective_dps > 0
    for skill, damage in (("Sigil of Power", 210), ("Spellslinger", 630)):
        received = character("S S S S", runes + f"\nRune: {skill}", damage)
        loaded_dps = shared_pob_service.load_build(received, slot=slot).effective_dps
        assert loaded_dps == expected.effective_dps
        for _ in range(2):
            xml = shared_pob_service.export_build(slot=slot, fmt="xml")
            item = ET.fromstring(xml).findtext("Items/Item")
            assert item and "Sockets: S S S\n" in item and runes in item
            assert skill not in item
            # Two 60% Perfect Iron Runes with 200% increased effect.
            assert "{rune}360% increased Spell Damage" in item
            reloaded_dps = shared_pob_service.load_build(xml, slot=slot).effective_dps
            assert reloaded_dps == expected.effective_dps
    unknown = character(
        "S S S S S S S", runes + "\nRune: None" * 3 + "\nRune: Unknown Augment", 210
    )
    first = shared_pob_service.load_build(unknown, slot=slot)
    for _ in range(2):
        xml = shared_pob_service.export_build(slot=slot, fmt="xml")
        item = ET.fromstring(xml).findtext("Items/Item")
        assert item and "Rune: Unknown Augment" in item
        assert "{rune}210% increased Spell Damage" in item
        assert shared_pob_service.load_build(xml, slot=slot).effective_dps == first.effective_dps


def test_bind_imported_supports_to_actual_item_and_passive_grants(
    shared_pob_service: BuildService,
) -> None:
    def character(skill: str, spec: str = "", items: str = "", sets: str = "") -> str:
        return f"""<PathOfBuilding2>
<Build level="69" targetVersion="0_1" mainSocketGroup="1"/>
<Skills><SkillSet id="1"><Skill enabled="true" label="Linked group" {sets}>
<Gem nameSpec="{skill}" level="21" quality="0" enabled="true"/>
<Gem nameSpec="Magnified Area II" level="1" quality="0" enabled="true"/>
</Skill></SkillSet></Skills>{spec}{items}</PathOfBuilding2>"""

    def equipment(slots: list[str]) -> str:
        items, assignments = [], []
        for index, slot in enumerate(slots, 1):
            items.append(
                f'<Item id="{index}">Rarity: RARE\nArc Wand\nAttuned Wand\nImplicits: 0\n'
                "Grants Skill: Level 17 Lightning Bolt</Item>"
            )
            assignments.append(f'<Slot name="{slot}" itemId="{index}"/>')
        return f'<Items>{"".join(items)}<ItemSet id="1">{"".join(assignments)}</ItemSet></Items>'

    spec = (
        '<Tree><Spec treeVersion="0_5" classInternalId="10" ascendancyInternalId="Monk1" '
        'nodes="11495,34081,19370"/></Tree>'
    )
    slot = "granted_skill_test"
    for skill, source, xml in (
        ("Hollow Focus", "Tree:19370", character("Hollow Focus", spec=spec)),
        (
            "Lightning Bolt",
            "Item:1:",
            character("Lightning Bolt", items=equipment(["Weapon 1"])),
        ),
    ):
        imported = shared_pob_service.load_build(xml, slot=slot)
        saved = shared_pob_service.export_build(slot=slot, fmt="xml")
        matches = [
            group
            for group in ET.fromstring(saved).findall("Skills/SkillSet/Skill")
            if group.find("Gem").get("nameSpec") == skill
        ]
        assert len(matches) == 1
        assert matches[0].get("source").startswith(source)
        assert matches[0].get("label") == "Linked group"
        assert [gem.get("nameSpec") for gem in matches[0]] == [skill, "Magnified Area II"]
        assert matches[0].find("Gem").get("level") != "21"
        assert imported.main_skill == skill and imported.calculated_skill_group == 1
        assert shared_pob_service.load_build(saved, slot=slot) == imported

    two_wands = equipment(["Weapon 1", "Weapon 1 Swap"])
    ambiguous = shared_pob_service.load_build(
        character("Lightning Bolt", items=two_wands), slot=slot
    )
    assert any("Lightning Bolt" in w for w in ambiguous.import_warnings)

    shared_pob_service.load_build(
        character("Lightning Bolt", items=two_wands, sets='set2="false"'), slot=slot
    )
    groups = ET.fromstring(shared_pob_service.export_build(slot=slot, fmt="xml")).findall(
        "Skills/SkillSet/Skill"
    )
    lightning = {
        g.get("slot"): g for g in groups if g.find("Gem").get("nameSpec") == "Lightning Bolt"
    }
    assert len(lightning["Weapon 1"].findall("Gem")) == 2
    assert len(lightning["Weapon 1 Swap"].findall("Gem")) == 1

    amulet = (
        '<Items><Item id="1">Rarity: RARE\nTest Amulet\nJade Amulet\nImplicits: 0\n'
        'Grants Skill: Level 20 Archmage</Item><ItemSet id="1">'
        '<Slot name="Amulet" itemId="1"/></ItemSet></Items>'
    )
    loaded_arch = shared_pob_service.load_build(character("Archmage", items=amulet), slot=slot)
    assert any("Archmage" in w and "Spirit" in w for w in loaded_arch.import_warnings)
    arch_audit = shared_pob_service.audit_build(slot)
    assert "ambiguous_granted_skills" in arch_audit.warning_codes
    groups = ET.fromstring(shared_pob_service.export_build(slot=slot, fmt="xml")).findall(
        "Skills/SkillSet/Skill"
    )
    archmages = [g for g in groups if g.find("Gem").get("nameSpec") == "Archmage"]
    assert len(archmages) == 2
    assert {g.get("slot") for g in archmages} == {None, "Amulet"}


def _chakra_build(*bindings: tuple[str, str]) -> str:
    root = ET.fromstring(
        '<PathOfBuilding2><Build level="70" targetVersion="0_1"/>'
        '<Tree activeSpec="1"><Spec treeVersion="0_5" classInternalId="10" '
        'ascendancyInternalId="Monk1" nodes="11495,20437,39552"/></Tree></PathOfBuilding2>'
    )
    items = ET.SubElement(root, "Items")
    ET.SubElement(items, "Item", id="10").text = (
        "Rarity: NORMAL\nDoubled Gauntlets\nSockets: S\nRune: Greater Iron Rune\nImplicits: 0"
    )
    item_set = ET.SubElement(items, "ItemSet", id="1")
    ET.SubElement(item_set, "Slot", name="Gloves", itemId="10")
    for index, (slot, name) in enumerate(bindings, 1):
        if slot == "Chakra":
            ET.SubElement(
                items, "Item", id=str(index)
            ).text = f"Rarity: MAGIC\n{name}\nImplicits: 0"
            ET.SubElement(item_set, "Slot", name=slot, itemId=str(index))
        else:
            ET.SubElement(item_set, "RuneSlot", slotName=slot, runeName=name)
    return ET.tostring(root, encoding="unicode")


def test_chakra_import_uses_pob_rune_effects_and_survives_reopen(
    shared_pob_service: BuildService,
) -> None:
    slot = "chakra_reopen"
    native = [
        ("Boots Rune #1", "Farrul's Rune of the Chase"),
        ("Helmet Rune #1", "Saqawal's Rune of Memory"),
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Desert Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    empty = shared_pob_service.load_build(_chakra_build(), slot=slot)
    expected = shared_pob_service.load_build(_chakra_build(*native), slot=slot)
    assert expected.movement_speed_mod > empty.movement_speed_mod
    loose = [("Chakra", name) for _, name in reversed(native)]
    assert shared_pob_service.load_build(_chakra_build(*loose), slot=slot) == expected
    saved = shared_pob_service.export_build(slot=slot, fmt="xml")
    assert "Rune: Greater Iron Rune" in saved
    assert {
        (s.get("slotName"), s.get("runeName"))
        for s in ET.fromstring(saved).findall("Items/ItemSet/RuneSlot")
    } == set(native)
    assert shared_pob_service.load_build(saved, slot=slot) == expected


def test_chakra_import_surfaces_ambiguous_or_overflow_runes_without_aborting(
    shared_pob_service: BuildService,
) -> None:
    slot = "chakra_ambiguous"
    occupied = [
        ("Body Armour Rune #1", "Greater Desert Rune"),
        ("Body Armour Rune #2", "Greater Storm Rune"),
        ("Gloves Rune #1", "Rune of Culmination"),
    ]
    expected = shared_pob_service.load_build(
        _chakra_build(*occupied, ("Helmet Rune #1", "Emergent Instinct")), slot=slot
    )
    assert (
        shared_pob_service.load_build(
            _chakra_build(*occupied, ("Chakra", "Emergent Instinct")), slot=slot
        )
        == expected
    )

    ambiguous = shared_pob_service.load_build(
        _chakra_build(("Chakra", "Emergent Instinct")), slot=slot
    )
    assert any("Emergent Instinct" in w for w in ambiguous.import_warnings)
    audit = shared_pob_service.audit_build(slot)
    assert any(
        m.source == "Chakra" and m.line == "Emergent Instinct" for m in audit.unparsed_modifiers
    )

    overflow = shared_pob_service.load_build(
        _chakra_build(
            ("Chakra", "Farrul's Rune of the Chase"),
            ("Chakra", "Farrul's Rune of the Chase"),
        ),
        slot=slot,
    )
    assert any("Farrul's Rune of the Chase" in w for w in overflow.import_warnings)
