# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for poe.ninja passive heatmap, skill population, trap detector, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.ninja.heatmap import (
    audit_heatmap_traps,
    build_passive_heatmap,
    build_skill_population,
    classify_ab_verdict,
    load_pob2_xml_corpus,
    render_heatmap_markdown,
    validate_xml_skill_slots,
)
from poe2brain.ninja.store import BuildStore
from poe2brain.pob.guide_xml import encode_pob2_xml_to_code
from poe2brain.pob.service import BuildService


def _make_sample_xml(
    *,
    class_name: str = "Ranger",
    asc_name: str = "Pathfinder",
    level: int = 95,
    shared_nodes: list[int],
    ws1_nodes: list[int] | None = None,
    ws2_nodes: list[int] | None = None,
    sockets: dict[int, str] | None = None,
    variant_overrides: dict[int, int] | None = None,
    anoint: str | None = None,
    skills: list[tuple[str, list[str]]] | None = None,
    extra_items: list[tuple[str, str]] | None = None,
) -> str:
    ws1 = ws1_nodes or []
    ws2 = ws2_nodes or []
    all_nodes = sorted(set(shared_nodes) | set(ws1) | set(ws2))
    nodes_csv = ",".join(str(n) for n in all_nodes)
    ws_tags = ""
    if ws1:
        ws_tags += f'<WeaponSet1 nodes="{",".join(str(n) for n in ws1)}"/>'
    if ws2:
        ws_tags += f'<WeaponSet2 nodes="{",".join(str(n) for n in ws2)}"/>'

    items_xml: list[str] = []
    slots_xml: list[str] = []
    sockets_xml: list[str] = []
    next_id = 1
    if anoint:
        items_xml.append(
            f'<Item id="{next_id}">\nRarity: RARE\nSolar Locket\nGold Amulet\n'
            f"Implicits: 1\n{{enchant}}Allocates {anoint}\n+50 to maximum Life\n</Item>"
        )
        slots_xml.append(f'<Slot name="Amulet" itemId="{next_id}"/>')
        next_id += 1
    for slot_name, raw_item in extra_items or []:
        items_xml.append(f'<Item id="{next_id}">\n{raw_item}\n</Item>')
        slots_xml.append(f'<Slot name="{slot_name}" itemId="{next_id}"/>')
        next_id += 1
    for sock_nid, jewel_raw in (sockets or {}).items():
        items_xml.append(f'<Item id="{next_id}">\n{jewel_raw}\n</Item>')
        sockets_xml.append(f'<Socket nodeId="{sock_nid}" itemId="{next_id}"/>')
        next_id += 1

    overrides_xml = ""
    if variant_overrides:
        ov_tags = "".join(
            f'<VariantOverride nodeId="{nid}" effectId="{eid}"/>'
            for nid, eid in variant_overrides.items()
        )
        overrides_xml = f"<Overrides>{ov_tags}</Overrides>"

    skill_tags = []
    for active, sups in skills or []:
        gem_tags = [f'<Gem nameSpec="{active}" level="20" quality="20"/>']
        for sup in sups:
            gem_tags.append(f'<Gem nameSpec="{sup}" level="1"/>')
        skill_tags.append(f'<Skill enabled="true" label="{active}">{"".join(gem_tags)}</Skill>')

    return (
        f'<PathOfBuilding2><Build level="{level}" targetVersion="0_1" '
        f'className="{class_name}" ascendClassName="{asc_name}" mainSocketGroup="1"/>'
        f'<Tree activeSpec="1"><Spec treeVersion="1_0" nodes="{nodes_csv}">'
        f"{ws_tags}<Sockets>{''.join(sockets_xml)}</Sockets>{overrides_xml}"
        f"</Spec></Tree>"
        f'<Skills activeSkillSet="1"><SkillSet id="1">{"".join(skill_tags)}</SkillSet></Skills>'
        f'<Items activeItemSet="1">{"".join(items_xml)}'
        f'<ItemSet id="1">{"".join(slots_xml)}</ItemSet></Items>'
        f"</PathOfBuilding2>"
    )


def _sample_corpus() -> list[str]:
    # Real PoE2 1.0 passive node IDs from poe2.sqlite:
    # 50459=RANGER, 1583=Pathfinder, 16433=Path Seeker (57253=Path of the Warrior),
    # 41619=Enduring Elixirs, 2814=Engineered Blaze, 44605=Remorseless, 35987=Blur,
    # 14343=Deterioration, 20397=Authority, 17303=Utility Ordnance,
    # 28492=Iron Reflexes (Keystone), 19598=Jewel Socket
    emerald = "Rarity: RARE\nViper Eye\nEmerald\nImplicits: 0\n10% increased Attack Damage"
    ruby = "Rarity: RARE\nBlood Shard\nRuby\nImplicits: 0\n10% increased Fire Damage"
    builds: list[str] = []
    for i in range(5):
        shared = [50459, 1583, 16433, 41619, 2814, 44605, 19598]
        if i < 4:
            shared.append(35987)  # Blur 80%
        if i < 2:
            shared.append(28492)  # Iron Reflexes 40%
        ws1 = [14343]  # Deterioration 100% WS1
        ws2 = [20397] + ([17303] if i < 3 else [])  # Authority 100% WS2, Utility Ordnance 60% WS2
        oil_sups = ["Elemental Focus", "Nova Projectiles", "Magnified Area II"]
        if i < 4:
            oil_sups.append("Short Fuse II")
        if i == 0:
            # Include a 1.0-removed support to verify exclude_removed_1_0 filtering
            oil_sups.append("Fire Penetration")
        inc_sups = ["Swift Affliction II", "Fire Attunement"] + (
            ["Rageforged II"] if i < 3 else ["Close Combat II"]
        )
        skills = [
            ("Oil Grenade", oil_sups),
            ("Incendiary Shot", inc_sups),
            ("Withering Presence", ["Clarity I"]),
        ]
        if i < 3:
            skills.append(("Tornado", ["Slow Potency"]))
        builds.append(
            _make_sample_xml(
                level=93 + i,
                shared_nodes=shared,
                ws1_nodes=ws1,
                ws2_nodes=ws2,
                sockets={19598: emerald if i < 3 else ruby},
                variant_overrides={16433: 57253},
                anoint="Flamekeeper" if i < 4 else "Immolation",
                skills=skills,
            )
        )
    return builds


