# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Static PoE2 class/ascendancy profiles, trap guardrails, and chase-demand tables."""

from __future__ import annotations

import re
from typing import Any

_GRANTS_SKILL_RE = re.compile(r"^Grants(?:\s+Skill)?:\s*(.+)$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# PoE1-only classes/ascendancies (plus classes not yet present in the loaded PoE2 tree) that
# are guarded when absent from live tree data.
POE1_OR_UNRELEASED_TRAP_CLASSES: dict[str, str] = {
    "scion": "Scion does not exist in Path of Exile 2.",
    "ascendant": "Ascendant (Scion) does not exist in Path of Exile 2.",
    "marauder": (
        "Marauder is a PoE1 class; check Warrior "
        "(Titan / Warbringer / Smith of Kitava) or Druid in PoE2."
    ),
    "juggernaut": (
        "Juggernaut is a PoE1 Marauder ascendancy; check Warrior "
        "(Titan / Smith of Kitava / Warbringer) in PoE2."
    ),
    "berserker": (
        "Berserker is a PoE1 Marauder ascendancy; check Warrior or Shaman "
        "(Rage scaling) in PoE2."
    ),
    "chieftain": (
        "Chieftain is a PoE1 Marauder ascendancy; check Smith of Kitava "
        "or Warbringer in PoE2."
    ),
    "templar": (
        "Templar is not in the current PoE2 tree; "
        "check Druid (Oracle / Shaman) or Monk (Invoker) instead."
    ),
    "inquisitor": (
        "Inquisitor is a PoE1 Templar ascendancy; check Monk Invoker "
        "('Sunder my Enemies...') or Oracle ('Forced Outcome') in PoE2."
    ),
    "hierophant": (
        "Hierophant is a PoE1 Templar ascendancy; check Sorceress "
        "(Stormweaver / Disciple of Varashta) or Druid (Oracle) in PoE2."
    ),
    "guardian": (
        "Guardian is a PoE1 Templar ascendancy; check Mercenary Tactician "
        "or Sorceress Disciple of Varashta in PoE2."
    ),
    "shadow": (
        "Shadow (The Assassin / The Infiltrator) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) "
        "and is not yet playable in the loaded 0.5.5 PoE2 tree; check Monk "
        "(Martial Artist / Invoker / Acolyte of Chayula) or Huntress."
    ),
    "assassin": (
        "The Assassin (Shadow) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree; check Blood Mage ('Sunder the Flesh'), "
        "Oracle ('Forced Outcome'), or Amazon ('Critical Strike')."
    ),
    "theassassin": (
        "The Assassin (Shadow) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree."
    ),
    "infiltrator": (
        "The Infiltrator (Shadow) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree."
    ),
    "theinfiltrator": (
        "The Infiltrator (Shadow) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree."
    ),
    "trickster": (
        "Trickster (PoE1 Shadow) does not exist in PoE2; check Monk Invoker / "
        "Martial Artist or Sorceress Disciple of Varashta."
    ),
    "saboteur": (
        "Saboteur (PoE1 Shadow) does not exist in PoE2; Shadow gets "
        "The Assassin & The Infiltrator in 1.0.0."
    ),
    "duelist": (
        "Duelist (The Knight / The Master at Arms) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) "
        "and is not yet playable in the loaded 0.5.5 PoE2 tree; check Mercenary "
        "(Gemling Legionnaire / Witchhunter / Tactician) or Huntress."
    ),
    "knight": (
        "The Knight (Duelist) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree."
    ),
    "theknight": (
        "The Knight (Duelist) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not yet "
        "playable in the loaded 0.5.5 PoE2 tree."
    ),
    "masteratarms": (
        "The Master at Arms (Duelist) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not "
        "yet playable in the loaded 0.5.5 PoE2 tree."
    ),
    "themasteratarms": (
        "The Master at Arms (Duelist) arrives in PoE2 1.0.0 (Conquerors of Wraeclast) and is not "
        "yet playable in the loaded 0.5.5 PoE2 tree."
    ),
    "slayer": (
        "Slayer (PoE1 Duelist) does not exist in PoE2; check Amazon ('Mystic Harvest') "
        "or Witchhunter ('Pitiless Killer' / 'Judge, Jury, and Executioner')."
    ),
    "gladiator": (
        "Gladiator (PoE1 Duelist) does not exist in PoE2; check Warbringer "
        "('Turtle Charm' / 'Renly's Training') or 1.0.0 Duelist."
    ),
    "champion": (
        "Champion (PoE1 Duelist) does not exist in PoE2; check Mercenary Tactician "
        "('Polish That Gear' / 'Whoever Pays Best')."
    ),
    "necromancer": (
        "Necromancer is a PoE1 Witch ascendancy; check Witch "
        "(Infernalist / Lich / Abyssal Lich) or Sorceress (Disciple of Varashta) in PoE2."
    ),
    "elementalist": (
        "Elementalist is a PoE1 Witch ascendancy; check Sorceress Stormweaver "
        "or Druid Shaman in PoE2."
    ),
    "occultist": (
        "Occultist is a PoE1 Witch ascendancy; check Witch Lich / Abyssal Lich "
        "('Incessant Cacophony' / 'Rupture the Soul') in PoE2."
    ),
    "raider": (
        "Raider is a PoE1 Ranger ascendancy; check Ranger Deadeye / Pathfinder "
        "or Huntress Amazon in PoE2."
    ),
    "warden": (
        "Warden is a PoE1 Ranger ascendancy; check Ranger Deadeye / Pathfinder "
        "or Huntress Amazon / Spirit Walker in PoE2."
    ),
}

ASCENDANCY_SHORTHAND_ALIASES: dict[str, str] = {
    "gemling": "Gemling Legionnaire",
    "legionnaire": "Gemling Legionnaire",
    "varashta": "Disciple of Varashta",
    "disciple": "Disciple of Varashta",
    "djinn": "Disciple of Varashta",
    "martial": "Martial Artist",
    "martialartist": "Martial Artist",
    "stonefist": "Martial Artist",
    "spiritwalker": "Spirit Walker",
    "walker": "Spirit Walker",
    "smith": "Smith of Kitava",
    "kitava": "Smith of Kitava",
    "chayula": "Acolyte of Chayula",
    "acolyte": "Acolyte of Chayula",
    "abyssallich": "Abyssal Lich",
    "abysslich": "Abyssal Lich",
    "bloodmage": "Blood Mage",
    "sanguimancer": "Blood Mage",
    "chrono": "Chronomancer",
    "storm": "Stormweaver",
    "witchhunter": "Witchhunter",
    "witch hunter": "Witchhunter",
    "knight": "The Knight",
    "theknight": "The Knight",
    "masteratarms": "The Master at Arms",
    "themasteratarms": "The Master at Arms",
    "assassin": "The Assassin",
    "theassassin": "The Assassin",
    "infiltrator": "The Infiltrator",
    "theinfiltrator": "The Infiltrator",
}

# Curated mechanical identity & bossing/mapping profiles for all 27 PoE2 1.0.0 Ascendancies.
_ASCENDANCY_PROFILES: dict[str, dict[str, Any]] = {
    "Gemling Legionnaire": {
        "summary": (
            "Universal attribute/gem-quality/max-resist hyper-scaler (Adaptive Capability, "
            "Thaumaturgical Infusion, Implanted Gems, Advanced Thaumaturgy — 1.0.0 rebalances "
            "68 skill alt-quality bonuses)."
        ),
        "archetypes": [
            "Elemental Crit Spear / Quarterstaff (Dialla's Desire + Advanced Thaumaturgy)",
            "Spark / Projectile Attribute Stacker",
            "Life/Mana & Max-Resist Stacker (Enhanced Effectiveness)",
        ],
        "boss_bonus": 9.4,
        "map_bonus": 9.4,
    },
    "Martial Artist": {
        "summary": (
            "Combo & Hollow-Form Monk unlocking tattooed Rune sockets (Runic Meridians; 1.0.0 "
            "bans Socket-Bound runes in Tattoos) and Way of the Stone gloves (1.0.0: +2% Base "
            "Crit, per-2-levels scaling; Hollow Form cannot gain Power Charges while active)."
        ),
        "archetypes": [
            "Whirling Assault + Falling Thunder Combo Burst",
            "Tempest Flurry / Storm Wave Quarterstaff (Runic Meridians)",
            "Hollow Form Unarmed Technique",
        ],
        "boss_bonus": 8.9,
        "map_bonus": 9.0,
    },
    "Disciple of Varashta": {
        "summary": (
            "Invulnerable elemental Djinn commander (Ruzhan / Navira / Kelari; 1.0.0 Ruzhan's "
            "Gambit & CDR-scaling Kelari's Malediction) with ES-to-Armour, faster ES recharge, "
            "and Instruments of Power (now scaling socketed augments)."
        ),
        "archetypes": [
            "Ruzhan / Navira / Kelari Elemental Djinn Caster",
            "High-ES Sacred Rituals + Varashta's Intuition Tank Caster",
            "Staff + Focus Instruments of Power Hybrid",
        ],
        "boss_bonus": 9.1,
        "map_bonus": 9.0,
    },
    "Oracle": {
        "summary": (
            "Foresight Druid with Inevitable Critical Hits (Forced Outcome — 1.0.0: 50% less "
            "Crit Dmg Bonus per missed crit), Unlucky enemy damage/crits, radius keystone "
            "allocation, and 50% inc Totem Cost Efficiency (Harmony Within)."
        ),
        "archetypes": [
            "Forced Outcome High-Crit Spell / CoC Caster",
            "Entwined Realities Keystone-Jump Caster",
            "Unnamed Heartwood + Harmony Within Spell/Attack Totems",
        ],
        "boss_bonus": 8.9,
        "map_bonus": 8.9,
    },
    "Spirit Walker": {
        "summary": (
            "Azmerian spirit-channeling Huntress (Vivid Stampede, Primal Bounty [+5-8% Extra "
            "Cold in 1.0.0], The Catha's Guidance, The Mórrigan's Balance) with 7 Unique Tamed "
            "Beasts and 60% weapon-damage companion scaling."
        ),
        "archetypes": [
            "Vivid Stampede / Primal Bounty Projectile Huntress",
            "The Natural Order Unique Tamed Beast + The Mórrigan's Balance",
            "Azmeri Idol Reservation & Companion Stacker",
        ],
        "boss_bonus": 8.8,
        "map_bonus": 9.4,
    },
    "Deadeye": {
        "summary": (
            "High-velocity projectile specialist with Tailwind (Gathering Winds), +1 Projectile "
            "(Endless Munitions), Frenzy doubling, and Mirage Deadeye."
        ),
        "archetypes": [
            "Lightning Arrow / Lightning Rod Bow Mapper",
            "Frenzy-Stacked Projectile Clearer",
            "Crossbow / Spear Far Shot Zoom",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 9.6,
    },
    "Infernalist": {
        "summary": (
            "1.0.0 overhauled Demonflame/Hound/Covenant Witch: 3-choice Infernal Covenant "
            "(Beidat/Ghorr/K'Tash), Loyal Hellhound (non-Companion) + Loyal Pack (+2 Hounds), "
            "Vassal of K'Tash (Demon Magus), reworked Pyromantic Pact, 33% Beidat Life "
            "reservations, and 15% Phys-as-Fire Altered Flesh (Bringer/Grinning/Seething removed)."
        ),
        "archetypes": [
            "Loyal Pack + Vassal of K'Tash / Covenant of K'Tash Minion Army",
            "Covenant of Ghorr Withering Bloatflies DoT Caster",
            "Pyromantic Pact High-Mana Fire / Demon Form Caster",
        ],
        "boss_bonus": 8.7,
        "map_bonus": 8.6,
    },
    "Stormweaver": {
        "summary": (
            "Arcane Surge (8s in 1.0.0) / MoM elemental caster with double Shocks (Strike Twice), "
            "double Chills (Heavy Snows), and +2 Elemental Skill Limits."
        ),
        "archetypes": [
            "Archmage Spark / Orb of Storms MoM Caster",
            "Double-Shock / Double-Chill Elemental Storm Crit",
            "Elemental Infusion Remnant Caster",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.9,
    },
    "Titan": {
        "summary": (
            "50% increased Small Passive effect (Hulking Form), +15% more Life, 50% more Body "
            "Armour, Crushing Blows, and 35% Surpassing Slam Aftershocks (Earthbreaker, 1.0.0)."
        ),
        "archetypes": [
            "Hammer of the Gods / Stampede Surpassing Aftershock Slammer",
            "Hulking Form Small-Passive Stacker",
            "Giant's Blood Dual-2H Mace / Armour Tank",
        ],
        "boss_bonus": 8.8,
        "map_bonus": 8.2,
    },
    "Lich": {
        "summary": (
            "Chaos/ES powerhouse with Eternal Life (Life cannot change while ES > 0), "
            "Crystalline Phylactery (100% jewel effect), +1 Curse, and 30% more spell damage."
        ),
        "archetypes": [
            "Eternal Life Low-Life / Damage-Bypass Mitigation Tank",
            "Decay / Essence Drain + Contagion + Soul Extraction Chaos DoT",
            "Unholy Might Minion / Spell Hybrid",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.6,
    },
    "Blood Mage": {
        "summary": (
            "15% base Spell Crit (Sunder the Flesh), Life-per-ES Body Armour (Crimson Power), "
            "20% Spell Life Leech, and 1.0.0 reworked Blood Barbs (Exsanguinate + Corrupted "
            "Blood), Blood Reservoir (Sanguine Tides), and Dominion of Blood (Gore Spike removed)."
        ),
        "archetypes": [
            "15% Base Spell Crit Sunder the Flesh Caster",
            "Blood Barbs Exsanguinate + Corrupted Blood Physical Caster",
            "Grasping Wounds + Blood Reservoir Life-Leech Tank",
        ],
        "boss_bonus": 8.7,
        "map_bonus": 8.3,
    },
    "Smith of Kitava": {
        "summary": (
            "Customizes Normal Body Armour (+Max All Res via Forged in Flame, Crit Immunity, "
            "Ailment Immunity) with 1.0.0 buffed Heat of the Forge (20–400% inc dmg Fire Spell "
            "on Hit, 30% Energy qual) and Manifest Weapon (+50% more dmg)."
        ),
        "archetypes": [
            "90% Max All-Res Forged in Flame Hardcore Tank",
            "Manifest Weapon (+50% more) / Temper Weapon Melee",
            "Heat of the Forge Fire Spell on Hit Melee Trigger",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.2,
    },
    "Chronomancer": {
        "summary": (
            "Time Freeze boss lockdown, Temporal Rift instant rewind, 30% deferred hit "
            "mitigation (Phased Form), cooldown reset, and 20% AoE slow."
        ),
        "archetypes": [
            "Time Freeze + Hammer/Comet Cooldown Reset Bosser",
            "Phased Form + Recoup Immortal Tank",
            "Temporal Rift HC Support / Control Caster",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 7.8,
    },
    "Invoker": {
        "summary": (
            "Elemental Crit Monk ignoring enemy elemental resistances on crit, 15% Extra "
            "Cold/Lightning (1.0.0), 50% more Ele Unbound Avatar, reduced 25% less Evasion tax, "
            "and Attack-tagged Elemental Expression."
        ),
        "archetypes": [
            "Ice Strike / Tempest Flurry Crit Monk",
            "Elemental Expression Attack-Scaling Trigger Monk",
            "Unbound Avatar Pinnacle Burst",
        ],
        "boss_bonus": 8.8,
        "map_bonus": 8.8,
    },
    "Amazon": {
        "summary": (
            "Converts excess Accuracy into base Crit Chance, adds 25% of weapon Accuracy as "
            "flat Phys, leeches Life from Elemental damage, and deals 50% more vs Open Weakness."
        ),
        "archetypes": [
            "Accuracy-Stacking Crit Spear / Bow",
            "Elemental Surge Charge Consumer",
            "Predatory Instinct Pinnacle Bosser",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.5,
    },
    "Ritualist": {
        "summary": (
            "+1 Ring Slot (Unfurled Finger) and 25% increased Ring/Amulet bonuses "
            "(Mystic Attunement), +1 Charm Slot, Ritual Sacrifice, and 1.0.0 Corrupted-Blood "
            "Blood Boil rework."
        ),
        "archetypes": [
            "3-Ring + Mystic Attunement Jewellery Attribute/Rarity Stacker",
            "Multi-Charm Mind Phylacteries Utility Build",
            "Corrupted Blood Boil Clearer",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.6,
    },
    "Shaman": {
        "summary": (
            "Unlocks Bonded modifiers on Runes/Idols (Wisdom of the Maji), +40 Spirit per empty "
            "Charm slot, Rage-to-Spell more damage, and elemental Adaptation."
        ),
        "archetypes": [
            "Wisdom of the Maji Bonded Rune/Idol Stacker",
            "Rage-Stacking Apocalypse Spell Druid",
            "Reactive Growth Elemental Tank",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.2,
    },
    "Tactician": {
        "summary": (
            "50% less Spirit reservation on persistent buffs, +1 Attack-synced Totem with "
            "30% more speed, Projectile Pin, and double max Glory storage (Whoever Pays Best, "
            "1.0.0; multi-banner is now baseline)."
        ),
        "archetypes": [
            "50% Buff Reservation Aura/Herald Stacker",
            "Siege Ballista / Artillery Totem Mercenary",
            "Double-Glory Multi-Banner & Pin-Lock Control",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.2,
    },
    "Witchhunter": {
        "summary": (
            "100 Weapon-Set Passive Points, Culling + Opening-Blows Decimating Strike, "
            "Concentration up to 40% more damage, Sorcery Ward (1.0.0 cap: 5,000 Ele barrier), "
            "and 100% Life corpse explosions."
        ),
        "archetypes": [
            "Dual-Tree 100-Point Weapon-Swap Specialist",
            "Zealous Inquisition Mapping Blaster",
            "Concentration-Break Boss Hunter",
        ],
        "boss_bonus": 8.1,
        "map_bonus": 8.5,
    },
    "Pathfinder": {
        "summary": (
            "Doubles max Poison stacks (4s base Poison in 1.0.0), immune to Slows, 60% Evasion "
            "to Elemental DR (Sustainable Practices, 1.0.0), 40% less MS penalty (Running "
            "Assault), Enduring Life Flasks, and heavily buffed Concoctions."
        ),
        "archetypes": [
            "Double-Stack Poison Bow / Necrotic Gas Cloud Pathfinder",
            "Buffed Shattering / Fulminating / Explosive / Bleeding Concoction",
            "Sustainable Practices 60% Evasion + Elemental DR Tank",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.7,
    },
    "Warbringer": {
        "summary": (
            "Turtle Charm Block (1.0.0: 15% dmg from Blocked hits, 8% small Block nodes), "
            "Wooden Wall (30% hit dmg to Totem), negative Armour Break (Imploding Impacts), "
            "zero-CD Warcry explosions, and buffed Answered Call Ancestral Spirits."
        ),
        "archetypes": [
            "Turtle Charm (15% Blocked Dmg) + Svalinn Block Tank",
            "Zero-Cooldown Corrupting Cry / Warcry Exploder",
            "Answered Call + Wooden Wall Totem/Melee Bosser",
        ],
        "boss_bonus": 8.4,
        "map_bonus": 8.2,
    },
    "Acolyte of Chayula": {
        "summary": (
            "Doubles Chaos Resistance (+10% max = 85%) + 20% Phys taken as Chaos (Chayula's "
            "Gift, 1.0.0), 4-choice Unravelling (Chaos->Freeze/Ignite/Shock), Chaos Leech, "
            "Order of the Keepers Companion & Shared Teachings (Volatility/Inner Turmoil removed)."
        ),
        "archetypes": [
            "85% Chaos Res + 20% Phys-as-Chaos Quarterstaff / Bow",
            "4-Choice Unravelling Chaos Ailment Bridge",
            "Order of the Keepers Companion & Shared Teachings",
        ],
        "boss_bonus": 8.2,
        "map_bonus": 8.2,
    },
    "Abyssal Lich": {
        "summary": (
            "Abyss-inflected Lich replacing Unholy Might/Power-Charge nodes with 1.0.0 rewritten "
            "Umbral Well soul bonuses (Block/Pierce/ES/Ignite/ManaRegen/ExtraCold/Immob/Impale), "
            "Steward of Kulemak, and self-targeted Culling Offerings."
        ),
        "archetypes": [
            "Umbral Well Reworked Soul-Stacking Caster / Minion Hybrid",
            "Steward of Kulemak Power-Charge Apparitions",
            "Self-Offering Eternal Life Witch",
        ],
        "boss_bonus": 8.0,
        "map_bonus": 8.0,
    },
    "The Knight": {
        "summary": (
            "PoE2 1.0.0 Duelist (Str/Dex) martial sword & defensive parry/armour-evasion "
            "ascendancy launching with Conquerors of Wraeclast (20+ 1H/2H Swords, 23 skills)."
        ),
        "archetypes": [
            "1H Sword + Targe Parry Counterattack (Eviscerate / Arcane Parry)",
            "2H Sword Cyclone / Worldcutter / Earthrend Melee",
            "Str/Dex Armour-Evasion Hybrid Duelist",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.5,
    },
    "The Master at Arms": {
        "summary": (
            "PoE2 1.0.0 Duelist (Str/Dex) weapon-mastery ascendancy launching with Conquerors "
            "of Wraeclast (20+ 1H/2H Swords, 23 Duelist skills)."
        ),
        "archetypes": [
            "Dual-Wield / Weapon-Swap Sword Specialist",
            "Perforate / Bleed / Impale Martial Duelist",
            "Multi-Weapon Martial Mastery",
        ],
        "boss_bonus": 8.5,
        "map_bonus": 8.5,
    },
    "The Assassin": {
        "summary": (
            "PoE2 1.0.0 Shadow (Dex/Int) critical, poison, dagger & shade ascendancy launching "
            "with Conquerors of Wraeclast (20+ Daggers, 29 Shadow skills)."
        ),
        "archetypes": [
            "Dagger Crit / Viper Strike / Cobra Lash Poison Assassin",
            "Blade Vortex / Ethereal Knives Crit Shadow",
            "Shroud / Whirling Blades High-Mobility Mapper",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.8,
    },
    "The Infiltrator": {
        "summary": (
            "PoE2 1.0.0 Shadow (Dex/Int) trap, stealth & shade specialist launching with "
            "Conquerors of Wraeclast (20+ Traps, 20+ Daggers, 29 Shadow skills)."
        ),
        "archetypes": [
            "Concussive Trap / Multitrap Sabotage Trapper",
            "Stealth / Shade Utility & Hit-and-Run Shadow",
            "Trap + Poison/Elemental Trigger Hybrid",
        ],
        "boss_bonus": 8.6,
        "map_bonus": 8.5,
    },
}

_DEMAND_ARCHETYPE_HINTS: tuple[tuple[tuple[str, ...], list[str]], ...] = (
    (("rakiata",), ["Gemling Legionnaire", "Martial Artist", "Elemental Attack Hits"]),
    (("dialla",), ["Gemling Legionnaire", "Oracle", "Quality / +Level Stacking"]),
    (("rigwald",), ["Martial Artist", "Gemling Legionnaire", "Weapon-Set Attack Scaling"]),
    (("garukhan",), ["Gemling Legionnaire", "Amazon", "Deadeye", "Bifurcated Crit Attacks"]),
    (("uul-netol",), ["Blood Mage", "Martial Artist", "Titan", "Phys/Chaos Scaling"]),
    (("uhtred",), ["Gemling Legionnaire", "Oracle", "Disciple of Varashta", "+Gem Level Scaling"]),
    (
        ("atziri-s-communion", "atziris-communion", "seraph"),
        ["Blood Mage", "Infernalist", "Gemling Legionnaire", "Life/Spirit Reservation"],
    ),
    (
        ("tul-s-stillness", "breachlord"),
        ["Martial Artist", "Invoker", "Stormweaver", "Cold/Lightning Scaling"],
    ),
    (
        ("mageblood",),
        ["Gemling Legionnaire", "Martial Artist", "Oracle", "Universal High-Budget Belt"],
    ),
    (("headhunter",), ["Deadeye", "Gemling Legionnaire", "Spirit Walker", "Juiced Mapping"]),
    (("the-ordained",), ["Gemling Legionnaire", "Amazon", "Spirit Walker", "Crit Lightning Spear"]),
    (
        ("morior-invictus",),
        ["Gemling Legionnaire", "Martial Artist", "Spirit/Attribute Rune Socket Stacking"],
    ),
    (
        ("svalinn",),
        ["Gemling Legionnaire", "Warbringer", "Smith of Kitava", "Lucky Block + Cast on Block"],
    ),
    (("olroth",), ["Gemling Legionnaire", "Blood Mage", "Titan", "Instant Life Recovery / Guard"]),
    (("jiquani",), ["Disciple of Varashta", "Stormweaver", "Oracle", "ES Recharge / Mana-Armour"]),
    (
        ("aldur",),
        ["Martial Artist", "Shaman", "Gemling Legionnaire", "Kalguuran Unique Runeforging"],
    ),
    (
        ("raven-touched",),
        ["Gemling Legionnaire", "Oracle", "Stormweaver", "Endgame Helmet Soul Core"],
    ),
    (
        ("the-taming", "kalandra"),
        ["Gemling Legionnaire", "Martial Artist", "Deadeye", "Tri-Ailment Elemental Scaling"],
    ),
    (
        ("rite-of-passage",),
        ["Gemling Legionnaire", "Martial Artist", "Deadeye", "Spirit of the Cat Charm"],
    ),
    (
        ("the-adorned", "against-the-darkness", "controlled-metamorphosis", "voices"),
        ["Gemling Legionnaire", "Oracle", "Lich", "Jewel Socket Stacking"],
    ),
    (("runeseeker",), ["Martial Artist", "Shaman", "Gemling Legionnaire", "Rune Effect Stacking"]),
    (("temporalis",), ["Stormweaver", "Oracle", "Gemling Legionnaire", "Zero-Cooldown Blink/Cast"]),
    (("her-declaration",), ["Gemling Legionnaire", "Tactician", "Persistent Buff Scaling"]),
)

_SKIP_CONST_STATS: frozenset[str] = frozenset(
    {
        "skill_desired_amount_override",
        "skill_specific_stat_description_mode",
        "channel_start_duration_as_%_of_attack_time",
        "channel_end_duration_as_%_of_attack_time",
        "channel_start_lock_cancelling_of_attack_time_%",
    }
)


def _norm_key(text: str) -> str:
    return _NON_ALNUM_RE.sub("", text.strip().lower())


def _extract_granted_skills(stats: list[str]) -> list[str]:
    skills: list[str] = []
    for line in stats:
        m = _GRANTS_SKILL_RE.match(line.strip())
        if m:
            sk = m.group(1).strip()
            if sk and sk not in skills:
                skills.append(sk)
    return skills


def _infer_demand_archetypes(slug: str, name: str) -> list[str]:
    hay = f"{slug} {name.lower()}"
    for needles, tags in _DEMAND_ARCHETYPE_HINTS:
        if any(n in hay for n in needles):
            return list(tags)
    return ["Endgame Meta"]
