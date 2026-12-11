# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Crafting mechanics parsed from synced GGG Currency/Omen descriptions."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from poe2brain.crafting.mechanics import (
    OmenEffect,
    OmenFlags,
    OperatorKind,
    omen_variants,
    parse_currency_rule,
    parse_omen_rule,
)
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.pool_catalog import PoolCatalog, RemovedLeverError
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity

_PERFECT = OperatorKind.PERFECT_ESSENCE_OR_ALLOY


@dataclass(frozen=True)
class _Lever:
    lever_id: str
    name: str
    category: str
    applies_to_rarities: str
    description: str


@pytest.fixture(scope="module")
def catalog() -> PoolCatalog:
    return PoolCatalog()


@pytest.mark.parametrize(
    ("lever_id", "kind", "from_rarities", "to_rarity", "adds", "removes"),
    [
        ("orb_of_transmutation", OperatorKind.TRANSMUTE, ("normal",), "magic", 1, 0),
        ("perfect_orb_of_augmentation", OperatorKind.AUGMENT, ("magic",), "magic", 1, 0),
        ("orb_of_alchemy", OperatorKind.ALCHEMY, ("normal", "magic"), "rare", 4, 0),
        ("greater_regal_orb", OperatorKind.REGAL, ("magic",), "rare", 1, 0),
        ("exalted_orb", OperatorKind.EXALT, ("rare",), "rare", 1, 0),
        ("perfect_chaos_orb", OperatorKind.CHAOS, ("rare",), "rare", 1, 1),
        ("orb_of_annulment", OperatorKind.ANNUL, ("magic", "rare"), None, 0, 1),
        ("lesser_essence_of_the_body", OperatorKind.REGULAR_ESSENCE, ("magic",), "rare", 1, 0),
        ("perfect_essence_of_the_body", _PERFECT, ("rare",), "rare", 1, 1),
        ("runic_alloy", _PERFECT, ("rare",), "rare", 1, 1),
        ("fracturing_orb", OperatorKind.FRACTURE, ("rare",), "rare", 0, 0),
        ("ancient_jawbone", OperatorKind.DESECRATION_BONE, ("rare",), "rare", 1, 0),
    ],
)
def test_currency_rules_follow_ggg_descriptions(
    catalog: PoolCatalog,
    lever_id: str,
    kind: OperatorKind,
    from_rarities: tuple[str, ...],
    to_rarity: str | None,
    adds: int,
    removes: int,
) -> None:
    rule = parse_currency_rule(catalog.resolve_lever(lever_id))
    assert rule is not None
    assert rule.kind == kind
    assert rule.from_rarities == tuple(ItemRarity(r) for r in from_rarities)
    assert rule.to_rarity == (ItemRarity(to_rarity) if to_rarity else None)
    assert (rule.adds, rule.removes) == (adds, removes)


def test_currency_rule_details_and_non_operators(catalog: PoolCatalog) -> None:
    alchemy = parse_currency_rule(catalog.resolve_lever("orb_of_alchemy"))
    assert alchemy is not None and alchemy.rerolls_all and alchemy.result_mods == 4
    fracture = parse_currency_rule(catalog.resolve_lever("fracturing_orb"))
    assert fracture is not None and fracture.min_mods == 4
    altered = parse_currency_rule(catalog.resolve_lever("altered_collarbone"))
    assert altered is not None and altered.unmodeled_outcomes
    cranium = parse_currency_rule(catalog.resolve_lever("preserved_cranium"))
    assert cranium is not None and cranium.kind == OperatorKind.DESECRATION_BONE
    assert cranium.item_classes == ("Jewel",)
    with pytest.raises(RemovedLeverError):
        catalog.resolve_lever("preserved_vertebrae")
    legacy_vertebrae = catalog.resolve_lever("preserved_vertebrae", allow_legacy=True)
    assert legacy_vertebrae.is_active_drop_in_patch is False
    assert all(
        lv.lever_id != "preserved_vertebrae" for lv in catalog.list_levers(active_only=True)
    )
    for lever_id in ("divine_orb", "vaal_orb", "orb_of_chance", "mirror_of_kalandra"):
        assert parse_currency_rule(catalog.resolve_lever(lever_id)) is None