def test_passive_heatmap_shared_ws1_ws2_jewels_anoints_and_compare_diff() -> None:
    corpus = _sample_corpus()
    # Compare build: missing Blur (35987, 80%) and Remorseless (44605, 100%),
    # has low-adoption bloat Heavy Drinker (15617, 0%)!
    compare = _make_sample_xml(
        shared_nodes=[50459, 1583, 16433, 41619, 2814, 15617, 19598],
        ws1_nodes=[14343],
        ws2_nodes=[20397],
        anoint="Flamekeeper",
        skills=[("Oil Grenade", ["Elemental Focus"])],
    )

    report = build_passive_heatmap(corpus, compare_xml=compare, min_pct=40.0, max_bloat_pct=15.0)
    assert report.sample_size == 5

    # Shared vs WS1 vs WS2 split verification
    assert report.nodes[2814].name == "Engineered Blaze"
    assert report.nodes[2814].pct == 100.0
    assert report.nodes[2814].dominant_role == "shared"
    assert report.nodes[14343].name == "Deterioration"
    assert report.nodes[14343].ws1_pct == 100.0
    assert report.nodes[14343].dominant_role == "weapon_set_1"
    assert report.nodes[20397].name == "Authority"
    assert report.nodes[20397].ws2_pct == 100.0
    assert report.nodes[20397].dominant_role == "weapon_set_2"

    # Keystones, Ascendancy, Jewel Sockets, Anoints, Variant Overrides
    assert any(k.node_id == 28492 and k.pct == 40.0 for k in report.keystones)
    assert any(a.node_id == 41619 and a.pct == 100.0 for a in report.ascendancy_nodes)
    assert report.jewel_sockets[0].node_id == 19598
    assert report.jewel_sockets[0].pct == 100.0
    assert report.jewel_sockets[0].top_jewels[0]["jewel"] == "Rare Emerald"
    assert report.anoints[0].name == "Flamekeeper"
    assert report.anoints[0].pct == 80.0
    assert report.anoints[0].in_current_build is True
    assert report.variant_choices[0].node_id == 16433
    assert report.variant_choices[0].effect_id == 57253

    # Compare diff: Missing high-consensus & Low-adoption bloat & Coverage score
    missing_ids = {m.node_id for m in report.missing_high_consensus}
    assert {35987, 44605, 17303, 28492} <= missing_ids
    bloat_ids = {b.node_id for b in report.low_adoption_bloat}
    assert 15617 in bloat_ids
    assert report.coverage is not None
    assert 0.0 < report.coverage.coverage_pct < 100.0
    assert 0.0 < report.coverage.weighted_coverage_pct < 100.0


def test_skill_population_removed_1_0_filter_and_slot_overflow() -> None:
    corpus = _sample_corpus()
    # Compare build has 10 socketed skills (overflow over 9!) + empty default weapon attack
    ten_skills = [
        ("Oil Grenade", ["Elemental Focus", "Deliberation"]),
        ("Incendiary Shot", ["Swift Affliction II"]),
        ("Withering Presence", ["Clarity I"]),
        ("Rapid Shot", []),
        ("Scrap Collector", []),
        ("Berserk", []),
        ("Elemental Weakness", []),
        ("Wind Dancer", []),
        ("Alchemist's Boon", []),
        ("Emergency Reload", []),
    ]
    compare = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=ten_skills,
    )
    # Inject an empty default weapon attack to confirm offline stripping matches .build export
    compare = compare.replace(
        "</SkillSet>",
        '<Skill enabled="true"><Gem nameSpec="Crossbow Shot" '
        'gemId="Metadata/Items/Gem/SkillGemPlayerDefaultCrossbow" level="20"/></Skill></SkillSet>',
    )

    pop = build_skill_population(corpus, compare_xml=compare, exclude_removed_1_0=True)
    assert pop.sample_size == 5
    assert "Fire Penetration" in pop.excluded_removed_1_0_gems
    oil = next(s for s in pop.skills if s.skill_name == "Oil Grenade")
    assert oil.pct == 100.0
    assert all(sup.name != "Fire Penetration" for sup in oil.supports)
    assert oil.top_link_sets

    # Verify compare diffs
    assert any(s.skill_name == "Tornado" for s in pop.missing_consensus_skills)
    assert any(s.skill_name == "Emergency Reload" for s in pop.low_adoption_skills)
    oil_diff = next(d for d in pop.per_skill_support_diffs if d.skill_name == "Oil Grenade")
    assert any(s.name == "Nova Projectiles" for s in oil_diff.missing_consensus_supports)
    assert any(s.name == "Deliberation" for s in oil_diff.low_adoption_supports)

    # Verify offline skill-slot cap check
    assert pop.skill_slot_check is not None
    assert pop.skill_slot_check.slots_used == 10
    assert pop.skill_slot_check.slot_budget == 9
    assert pop.skill_slot_check.overflow == 1
    assert pop.skill_slot_check.warning is not None
    assert len(pop.skill_slot_check.stripped_default_weapon_attacks) == 1

    # Verify Gemling (+3) and Unset Ring (+1) offline slot budget
    unset_ring_xml = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=ten_skills,
        extra_items=[
            (
                "Ring 1",
                "Rarity: RARE\nBand\nUnset Ring\nImplicits: 1\nGrants 1 additional Skill Slot",
            )
        ],
    )
    check_unset = validate_xml_skill_slots(unset_ring_xml)
    assert check_unset.slot_budget == 10
    assert check_unset.overflow == 0

    gemling_xml = _make_sample_xml(
        class_name="Mercenary",
        asc_name="Gemling Legionnaire",
        shared_nodes=[50986, 57819],
        skills=ten_skills,
    )
    check_gemling = validate_xml_skill_slots(gemling_xml)
    assert check_gemling.slot_budget == 12
    assert check_gemling.overflow == 0

    # Verify include_removed_1_0=False retains Fire Penetration
    pop_with_removed = build_skill_population(corpus, exclude_removed_1_0=False)
    oil_all = next(s for s in pop_with_removed.skills if s.skill_name == "Oil Grenade")
    assert any(sup.name == "Fire Penetration" and sup.is_removed_1_0 for sup in oil_all.supports)


