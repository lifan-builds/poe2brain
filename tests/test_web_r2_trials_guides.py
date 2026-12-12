# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Website-Bench Round 2 Track 2 tests: W12b (Trial Readiness) & W07a (Maxroll Guide/Planner)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import httpx
import pytest

from poe2brain.http import BrowserVerificationRequired, GGGRateLimiter, Poe2HttpClient
from poe2brain.models.builds import BuildStats, HcRipAuditReport
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob.guide_importers import (
    GuideImportError,
    _extract_maxroll_planner_candidates,
    import_guide_url,
    parse_maxroll_planner_payload,
)
from poe2brain.pob.hc_audit import evaluate_trial_readiness
from poe2brain.pob.service import BuildService

FIXTURE_AMAZON = (
    Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"
)


def _load_fixture_code(fixture_id: str) -> str:
    fixture_path = Path(__file__).parent / "fixtures" / "sample_builds.json.gz"
    with gzip.open(fixture_path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


def test_w12b_ci_es_build_flags_no_es_instant_brick_and_ci_chaos_immunity() -> None:
    ci_stats = BuildStats(
        class_name="Sorceress",
        ascendancy_name="Stormweaver",
        level=95,
        life=1.0,
        life_unreserved=1.0,
        energy_shield=11500.0,
        es_recharge=1800.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=100.0,
        chaos_immune=True,
        phys_max_hit=15000.0,
        fire_max_hit=48000.0,
        cold_max_hit=48000.0,
        lightning_max_hit=48000.0,
        chaos_max_hit=999999.0,
        movement_speed_mod=1.40,
        keystones=["Chaos Inoculation"],
        active_skills=["Arc", "Blink"],
    )
    rep = evaluate_trial_readiness(ci_stats)

    sek = rep.sekhema_zarokh
    assert sek.primary_defense == "es_ci"
    assert sek.verdict == "caution"
    assert sek.honour_pool_proxy == 11501.0
    assert sek.movement_speed_pct == 40.0
    assert sek.has_mobility_skill is True
    sek_ids = {r.risk_id: r.severity for r in sek.risk_flags}
    assert sek_ids["sekhema_no_es_affliction"] == "critical"
    assert "You have no Energy Shield" in sek.avoid_afflictions[0]
    assert sek.recommended_boons

    chaos = rep.trial_of_chaos
    chaos_ids = {r.risk_id for r in chaos.risk_flags}
    assert "chaos_trial_low_chaos_defense" not in chaos_ids
    assert "chaos_trial_es_dot_bypass" not in chaos_ids
    assert any("Stalking Ruin" in m for m in chaos.avoid_ultimatum_mods)


def test_w12b_evasion_low_chaos_phys_degen_build_flags_high_risk_both_trials() -> None:
    amazon_stats = BuildStats(
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=97,
        life=1824.0,
        life_unreserved=1824.0,
        energy_shield=200.0,
        evasion=10953.0,
        evade_chance=29.2,
        deflect_chance=78.8,
        armour=587.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=21.0,
        phys_max_hit=3340.0,
        fire_max_hit=11296.0,
        cold_max_hit=11296.0,
        lightning_max_hit=11296.0,
        chaos_max_hit=3877.0,
        life_regen=-54.72,
        movement_speed_mod=1.747,
        active_skills=["Ice Shot", "Rhoa Mount"],
    )
    rep = evaluate_trial_readiness(amazon_stats)

    sek = rep.sekhema_zarokh
    assert sek.primary_defense == "evasion"
    assert sek.verdict == "high_risk"
    assert sek.honour_pool_proxy == 2024.0
    sek_ids = {r.risk_id for r in sek.risk_flags}
    assert {
        "sekhema_no_evasion_affliction",
        "sekhema_low_honour_pool",
        "sekhema_low_phys_max_hit",
        "sekhema_low_ele_max_hit",
        "sekhema_negative_sustain",
    }.issubset(sek_ids)
    assert any("You have no Evasion" in a for a in sek.avoid_afflictions)

    chaos = rep.trial_of_chaos
    assert chaos.verdict == "high_risk"
    chaos_ids = {r.risk_id: r.severity for r in chaos.risk_flags}
    assert chaos_ids["chaos_trial_low_phys_max_hit"] == "critical"
    assert chaos_ids["chaos_trial_low_chaos_defense"] == "critical"
    assert chaos_ids["chaos_trial_negative_recovery"] == "high"
    assert chaos_ids["chaos_trial_no_crit_mitigation"] == "high"
    assert any("Impending Doom" in m for m in chaos.avoid_ultimatum_mods)
    assert any("Blood Globules" in m for m in chaos.avoid_ultimatum_mods)


def test_w12b_armour_low_ms_zarokh_hourglass_and_blink_mitigation() -> None:
    slow_titan = BuildStats(
        class_name="Warrior",
        ascendancy_name="Titan",
        level=92,
        life=4600.0,
        life_unreserved=4600.0,
        armour=18000.0,
        physical_damage_reduction=55.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=75.0,
        phys_max_hit=22000.0,
        fire_max_hit=36000.0,
        cold_max_hit=36000.0,
        lightning_max_hit=36000.0,
        chaos_max_hit=18000.0,
        life_regen=210.0,
        movement_speed_mod=1.10,  # +10% MS, no mobility skill
        active_skills=["Boneshatter", "Infernal Cry"],
    )
    rep_slow = evaluate_trial_readiness(slow_titan)
    sek_slow = rep_slow.sekhema_zarokh
    assert sek_slow.primary_defense == "armour"
    assert sek_slow.movement_speed_pct == 10.0
    assert sek_slow.has_mobility_skill is False
    assert sek_slow.verdict == "high_risk"
    slow_ids = {r.risk_id: r.severity for r in sek_slow.risk_flags}
    assert slow_ids["sekhema_no_armour_affliction"] == "high"
    assert slow_ids["sekhema_low_movement_speed"] == "critical"
    assert "Reduced Movement Speed" in sek_slow.avoid_afflictions[0]
    assert "Hare Foot" in sek_slow.recommended_boons[0]

    # Adding Blink lowers MS risk severity from critical -> medium (caution)
    titan_blink = slow_titan.model_copy(
        update={"movement_speed_mod": 1.18, "active_skills": ["Boneshatter", "Blink"]}
    )
    rep_blink = evaluate_trial_readiness(titan_blink)
    assert rep_blink.sekhema_zarokh.has_mobility_skill is True
    blink_ids = {r.risk_id: r.severity for r in rep_blink.sekhema_zarokh.risk_flags}
    assert blink_ids["sekhema_low_movement_speed"] == "medium"
    assert rep_blink.sekhema_zarokh.verdict == "caution"


def test_w12b_ready_tank_with_brass_dome_and_zh_localization() -> None:
    ready_tank = BuildStats(
        class_name="Mercenary",
        ascendancy_name="Witchhunter",
        level=98,
        life=4800.0,
        life_unreserved=4800.0,
        energy_shield=400.0,
        armour=2200.0,
        fire_resist=74.0,
        cold_resist=74.0,
        lightning_resist=74.0,
        chaos_resist=75.0,
        phys_max_hit=18000.0,
        fire_max_hit=38000.0,
        cold_max_hit=38000.0,
        lightning_max_hit=38000.0,
        chaos_max_hit=20000.0,
        life_regen=185.0,
        movement_speed_mod=1.35,
        active_skills=["Crossbow Shot", "Blink"],
    )
    items = [{"slot": "Body Armour", "name": "The Brass Dome", "baseName": "Champion Cuirass"}]

    rep_en = evaluate_trial_readiness(ready_tank, items=items)
    assert rep_en.sekhema_zarokh.verdict == "ready"
    assert rep_en.trial_of_chaos.verdict == "ready"
    assert rep_en.trial_of_chaos.has_crit_mitigation is True

    # zh-CN and zh-TW localization on an ES build
    es_stats = ready_tank.model_copy(
        update={
            "life": 1.0,
            "life_unreserved": 1.0,
            "energy_shield": 11500.0,
            "chaos_resist": 100.0,
        }
    )
    rep_zh_cn = evaluate_trial_readiness(es_stats, lang="zh-CN")
    assert "能量护盾" in rep_zh_cn.sekhema_zarokh.avoid_afflictions[0]
    assert "丝克玛" in rep_zh_cn.sekhema_zarokh.summary
    assert "混沌试炼" in rep_zh_cn.trial_of_chaos.summary
    assert any("潜行毁灭" in m for m in rep_zh_cn.trial_of_chaos.avoid_ultimatum_mods)

    rep_zh_tw = evaluate_trial_readiness(es_stats, lang="zh-TW")
    assert "能量護盾" in rep_zh_tw.sekhema_zarokh.avoid_afflictions[0]
    assert "絲克瑪" in rep_zh_tw.sekhema_zarokh.summary
    assert "謹慎可打" in rep_zh_tw.trial_of_chaos.summary
    assert any("潛行毀滅" in m for m in rep_zh_tw.trial_of_chaos.avoid_ultimatum_mods)


def test_w12b_live_pob2_hc_audit_populates_trial_readiness_on_builds_a_and_b(
    shared_pob_service: BuildService,
) -> None:
    """Real headless PoB2 verification on Build A (Amazon) & Build B (Abyssal Lich)."""
    try:
        # Build A: Amazon Ice Shot (low Chaos Res, low Phys Max Hit, -54.7/s degen, Evasion)
        shared_pob_service.load_build(FIXTURE_AMAZON, slot="r2_w12b_a")
        rep_a: HcRipAuditReport = shared_pob_service.audit_hc_rip_risks(
            slot="r2_w12b_a", top_defensive_nodes=0
        )
        assert rep_a.trial_readiness is not None
        sek_a = rep_a.trial_readiness.sekhema_zarokh
        chaos_a = rep_a.trial_readiness.trial_of_chaos
        assert sek_a.primary_defense == "evasion"
        assert sek_a.verdict == "high_risk"
        assert any(r.risk_id == "sekhema_no_evasion_affliction" for r in sek_a.risk_flags)
        assert chaos_a.verdict == "high_risk"
        assert any(r.risk_id == "chaos_trial_low_phys_max_hit" for r in chaos_a.risk_flags)
        assert any(r.risk_id == "chaos_trial_low_chaos_defense" for r in chaos_a.risk_flags)
        assert any(r.risk_id == "chaos_trial_negative_recovery" for r in chaos_a.risk_flags)

        # Build B: Abyssal Lich (high ES, low unreserved Life -> Sekhema no-ES instant brick)
        shared_pob_service.load_build(_load_fixture_code("abyssal-lich-01"), slot="r2_w12b_b")
        rep_b = shared_pob_service.audit_hc_rip_risks(
            slot="r2_w12b_b", top_defensive_nodes=0, lang="zh-CN"
        )
        assert rep_b.trial_readiness is not None
        sek_b = rep_b.trial_readiness.sekhema_zarokh
        assert sek_b.primary_defense in {"es_hybrid", "es_ci"}
        assert any(r.risk_id == "sekhema_no_es_affliction" for r in sek_b.risk_flags)
        assert "能量护盾" in sek_b.avoid_afflictions[0]
        assert "丝克玛" in sek_b.summary
    finally:
        for tmp_slot in ("r2_w12b_a", "r2_w12b_b"):
            shared_pob_service.delete_slot(tmp_slot)


def _sample_maxroll_v2_planner_payload() -> dict[str, object]:
    """Representative real live Maxroll `planners.maxroll.gg/profiles/poe2/<id>` v2 payload."""
    inner_data = {
        "activeProfile": 0,
        "profiles": [
            {
                "id": "camp01",
                "name": "Campaign",
                "class": "IntFourb",
                "ascendancy": "Sorceress1",
                "level": 40,
                "skills": {
                    "steps": [
                        {
                            "name": "Act 2",
                            "skills": [
                                {
                                    "gems": [
                                        {
                                            "id": "Metadata/Items/Gems/SkillGemSpark",
                                            "level": 8,
                                            "quality": 0,
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                },
                "equipment": {"variants": [{"name": "Act 2", "items": {}}]},
                "passives": {"variants": [{"name": "Act 2", "history": [44871]}]},
            },
            {
                "id": "endg02",
                "name": "Endgame",
                "class": "IntFourb",
                "ascendancy": "Sorceress1",
                "level": 95,
                "skills": {
                    "steps": [
                        {
                            "name": "Endgame",
                            "skills": [
                                {
                                    "gems": [
                                        {
                                            "id": "Metadata/Items/Gems/SkillGemArc",
                                            "level": 21,
                                            "quality": 20,
                                        },
                                        {
                                            "id": "Metadata/Items/Gems/SupportGemArcaneTempoThree",
                                            "level": 20,
                                            "quality": 0,
                                        },
                                        {
                                            "id": "Metadata/Items/Gem/SupportGemWildshardsThree",
                                            "level": 1,
                                            "quality": 0,
                                        },
                                    ]
                                }
                            ],
                        }
                    ]
                },
                "equipment": {
                    "variants": [
                        {
                            "name": "Endgame",
                            "items": {
                                "Helm": 401,
                                "Amulet": 405,
                                "Weapon": 406,
                                "Weapon2": 415,
                                "BodyArmour": 414,
                            },
                        }
                    ]
                },
                "passives": {
                    "variants": [
                        {
                            "name": "Endgame",
                            "history": [
                                {"add": [44871, 30346, 34006, 99999]},
                                {"remove": [99999]},
                                {"id": 54232, "set": 1},
                                {"id": 16168, "set": 2},
                            ],
                        }
                    ]
                },
            },
        ],
        "items": {
            "401": {
                "base": "Metadata/Items/Armours/Helmets/FourHelmetInt8Endgame",
                "ilvl": 84,
                "quality": 20,
                "rarity": "rare",
                "sockets": ["Metadata/Items/SoulCores/SoulCoreMaxMana"],
                "mods": {
                    "explicit": {
                        "LocalIncreasedEnergyShield8": {"local_energy_shield": 73},
                        "IncreasedMana10": {"base_maximum_mana": 149},
                        "Intelligence9": {"additional_intelligence": 36},
                    }
                },
            },
            "405": {
                "base": "Metadata/Items/Amulets/FourAmulet6",
                "ilvl": 85,
                "quality": 20,
                "rarity": "rare",
                "mods": {
                    "explicit": {
                        "GlobalSpellGemsLevel3": {"spell_skill_gem_level_+": 3},
                        "IncreasedSpirit5": {"base_spirit_from_equipment": 50},
                    },
                    "enchant": {"GrantedPassive": {"mod_granted_passive_hash": 44566}},
                },
            },
            "406": {
                "base": "Metadata/Items/Weapons/OneHandWeapons/Wands/FourWand3",
                "ilvl": 85,
                "quality": 20,
                "rarity": "rare",
                "mods": {
                    "explicit": {
                        "MoreSpellDamageOnWeapon8": {"wand_mod_all_spell_damage_+%_final": 55},
                        "GlobalLightningSpellGemsLevelWeaponPrefix4": {
                            "lightning_spell_skill_gem_level_+": 4
                        },
                        "IncreasedCastSpeed7": {"base_cast_speed_+%": 35},
                    }
                },
            },
            "415": {
                "base": "Metadata/Items/Weapons/TwoHandWeapons/Staves/FourStaff6",
                "ilvl": 82,
                "quality": 20,
                "rarity": "rare",
                "mods": {},
            },
            "414": {
                "base": "Metadata/Items/Armours/BodyArmours/FourBodyStrDexInt2",
                "ilvl": 83,
                "quality": 20,
                "rarity": "unique",
                "name": "Atziri's Splendour",
                "mods": {},
            },
        },
    }
    return {
        "id": "ir20u90w",
        "name": "Havoc Arc Stormweaver",
        "class": "Sorceress1",
        "game": "poe2",
        "data": json.dumps(inner_data),
    }


def test_w07a_extract_maxroll_planner_candidates_filters_nav_and_prioritizes_embeds() -> None:
    html = """
    <html><body>
      <nav>
        <a href="https://maxroll.gg/poe2/planner/community-builds">Community</a>
        <a href="https://maxroll.gg/poe2/planner/maxroll-builds">Maxroll</a>
      </nav>
      <a href="https://backend.maxroll.gg/poe2/planner/back1234#1&amp;ascendancy">Backend</a>
      <div class="poe2-embed" data-poe2-profile="oqe5o00p" data-poe2-type="equipment"></div>
      <a href="https://maxroll.gg/poe2/planner/ir20u90w#planner=2&amp;skills">Main</a>
    </body></html>
    """
    cands = _extract_maxroll_planner_candidates(html)
    ids = [pid for pid, _ in cands]
    assert ids == ["oqe5o00p", "ir20u90w", "back1234"]
    assert dict(cands)["ir20u90w"] == "2"
    assert dict(cands)["back1234"] == "1"


def test_w07a_maxroll_v2_planner_schema_decodes_and_loads_into_pob2(
    shared_pob_service: BuildService,
) -> None:
    payload = _sample_maxroll_v2_planner_payload()
    xml_txt, pob_code, title, notes = parse_maxroll_planner_payload(
        payload,
        url="https://planners.maxroll.gg/profiles/poe2/ir20u90w",
        planner_id="ir20u90w",
    )
    assert title == "Havoc Arc Stormweaver (Endgame)"
    assert notes
    assert "Rare Ancestral Tiara\nAncestral Tiara" in xml_txt
    assert "Soul Core of Zalatl" in xml_txt
    assert "{enchant}Allocates Lightning Rod" in xml_txt
    assert 'name="Weapon 1 Swap"' in xml_txt
    assert 'weaponSet1Nodes="54232"' in xml_txt
    assert 'weaponSet2Nodes="16168"' in xml_txt
    assert "99999" not in xml_txt  # removed in passive history replay

    insp = inspect_pob2_xml_or_code(pob_code)
    assert insp.class_name == "Sorceress"
    assert insp.ascendancy_name == "Stormweaver"
    assert insp.level == 95
    assert insp.main_skill == "Arc"
    assert "Shifting Rapid Casting" in insp.main_skill_supports
    assert "Sione's Temper" in insp.main_skill_supports
    assert "Lightning Rod" in insp.anoints
    assert "Atziri's Splendour" in insp.unique_items

    # Load synthesized XML into real headless PoB2 and verify non-zero stats & parsed gear!
    try:
        st = shared_pob_service.load_build(xml_txt, slot="r2_w07a_maxroll_v2")
        assert st.class_name == "Sorceress"
        assert st.ascendancy_name == "Stormweaver"
        assert st.main_skill == "Arc"
        assert st.effective_dps > 500.0
        assert st.energy_shield > 300.0
        assert st.mana > 500.0
    finally:
        shared_pob_service.delete_slot("r2_w07a_maxroll_v2")


def test_w07a_maxroll_guide_404_fallback_and_mobalytics_cf_handoff() -> None:
    payload = _sample_maxroll_v2_planner_payload()

    def _handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://maxroll.gg/poe2/build-guides/missing-guide-slug":
            return httpx.Response(404, text="<html>Not Found</html>")
        if u == "https://maxroll.gg/poe2/build-guides/arc-stormweaver-build-guide":
            # Embeds a dead candidate first, followed by valid `ir20u90w`
            return httpx.Response(
                200,
                text=(
                    '<html><div data-poe2-profile="deadbeef"></div>'
                    '<a href="https://maxroll.gg/poe2/planner/ir20u90w">Planner</a></html>'
                ),
            )
        if u == "https://planners.maxroll.gg/profiles/poe2/deadbeef":
            return httpx.Response(404, text="not found")
        if u == "https://maxroll.gg/poe2/planner/deadbeef":
            return httpx.Response(200, text="<html><body>SPA shell</body></html>")
        if u == "https://planners.maxroll.gg/profiles/poe2/ir20u90w":
            return httpx.Response(200, json=payload)
        if u == "https://mobalytics.gg/poe-2/builds/cf-gated-build":
            return httpx.Response(
                403,
                text=(
                    "<html><head><title>Just a moment...</title></head>"
                    "<body>/cdn-cgi/challenge-platform/</body></html>"
                ),
                headers={"content-type": "text/html", "server": "cloudflare"},
            )
        return httpx.Response(404, text="not found")

    client = Poe2HttpClient(
        rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        sync_transport=httpx.MockTransport(_handler),
    )
    try:
        # 1. Missing guide slug -> structured `not_found`, NEVER generic `network_error`!
        with pytest.raises(GuideImportError) as exc_404:
            import_guide_url(
                "https://maxroll.gg/poe2/build-guides/missing-guide-slug",
                http_client=client,
            )
        assert exc_404.value.site == "maxroll"
        assert exc_404.value.reason == "not_found"
        assert "404" in str(exc_404.value)
        assert exc_404.value.hint

        # 2. Multi-candidate guide falls through dead ID to live `ir20u90w`
        res = import_guide_url(
            "https://maxroll.gg/poe2/build-guides/arc-stormweaver-build-guide",
            http_client=client,
        )
        assert res.source_kind == "maxroll_planner"
        assert res.resolved_url == "https://planners.maxroll.gg/profiles/poe2/ir20u90w"
        assert res.build_name == "Havoc Arc Stormweaver (Endgame)"
        assert any("ir20u90w" in n for n in res.notes)

        # 3. Cloudflare-gated Mobalytics page -> honest browser handoff (never bypassed)
        with pytest.raises((GuideImportError, BrowserVerificationRequired)) as exc_cf:
            import_guide_url(
                "https://mobalytics.gg/poe-2/builds/cf-gated-build",
                http_client=client,
            )
        assert isinstance(exc_cf.value, GuideImportError)
        assert exc_cf.value.site == "mobalytics"
        assert exc_cf.value.reason == "blocked_or_gated"
        assert "browser" in exc_cf.value.hint.lower()
    finally:
        client.close()


def test_top_five_audit_budgets_every_finalist(shared_pob_service: BuildService) -> None:
    from poe2brain.upgrade_auditor import (
        _allocate_slot_budgets,
        audit_build_upgrades,
        get_example_build,
    )

    budgets = _allocate_slot_budgets(10, 6)
    assert len(budgets) == 6 and min(budgets) > 0
    report = audit_build_upgrades(
        get_example_build("amazon").pob_code,
        top_k=5,
        budget_divine=10,
        live_trade=False,
        service=shared_pob_service,
    )
    assert 0 < len(report.top_upgrades) <= 5
    assert report.estimated_spend_divine <= 10


def test_audit_http_honors_configured_and_explicit_league() -> None:
    from unittest.mock import Mock

    from poe2brain.web_app import AuditWebEngine

    audit = Mock()
    audit.return_value.model_dump.return_value = {}
    engine = AuditWebEngine(service=Mock(), audit_fn=audit, default_league="Standard")
    for extra, expected in [({}, "Standard"), ({"league": "Hardcore"}, "Hardcore")]:
        body = json.dumps({"pob_code": "sample", "include_card_html": False, **extra})
        response = engine.handle_request(
            "POST", "/api/audit", {"Content-Type": "application/json"}, body.encode()
        )
        assert response.status == 200
        assert audit.call_args.kwargs["league"] == expected
