# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2 equipment slots and input names, independent of the build and game data loaders."""

import re

WEAPON_SETS = (1, 2, 3)
WEAPON_SLOTS = {
    1: ("Weapon 1", "Weapon 2"),
    2: ("Weapon 1 Swap", "Weapon 2 Swap"),
    3: ("Weapon 1 Set 3", "Weapon 2 Set 3"),
}
ARMOUR_SLOTS = ("Helmet", "Body Armour", "Gloves", "Boots")
JEWELLERY_SLOTS = ("Amulet", "Ring 1", "Ring 2", "Belt")
FLASK_SLOTS = ("Flask 1", "Flask 2")
CHARM_SLOTS = tuple(f"Charm {i}" for i in range(1, 7))
_WEAPON_SET_BY_SLOT = {slot: ws for ws, slots in WEAPON_SLOTS.items() for slot in slots}
EQUIPMENT_SLOTS = (
    *_WEAPON_SET_BY_SLOT,
    *ARMOUR_SLOTS,
    *JEWELLERY_SLOTS,
    *FLASK_SLOTS,
    *CHARM_SLOTS,
    "Chakra",
)

SLOT_ALIASES = {
    **{slot.lower().replace(" ", ""): slot for slot in EQUIPMENT_SLOTS},
    **{
        f"weapon{hand}set{ws}": slot
        for ws, slots in WEAPON_SLOTS.items()
        for hand, slot in enumerate(slots, 1)
    },
    "weapon": "Weapon 1",
    "mainhand": "Weapon 1",
    "primaryweapon": "Weapon 1",
    "offhand": "Weapon 2",
    "secondaryweapon": "Weapon 2",
    "weaponswap1": "Weapon 1 Swap",
    "mainhandswap": "Weapon 1 Swap",
    "weaponswap2": "Weapon 2 Swap",
    "offhandswap": "Weapon 2 Swap",
    "helm": "Helmet",
    "head": "Helmet",
    "body": "Body Armour",
    "bodyarmor": "Body Armour",
    "chest": "Body Armour",
    "hands": "Gloves",
    "feet": "Boots",
    "neck": "Amulet",
    "ring": "Ring 1",
    "leftring": "Ring 1",
    "ringleft": "Ring 1",
    "rightring": "Ring 2",
    "ringright": "Ring 2",
    "waist": "Belt",
    "lifeflask": "Flask 1",
    "manaflask": "Flask 2",
}

# In inventory IDs the numeric suffix identifies the set, not the hand.
INVENTORY_SLOTS = {
    **SLOT_ALIASES,
    "weapon2": "Weapon 1 Swap",
    "offhand2": "Weapon 2 Swap",
    "weapon3": "Weapon 1 Set 3",
    "offhand3": "Weapon 2 Set 3",
}


def normalize_slot_name(slot: str) -> str:
    return SLOT_ALIASES.get(re.sub(r"[^a-z0-9]+", "", slot.lower()), slot.strip())


def weapon_set_for_slot(slot: str) -> int | None:
    return _WEAPON_SET_BY_SLOT.get(normalize_slot_name(slot))


def weapon_slots_for_set(weapon_set: int) -> frozenset[str]:
    return frozenset(WEAPON_SLOTS[weapon_set])