def test_audit_heatmap_traps_classification_and_real_traps() -> None:
    """Verify trap detector catches Utility Ordnance, Iron Reflexes, Short Fuse II, and upgrades."""
    corpus = _sample_corpus()
    compare = _make_sample_xml(
        shared_nodes=[50459, 1583, 16433, 41619],
        skills=[("Oil Grenade", ["Elemental Focus"])],
    )
    passive_hm = build_passive_heatmap(corpus, compare_xml=compare)
    skill_pop = build_skill_population(corpus, compare_xml=compare)

    passive_results: dict[int, dict[str, Any]] = {
        2814: {
            "dps_delta": 0.0,
            "dps_delta_pct": 0.0,
            "ehp_delta": 0.0,
            "ehp_delta_pct": 0.0,
            "utility_deltas": {"aoe_delta_pct": 26.85},
        },
        44605: {
            "dps_delta": 1400.0,
            "dps_delta_pct": 3.52,
            "ehp_delta": 120.0,
            "ehp_delta_pct": 0.43,
        },
        17303: {
            "dps_delta": -7400.0,
            "dps_delta_pct": -18.73,
            "ehp_delta": 0.0,
            "ehp_delta_pct": 0.0,
            "utility_deltas": {"cooldown_delta": -0.222},
        },
        28492: {
            "dps_delta": 0.0,
            "dps_delta_pct": 0.0,
            "ehp_delta": -14000.0,
            "ehp_delta_pct": -52.23,
        },
        35987: {"dps_delta": 0.0, "dps_delta_pct": 0.0, "ehp_delta": 1500.0, "ehp_delta_pct": 5.38},
    }
    support_results: dict[tuple[str, str], dict[str, Any]] = {
        ("Oil Grenade", "Short Fuse II"): {
            "dps_delta": -12500.0,
            "dps_delta_pct": -31.8,
            "ehp_delta": 0.0,
            "ehp_delta_pct": 0.0,
        },
        ("Oil Grenade", "Nova Projectiles"): {
            "dps_delta": 3200.0,
            "dps_delta_pct": 8.0,
            "ehp_delta": -1500.0,
            "ehp_delta_pct": -4.0,
        },
    }

    audit = audit_heatmap_traps(
        compare,
        passive_hm,
        skill_population=skill_pop,
        min_adoption_pct=20.0,
        passive_evaluator=lambda nid: passive_results.get(
            nid, {"dps_delta": 0.0, "dps_delta_pct": 0.0, "ehp_delta": 0.0, "ehp_delta_pct": 0.0}
        ),
        support_evaluator=lambda sk, sup: support_results.get(
            (sk, sup),
            {"dps_delta": 0.0, "dps_delta_pct": 0.0, "ehp_delta": 0.0, "ehp_delta_pct": 0.0},
        ),
    )

    verdicts = {(i.kind, i.name): i.verdict for i in audit.items}
    assert verdicts[("passive", "Engineered Blaze")] == "confirmed_upgrade"
    assert verdicts[("passive", "Remorseless")] == "confirmed_upgrade"
    assert verdicts[("passive", "Blur")] == "confirmed_upgrade"
    assert verdicts[("passive", "Utility Ordnance")] == "trap_warning"
    assert verdicts[("passive", "Iron Reflexes")] == "trap_warning"
    assert verdicts[("support", "Short Fuse II")] == "trap_warning"
    assert verdicts[("support", "Nova Projectiles")] == "tradeoff"

    # Also test direct classifier edge cases
    v_tr, _ = classify_ab_verdict(dps_delta_pct=6.0, ehp_delta_pct=-6.0)
    assert v_tr == "tradeoff"
    v_up, _ = classify_ab_verdict(dps_delta_pct=4.5, ehp_delta_pct=0.0)
    assert v_up == "confirmed_upgrade"


def test_audit_heatmap_traps_live_headless_pob2(build_service: BuildService) -> None:
    """Run real headless PoB2 A/B trap audit on a Ranger build (offline)."""
    corpus = _sample_corpus()
    compare = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=[("Incendiary Shot", ["Swift Affliction II"])],
        extra_items=[
            (
                "Weapon 1",
                "Rarity: RARE\nTest Bow\nDyad Crossbow\nImplicits: 0\n"
                "100% increased Physical Damage\n+50 to all Attributes",
            ),
            (
                "Body Armour",
                "Rarity: RARE\nEvasion Vest\nSleek Jacket\nImplicits: 0\n"
                "+500 to Evasion Rating\n+100 to maximum Life",
            ),
        ],
    )
    passive_hm = build_passive_heatmap(corpus, compare_xml=compare)
    audit = audit_heatmap_traps(
        compare,
        passive_hm,
        min_adoption_pct=40.0,
        max_passives=4,
        max_supports=0,
        service=build_service,
    )
    assert audit.evaluated_count >= 1
    assert audit.baseline_dps is not None and audit.baseline_dps > 0
    assert all(i.verdict in {"confirmed_upgrade", "tradeoff", "trap_warning"} for i in audit.items)


