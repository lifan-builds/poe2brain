-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Snapshot upstream values before installing hooks and keep 1.0 name mappings per bridge.

return function(ctx)
	local data = ctx.data

	-- Save upstream 0.5.5 baseline ailment & crit constants so OFF mode and cleanup always restore them.
	local ORIG_AILMENT_CONSTANTS = {
		PoisonDurationBase = data and data.misc and data.misc.PoisonDurationBase or 2,
		BleedPercentBase = data and data.misc and data.misc.BleedPercentBase or 0.15,
		BleedDurationBase = data and data.misc and data.misc.BleedDurationBase or 5,
		IgniteDurationBase = data and data.misc and data.misc.IgniteDurationBase or 4,
	}
	local ORIG_INEVITABLE_CRIT_PER_REROLL = data and data.inevitableCritDamageBonusPerReroll

	local OVERLAY_1_0_AILMENT_CONSTANTS = {
		PoisonDurationBase = 4,     -- 2s -> 4s (official 1.0.0 PN)
		BleedPercentBase = 0.30,    -- 15% -> 30% pre-mitigation Phys hit/s (official 1.0.0 PN)
		BleedDurationBase = 8,      -- 5s -> 8s vs monsters (official 1.0.0 PN)
		IgniteDurationBase = 5,     -- 4s -> 5s (official 1.0.0 PN)
	}

	-- Complete 1.0 removed / deleted / converted support set (verified against PoB2 0.5.5 Data/Gems.lua).
	local REMOVED_SUPPORTS_1_0 = {
		["admixture"] = true,
		["alignment i"] = true,
		["alignment ii"] = true,
		["alignment iii"] = true,
		["armour break i"] = true,
		["armour break ii"] = true,
		["armour break iii"] = true,
		["barbs iii"] = true,
		["bleed i"] = true,
		["bleed ii"] = true,
		["bleed iii"] = true,
		["bleed iv"] = true,
		["blindside"] = true,
		["bounty ii"] = true,
		["branching fissures i"] = true,
		["branching fissures ii"] = true,
		["brutus' brain"] = true,
		["catha's brilliance"] = true,
		["catharsis"] = true,
		["cold penetration"] = true,
		["commiserate"] = true,
		["crackling barrier"] = true,
		["excise"] = true,
		["execrate"] = true,
		["fire penetration"] = true,
		["fire penetration i"] = true,
		["fire penetration ii"] = true,
		["incision"] = true,
		["inexorable critical i"] = true,
		["inexorable critical ii"] = true,
		["lightning penetration"] = true,
		["overreach"] = true,
		["persistent ground iii"] = true,
		["pin ii"] = true,
		["pin iii"] = true,
		["pinpoint critical"] = true,
		["poison i"] = true,
		["poison ii"] = true,
		["poison iii"] = true,
		["practical magic ii"] = true,
		["projectile acceleration iii"] = true,
		["rapid attacks iii"] = true,
		["refutation"] = true,
		["reinforced totems i"] = true,
		["reinforced totems ii"] = true,
		["remnant potency iii"] = true,
		["rending apex"] = true,
		["syzygy"] = true,
		["upwelling i"] = true,
		["upwelling ii"] = true,
		["urgent totems iii"] = true,
		["volatility"] = true,
	}

	-- Complete 1.0 renamed active/spirit skills & all 30 renamed supports -> 0.5.5 PoB2 names
	-- (verbatim from https://pathofexile2.com/community/post/683).
	-- Note: "elemental conflux" already exists as an active Spirit skill in 0.5.5;
	-- it only maps to "Elemental Armament III" in support context (e.g. "Elemental Conflux Support" or support slot).
	local RENAMED_GEMS_1_0_TO_0_5 = {
		-- Active / Spirit skill renames (note Galvanic Shards <-> Shockburst Rounds swapped!)
		["shockburst shards"] = "Galvanic Shards",
		["galvanic rounds"] = "Shockburst Rounds",
		["projected mirage"] = "Mirage Archer",
		-- All 30 renamed support gems
		["malignant growth"] = "Accelerated Growth II",
		["find weakness"] = "Ambush",
		["measured ammo conservation"] = "Ammo Conservation III",
		["master's will"] = "Bidding III",
		["surprise attack"] = "Blind I",
		["blinding potency"] = "Blind II",
		["pure brutality"] = "Brutality III",
		["ancestral crescendo"] = "Crescendo III",
		["charged sparks"] = "Empowered Sparks I",
		["polar sparks"] = "Empowered Sparks II",
		["inferno"] = "Eternal Flame III",
		["fresh clip"] = "Fresh Clip I",
		["rapid clip"] = "Fresh Clip II",
		["charge inhibitor"] = "Inhibitor",
		["tectonic ground"] = "Jagged Ground II",
		["burst nova"] = "Nova Projectiles II",
		["overamplification"] = "Overcharge",
		["pin"] = "Pin I",
		["pervasive profanity"] = "Profanity II",
		["phasing"] = "Projectile Acceleration II",
		["heavy projectiles i"] = "Projectile Deceleration I",
		["heavy projectiles ii"] = "Projectile Deceleration II",
		["frantic rapid attacks"] = "Rapid Attacks III",
		["subjugation"] = "Refraction III",
		["remnant resonance"] = "Remnant Potency II",
		["relentless stun"] = "Stun III",
		["acute affliction"] = "Swift Affliction III",
		["thrill of the kill i"] = "Thrill of the Kill",
		["seismic upheaval"] = "Upheaval II",
	}

	-- Support-only rename entries that collide with an existing 0.5.5 active skill name.
	local RENAMED_SUPPORT_ONLY_1_0_TO_0_5 = {
		["elemental conflux"] = "Elemental Armament III",
	}

	-- Fallback when a 0.5.5 target tier isn't present in Data/Gems.lua (e.g., Empowered Sparks II).
	local GEM_TARGET_FALLBACKS_0_5 = {
		["Empowered Sparks II"] = "Empowered Sparks I",
	}

	-- Official 1.0 renamed base items & augments -> 0.5.5 PoB2 names (post/683).
	local RENAMED_BASES_1_0_TO_0_5 = {
		["bladed spear"] = "Sword Spear",
		["runemastered lace hood"] = "Lace Hood",
	}

	local RENAMED_RUNES_1_0_TO_0_5 = {
		["legacy of eyes of the runefather"] = "Legacy of a Worthy Foe",
	}

	-- New 1.0 classes & ascendancies -> nearest 0.5.5 fallback class (resolved dynamically via tree.classNameMap).
	local CLASS_1_0_FALLBACKS = {
		["duelist"] = { canonicalClass = "Duelist", fallbackClass = "Mercenary" },
		["the knight"] = { canonicalClass = "Duelist", canonicalAsc = "The Knight", fallbackClass = "Mercenary" },
		["knight"] = { canonicalClass = "Duelist", canonicalAsc = "The Knight", fallbackClass = "Mercenary" },
		["the master at arms"] = { canonicalClass = "Duelist", canonicalAsc = "The Master at Arms", fallbackClass = "Mercenary" },
		["master at arms"] = { canonicalClass = "Duelist", canonicalAsc = "The Master at Arms", fallbackClass = "Mercenary" },
		["masteratarms"] = { canonicalClass = "Duelist", canonicalAsc = "The Master at Arms", fallbackClass = "Mercenary" },
		["shadow"] = { canonicalClass = "Shadow", fallbackClass = "Monk" },
		["the assassin"] = { canonicalClass = "Shadow", canonicalAsc = "The Assassin", fallbackClass = "Monk" },
		["assassin"] = { canonicalClass = "Shadow", canonicalAsc = "The Assassin", fallbackClass = "Monk" },
		["the infiltrator"] = { canonicalClass = "Shadow", canonicalAsc = "The Infiltrator", fallbackClass = "Monk" },
		["infiltrator"] = { canonicalClass = "Shadow", canonicalAsc = "The Infiltrator", fallbackClass = "Monk" },
	}

	-- Canonical 0.5.5 proxy bases (all verified in upstream PoB2 0.5.5 Data/Bases/) for unknown 1.0 item bases.
	local PROXY_BASE_BY_ITEM_CLASS = {
		["tower shields"] = "Splintered Tower Shield",
		["tower shield"] = "Splintered Tower Shield",
		["crest shields"] = "Blazon Crest Shield",
		["crest shield"] = "Blazon Crest Shield",
		["targes"] = "Hardwood Targe",
		["targe"] = "Hardwood Targe",
		["round shields"] = "Hardwood Targe",
		["bucklers"] = "Leather Buckler",
		["buckler"] = "Leather Buckler",
		["shields"] = "Splintered Tower Shield",
		["one hand swords"] = "Shortsword",
		["one hand sword"] = "Shortsword",
		["one-hand swords"] = "Shortsword",
		["two hand swords"] = "Iron Greatsword",
		["two hand sword"] = "Iron Greatsword",
		["two-hand swords"] = "Iron Greatsword",
		["swords"] = "Shortsword",
		["daggers"] = "Glass Shank",
		["dagger"] = "Glass Shank",
		["traps"] = "Clay Trap",
		["trap"] = "Clay Trap",
		["trap tools"] = "Clay Trap",
		["spears"] = "Hardwood Spear",
		["spear"] = "Hardwood Spear",
		["wands"] = "Attuned Wand",
		["staves"] = "Ashen Staff",
		["foci"] = "Twig Focus",
		["focus"] = "Twig Focus",
		["bows"] = "Crude Bow",
		["crossbows"] = "Makeshift Crossbow",
		["quarterstaves"] = "Wrapped Quarterstaff",
		["one hand maces"] = "Wooden Club",
		["two hand maces"] = "Felled Greatclub",
		["sceptres"] = "Rattling Sceptre",
		["flails"] = "Splintered Flail",
		["talismans"] = "Changeling Talisman",
	}

	local PROXY_BASE_SUFFIX_RULES = {
		{ "tower shield", "Splintered Tower Shield" },
		{ "crest shield", "Blazon Crest Shield" },
		{ "targe", "Hardwood Targe" },
		{ "buckler", "Leather Buckler" },
		{ "greatsword", "Iron Greatsword" },
		{ "claymore", "Iron Greatsword" },
		{ "zweihander", "Iron Greatsword" },
		{ "two hand sword", "Iron Greatsword" },
		{ "two-hand sword", "Iron Greatsword" },
		{ "bastard sword", "Shortsword" },
		{ "longsword", "Shortsword" },
		{ "shortsword", "Shortsword" },
		{ "rapier", "Shortsword" },
		{ "sabre", "Shortsword" },
		{ "scimitar", "Shortsword" },
		{ "sword", "Shortsword" },
		{ "dagger", "Glass Shank" },
		{ "stiletto", "Glass Shank" },
		{ "poignard", "Glass Shank" },
		{ "kris", "Glass Shank" },
		{ "shank", "Glass Shank" },
		{ "trap", "Clay Trap" },
		{ "spear", "Hardwood Spear" },
	}

	return {
		ORIG_AILMENT_CONSTANTS = ORIG_AILMENT_CONSTANTS,
		ORIG_INEVITABLE_CRIT_PER_REROLL = ORIG_INEVITABLE_CRIT_PER_REROLL,
		OVERLAY_1_0_AILMENT_CONSTANTS = OVERLAY_1_0_AILMENT_CONSTANTS,
		REMOVED_SUPPORTS_1_0 = REMOVED_SUPPORTS_1_0,
		RENAMED_GEMS_1_0_TO_0_5 = RENAMED_GEMS_1_0_TO_0_5,
		RENAMED_SUPPORT_ONLY_1_0_TO_0_5 = RENAMED_SUPPORT_ONLY_1_0_TO_0_5,
		GEM_TARGET_FALLBACKS_0_5 = GEM_TARGET_FALLBACKS_0_5,
		RENAMED_BASES_1_0_TO_0_5 = RENAMED_BASES_1_0_TO_0_5,
		RENAMED_RUNES_1_0_TO_0_5 = RENAMED_RUNES_1_0_TO_0_5,
		CLASS_1_0_FALLBACKS = CLASS_1_0_FALLBACKS,
		PROXY_BASE_BY_ITEM_CLASS = PROXY_BASE_BY_ITEM_CLASS,
		PROXY_BASE_SUFFIX_RULES = PROXY_BASE_SUFFIX_RULES,
	}
end
