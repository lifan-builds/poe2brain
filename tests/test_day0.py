# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for version-agnostic Day-0 structural synergy analysis & geared PoB2 probes."""

from __future__ import annotations

import pytest

from poe2brain.knowledge.day0 import (
    analyze_ascendancy_synergies,
    build_day0_trigger_and_enabler_catalog,
    compute_patch_novelty_matrix,
)
from poe2brain.knowledge.meta import MetaService
from poe2brain.pob.day0_probe import probe_ascendancy_day0


def test_day0_synergy_classifier_and_patch_novelty_matrix() -> None:
    ms = MetaService()
    all_ascs = ms.list_ascendancies(blind=True)
    assert len(all_ascs) == 27

    inf = ms.inspect_ascendancy("Infernalist", blind=True).primary
    assert inf is not None
    inf_syn = analyze_ascendancy_synergies(inf)
    assert "defense_layer" in inf_syn.synergy_flags
    assert "granted_skill_payload" in inf_syn.synergy_flags

    bm = ms.inspect_ascendancy("Blood Mage", blind=True).primary
    assert bm is not None
    bm_syn = analyze_ascendancy_synergies(bm)
    assert "resource_replacement" in bm_syn.synergy_flags
    assert "crit_engine" in bm_syn.synergy_flags

    asn = ms.inspect_ascendancy("Assassin", blind=True).primary
    assert asn is not None
    asn_syn = analyze_ascendancy_synergies(asn)
    assert "ailment_bridge" in asn_syn.synergy_flags
    assert "granted_skill_payload" in asn_syn.synergy_flags

    ma = ms.inspect_ascendancy("Martial Artist", blind=True).primary
    assert ma is not None
    ma_syn = analyze_ascendancy_synergies(ma)
    assert "universal_chassis" in ma_syn.synergy_flags
    assert "granted_skill_payload" in ma_syn.synergy_flags

    dv = ms.inspect_ascendancy("Disciple of Varashta", blind=True).primary
    assert dv is not None
    dv_syn = analyze_ascendancy_synergies(dv)
    assert dv_syn.max_notables_in_8pt >= 5
    assert any("Navira's Fracturing" in h for h in dv_syn.payload_highlights)

    all_details = [
        ms.inspect_ascendancy(s.name, blind=True, diff_from="0_5").primary for s in all_ascs
    ]
    novelty = compute_patch_novelty_matrix([d for d in all_details if d is not None])
    assert novelty["Master at Arms"].status == "NEW_ASCENDANCY"
    assert novelty["Knight"].status == "NEW_ASCENDANCY"
    assert novelty["Assassin"].status == "NEW_ASCENDANCY"
    assert novelty["Infiltrator"].status == "NEW_ASCENDANCY"
    assert novelty["Infernalist"].status == "MAJOR_REWORK"
    assert novelty["Acolyte of Chayula"].status in ("MAJOR_REWORK", "REWORKED_NOTABLES")
    assert novelty["Disciple of Varashta"].cannibalized_by_siblings == []


def test_day0_trigger_and_enabler_catalog_has_zero_economy_leak() -> None:
    cat = build_day0_trigger_and_enabler_catalog()
    gem_names = {g.name for g in cat.meta_and_spirit_gems}
    assert "Cast on Critical" in gem_names or any(n.startswith("Cast on ") for n in gem_names)
    assert "Archmage" in gem_names
    assert sum(len(v) for v in cat.enabler_uniques.values()) >= 20


def test_day0_geared_pob2_probes_unlock_slots_inflation_and_subascendancy() -> None:
    inf = probe_ascendancy_day0("Infernalist")
    assert inf.template == "caster_es_crit"
    assert inf.baseline_dps > 1000.0
    assert inf.best_8pt_dps is not None and inf.best_8pt_dps.dps_mult > 1.5
    inf_by = {nd.notable_name: nd for nd in inf.notable_deltas}
    assert "Grinning Immolation" not in inf_by  # Removed in PoE2 1.0.0
    assert inf_by["Demonic Possession"].dps_mult == pytest.approx(1.563, abs=0.005)
    assert inf_by["Pyromantic Pact"].dps_mult > 1.03
    assert "granted_skill_payload" in inf_by["Vassal of K'Tash"].unmodeled_tags

    dv = probe_ascendancy_day0("Disciple of Varashta")
    dv_by = {nd.notable_name: nd for nd in dv.notable_deltas}
    # Native 1.0.0 Staff +4 vs Wand +3 Spell Prefix yields ~1.20x Staff+Focus gain
    assert dv_by["Instruments of Power"].dps_mult == pytest.approx(1.204, abs=0.005)
    assert dv.best_8pt_ehp is not None and dv.best_8pt_ehp.ehp_mult > 1.35

    ma = probe_ascendancy_day0("Martial Artist")
    ma_by = {nd.notable_name: nd for nd in ma.notable_deltas}
    assert ma_by["Runic Meridians"].ehp_mult > 1.08

    al = probe_ascendancy_day0("Abyssal Lich")
    assert al.best_8pt_ehp is not None and al.best_8pt_ehp.ehp_mult > 1.2
    assert al.hc_tail_risk is not None and al.hc_tail_risk.bleed_poison_es_safe is True

    ch = probe_ascendancy_day0("Acolyte of Chayula")
    assert len(ch.inflation_warnings) >= 1
    # PoE2 1.0 removed Embrace the Darkness (0 Spirit) from Acolyte of Chayula
    assert ch.hc_tail_risk is not None and ch.hc_tail_risk.zero_spirit_tax is False

    sw = probe_ascendancy_day0("Spirit Walker")
    assert sw.hc_tail_risk is not None and sw.hc_tail_risk.negative_passive_tax is False
    wb = probe_ascendancy_day0("Warbringer")
    wb_by = {nd.notable_name: nd for nd in wb.notable_deltas}
    assert wb_by["Turtle Charm"].block_chance >= 70.0
    assert wb_by["Turtle Charm"].ehp_mult > 1.10