def test_ninja_heatmap_cli_xml_dir_build_store_json_and_markdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI poe2 ninja heatmap works offline with --xml-dir, BuildStore, --compare, and --json."""
    corpus = _sample_corpus()
    xml_dir = tmp_path / "xmls"
    xml_dir.mkdir()
    for idx, xml in enumerate(corpus):
        (xml_dir / f"build_{idx:02d}.xml").write_text(xml, encoding="utf-8")

    compare_file = tmp_path / "my_build.xml"
    compare_file.write_text(
        _make_sample_xml(
            shared_nodes=[50459, 1583, 16433, 41619, 2814, 15617],
            skills=[("Oil Grenade", ["Elemental Focus"])],
        ),
        encoding="utf-8",
    )

    runner = CliRunner()
    res_json = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--xml-dir",
            str(xml_dir),
            "--compare",
            str(compare_file),
            "--json",
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    payload = json.loads(res_json.stdout)
    assert payload["sample_size"] == 5
    assert payload["passive_heatmap"]["top_notables"]
    assert payload["passive_heatmap"]["missing_high_consensus"]
    assert payload["skill_population"]["skills"][0]["skill_name"] == "Oil Grenade"

    res_md = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--xml-dir",
            str(xml_dir),
            "--compare",
            str(compare_file),
            "--markdown",
        ],
    )
    assert res_md.exit_code == 0, res_md.output
    assert "# poe.ninja Passive & Skill Heatmap (n=5)" in res_md.stdout
    assert "Engineered Blaze" in res_md.stdout
    assert "Oil Grenade" in res_md.stdout

    # Also verify BuildStore offline querying via --ascendancy / --skill / --min-level
    cache_dir = tmp_path / "cache"
    store = BuildStore(cache_dir / "builds.sqlite")
    for idx, xml in enumerate(corpus):
        store.upsert_build(
            {
                "account": f"acct{idx}",
                "character": f"char{idx}",
                "league": "Conquerors of Wraeclast",
                "class_name": "Ranger",
                "ascendancy_name": "Pathfinder",
                "level": 93 + idx,
                "main_skill": "Oil Grenade",
                "active_skills": ["Oil Grenade", "Incendiary Shot"],
                "effective_dps": 50000.0 + idx * 1000.0,
                "pob_code": encode_pob2_xml_to_code(xml),
            }
        )
    loaded = load_pob2_xml_corpus(
        build_store=store,
        league="Conquerors of Wraeclast",
        ascendancy="Pathfinder",
        skill="Oil Grenade",
        min_level=95,
        limit=10,
    )
    assert len(loaded) == 3

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_BUILD_STORE_PATH", str(cache_dir / "builds.sqlite"))
    res_store = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--league",
            "Conquerors of Wraeclast",
            "--ascendancy",
            "Pathfinder",
            "--skill",
            "Oil Grenade",
            "--min-level",
            "95",
            "--json",
        ],
    )
    assert res_store.exit_code == 0, res_store.output
    store_payload = json.loads(res_store.stdout)
    assert store_payload["sample_size"] == 3
    assert store_payload["source"] == "build_store"

    # Markdown renderer smoke test directly
    md_text = render_heatmap_markdown(
        build_passive_heatmap(corpus),
        build_skill_population(corpus),
    )
    assert "## Top Notables" in md_text
    assert "## Skill & Support Gem Population" in md_text


def test_missing_gamedata_db_is_not_cached_empty(tmp_path: Path) -> None:
    """Loading before gamedata DB exists must not poison cache for subsequent calls."""
    import shutil

    from poe2brain.config import get_gamedata_db_path

    missing_db = tmp_path / "delayed_poe2.sqlite"
    xml = _make_sample_xml(shared_nodes=[2814])

    first = build_passive_heatmap([xml], db_path=missing_db)
    assert first.nodes[2814].kind == "unknown"

    shutil.copyfile(get_gamedata_db_path(), missing_db)
    second = build_passive_heatmap([xml], db_path=missing_db)
    assert second.nodes[2814].name == "Engineered Blaze"
    assert second.nodes[2814].kind == "notable"


def test_unset_ring_fallback_matches_base_name_only() -> None:
    """A Gold Ring named 'Unset Ring' must NOT grant a bonus skill slot."""
    ten_skills = [(f"Skill {i}", []) for i in range(10)]
    decoy_xml = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=ten_skills,
        extra_items=[
            (
                "Ring 1",
                "Rarity: RARE\nUnset Ring\nGold Ring\nImplicits: 0\n+20 to maximum Life",
            )
        ],
    )
    check_decoy = validate_xml_skill_slots(decoy_xml)
    assert check_decoy.slot_budget == 9
    assert check_decoy.overflow == 1

    real_unset_xml = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=ten_skills,
        extra_items=[("Ring 1", "Rarity: RARE\nViper Band\nUnset Ring\nImplicits: 0")],
    )
    check_real = validate_xml_skill_slots(real_unset_xml)
    assert check_real.slot_budget == 10
    assert check_real.overflow == 0


def test_corpus_limit_counts_usable_builds_only(tmp_path: Path) -> None:
    """Malformed XML files or bad BuildStore share codes must not consume --limit."""
    valid_xml = _sample_corpus()[0]

    xml_dir = tmp_path / "mixed"
    xml_dir.mkdir()
    (xml_dir / "00_binary.xml").write_bytes(b"\xff\xfe\x00\x80invalid_utf8")
    (xml_dir / "00_corrupt.xml").write_text("<PathOfBuilding2><Broken", encoding="utf-8")
    (xml_dir / "01_wrong_root.xml").write_text("<NotPoB/>", encoding="utf-8")
    (xml_dir / "02_valid.xml").write_text(valid_xml, encoding="utf-8")
    loaded_dir = load_pob2_xml_corpus(xml_dir=xml_dir, limit=1)
    assert len(loaded_dir) == 1

    store = BuildStore(tmp_path / "store.sqlite")
    store.upsert_build(
        {
            "account": "bad",
            "character": "top_rank",
            "league": "Conquerors of Wraeclast",
            "class_name": "Ranger",
            "ascendancy_name": "Pathfinder",
            "level": 100,
            "main_skill": "Oil Grenade",
            "effective_dps": 999999.0,
            "pob_code": "!!!not_valid_pob_code!!!",
        }
    )
    store.upsert_build(
        {
            "account": "good",
            "character": "second_rank",
            "league": "Conquerors of Wraeclast",
            "class_name": "Ranger",
            "ascendancy_name": "Pathfinder",
            "level": 95,
            "main_skill": "Oil Grenade",
            "effective_dps": 50000.0,
            "pob_code": encode_pob2_xml_to_code(valid_xml),
        }
    )
    loaded_store = load_pob2_xml_corpus(
        build_store=store,
        league="Conquerors of Wraeclast",
        ascendancy="Pathfinder",
        limit=1,
    )
    assert len(loaded_store) == 1


def test_duplicate_skill_group_ranks_by_eligible_supports() -> None:
    """Removed 1.0 supports are excluded before ranking duplicate copies on corpus & compare."""
    xml = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=[
            ("Oil Grenade", ["Fire Penetration", "Volatility"]),
            ("Oil Grenade", ["Elemental Focus"]),
        ],
    )
    corpus_xml = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=[("Oil Grenade", ["Elemental Focus", "Nova Projectiles"])],
    )
    pop = build_skill_population([xml, corpus_xml], compare_xml=xml, exclude_removed_1_0=True)
    oil = next(s for s in pop.skills if s.skill_name == "Oil Grenade")
    assert "Elemental Focus" in [s.name for s in oil.supports]
    assert {"Fire Penetration", "Volatility"} <= set(pop.excluded_removed_1_0_gems)
    oil_diff = next(d for d in pop.per_skill_support_diffs if d.skill_name == "Oil Grenade")
    assert oil_diff.current_supports == ["Elemental Focus"]


def test_audit_traps_live_pob2_supports_and_slot_isolation() -> None:
    """Live PoB2 support A/B uses auto_bootstrap=False private bridge and isolates FullDPS."""
    from poe2brain.pob.bridge import Pob2Bridge

    private_bridge = Pob2Bridge(auto_bootstrap=False)
    if not private_bridge.paths.is_ready:
        pytest.skip("PoB2 runtime not bootstrapped")
    private_svc = BuildService(bridge=private_bridge, owns_bridge=True)
    try:
        # Pre-populate both 'main' and '_heatmap_trap_audit' to confirm neither is clobbered
        sentinel_xml = _make_sample_xml(
            class_name="Sorceress",
            asc_name="Stormweaver",
            shared_nodes=[54447],
            skills=[("Spark", [])],
        )
        private_svc.load_build(sentinel_xml, slot="_heatmap_trap_audit")
        private_svc.load_build(sentinel_xml, slot="main")

        corpus = _sample_corpus()
        compare = _make_sample_xml(
            shared_nodes=[50459, 1583],
            # Two copies of Incendiary Shot: Group 1 (main, FullDPS) is missing Fire Attunement,
            # Group 2 already has Fire Attunement — audit must select and simulate Group 1.
            # Group 3 is non-FullDPS Oil Grenade: must measure Oil Grenade's own DPS, NOT Group 1!
            skills=[
                ("Incendiary Shot", ["Swift Affliction II"]),
                ("Incendiary Shot", ["Fire Attunement"]),
                ("Oil Grenade", ["Elemental Focus"]),
            ],
            extra_items=[
                (
                    "Weapon 1",
                    "Rarity: RARE\nTest Bow\nDyad Crossbow\nImplicits: 0\n"
                    "100% increased Physical Damage\n+50 to all Attributes",
                ),
            ],
        )
        # Mark ONLY Group 1 (Incendiary Shot) as includeInFullDPS="true" so FullDPS != Oil Grenade
        compare = compare.replace(
            '<Skill enabled="true" label="Incendiary Shot">',
            '<Skill enabled="true" includeInFullDPS="true" label="Incendiary Shot">',
            1,
        )
        passive_hm = build_passive_heatmap(corpus, compare_xml=compare)
        skill_pop = build_skill_population(corpus, compare_xml=compare)

        audit = audit_heatmap_traps(
            compare,
            passive_hm,
            skill_population=skill_pop,
            min_adoption_pct=40.0,
            max_passives=0,
            max_supports=6,
            service=private_svc,
        )
        assert audit.evaluated_count >= 2
        assert audit.notes == []
        fire_att = next(
            i for i in audit.items if i.kind == "support" and i.name == "Fire Attunement"
        )
        assert fire_att.skill_name == "Incendiary Shot"
        assert fire_att.dps_delta_pct is not None and fire_att.dps_delta_pct > 0.0
        assert fire_att.verdict == "confirmed_upgrade"
        assert "[measured on build EffectiveDPS]" in fire_att.reason

        # Secondary non-FullDPS Oil Grenade must measure its own DPS, catching Short Fuse II trap!
        oil_items = [i for i in audit.items if i.skill_name == "Oil Grenade"]
        assert oil_items
        assert all("[measured on Oil Grenade (group #3)]" in i.reason for i in oil_items)
        short_fuse = next(
            (i for i in oil_items if i.name == "Short Fuse II"),
            None,
        )
        assert short_fuse is not None
        assert short_fuse.dps_delta_pct is not None and short_fuse.dps_delta_pct < -5.0
        assert short_fuse.verdict == "trap_warning"

        # Verify slot isolation: 'main' is still active, '_heatmap_trap_audit' intact, no leak
        slots_info = private_svc.list_slots()
        assert slots_info["activeSlot"] == "main"
        slot_names = {s["slot"] for s in slots_info["slots"]}
        assert "_heatmap_trap_audit" in slot_names
        assert not any(name.startswith("__heatmap_trap_") for name in slot_names)
        assert private_svc.get_stats("_heatmap_trap_audit").class_name == "Sorceress"
    finally:
        private_svc.close()


def test_audit_traps_uses_effective_dps_and_cleans_up_on_baseline_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify EffectiveDPS, AreaOfEffectMod extra_fields, shared-bridge cleanup, and errors."""
    from unittest.mock import MagicMock

    corpus = _sample_corpus()
    compare = _make_sample_xml(shared_nodes=[50459, 1583], skills=[("Oil Grenade", [])])
    passive_hm = build_passive_heatmap(corpus, compare_xml=compare)

    # 1) EffectiveDPS + zero-after preservation + AreaOfEffectMod extra_fields utility upgrade
    fake_svc = MagicMock()
    fake_svc.list_slots.return_value = {"activeSlot": "main", "slots": [{"slot": "main"}]}
    fake_svc.load_build.return_value = MagicMock(effective_dps=1000.0, total_ehp=5000.0)
    seen_extra_fields: list[Any] = []
    calls = iter(
        [
            {
                "before": {
                    "EffectiveDPS": 1000.0,
                    "FullDPS": 0.0,
                    "CombinedDPS": 0.0,
                    "TotalDPS": 0.0,
                    "TotalEHP": 5000.0,
                },
                "after": {
                    "EffectiveDPS": 1250.0,
                    "FullDPS": 0.0,
                    "CombinedDPS": 0.0,
                    "TotalDPS": 0.0,
                    "TotalEHP": 5000.0,
                },
            },
            {
                "before": {
                    "EffectiveDPS": 1000.0,
                    "FullDPS": 0.0,
                    "TotalEHP": 5000.0,
                },
                "after": {
                    "EffectiveDPS": 0.0,
                    "FullDPS": 0.0,
                    "TotalEHP": 5000.0,
                },
            },
            {
                "before": {
                    "EffectiveDPS": 1000.0,
                    "TotalEHP": 5000.0,
                    "AreaOfEffectMod": 1.0,
                },
                "after": {
                    "EffectiveDPS": 1000.0,
                    "TotalEHP": 5000.0,
                    "AreaOfEffectMod": 1.25,
                },
            },
        ]
    )

    def _diff_stub(**kwargs: Any) -> dict[str, Any]:
        seen_extra_fields.append(kwargs.get("extra_fields"))
        return next(calls)

    fake_svc.diff_passive_nodes.side_effect = _diff_stub
    # Simulate scratch slot appearing after load_build so cleanup confirms presence before delete
    created_name: list[str] = []

    def _fake_load(_xml: str, *, slot: str, **_kw: Any) -> Any:
        created_name.append(slot)
        fake_svc.list_slots.return_value = {
            "activeSlot": slot,
            "slots": [{"slot": "main"}, {"slot": slot}],
        }
        return MagicMock(effective_dps=1000.0, total_ehp=5000.0)

    fake_svc.load_build.side_effect = _fake_load
    audit = audit_heatmap_traps(
        compare,
        passive_hm,
        min_adoption_pct=40.0,
        max_passives=3,
        max_supports=0,
        service=fake_svc,
    )
    assert audit.items[0].dps_delta_pct == 25.0
    assert audit.items[0].verdict == "confirmed_upgrade"
    assert audit.items[1].dps_delta_pct == -100.0
    assert audit.items[1].verdict == "trap_warning"
    assert audit.items[2].utility_deltas["aoe_delta_pct"] == 25.0
    assert audit.items[2].verdict == "confirmed_upgrade"
    assert seen_extra_fields == [["AreaOfEffectMod"]] * 3
    fake_svc.delete_slot.assert_called_once_with(created_name[0])
    fake_svc.close.assert_not_called()

    # 2) Owned BuildService STILL restores active slot & deletes scratch slot BEFORE close()
    owned_events: list[str] = []
    owned_svc = MagicMock()
    owned_slot_holder: list[str] = []
    owned_svc.list_slots.side_effect = lambda: {
        "activeSlot": owned_slot_holder[0] if owned_slot_holder else "main",
        "slots": [{"slot": "main"}]
        + ([{"slot": owned_slot_holder[0]}] if owned_slot_holder else []),
    }

    def _owned_load(_xml: str, *, slot: str, **_kw: Any) -> Any:
        owned_slot_holder.append(slot)
        raise RuntimeError("baseline boom")

    owned_svc.load_build.side_effect = _owned_load
    owned_svc.bridge.call.side_effect = lambda m, p: owned_events.append(f"{m}:{p['slot']}")
    owned_svc.delete_slot.side_effect = lambda s: owned_events.append(f"delete:{s}")
    owned_svc.close.side_effect = lambda: owned_events.append("close")
    monkeypatch.setattr("poe2brain.pob.service.BuildService", lambda: owned_svc)
    with pytest.raises(RuntimeError, match="baseline boom"):
        audit_heatmap_traps(compare, passive_hm, max_passives=1, max_supports=0)
    assert owned_events == [
        "switch_slot:main",
        f"delete:{owned_slot_holder[0]}",
        "close",
    ]

    # 3) list_slots() failure aborts cleanly before load_build without deleting any user slot
    broken_svc = MagicMock()
    broken_svc.list_slots.side_effect = RuntimeError("bridge offline")
    with pytest.raises(RuntimeError, match="bridge offline"):
        audit_heatmap_traps(compare, passive_hm, max_passives=1, max_supports=0, service=broken_svc)
    broken_svc.load_build.assert_not_called()
    broken_svc.delete_slot.assert_not_called()

    # 4) Negative limits raise ValueError
    with pytest.raises(ValueError, match="max_passives"):
        audit_heatmap_traps(compare, passive_hm, max_passives=-1)


