# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared clipboard syntax for the CLI fast path and typed item parser."""

from __future__ import annotations

ITEM_CLASS_TO_CATEGORY: dict[str, tuple[str, str | None]] = {
    "Amulets": ("Amulet", "accessory.amulet"),
    "Rings": ("Ring", "accessory.ring"),
    "Belts": ("Belt", "accessory.belt"),
    "Trinkets": ("Trinket", "accessory.trinket"),
    "Body Armours": ("Body Armour", "armour.chest"),
    "Helmets": ("Helmet", "armour.helmet"),
    "Gloves": ("Gloves", "armour.gloves"),
    "Boots": ("Boots", "armour.boots"),
    "Shields": ("Shield", "armour.shield"),
    "Tower Shields": ("Tower Shield", "armour.shield"),
    "Crest Shields": ("Crest Shield", "armour.shield"),
    "Targes": ("Targe", "armour.shield"),
    "Round Shields": ("Targe", "armour.shield"),  # soft alias for official 1.0 Targes
    "Bucklers": ("Buckler", "armour.buckler"),
    "Foci": ("Focus", "armour.focus"),
    "Quivers": ("Quiver", "armour.quiver"),
    "Bows": ("Bow", "weapon.bow"),
    "Crossbows": ("Crossbow", "weapon.crossbow"),
    "Wands": ("Wand", "weapon.wand"),
    "Sceptres": ("Sceptre", "weapon.sceptre"),
    "Staves": ("Staff", "weapon.staff"),
    "Quarterstaves": ("Warstaff", "weapon.warstaff"),
    "Warstaves": ("Warstaff", "weapon.warstaff"),
    "One Hand Swords": ("One-Handed Sword", "weapon.onesword"),
    "Two Hand Swords": ("Two-Handed Sword", "weapon.twosword"),
    "One Hand Axes": ("One-Handed Axe", "weapon.oneaxe"),
    "Two Hand Axes": ("Two-Handed Axe", "weapon.twoaxe"),
    "One Hand Maces": ("One-Handed Mace", "weapon.onemace"),
    "Two Hand Maces": ("Two-Handed Mace", "weapon.twomace"),
    "Claws": ("Claw", "weapon.claw"),
    "Daggers": ("Dagger", "weapon.dagger"),
    "Rune Daggers": ("Rune Dagger", "weapon.runedagger"),
    "Spears": ("Spear", "weapon.spear"),
    "Flails": ("Flail", "weapon.flail"),
    "Talismans": ("Talisman", "weapon.talisman"),
    "Traps": ("Trap", "weapon.trap"),
    "TrapTool": ("Trap", "weapon.trap"),
    "Fishing Rods": ("Fishing Rod", "weapon.rod"),
    "Life Flasks": ("Life Flask", "flask.life"),
    "Mana Flasks": ("Mana Flask", "flask.mana"),
    "Charms": ("Charm", "flask.charm"),
    "Jewels": ("Jewel", "jewel"),
    "Abyss Jewels": ("Abyss Jewel", "jewel.abyss"),
    "Waystones": ("Waystone", "map.waystone"),
    "Maps": ("Map", "map"),
    "Tablet": ("Tablet", "map.tablet"),
    "Tablets": ("Tablet", "map.tablet"),
    "Precursor Tablets": ("Tablet", "map.tablet"),
    "TowerAugmentation": ("Tablet", "map.tablet"),
    "Map Fragments": ("Map Fragment", "map.fragment"),
    "Breachstones": ("Breachstone", "map.breachstone"),
    "Breachstone": ("Breachstone", "map.breachstone"),
    "Expedition Logbooks": ("Logbook", "map.logbook"),
    "Trial Coins": ("Trial Coin", "map.barya"),
    "Inscribed Ultimatum": ("Ultimatum", "map.ultimatum"),
    "Inscribed Ultimatums": ("Ultimatum", "map.ultimatum"),
    "Pinnacle Keys": ("Pinnacle Key", "map.bosskey"),
    "Vault Keys": ("Reliquary Key", "map.bosskey"),
    "Relics": ("Relic", "sanctum.relic"),
    "Skill Gems": ("Skill Gem", "gem.activegem"),
    "Active Skill Gems": ("Skill Gem", "gem.activegem"),
    "Active Skill Gem": ("Skill Gem", "gem.activegem"),
    "Spirit Gems": ("Spirit Gem", "gem.activegem"),
    "Buff Gems": ("Spirit Gem", "gem.activegem"),
    "Support Gems": ("Support Gem", "gem.supportgem"),
    "Support Skill Gems": ("Support Gem", "gem.supportgem"),
    "Support Skill Gem": ("Support Gem", "gem.supportgem"),
    "Meta Skill Gems": ("Meta Gem", "gem.metagem"),
    "Meta Skill Gem": ("Meta Gem", "gem.metagem"),
    "Uncut Skill Gems": ("Uncut Skill Gem", "currency"),
    "Uncut Spirit Gems": ("Uncut Spirit Gem", "currency"),
    "Uncut Support Gems": ("Uncut Support Gem", "currency"),
    "Socketable": ("Socketable", "currency.socketable"),
    "Soul Cores": ("Soul Core", "currency.soulcore"),
    "SoulCore": ("Soul Core", "currency.soulcore"),
    "Runes": ("Rune", "currency.rune"),
    "Idols": ("Idol", "currency.idol"),
    "Omen": ("Omen", "currency.omen"),
    "Omens": ("Omen", "currency.omen"),
    "Stackable Currency": ("Currency", "currency"),
    "StackableCurrency": ("Currency", "currency"),
    "Currency": ("Currency", "currency"),
    "Divination Cards": ("Divination Card", "card"),
}