def test_omen_rules_follow_ggg_descriptions(catalog: PoolCatalog) -> None:
    def rule(lever_id: str):
        r = parse_omen_rule(catalog.resolve_lever(lever_id))
        assert r is not None
        return r

    assert rule("omen_of_sinistral_exaltation").side == AffixSide.PREFIX
    assert rule("omen_of_dextral_alchemy").effects == {OmenEffect.MAXIMISE_SIDE}
    assert rule("omen_of_greater_annulment").effects == {OmenEffect.DOUBLE}
    assert rule("omen_of_whittling").target == OperatorKind.CHAOS
    assert rule("omen_of_light").effects == {OmenEffect.DESECRATED_ONLY}
    assert rule("omen_of_dextral_crystallisation").target == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
    liege = rule("omen_of_the_liege")
    assert (liege.boss, liege.item_classes) == ("amanamu", ("Weapon", "Amulet", "Ring", "Belt"))
    assert rule("omen_of_abyssal_echoes").effects == {OmenEffect.REROLL_REVEAL}
    assert not rule("omen_of_putrefaction").is_modeled
    for lever_id in ("omen_of_corruption", "omen_of_amelioration"):
        assert parse_omen_rule(catalog.resolve_lever(lever_id)) is None
    for removed_omen in (
        "omen_of_chaotic_rarity",
        "omen_of_chaotic_quantity",
        "omen_of_chaotic_monsters",
        "omen_of_chaotic_effectiveness",
    ):
        with pytest.raises(RemovedLeverError):
            catalog.resolve_lever(removed_omen)
        assert parse_omen_rule(catalog.resolve_lever(removed_omen, allow_legacy=True)) is None


def test_reworded_or_new_omen_is_parsed_without_code_changes() -> None:
    lever = _Lever(
        lever_id="omen_of_future_exaltation",
        name="Omen of Future Exaltation",
        category="omen",
        applies_to_rarities="active_inventory_modifier",
        description="While this item is active in your inventory your next\n"
        "Exalted Orb will add two random modifiers",
    )
    rule = parse_omen_rule(lever)
    assert rule is not None
    assert (rule.target, rule.effects) == (OperatorKind.EXALT, {OmenEffect.DOUBLE})
    assert OmenFlags.from_rules([rule]).has_greater_exalt


def test_kernel_operator_table_is_derived_from_rules() -> None:
    with ModPoolEngine() as engine:
        kernel = engine.kernel
        exalt = kernel.operators_of_kind(OperatorKind.EXALT)[0]
        assert set(exalt.compatible_omens) == {
            "omen_of_sinistral_exaltation",
            "omen_of_dextral_exaltation",
            "omen_of_greater_exaltation",
            "omen_of_catalysing_exaltation",
        }
        bone_ids = {
            sp.lever.lever_id for sp in kernel.operators_of_kind(OperatorKind.DESECRATION_BONE)
        }
        assert "preserved_vertebrae" not in bone_ids
        rib = next(
            sp
            for sp in kernel.operators_of_kind(OperatorKind.DESECRATION_BONE)
            if sp.lever.lever_id == "preserved_rib"
        )
        assert "omen_of_the_liege" not in rib.compatible_omens
        assert "omen_of_putrefaction" not in rib.compatible_omens
        light = kernel.omen_for(OperatorKind.ANNUL, OmenEffect.DESECRATED_ONLY)
        assert light is not None and light.lever_id == "omen_of_light"

        variants = omen_variants(
            next(
                sp
                for sp in kernel.operators_of_kind(OperatorKind.DESECRATION_BONE)
                if sp.lever.lever_id == "preserved_jawbone"
            ).omen_rules,
            lambda r: True,
        )
        stacked = [tuple(r.lever_id for r in v) for v in variants if len(v) == 2]
        assert ("omen_of_the_liege", "omen_of_abyssal_echoes") in stacked


def test_jewel_desecration_is_planned_when_it_is_the_only_route() -> None:
    from poe2brain.crafting.planner import CraftingPlanner

    with ModPoolEngine() as engine:
        plan = CraftingPlanner(engine).plan_craft(
            base="Ruby",
            ilvl=82,
            target_mods=["AbyssModJewelPrefixThornsDamageArmour"],
            n_sims=200,
            seed=1,
        )
    actions = [s.recommended_action for s in plan.policy_steps]
    assert any("Preserved Cranium" in a for a in actions), actions
    assert plan.expected_cost_exalted > 0