def test_cli_verify_limit_notes_and_offline_update_suppression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI rejects negative --verify-limit, renders notes/empty status, and stays offline."""
    corpus = _sample_corpus()
    xml_dir = tmp_path / "xmls"
    xml_dir.mkdir()
    (xml_dir / "01.xml").write_text(corpus[0], encoding="utf-8")
    compare_file = tmp_path / "my.xml"
    compare_file.write_text(
        _make_sample_xml(shared_nodes=[50459, 1583], skills=[("Oil Grenade", [])]),
        encoding="utf-8",
    )

    runner = CliRunner()
    # 1) Reject negative --verify-limit
    neg = runner.invoke(
        app,
        ["ninja", "heatmap", "--xml-dir", str(xml_dir), "--verify-limit", "-1"],
    )
    assert neg.exit_code != 0

    # 2) Suppress update notice AND realm prompt for --xml-dir offline workflow
    seen_flags: list[tuple[bool, bool]] = []
    import poe2brain.cli.ninja_cmds as ninja_cmds_mod

    orig_run_cli = ninja_cmds_mod._run_cli

    def _spy_run_cli(*args: Any, **kwargs: Any) -> Any:
        seen_flags.append(
            (bool(kwargs.get("suppress_update_notice")), bool(kwargs.get("prompt_realm", True)))
        )
        return orig_run_cli(*args, **kwargs)

    monkeypatch.setattr(ninja_cmds_mod, "_run_cli", _spy_run_cli)
    res_off = runner.invoke(app, ["ninja", "heatmap", "--xml-dir", str(xml_dir), "--json"])
    assert res_off.exit_code == 0, res_off.output
    assert seen_flags == [(True, False)]

    # 3) Verification notes AND empty-candidates status render in terminal & Markdown
    from poe2brain.ninja.heatmap import HeatmapTrapAuditReport

    failed_audit = HeatmapTrapAuditReport(
        evaluated_count=0,
        items=[],
        notes=["Skipped passive Engineered Blaze (2814): simulated error"],
    )
    md = render_heatmap_markdown(build_passive_heatmap(corpus), trap_audit=failed_audit)
    assert "## PoB2 A/B Consensus Trap Audit" in md
    assert "Skipped passive Engineered Blaze (2814): simulated error" in md

    empty_audit = HeatmapTrapAuditReport(evaluated_count=0, items=[], notes=[])
    md_empty = render_heatmap_markdown(build_passive_heatmap(corpus), trap_audit=empty_audit)
    assert "## PoB2 A/B Consensus Trap Audit" in md_empty
    assert "No eligible candidates" in md_empty

    monkeypatch.setattr(
        "poe2brain.ninja.heatmap.audit_heatmap_traps",
        lambda *a, **kw: failed_audit,
    )
    monkeypatch.setattr(ninja_cmds_mod._mcp(), "get_build_service", lambda: object())
    res_term = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--xml-dir",
            str(xml_dir),
            "--compare",
            str(compare_file),
            "--verify-pob",
        ],
    )
    assert res_term.exit_code == 0, res_term.output
    assert "Skipped passive Engineered Blaze (2814): simulated error" in res_term.output

    monkeypatch.setattr(
        "poe2brain.ninja.heatmap.audit_heatmap_traps",
        lambda *a, **kw: empty_audit,
    )
    res_empty = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--xml-dir",
            str(xml_dir),
            "--compare",
            str(compare_file),
            "--verify-pob",
        ],
    )
    assert res_empty.exit_code == 0, res_empty.output
    assert "No eligible candidates" in res_empty.output

    # 4) Terminal audit table renders support target skill and scope/reason
    from poe2brain.ninja.heatmap import TrapAuditCandidate

    scoped_audit = HeatmapTrapAuditReport(
        evaluated_count=1,
        items=[
            TrapAuditCandidate(
                kind="support",
                name="Short Fuse II",
                skill_name="Oil Grenade",
                adoption_pct=80.0,
                dps_delta=-5000.0,
                dps_delta_pct=-31.8,
                ehp_delta=0.0,
                ehp_delta_pct=0.0,
                verdict="trap_warning",
                reason=(
                    "Net negative primary impact (DPS -31.8%). "
                    "[measured on Oil Grenade (group #3)]"
                ),
            )
        ],
    )
    monkeypatch.setattr(
        "poe2brain.ninja.heatmap.audit_heatmap_traps",
        lambda *a, **kw: scoped_audit,
    )
    res_scoped = runner.invoke(
        app,
        [
            "ninja",
            "heatmap",
            "--xml-dir",
            str(xml_dir),
            "--compare",
            str(compare_file),
            "--verify-pob",
        ],
    )
    assert res_scoped.exit_code == 0, res_scoped.output
    # Reconstruct each column of the trap-audit Rich table so assertions stay
    # independent of 80-column CI line wrapping while still verifying zero truncation.
    audit_section = res_scoped.output.split("PoB2 A/B Consensus Trap Audit", 1)[1]
    border = "│" if "│" in audit_section else "|"
    data_rows = [
        [cell.strip() for cell in stripped[1:-1].split(border)]
        for line in audit_section.splitlines()
        if (stripped := line.strip()).startswith(border) and stripped.endswith(border)
    ]
    assert data_rows, f"Expected rendered trap-audit rows:\n{audit_section}"
    col_compact = [
        "".join(
            "".join(part.split())
            for row in data_rows
            if col_idx < len(row) and (part := row[col_idx])
        )
        for col_idx in range(len(data_rows[0]))
    ]
    assert "ShortFuseII(OilGrenade)" in col_compact[1]
    assert "trap_warning" in col_compact[5]
    assert "OilGrenade(group#3)" in col_compact[6]
    assert all("…" not in text and "..." not in text for text in col_compact)


def test_round3_unicode_digits_oserror_focus_restore_and_cleanup_edge_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover Round-3 edge cases: ASCII digits, OSError surface, focus restore, delete_slot."""
    from unittest.mock import MagicMock

    # 1) Unicode superscript digit in level/nodes does not crash parsing
    unicode_xml = (
        '<PathOfBuilding2><Build level="²" mainSocketGroup="²" className="Ranger"/>'
        '<Tree activeSpec="²"><Spec nodes="50459,²"/></Tree>'
        '<Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="²"><Gem nameSpec="Oil Grenade"/></Skill>'
        "</SkillSet></Skills></PathOfBuilding2>"
    )
    loaded_u = load_pob2_xml_corpus(xml_texts=[unicode_xml], limit=1)
    assert len(loaded_u) == 1
    hm_u = build_passive_heatmap(loaded_u)
    assert hm_u.sample_size == 1

    # 2) Filesystem OSError in xml_dir surfaces with offending file path (not silently skipped)
    err_dir = tmp_path / "err_dir"
    err_dir.mkdir()
    bad_file = err_dir / "01_unreadable.xml"
    bad_file.write_text("<PathOfBuilding2/>", encoding="utf-8")
    orig_read_text = Path.read_text

    def _boom_read(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == bad_file:
            raise PermissionError("permission denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _boom_read)
    with pytest.raises(OSError, match="01_unreadable.xml"):
        load_pob2_xml_corpus(xml_dir=err_dir, limit=1)
    monkeypatch.undo()

    # 3) Focused non-FullDPS support uses selected-skill DPS even when build FullDPS is unchanged
    corpus = _sample_corpus()
    compare = _make_sample_xml(
        shared_nodes=[50459, 1583],
        skills=[("Incendiary Shot", ["Swift Affliction II"]), ("Oil Grenade", ["Elemental Focus"])],
    )
    passive_hm = build_passive_heatmap(corpus, compare_xml=compare)
    skill_pop = build_skill_population(corpus, compare_xml=compare)

    svc = MagicMock()
    svc.list_slots.return_value = {"activeSlot": "main", "slots": [{"slot": "main"}]}
    svc.load_build.return_value = MagicMock(effective_dps=50000.0, total_ehp=10000.0)
    svc.inspect_build.return_value = {
        "skills": {
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "isMainSkill": True,
                    "includeInFullDPS": True,
                    "mainActiveSkillName": "Incendiary Shot",
                    "gems": [{"name": "Incendiary Shot", "isSupport": False}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "isMainSkill": False,
                    "includeInFullDPS": False,
                    "mainActiveSkillName": "Oil Grenade",
                    "gems": [{"name": "Oil Grenade", "isSupport": False}],
                },
            ]
        }
    }
    # Build-wide FullDPS stays 50000 (effective_dps_delta=0), but Oil Grenade drops 10000 -> 6820!
    svc.what_if.return_value = MagicMock(
        effective_dps_delta=0.0,
        effective_dps_pct=0.0,
        total_ehp_delta=0.0,
        total_ehp_pct=0.0,
        baseline_stats=MagicMock(
            player_skill_dps=10000.0, minion_skill_dps=None, effective_dps=50000.0
        ),
        after_stats=MagicMock(
            player_skill_dps=6820.0, minion_skill_dps=None, effective_dps=50000.0
        ),
    )
    audit = audit_heatmap_traps(
        compare,
        passive_hm,
        skill_population=skill_pop,
        min_adoption_pct=80.0,
        max_passives=0,
        max_supports=4,
        service=svc,
    )
    oil_evals = [i for i in audit.items if i.skill_name == "Oil Grenade"]
    assert oil_evals
    assert oil_evals[0].dps_delta_pct == -31.8
    assert oil_evals[0].verdict == "trap_warning"

    # 4) Failed focus load ALWAYS re-establishes baseline even when focused_skill_group was None;
    #    if restore fails, candidate is skipped with a note (no what_if call).
    focus_calls: list[Any] = []
    svc_fail = MagicMock()
    svc_fail.list_slots.side_effect = [
        {"activeSlot": "main", "slots": [{"slot": "main"}]},
        RuntimeError("list_slots failed during cleanup"),
    ]
    svc_fail.inspect_build.return_value = {
        "skills": {
            "socketGroups": [
                {
                    "index": 2,
                    "enabled": True,
                    "isMainSkill": False,
                    "includeInFullDPS": False,
                    "mainActiveSkillName": "Oil Grenade",
                    "gems": [{"name": "Oil Grenade", "isSupport": False}],
                },
            ]
        }
    }

    def _load_fail(_xml: str, *, slot: str, skill_group: int | None = None, **_kw: Any) -> Any:
        focus_calls.append(skill_group)
        if len(focus_calls) == 1:
            return MagicMock(effective_dps=1000.0, total_ehp=5000.0)
        if skill_group is not None:
            raise RuntimeError("cannot focus buff")
        raise RuntimeError("restore boom")

    svc_fail.load_build.side_effect = _load_fail
    # Also verify delete_slot is still attempted when cleanup list_slots() fails, and non-absent
    # delete errors append a cleanup warning note!
    svc_fail.delete_slot.side_effect = RuntimeError("disk io error")
    audit_fail = audit_heatmap_traps(
        compare,
        passive_hm,
        skill_population=skill_pop,
        min_adoption_pct=80.0,
        max_passives=0,
        max_supports=1,
        service=svc_fail,
    )
    assert focus_calls == [None, 2, None]
    svc_fail.what_if.assert_not_called()
    svc_fail.delete_slot.assert_called_once()
    assert any("baseline restore failed" in n for n in audit_fail.notes)
    assert any("Cleanup warning for scratch slot" in n for n in audit_fail.notes)