HELP_TEXT_PREFIXES = (
    "Right Click to ",
    "Right-click to ",
    "Can be used in a ",
    "Place into an allocated ",
    "Place one or more Skill Gems ",
    "Place into a Skill's Support ",
    "Used automatically when condition is met.",
    "Socket this into ",
    "Combine this with ",
    "Click to ",
)

_EQUIPMENT_CATEGORIES = frozenset(
    {
        "Amulet",
        "Ring",
        "Belt",
        "Body Armour",
        "Helmet",
        "Gloves",
        "Boots",
        "Shield",
        "Tower Shield",
        "Crest Shield",
        "Targe",
        "Round Shield",  # soft alias for official 1.0 Targes
        "Buckler",
        "Focus",
        "Quiver",
        "Bow",
        "Crossbow",
        "Wand",
        "Sceptre",
        "Staff",
        "Warstaff",
        "One-Handed Sword",
        "Two-Handed Sword",
        "One-Handed Axe",
        "Two-Handed Axe",
        "One-Handed Mace",
        "Two-Handed Mace",
        "Claw",
        "Dagger",
        "Rune Dagger",
        "Spear",
        "Flail",
        "Talisman",
        "Trap",
    }
)

BASE_SKILL_LINES = {
    "Grants Skill: Parry",
    "Grants Skill: Raise Shield",
    "Grants Skill: Spear Throw",
}


def stat_lookup_text(text: str) -> str:
    """Older and current advanced Mageblood copies append a range to the option."""
    if text.endswith(")") and text.casefold().startswith("legacy of "):
        name, _, suffix = text.rpartition("(")
        if suffix.casefold() in ("amethyst-topaz)", "...)"):
            return name.rstrip()
    return text


def _extract_named_runes(sections: list[list[str]]) -> list[str]:
    """Separate socket identities from combined effect lines in extended clipboard data."""
    names = []
    for section in sections:
        names.extend(line[5:].strip() for line in section if line.startswith("Rune:"))
        section[:] = [line for line in section if not line.startswith("Rune:")]
    sections[:] = [section for section in sections if section]
    return names


def _split_sections(clipboard: str) -> list[list[str]]:
    sections: list[list[str]] = [[]]
    for raw_line in clipboard.strip().splitlines():
        line = raw_line.strip()
        if line == "--------":
            if sections[-1]:
                sections.append([])
        elif line and line not in ("无法交易", "不可交易", "無法交易"):
            sections[-1].append(line)
    return [s for s in sections if s]
