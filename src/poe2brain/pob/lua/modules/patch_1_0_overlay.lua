-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/patch_1_0_overlay.lua
-- Path of Exile 2 1.0.0 ("Conquerors of Wraeclast") calculation overlay & import resilience.
-- Official reference: https://pathofexile2.com/community/post/683
--
-- Strictly non-invasive: never mutates cached upstream PathOfBuilding-PoE2 files.
-- Default mode is "1.0" ON until upstream PoB2 ships native 1.0 `.datc64` exports in
-- `src/Data/` (decoupled from `TreeData/1_0/tree.lua`; `set_patch_overlay("off")` remains callable for A/B diffs).

return function(ctx)
	local common = ctx.common
	local data = ctx.data
	local methods = ctx.methods
	local safeNum = ctx.safeNum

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

	-- Helper: clean apostrophes / whitespace for case-insensitive matching.
	local function normKey(s)
		if type(s) ~= "string" then
			return ""
		end
		local cleaned = s:gsub("\226\128\153", "'"):gsub("\226\128\152", "'"):gsub("^%s+", ""):gsub("%s+$", ""):gsub("%s+", " ")
		return cleaned:lower()
	end

	-- Helper: construct a valid PoB2 mod table cleanly.
	local function makeMod(name, mtype, val, flags, kflags, ...)
		return {
			name = name,
			type = mtype,
			value = val,
			flags = flags or 0,
			keywordFlags = kflags or 0,
			...,
		}
	end

	-- Staging / persistence helpers for 1.0 import resilience notes.
	local function appendUnique(list, value)
		if type(list) ~= "table" or type(value) ~= "string" or value == "" then
			return
		end
		for _, existing in ipairs(list) do
			if existing == value then
				return
			end
		end
		list[#list + 1] = value
	end

	local function recordPendingUnmodeled(msg)
		if type(msg) ~= "string" or msg == "" then
			return
		end
		if type(ctx._p10PendingImport) == "table" then
			ctx._p10PendingImport.unmodeled = ctx._p10PendingImport.unmodeled or {}
			appendUnique(ctx._p10PendingImport.unmodeled, msg)
		elseif ctx.build and ctx.build.savers then
			local cur = ctx.build.savers.Poe2Brain
			local list = {}
			if cur and type(cur.unmodeled10Elements) == "table" then
				for _, v in ipairs(cur.unmodeled10Elements) do
					list[#list + 1] = v
				end
			end
			appendUnique(list, msg)
			if ctx.setPoe2BrainMeta then
				ctx.setPoe2BrainMeta({ unmodeled10Elements = list })
			end
		end
	end

	local function recordPendingRenamedGem(fromName, toName)
		if type(fromName) ~= "string" or type(toName) ~= "string" or fromName == "" or toName == "" then
			return
		end
		if normKey(fromName) == normKey(toName) then
			return
		end
		local label = fromName .. " -> " .. toName
		if type(ctx._p10PendingImport) == "table" then
			ctx._p10PendingImport.renamedGems = ctx._p10PendingImport.renamedGems or {}
			appendUnique(ctx._p10PendingImport.renamedGems, label)
		elseif ctx.build and ctx.build.savers then
			local cur = ctx.build.savers.Poe2Brain
			local list = {}
			if cur and type(cur.renamedGems10) == "table" then
				for _, v in ipairs(cur.renamedGems10) do
					list[#list + 1] = v
				end
			end
			appendUnique(list, label)
			if ctx.setPoe2BrainMeta then
				ctx.setPoe2BrainMeta({ renamedGems10 = list })
			end
		end
	end

	local function parseOverlayMode(raw)
		if raw == false then
			return "off"
		end
		if raw == nil or raw == true then
			return "1.0"
		end
		local s = tostring(raw):lower():match("^%s*(.-)%s*$")
		if s == "off" or s == "0" or s == "false" or s == "none" then
			return "off"
		end
		if s == "" or s == "auto" or s == "1.0" or s == "1.0.0" or s == "1_0" or s == "1" or s == "true" or s == "on" then
			return "1.0"
		end
		error("Invalid patch overlay mode '" .. tostring(raw) .. "' (expected 'off', '1.0', or 'auto')", 0)
	end

	local initEnvVal = os.getenv("POE2BRAIN_POB_PATCH_OVERLAY")
	if initEnvVal == nil or tostring(initEnvVal):match("^%s*$") then
		ctx.patchOverlayRequested = "1.0"
	else
		local okEnv, initMode = pcall(parseOverlayMode, initEnvVal)
		ctx.patchOverlayRequested = (okEnv and initMode) or "1.0"
	end

	local function hasGemNameInData(name)
		if not name or not data or type(data.gems) ~= "table" then
			return false
		end
		local targetLow = normKey(name)
		for _, g in pairs(data.gems) do
			if type(g) == "table" and normKey(g.name) == targetLow then
				return true
			end
		end
		return false
	end

	-- Detect once at boot (before any overlay swaps) whether upstream PoB2 `src/Data/`
	-- already ships native 1.0 `.datc64` exports (decoupled from `TreeData/1_0/tree.lua`).
	local hasNative10Data = (
		ORIG_INEVITABLE_CRIT_PER_REROLL == -50
		or ORIG_AILMENT_CONSTANTS.IgniteDurationBase == 5
		or (ORIG_AILMENT_CONSTANTS.PoisonDurationBase == 4 and ORIG_AILMENT_CONSTANTS.BleedDurationBase == 8)
		or hasGemNameInData("Shockburst Shards")
		or hasGemNameInData("Surprise Attack")
	)
	ctx.hasNative10Data = hasNative10Data

	local function getTreeVersion(build)
		local b = build or ctx.build
		return (b and b.spec and b.spec.treeVersion) or latestTreeVersion or "1_0"
	end

	local function getEffectivePatchOverlay()
		return (hasNative10Data or ctx.patchOverlayRequested == "off") and "off" or "1.0"
	end

	local function isPatch10OverlayActive()
		return getEffectivePatchOverlay() == "1.0"
	end

	-- Resolve a 1.0 renamed gem/support name to its 0.5.5 PoB2 gem name (or nil if not renamed).
	local function resolveRenamedGem10(rawName, isSupportHint)
		if type(rawName) ~= "string" or rawName == "" then
			return nil
		end
		local k = normKey(rawName)
		local hadSupportSuffix = k:match("%s+support$") ~= nil
		local stripped = hadSupportSuffix and k:gsub("%s+support$", "") or k
		local mapped = RENAMED_GEMS_1_0_TO_0_5[k] or RENAMED_GEMS_1_0_TO_0_5[stripped]
		if not mapped and (isSupportHint or hadSupportSuffix) then
			mapped = RENAMED_SUPPORT_ONLY_1_0_TO_0_5[k] or RENAMED_SUPPORT_ONLY_1_0_TO_0_5[stripped]
		end
		if not mapped then
			return nil
		end
		if not hasGemNameInData(mapped) and GEM_TARGET_FALLBACKS_0_5[mapped] then
			mapped = GEM_TARGET_FALLBACKS_0_5[mapped]
		end
		return mapped
	end

	local function resolveClass10Fallback(name)
		if type(name) ~= "string" or name == "" then
			return nil
		end
		return CLASS_1_0_FALLBACKS[normKey(name)]
	end

	local function findTreeClassIdByName(tree, className)
		if type(tree) ~= "table" then
			return nil
		end
		if type(tree.classNameMap) == "table" and tree.classNameMap[className] ~= nil then
			return tree.classNameMap[className]
		end
		local targetLow = normKey(className)
		for cid, c in pairs(tree.classes or {}) do
			if type(cid) == "number" and type(c) == "table" and normKey(c.name) == targetLow then
				return cid
			end
		end
		-- Ultimate fallback: lowest valid numeric classId in tree.classes
		local best = nil
		for cid, c in pairs(tree.classes or {}) do
			if type(cid) == "number" and type(c) == "table" and c.startNodeId then
				if best == nil or cid < best then
					best = cid
				end
			end
		end
		return best
	end

	local function hasItemBaseName(d, baseName)
		if type(d) ~= "table" or type(baseName) ~= "string" or baseName == "" then
			return false
		end
		if type(d.itemBasesByName) == "table" and d.itemBasesByName[baseName] ~= nil then
			return true
		end
		if type(d.itemBases) == "table" and d.itemBases[baseName] ~= nil then
			return true
		end
		return false
	end

	local function resolveProxyBase10(itemClass, baseCandidate)
		if type(baseCandidate) == "string" and baseCandidate ~= "" then
			local lowBase = normKey(baseCandidate)
			if RENAMED_BASES_1_0_TO_0_5[lowBase] and hasItemBaseName(data, RENAMED_BASES_1_0_TO_0_5[lowBase]) then
				return RENAMED_BASES_1_0_TO_0_5[lowBase], true
			end
			for _, rule in ipairs(PROXY_BASE_SUFFIX_RULES) do
				if lowBase:find(rule[1], 1, true) then
					if hasItemBaseName(data, rule[2]) then
						return rule[2], false
					end
				end
			end
		end
		if type(itemClass) == "string" and itemClass ~= "" then
			local lowCls = normKey(itemClass)
			local mapped = PROXY_BASE_BY_ITEM_CLASS[lowCls]
			if mapped and hasItemBaseName(data, mapped) then
				return mapped, false
			end
		end
		return nil, false
	end

	local function is10SocketBoundRune(runeName)
		if type(runeName) ~= "string" or runeName == "" or runeName == "None" then
			return false
		end
		local low = normKey(runeName)
		if low == "astrid's creativity" or low:sub(1, 10) == "legacy of " then
			return true
		end
		local lookupName = RENAMED_RUNES_1_0_TO_0_5[low] or runeName
		local runeData = data and data.itemMods and data.itemMods.Runes and data.itemMods.Runes[lookupName]
		if type(runeData) == "table" then
			for _, slotMod in pairs(runeData) do
				if type(slotMod) == "table" then
					if slotMod.isSocketBound == true or slotMod.limitId == "AldursLegacyLimit1" then
						return true
					end
				end
			end
		end
		return false
	end

	-- Extend ctx.setPoe2BrainMeta and ctx.loadEngineFromXML so unmodeled10Elements and renamedGems10
	-- round-trip cleanly across slot switches and XML serialization.
	do
		local origSetMeta = ctx.setPoe2BrainMeta
		if type(origSetMeta) == "function" then
			ctx.setPoe2BrainMeta = function(fields)
				local build = ctx.build
				if not build or not build.savers then
					return origSetMeta(fields)
				end
				local cur = build.savers.Poe2Brain or {}
				for k, v in pairs(fields or {}) do
					cur[k] = v
				end
				cur.Save = function(self, node)
					node.attrib = {
						sourceSocketGroup = self.sourceSocketGroup and tostring(self.sourceSocketGroup) or nil,
						confirmed = self.confirmed and "true" or nil,
						unresolvedEquipment = ctx.joinPipeList(self.unresolvedEquipment),
						unplacedChakraRunes = ctx.joinPipeList(self.unplacedChakraRunes),
						ambiguousGrantedSkills = ctx.joinPipeList(self.ambiguousGrantedSkills),
						unmodeled10Elements = ctx.joinPipeList(self.unmodeled10Elements),
						renamedGems10 = ctx.joinPipeList(self.renamedGems10),
					}
				end
				if cur.sourceSocketGroup or cur.confirmed or cur.unresolvedEquipment
					or cur.unplacedChakraRunes or cur.ambiguousGrantedSkills
					or (type(cur.unmodeled10Elements) == "table" and #cur.unmodeled10Elements > 0)
					or (type(cur.renamedGems10) == "table" and #cur.renamedGems10 > 0) then
					build.savers.Poe2Brain = cur
				else
					build.savers.Poe2Brain = nil
				end
			end
		end

		local origLoadEngine = ctx.loadEngineFromXML
		if type(origLoadEngine) == "function" then
			ctx.loadEngineFromXML = function(xmlText, buildName)
				origLoadEngine(xmlText, buildName)
				local build = ctx.build
				if not build or type(build.xmlSectionList) ~= "table" then
					return
				end
				local unmodeled, renamed
				for _, node in ipairs(build.xmlSectionList) do
					if node.elem == "Poe2Brain" and type(node.attrib) == "table" then
						unmodeled = ctx.splitPipeList(node.attrib.unmodeled10Elements)
						renamed = ctx.splitPipeList(node.attrib.renamedGems10)
					end
				end
				if unmodeled or renamed then
					local cur = (build.savers and build.savers.Poe2Brain) or {}
					ctx.setPoe2BrainMeta({
						unmodeled10Elements = unmodeled or cur.unmodeled10Elements,
						renamedGems10 = renamed or cur.renamedGems10,
					})
				end
			end
		end
	end

	-- The 1.0 data export still ships CalcPerform's three-charm cap and legacy 0.5 Umbral Well buffs.
	local threeCharmCap = false
	local calcHasUmbralWell = false
	local calcHasUmbralWellCold = false
	for line in io.lines("Modules/CalcPerform.lua") do
		if line:match('m_min%([^;]*"CharmLimit"[^;]*,%s*3%s*%)') then
			threeCharmCap = true
		end
		if line:find('modDB:Flag(nil, "UmbralWell")', 1, true) then
			calcHasUmbralWell = true
		end
		if line:find("DamageGainAsCold", 1, true) then
			calcHasUmbralWellCold = true
		end
	end
	local legacyUmbralWell = calcHasUmbralWell and not calcHasUmbralWellCold

	local function useSixCharmSlots()
		return hasNative10Data or isPatch10OverlayActive()
	end

	local function useUmbralWell10()
		return legacyUmbralWell and (hasNative10Data or isPatch10OverlayActive())
	end

	-- Ensure Charm 4..6 slots exist on an ItemsTab instance (preserving orderedSlots order).
	local function ensureOverlayCharmSlots(itemsTab)
		if not itemsTab or type(itemsTab.slots) ~= "table" then
			return false
		end
		if itemsTab.slots["Charm 4"] and itemsTab.slots["Charm 5"] and itemsTab.slots["Charm 6"] then
			return false
		end
		local added = false
		local charm3 = itemsTab.slots["Charm 3"]
		if not charm3 then
			return false
		end
		local prevSlot = charm3
		local insertIdx = nil
		for i, s in ipairs(itemsTab.orderedSlots or {}) do
			if s.slotName == "Charm 3" then
				insertIdx = i + 1
				break
			end
		end
		for n = 4, 6 do
			local slotName = "Charm " .. tostring(n)
			local slot = itemsTab.slots[slotName]
			if not slot then
				slot = new("ItemSlotControl"):ItemSlotControl({ "TOPLEFT", prevSlot, "BOTTOMLEFT" }, 0, 2, itemsTab, slotName)
				itemsTab.slots[slotName] = slot
				if insertIdx then
					table.insert(itemsTab.orderedSlots, insertIdx, slot)
					insertIdx = insertIdx + 1
				else
					table.insert(itemsTab.orderedSlots, slot)
				end
				if itemsTab.controls then
					table.insert(itemsTab.controls, slot)
				end
				for _, itemSet in pairs(itemsTab.itemSets or {}) do
					if type(itemSet) == "table" and itemSet[slotName] == nil then
						itemSet[slotName] = { selItemId = 0 }
					end
				end
				added = true
			end
			prevSlot = slot
		end
		if added and itemsTab.PopulateSlots then
			pcall(itemsTab.PopulateSlots, itemsTab)
		end
		return added
	end

	-- Hook ItemsTab.New / CreateItemSet / Load so builds created or loaded from XML expose Charm 4..6 with native or overlaid data.
	do
		local itemsTabCls = common.classes.ItemsTab
		if type(itemsTabCls) == "table" then
			local origItemsTabNew = itemsTabCls.New
			if type(origItemsTabNew) == "function" then
				function itemsTabCls:New(...)
					local res = origItemsTabNew(self, ...)
					if useSixCharmSlots() then
						ensureOverlayCharmSlots(self)
					end
					return res
				end
			end
			local origCreateItemSet = itemsTabCls.CreateItemSet
			if type(origCreateItemSet) == "function" then
				function itemsTabCls:CreateItemSet(...)
					if useSixCharmSlots() then
						ensureOverlayCharmSlots(self)
					end
					return origCreateItemSet(self, ...)
				end
			end
			local origItemsTabLoad = itemsTabCls.Load
			if type(origItemsTabLoad) == "function" then
				function itemsTabCls:Load(...)
					if useSixCharmSlots() then
						ensureOverlayCharmSlots(self)
					end
					return origItemsTabLoad(self, ...)
				end
			end
		end
	end

	-- 1.0 mod text parser wrapper (wraps modLib.parseMod ONLY when overlay is ON; never pollutes parseModCache).
	local origParseMod = (type(modLib) == "table" and type(modLib.parseMod) == "function") and modLib.parseMod or nil

	-- Forward-guards: detect if upstream PoB2 already merged PR #2703 (Arcane Archery) or #2701 (Withering Disintegration)
	-- so overlay never double-halves Wand bonuses or double-applies Withered Chaos Hit damage taken.
	local upstreamHandlesArcaneArcheryWand = false
	local upstreamHandlesWitheringDisintegration = false
	if origParseMod then
		local lAA, exAA = origParseMod("50% less bonuses gained from Equipped Wand")
		if type(lAA) == "table" and #lAA > 0 and not exAA then
			upstreamHandlesArcaneArcheryWand = true
		end
		local lWD, exWD = origParseMod("Withered you inflict also increases Chaos Hit Damage Taken")
		if type(lWD) == "table" and #lWD > 0 and not exWD then
			upstreamHandlesWitheringDisintegration = true
		end
	end

	local function firstUpper(s)
		if type(s) ~= "string" or s == "" then
			return ""
		end
		return s:sub(1, 1):upper() .. s:sub(2)
	end

	local function parseStandalone10Base(text)
		if type(text) ~= "string" or text == "" then
			return nil
		end
		local t = normKey(text)
		local n = t:match("^([%d%.]+)%% increased amount leeched$")
		if n then
			local v = tonumber(n)
			return {
				makeMod("LifeLeechAmount", "INC", v, 0, 0),
				makeMod("ManaLeechAmount", "INC", v, 0, 0),
				makeMod("EnergyShieldLeechAmount", "INC", v, 0, 0),
			}
		end
		n = t:match("^([%d%.]+)%% increased bleeding magnitude$")
		if n then
			return { makeMod("AilmentMagnitude", "INC", tonumber(n), 0, KeywordFlag.Bleed) }
		end
		n = t:match("^([%d%.]+)%% increased impale magnitude$")
		if n then
			return { makeMod("ImpaleEffect", "INC", tonumber(n), 0, 0) }
		end
		if origParseMod then
			local list, extra = origParseMod(text)
			if type(list) == "table" and #list > 0 and not extra then
				return copyTable(list)
			end
		end
		return nil
	end

	local function attachTagToModList(list, tag)
		if type(list) ~= "table" or #list == 0 then
			return nil
		end
		local out = copyTable(list)
		for _, m in ipairs(out) do
			if type(m) == "table" then
				m[#m + 1] = copyTable(tag)
			end
		end
		return out
	end

	local function parseOverlay10ModLine(rawLine)
		if type(rawLine) ~= "string" or rawLine == "" then
			return nil
		end
		local low = normKey(rawLine)
		if low == "" then
			return nil
		end

		local numStr
		-- 1. Caster Weapons / Foci 1.0 wording gaps in PoB2 0.5.5 (% more / increased Physical or Elemental Spell Damage)
		numStr = low:match("^([%d%.]+)%% more physical spell damage$")
		if numStr then
			return { makeMod("PhysicalDamage", "MORE", tonumber(numStr), ModFlag.Spell, 0) }
		end
		numStr = low:match("^([%d%.]+)%% less physical spell damage$")
		if numStr then
			return { makeMod("PhysicalDamage", "MORE", -tonumber(numStr), ModFlag.Spell, 0) }
		end
		numStr = low:match("^([%d%.]+)%% more elemental spell damage$")
		if numStr then
			return { makeMod("ElementalDamage", "MORE", tonumber(numStr), ModFlag.Spell, 0) }
		end
		numStr = low:match("^([%d%.]+)%% less elemental spell damage$")
		if numStr then
			return { makeMod("ElementalDamage", "MORE", -tonumber(numStr), ModFlag.Spell, 0) }
		end
		numStr = low:match("^([%d%.]+)%% increased physical spell damage$")
		if numStr then
			return { makeMod("PhysicalDamage", "INC", tonumber(numStr), ModFlag.Spell, 0) }
		end
		numStr = low:match("^([%d%.]+)%% increased elemental spell damage$")
		if numStr then
			return { makeMod("ElementalDamage", "INC", tonumber(numStr), ModFlag.Spell, 0) }
		end

		-- 2. Martial Weapons 1.0 explicit "local Critical Hit Chance" / "Critical Strike Chance" variants
		--    (Plain "X% increased Critical Hit Chance" & "+X% to Critical Hit Chance" already parse as local on weapons in 0.5.5.)
		numStr = low:match("^([%d%.]+)%% increased local critical hit chance$")
			or low:match("^([%d%.]+)%% increased critical strike chance$")
			or low:match("^([%d%.]+)%% increased local critical strike chance$")
		if numStr then
			return { makeMod("CritChance", "INC", tonumber(numStr), 0, 0) }
		end
		numStr = low:match("^%+([%d%.]+)%% to local critical hit chance$")
			or low:match("^%+([%d%.]+)%% to base critical hit chance$")
		if numStr then
			return { makeMod("CritChance", "BASE", tonumber(numStr), 0, 0) }
		end

		-- 3. 1.0 Rathpith Globe wording ("Non-Channelling Skills have/deal ... Spell ...")
		local rVal, rDiv = low:match("^non%-channelling skills have ([%d%.]+)%% increased spell critical hit chance per (%d+) maximum life$")
		if rVal and rDiv then
			return {
				makeMod(
					"CritChance", "INC", tonumber(rVal), ModFlag.Spell, 0,
					{ type = "PerStat", stat = "Life", div = tonumber(rDiv) },
					{ type = "SkillType", skillType = SkillType.Channel, neg = true }
				),
			}
		end
		rVal, rDiv = low:match("^non%-channelling skills deal ([%d%.]+)%% increased spell damage per (%d+) maximum life$")
		if rVal and rDiv then
			return {
				makeMod(
					"Damage", "INC", tonumber(rVal), ModFlag.Spell, 0,
					{ type = "PerStat", stat = "Life", div = tonumber(rDiv) },
					{ type = "SkillType", skillType = SkillType.Channel, neg = true }
				),
			}
		end

		-- 4. 1.0 Unique, Augment & Socket lines not present in PoB2 0.5.5 ModParser
		if low == "sinister jewel socket" then
			return { makeMod("SinisterJewelSocket10", "FLAG", true, 0, 0) }
		end
		if low == "you count as on low life" then
			return { makeMod("Condition:LowLife", "FLAG", true, 0, 0) }
		end
		if low == "you have no spirit" then
			return { makeMod("Spirit", "OVERRIDE", 0, 0, 0) }
		end
		numStr = low:match("^spells have %+([%d%.]+) seconds? to total cast time$")
		if numStr then
			return { makeMod("TotalCastTime", "BASE", tonumber(numStr), ModFlag.Spell, 0) }
		end
		if low == "increases and reductions to light radius also apply to ignite magnitude" then
			return { makeMod("LightRadiusAppliesToIgniteMagnitude10", "FLAG", true, 0, 0) }
		end
		if low == "charms cannot be used" then
			return { makeMod("CharmsCannotBeUsed10", "FLAG", true, 0, 0) }
		end
		numStr = low:match("^%+(%d+) charm slots?$")
		if numStr then
			return { makeMod("CharmLimit", "BASE", tonumber(numStr), 0, 0) }
		end

		-- 5. Reworked & 6 New 1.0 Keystones (verbatim GGG 1.0.0 tree text + keyword support for customMods / what_if / audit)
		if low == "pain attunement"
			or low:find("^deal %d+%% more damage for %d+ seconds when you are hit by an enemy when on low life") then
			return { makeMod("PainAttunement10", "FLAG", true, 0, 0) }
		end
		if low == "hits against you have 50% more critical damage bonus" then
			return { makeMod("PainAttunement10EnemyCrit", "FLAG", true, 0, 0) }
		end
		if low == "unwavering stance"
			or low == "sprint bonus is halved"
			or low == "movement speed bonus from sprinting is halved"
			or low == "hits you take while sprinting build up 35% heavy stun instead of heavily stunning"
			or low == "hits taken while sprinting only cause 35% heavy stun buildup" then
			return { makeMod("UnwaveringStance10", "FLAG", true, 0, 0) }
		end
		if low == "dance with death" then
			return { makeMod("DanceWithDeath10", "FLAG", true, 0, 0) }
		end
		if low == "withering disintegration"
			or (not upstreamHandlesWitheringDisintegration and low:find("withered you inflict also increases? chaos hit damage taken", 1)) then
			return { makeMod("WitheringDisintegration", "FLAG", true, 0, 0) }
		end
		if not upstreamHandlesWitheringDisintegration and low == "you deal no damage over time" then
			return { makeMod("Damage", "MORE", -100, ModFlag.Dot, 0) }
		end
		if low == "arcane archery" then
			if upstreamHandlesArcaneArcheryWand then
				-- Upstream v0.25.0 (#2703) natively scales Equipped Wand bonuses via EffectOfBonusesFromWand
				-- on the real 1_0 tree node, while bare "Arcane Archery" in customMods is not yet in data.keystones.
				return {
					makeMod("ArcaneArchery10", "FLAG", true, 0, 0),
					makeMod("ArcaneArchery", "FLAG", true, 0, 0),
					makeMod("EffectOfBonusesFromWand", "MORE", -50, 0, 0),
				}
			end
			return {
				makeMod("ArcaneArchery10", "FLAG", true, 0, 0),
				makeMod("ArcaneArchery", "FLAG", true, 0, 0),
			}
		end
		if not upstreamHandlesArcaneArcheryWand and (
			low == "50% reduced bonuses gained from equipped wand"
			or low == "50% less bonuses gained from equipped wand"
			or low == "you can equip a wand while wielding a bow"
		) then
			return {
				makeMod("ArcaneArchery10", "FLAG", true, 0, 0),
				makeMod("ArcaneArchery", "FLAG", true, 0, 0),
			}
		end
		if low == "indomitable will"
			or low:find("energy shield to your stun or ailment threshold", 1, true)
			or low:find("stun threshold and ailment threshold from energy shield instead apply to mana", 1, true) then
			return { makeMod("IndomitableWill10", "FLAG", true, 0, 0) }
		end
		if low == "embrace the night"
			or low == "if you would lose energy shield or life from taking damage, reserve that much nightguard instead if able" then
			return { makeMod("EmbraceTheNight10", "FLAG", true, 0, 0) }
		end
		numStr = low:match("^base maximum nightguard is (%d+)$")
		if numStr then
			return {
				makeMod("EmbraceTheNight10", "FLAG", true, 0, 0),
				makeMod("NightguardBase", "BASE", tonumber(numStr), 0, 0),
			}
		end
		numStr = low:match("^%+(%d+) to maximum nightguard per level$")
		if numStr then
			return { makeMod("NightguardPerLevel", "BASE", tonumber(numStr), 0, 0) }
		end
		numStr = low:match("^nightguard reservation lasts for (%d+) seconds?$")
		if numStr then
			return { makeMod("NightguardDuration", "BASE", tonumber(numStr), 0, 0) }
		end
		if low == "emergency aid"
			or low == "your companions use your life flasks when reaching low life" then
			return { makeMod("EmergencyAid10", "FLAG", true, 0, 0) }
		end
		-- Trarthan Ingenuity (#2698) first line is native in v0.25.0; keep second line cleanly parsed.
		numStr = low:match("^grenade skills require consuming (%d+) mana flask charges?$")
		if numStr then
			return { makeMod("TrarthanIngenuityManaFlaskCost10", "BASE", tonumber(numStr), 0, 0) }
		end
		if low == "you cannot recover energy shield from regeneration" then
			return { makeMod("NoEnergyShieldRegen", "FLAG", true, 0, 0) }
		end
		if low == "instruments of power" then
			return {
				makeMod("EffectOfBonusesFromFocus", "INC", -50, 0, 0),
				makeMod("InstrumentsOfPower", "FLAG", true, 0, 0),
			}
		end
		if low == "unbound avatar" then
			return { makeMod("UnboundAvatar10", "FLAG", true, 0, 0) }
		end

		-- 6. High-impact 1.0 tree stat lines not yet in PoB2 v0.25.0 (#2704/#2705/#2706 already native upstream)
		numStr = low:match("^([%d%.]+)%% increased impale magnitude$")
		if numStr then
			return { makeMod("ImpaleEffect", "INC", tonumber(numStr), 0, 0) }
		end
		numStr = low:match("^([%d%.]+)%% increased damage with ambushing skills$")
		if numStr then
			return { makeMod("Damage", "INC", tonumber(numStr), 0, 0, { type = "Condition", var = "AmbushingSkill" }) }
		end
		numStr = low:match("^([%d%.]+)%% increased critical damage bonus with ambushing skills$")
		if numStr then
			return { makeMod("CritMultiplier", "INC", tonumber(numStr), 0, 0, { type = "Condition", var = "AmbushingSkill" }) }
		end
		local asVal, asDiv, asLim = low:match("^([%d%.]+)%% increased attack speed per (%d+) dexterity, up to a maximum of (%d+)%%$")
		if asVal and asDiv and asLim then
			return { makeMod("Speed", "INC", tonumber(asVal), ModFlag.Attack, 0, { type = "PerStat", stat = "Dex", div = tonumber(asDiv), limit = tonumber(asLim), limitTotal = true }) }
		end
		local dotVal, dotDiv = low:match("^([%d%.]+)%% increased chaos damage over time per (%d+)%% capped chaos resistance$")
		if dotVal and dotDiv then
			return { makeMod("ChaosDamage", "INC", tonumber(dotVal), 0, KeywordFlag.ChaosDot, { type = "PerStat", stat = "ChaosResist", div = tonumber(dotDiv) }) }
		end
		numStr = low:match("^([%d%.]+)%% increased reservation efficiency of non%-minion skills$")
		if numStr then
			return { makeMod("ReservationEfficiency", "INC", tonumber(numStr), 0, 0, { type = "SkillType", skillType = SkillType.Minion, neg = true }) }
		end
		numStr = low:match("^%+([%d%.]+)%% to maximum elemental resistances while you have a totem$")
		if numStr then
			return { makeMod("ElementalResistMax", "BASE", tonumber(numStr), 0, 0, { type = "Condition", var = "HaveTotem" }) }
		end
		numStr = low:match("^([%d%.]+)%% increased mana cost efficiency of skills used by totems$")
		if numStr then
			return { makeMod("ManaCostEfficiency", "INC", tonumber(numStr), 0, 0, { type = "SkillType", skillType = SkillType.Totem }) }
		end
		numStr = low:match("^([%d%.]+)%% increased cost efficiency of skills used by totems$")
		if numStr then
			return { makeMod("CostEfficiency", "INC", tonumber(numStr), 0, 0, { type = "SkillType", skillType = SkillType.Totem }) }
		end
		numStr = low:match("^([%d%.]+)%% increased mana cost efficiency of channelling skills$")
		if numStr then
			return { makeMod("ManaCostEfficiency", "INC", tonumber(numStr), 0, 0, { type = "SkillType", skillType = SkillType.Channel }) }
		end
		local fzExtra, fzElem = low:match("^skills that have consumed a frenzy charge gain ([%d%.]+)%% of damage as extra (%a+) damage$")
		if fzExtra and (fzElem == "fire" or fzElem == "cold" or fzElem == "lightning" or fzElem == "chaos" or fzElem == "physical") then
			return { makeMod("DamageGainAs" .. firstUpper(fzElem), "BASE", tonumber(fzExtra), 0, 0, { type = "Multiplier", var = "RemovableFrenzyCharge", limit = 1 }) }
		end

		-- 7. Remaining 1.0 condition suffix delegators not yet in PoB2 v0.25.0 ModParser
		local pfx = low:match("^(.-) while parrying$")
		if pfx then
			local parsed = parseStandalone10Base(pfx)
			if parsed then
				return attachTagToModList(parsed, { type = "Condition", var = "Parrying" })
			end
		end

		pfx = low:match("^(.-) against targets that are on low life$")
		if pfx then
			local parsed = parseStandalone10Base(pfx)
			if parsed then
				return attachTagToModList(parsed, { type = "ActorCondition", actor = "enemy", var = "LowLife" })
			end
		end

		return nil
	end

	do
		if type(modLib) == "table" and type(origParseMod) == "function" then
			modLib.parseMod = function(line, isComb)
				-- Native 1.0 ModRunes adds "Other" to the Fox Idol line, but ModParser omits it.
				if line == "Other Idols socketed in this item gain the benefits of their Bonded modifiers" then
					return { makeMod("SocketedIdolsUseBondedModifiers", "FLAG", true, 0, 0) }, nil
				end
				if isPatch10OverlayActive(ctx.build) then
					local customList = parseOverlay10ModLine(line)
					if customList then
						return copyTable(customList), nil
					end
				end
				return origParseMod(line, isComb)
			end
		end
	end

	-- 1.0 combat-state config options not yet present in upstream PoB2 v0.25.0 ConfigOptions.lua.
	local OVERLAY_1_0_CONFIG_OPTIONS = {
		{ var = "conditionAmbushingSkill", type = "check", label = "Are you using an Ambushing Skill?", cond = "AmbushingSkill" },
		{ var = "conditionParrying", type = "check", label = "Are you Parrying?", cond = "Parrying" },
	}
	local OVERLAY_1_0_NEW_CONFIG_OPTIONS = {}
	do
		local metaMap = ctx.configMetaByVar or {}
		for _, opt in ipairs(OVERLAY_1_0_CONFIG_OPTIONS) do
			if not metaMap[opt.var] then
				metaMap[opt.var] = {
					var = opt.var,
					section = "1.0 Combat State",
					type = opt.type,
					label = opt.label,
				}
				OVERLAY_1_0_NEW_CONFIG_OPTIONS[#OVERLAY_1_0_NEW_CONFIG_OPTIONS + 1] = opt
			end
		end
		local cfgTabCls = common.classes.ConfigTab
		if type(cfgTabCls) == "table" and type(cfgTabCls.BuildModList) == "function" and #OVERLAY_1_0_NEW_CONFIG_OPTIONS > 0 then
			local origCfgBuildModList = cfgTabCls.BuildModList
			function cfgTabCls:BuildModList(...)
				local res = origCfgBuildModList(self, ...)
				if isPatch10OverlayActive(self.build) and self.modList then
					local activeSet = self.configSets and self.configSets[self.activeConfigSetId]
					local input = (activeSet and activeSet.input) or self.input or {}
					for _, opt in ipairs(OVERLAY_1_0_NEW_CONFIG_OPTIONS) do
						local val = input[opt.var]
						if opt.type == "check" and val then
							self.modList:NewMod("Condition:" .. opt.cond, "FLAG", true, "Config", { type = "Condition", var = "Combat" })
							if opt.cond == "UsingLifeFlask" or opt.cond == "UsingManaFlask" then
								self.modList:NewMod("Condition:UsingFlask", "FLAG", true, "Config", { type = "Condition", var = "Combat" })
							end
						elseif opt.type == "count" and type(val) == "number" and val > 0 then
							self.modList:NewMod("Multiplier:" .. opt.mult, "BASE", val, "Config", { type = "Condition", var = "Combat" })
						end
					end
				end
				return res
			end
		end
	end

	-- Re-process already-loaded 1_0 PassiveTree nodes (boot-order sync + clean ON/OFF A/B round-trip)
	-- and guarantee Sinister Jewel Socket flags + non-nil node.stats on every loaded tree.
	local trackedOverlayTreeNodes = setmetatable({}, { __mode = "k" })

	local function nodeLooksSinister(node)
		if type(node) ~= "table" or not node.isJewelSocket then
			return false
		end
		if node.sinister then
			return true
		end
		local dnLow = normKey(node.dn or node.name or "")
		if dnLow == "sinister jewel socket" then
			return true
		end
		for _, line in ipairs(node.sd or node.stats or {}) do
			if normKey(line) == "sinister jewel socket" then
				return true
			end
		end
		return false
	end

	local function nodeHasOverlay10Lines(node)
		if type(node) ~= "table" or type(node.sd) ~= "table" or #node.sd == 0 then
			return false
		end
		for i, line in ipairs(node.sd) do
			if parseOverlay10ModLine(line) ~= nil then
				return true
			end
			if node.sd[i + 1] then
				local comb = tostring(line) .. " " .. tostring(node.sd[i + 1])
				if parseOverlay10ModLine(comb) ~= nil then
					return true
				end
			end
		end
		return false
	end

	local function syncTree10Nodes(tree, activeSpec)
		if type(tree) ~= "table" or type(tree.nodes) ~= "table" or type(tree.ProcessStats) ~= "function" then
			return
		end
		local tracked = trackedOverlayTreeNodes[tree]
		if not tracked then
			tracked = { nodes = {}, nodeIds = {}, switchNodes = {} }
			for nid, node in pairs(tree.nodes) do
				if type(nid) == "number" and type(node) == "table" then
					if node.stats == nil then
						node.stats = {}
					end
					if node.sd == nil then
						node.sd = node.stats
					end
					if nodeLooksSinister(node) then
						node.sinister = true
					end
					if nodeHasOverlay10Lines(node) then
						tracked.nodes[#tracked.nodes + 1] = node
						tracked.nodeIds[nid] = true
					end
					if (node.isSwitchable or node.isMultipleChoiceVariant) and type(node.options) == "table" then
						for _, sw in pairs(node.options) do
							if type(sw) == "table" then
								if sw.stats == nil then
									sw.stats = {}
								end
								if sw.sd == nil then
									sw.sd = sw.stats
								end
								if nodeHasOverlay10Lines(sw) then
									tracked.switchNodes[#tracked.switchNodes + 1] = sw
									tracked.nodeIds[nid] = true
								end
							end
						end
					end
				end
			end
			trackedOverlayTreeNodes[tree] = tracked
		end
		for _, node in ipairs(tracked.nodes) do
			node.unknown = nil
			node.extra = nil
			tree:ProcessStats(node)
		end
		for _, sw in ipairs(tracked.switchNodes) do
			sw.unknown = nil
			sw.extra = nil
			tree:ProcessStats(sw)
		end
		if type(activeSpec) == "table" and activeSpec.tree == tree then
			for nid in pairs(tracked.nodeIds) do
				local sn = activeSpec.nodes and activeSpec.nodes[nid]
				if type(sn) == "table" then
					sn.unknown = nil
					sn.extra = nil
					tree:ProcessStats(sn)
				end
				local an = activeSpec.allocNodes and activeSpec.allocNodes[nid]
				if type(an) == "table" and an ~= sn then
					an.unknown = nil
					an.extra = nil
					tree:ProcessStats(an)
				end
			end
		end
	end

	local function syncAllLoadedTrees10(build)
		local mainObj = ctx.mainObj
		if not mainObj or type(mainObj.tree) ~= "table" then
			return
		end
		local activeSpec = build and build.spec
		for _, t in pairs(mainObj.tree) do
			syncTree10Nodes(t, activeSpec)
		end
	end

	-- Sync already-loaded trees immediately (TreeData/1_0 booted at pob2_bridge.lua:305)
	-- and hook Main:LoadTree for any trees loaded lazily later.
	if ctx.mainObj and type(ctx.mainObj.LoadTree) == "function" then
		local origLoadTree = ctx.mainObj.LoadTree
		function ctx.mainObj:LoadTree(treeVersion, ...)
			local wasCached = self.tree and self.tree[treeVersion] ~= nil
			local t = origLoadTree(self, treeVersion, ...)
			if t and not wasCached then
				syncTree10Nodes(t, nil)
			end
			return t
		end
	end
	syncAllLoadedTrees10(ctx.build)

	-- Helper: check whether a runeModLine is Fox Idol's own bonded modifier on Body Armour.
	local foxIdolBodyBondedLines = {}
	do
		local foxEntry = data and data.itemMods and data.itemMods.Runes and data.itemMods.Runes["Fox Idol"]
		local bodyEntry = foxEntry and foxEntry["body armour"]
		if bodyEntry and type(bodyEntry.bonded) == "table" then
			for _, ln in ipairs(bodyEntry.bonded) do
				if type(ln) == "string" then
					foxIdolBodyBondedLines[ln:lower()] = true
					foxIdolBodyBondedLines[("bonded: " .. ln):lower()] = true
				end
			end
		end
		foxIdolBodyBondedLines["+5% to quality of all skills"] = true
		foxIdolBodyBondedLines["bonded: +5% to quality of all skills"] = true
	end

	local function itemHasRune(item, targetName)
		if not item or type(item.runes) ~= "table" then
			return false
		end
		local wantLow = normKey(targetName)
		for _, rn in ipairs(item.runes) do
			if normKey(rn) == wantLow then
				return true
			end
		end
		return false
	end

	local function isFoxIdolSelfBondedLine(modLine)
		if not modLine or not modLine.bonded then
			return false
		end
		local low = tostring(modLine.line or ""):lower():match("^%s*(.-)%s*$")
		if foxIdolBodyBondedLines[low] then
			return true
		end
		if low:find("to quality of all skills", 1, true) then
			return true
		end
		return false
	end

	-- Ancient Potent Liquid Melancholy 1.0 small-passive -25% penalty func (Matches ModParser.lua:7157).
	local function melancholy10SmallPassivePenalty(node, out, radData)
		if node and node.type == "Normal" and not node.isAttribute then
			local src = (radData and radData.modSource) or "Ancient Potent Liquid Melancholy (1.0)"
			out:NewMod("JewelSmallPassiveSkillEffect", "INC", -25, src, { type = "GlobalEffect", effectType = "Global", unscalable = true })
		end
	end

	-- Rewrite raw item text for 1.0 renamed bases/runes and optional 1.0 proxy base fallback.
	local function preprocessItemRaw10(raw)
		if type(raw) ~= "string" or raw == "" then
			return raw, nil, nil
		end
		local lines = {}
		local renamedBaseNote = nil
		local hasRuneOfLiberation = false
		local itemClass = nil
		for line in (raw .. "\n"):gmatch("([^\r\n]*)\r?\n") do
			local trimmed = line:match("^%s*(.-)%s*$")
			local low = normKey(trimmed)
			local icVal = trimmed:match("^Item Class:%s*(.+)$")
			if icVal then
				itemClass = icVal
			end
			if RENAMED_BASES_1_0_TO_0_5[low] then
				renamedBaseNote = trimmed .. " -> " .. RENAMED_BASES_1_0_TO_0_5[low]
				lines[#lines + 1] = RENAMED_BASES_1_0_TO_0_5[low]
			elseif low:match("^rune:%s*(.+)$") then
				local rName = low:match("^rune:%s*(.+)$")
				if RENAMED_RUNES_1_0_TO_0_5[rName] then
					lines[#lines + 1] = "Rune: " .. RENAMED_RUNES_1_0_TO_0_5[rName]
				elseif rName == "rune of liberation" then
					hasRuneOfLiberation = true
					lines[#lines + 1] = line
				else
					lines[#lines + 1] = line
				end
			else
				lines[#lines + 1] = line
			end
		end
		-- Remove trailing empty line added by sentinel "\n" if original didn't end with "\n"
		if #lines > 0 and lines[#lines] == "" and raw:sub(-1) ~= "\n" then
			table.remove(lines, #lines)
		end
		return table.concat(lines, "\n"), itemClass, hasRuneOfLiberation, renamedBaseNote
	end

	local function buildProxiedItemRaw10(raw)
		if type(raw) ~= "string" or raw == "" then
			return nil, nil, nil
		end
		local lines = {}
		for line in (raw .. "\n"):gmatch("([^\r\n]*)\r?\n") do
			lines[#lines + 1] = line
		end
		if #lines > 0 and lines[#lines] == "" and raw:sub(-1) ~= "\n" then
			table.remove(lines, #lines)
		end

		local itemClass = nil
		local rarity = nil
		local idx = 1
		while idx <= #lines and lines[idx]:match("^%s*$") do
			idx = idx + 1
		end
		if lines[idx] and lines[idx]:match("^%s*Item Class:%s*(.+)$") then
			itemClass = lines[idx]:match("^%s*Item Class:%s*(.-)%s*$")
			idx = idx + 1
		end
		if lines[idx] and lines[idx]:match("^%s*Rarity:%s*(%a+)") then
			rarity = lines[idx]:match("^%s*Rarity:%s*(%a+)"):upper()
			idx = idx + 1
		end
		if lines[idx] and lines[idx]:match("^%s*%-%-%-%-%-%-%-%-%s*$") then
			idx = idx + 1
		end

		-- Identify base-type line index:
		-- For RARE/UNIQUE/RELIC: name is at idx, base is at idx + 1 (unless unidentified unique where base is at idx).
		-- For NORMAL/MAGIC (or no Rarity header): base is at idx.
		local baseIdx = idx
		if rarity == "RARE" or rarity == "UNIQUE" or rarity == "RELIC" then
			if lines[idx + 1] and not lines[idx + 1]:match("^%s*%-%-%-%-%-%-%-%-%s*$") and not lines[idx + 1]:find(":", 1, true) then
				baseIdx = idx + 1
			end
		end
		local origBaseLine = lines[baseIdx] and lines[baseIdx]:match("^%s*(.-)%s*$") or ""
		local proxyBase, isExactRename = resolveProxyBase10(itemClass, origBaseLine)
		if not proxyBase and baseIdx > idx then
			-- Also probe idx in case of unidentified unique / single-line base
			local altBaseLine = lines[idx] and lines[idx]:match("^%s*(.-)%s*$") or ""
			proxyBase, isExactRename = resolveProxyBase10(itemClass, altBaseLine)
			if proxyBase then
				baseIdx = idx
				origBaseLine = altBaseLine
			end
		end
		if not proxyBase then
			return nil, nil, nil
		end
		lines[baseIdx] = proxyBase
		return table.concat(lines, "\n"), origBaseLine ~= "" and origBaseLine or (itemClass or "Unknown 1.0 Base"), proxyBase, isExactRename
	end

	-- Hook Item:ParseRaw for 1.0 renamed bases/runes, unknown 1.0 base proxy fallback, and base quality capture.
	do
		local origParseRaw = common.classes.Item.ParseRaw
		if type(origParseRaw) == "function" then
			function common.classes.Item:ParseRaw(raw, rarity, highQuality, ...)
				self._p10BaseQuality = nil
				self._p10QualityClamped = nil
				self._p10ProxyBaseFrom = nil
				self._p10HasRuneOfLiberation = nil
				self._p10OrigRaw = raw

				local overlayOn = isPatch10OverlayActive(ctx.build)
				local parseInput = raw
				local hasRuneOfLib = false
				if overlayOn and type(raw) == "string" then
					local preRaw, _, foundLib = preprocessItemRaw10(raw)
					parseInput = preRaw
					hasRuneOfLib = foundLib == true
				end

				origParseRaw(self, parseInput, rarity, highQuality, ...)

				if overlayOn and not self.base and type(parseInput) == "string" then
					local proxiedRaw, origBaseLabel, proxyBase, isExactRename = buildProxiedItemRaw10(parseInput)
					if proxiedRaw then
						origParseRaw(self, proxiedRaw, rarity, highQuality, ...)
						if self.base then
							self._p10ProxyBaseFrom = origBaseLabel
							if not isExactRename then
								recordPendingUnmodeled("unknown_base:" .. tostring(origBaseLabel) .. " -> proxy:" .. tostring(proxyBase))
							end
						end
					end
				end

				if hasRuneOfLib or itemHasRune(self, "Rune of Liberation") then
					self._p10HasRuneOfLiberation = true
				end
				if self.quality ~= nil then
					self._p10BaseQuality = self.quality
				end
			end
		end
	end

	-- Deterministic 1.0 Reworked Meta Uniques overrides (all exact values verified verbatim in post/683).
	-- Operates strictly on the per-build fresh `baseList` inside BuildModListForSlotNum so OFF mode never drifts.
	local function modHasPerStat(m, statName)
		if type(m) ~= "table" then
			return false
		end
		for _, tag in ipairs(m) do
			if type(tag) == "table" and tag.type == "PerStat" and tag.stat == statName then
				return true
			end
		end
		return false
	end

	local function patchUniqueBaseList10(item, baseList)
		if not item or (item.rarity ~= "UNIQUE" and item.rarity ~= "RELIC") then
			return
		end
		local title = normKey(item.title or item.name or "")
		if title == "" then
			return
		end
		-- Strip ", BaseName" suffix if item.title wasn't separated
		local commaPos = title:find(",", 1, true)
		if commaPos then
			title = title:sub(1, commaPos - 1):gsub("%s+$", "")
		end
		local src = item.modSource or ("Unique10:" .. title)

		if title == "the brass dome" then
			-- post/683: -10 to -5% to all Maximum Elemental Resistances (previously -5 to -1%)
			for i, m in ipairs(baseList) do
				if m and m.type == "BASE" and type(m.value) == "number"
					and (m.name == "ElementalResistMax" or m.name == "FireResistMax" or m.name == "ColdResistMax" or m.name == "LightningResistMax")
					and m.value < 0 and m.value > -5 then
					local c = copyTable(m, true)
					c.value = -5
					baseList[i] = c
				end
			end
		elseif title == "rathpith globe" then
			-- post/683: 1% Spell Crit (was 3%), 7% Spell Damage (was 6%), 7% Life cost (was 6%) per 100 Max Life
			for i, m in ipairs(baseList) do
				if m and type(m.value) == "number" then
					if m.name == "CritChance" and m.type == "INC" and modHasPerStat(m, "Life") and m.value == 3 then
						local c = copyTable(m, true)
						c.value = 1
						baseList[i] = c
					elseif m.name == "Damage" and m.type == "INC" and modHasPerStat(m, "Life") and m.value == 6 then
						local c = copyTable(m, true)
						c.value = 7
						baseList[i] = c
					elseif m.name == "LifeCostBase" and m.type == "BASE" then
						local hasLifePct6 = false
						for _, tag in ipairs(m) do
							if type(tag) == "table" and tag.type == "PercentStat" and tag.stat == "Life" and tag.percent == 6 then
								hasLifePct6 = true
								break
							end
						end
						if hasLifePct6 then
							local c = copyTable(m, true)
							for _, tag in ipairs(c) do
								if type(tag) == "table" and tag.type == "PercentStat" and tag.stat == "Life" and tag.percent == 6 then
									tag.percent = 7
								end
							end
							baseList[i] = c
						end
					end
				end
			end
		elseif title == "palm of the dreamer" then
			-- post/683: 100% reduced Spirit (local on Shrine Sceptre)
			local hasReducedSpirit = false
			for _, m in ipairs(baseList) do
				if m and m.name == "Spirit" and m.type == "INC" and type(m.value) == "number" and m.value <= -100 then
					hasReducedSpirit = true
					break
				end
			end
			if not hasReducedSpirit then
				baseList:NewMod("Spirit", "INC", -100, src)
			end
		elseif title == "sacred flame"
			or title == "guiding palm of the eye"
			or title == "guiding palm of the heart"
			or title == "guiding palm of the mind" then
			-- post/683: 50% reduced Spirit (local on Shrine Sceptre)
			local hasReducedSpirit = false
			for _, m in ipairs(baseList) do
				if m and m.name == "Spirit" and m.type == "INC" and type(m.value) == "number" and m.value <= -50 then
					hasReducedSpirit = true
					break
				end
			end
			if not hasReducedSpirit then
				baseList:NewMod("Spirit", "INC", -50, src)
			end
		elseif title == "alpha's howl" then
			-- post/683: +60 to Spirit (previously +100)
			for i, m in ipairs(baseList) do
				if m and m.name == "Spirit" and m.type == "BASE" and type(m.value) == "number" and m.value > 60 then
					local c = copyTable(m, true)
					c.value = 60
					baseList[i] = c
				end
			end
		elseif title == "radiant grief" then
			-- post/683: +25-35% Fire Res (was 15-25%), Light Radius applies to Ignite Magnitude, no Presence auto-ignite
			local hasLightIgnite = false
			for i = #baseList, 1, -1 do
				local m = baseList[i]
				if m then
					if m.name == "FireResist" and m.type == "BASE" and type(m.value) == "number" and m.value > 0 and m.value < 25 then
						local c = copyTable(m, true)
						c.value = 25
						baseList[i] = c
					elseif m.name == "LightRadiusAppliesToIgniteMagnitude10" then
						hasLightIgnite = true
					elseif type(m.name) == "string" and (m.name:find("Ignite", 1, true) and m.name ~= "LightRadiusAppliesToIgniteMagnitude10") then
						table.remove(baseList, i)
					end
				end
			end
			if not hasLightIgnite then
				baseList:NewMod("LightRadiusAppliesToIgniteMagnitude10", "FLAG", true, src)
			end
		elseif title == "pragmatism" then
			-- post/683: +17% Chaos Res (was -17%), +2 Charm Slots if none present, Charms cannot be used
			local hasCharmLimit = false
			for i, m in ipairs(baseList) do
				if m then
					if m.name == "ChaosResist" and m.type == "BASE" and type(m.value) == "number" and m.value < 0 and m.value >= -17 then
						local c = copyTable(m, true)
						c.value = math.abs(m.value)
						baseList[i] = c
					elseif m.name == "CharmLimit" and m.type == "BASE" then
						hasCharmLimit = true
					end
				end
			end
			if not hasCharmLimit then
				baseList:NewMod("CharmLimit", "BASE", 2, src)
			end
			baseList:NewMod("CharmsCannotBeUsed10", "FLAG", true, src)
		elseif title == "doryani's prototype" then
			-- post/683: -20 to -40% Lightning Resistance (midpoint -30% when old item lacks the line)
			local hasNegLight = false
			for _, m in ipairs(baseList) do
				if m and m.name == "LightningResist" and m.type == "BASE" and type(m.value) == "number" and m.value < 0 then
					hasNegLight = true
					break
				end
			end
			if not hasNegLight then
				baseList:NewMod("LightningResist", "BASE", -30, src)
			end
		elseif title == "coward's legacy" then
			-- post/683: You count as on Low Life (always), +5% increased Movement Speed
			local hasLowLife = false
			local hasMove = false
			for _, m in ipairs(baseList) do
				if m then
					if m.name == "Condition:LowLife" then
						hasLowLife = true
					elseif m.name == "MovementSpeed" and m.type == "INC" and type(m.value) == "number" and m.value > 0 then
						hasMove = true
					end
				end
			end
			if not hasLowLife then
				baseList:NewMod("Condition:LowLife", "FLAG", true, src)
			end
			if not hasMove then
				baseList:NewMod("MovementSpeed", "INC", 5, src)
			end
		elseif title == "doedre's tenure" then
			-- post/683: Spells have +0.1s to Total Cast Time (was 15-25% reduced Cast Speed)
			local hasTotalCastTime = false
			for i = #baseList, 1, -1 do
				local m = baseList[i]
				if m then
					if m.name == "Speed" and m.type == "INC" and m.flags == ModFlag.Cast and type(m.value) == "number" and m.value < 0 then
						table.remove(baseList, i)
					elseif m.name == "TotalCastTime" and m.type == "BASE" then
						hasTotalCastTime = true
					end
				end
			end
			if not hasTotalCastTime then
				baseList:NewMod("TotalCastTime", "BASE", 0.1, src, ModFlag.Spell)
			end
		elseif title == "tangletongue" then
			-- post/683: +4-6% to Critical Hit Chance (previously +5-8%)
			for i, m in ipairs(baseList) do
				if m and m.name == "CritChance" and m.type == "BASE" and type(m.value) == "number" and m.value > 6 then
					local c = copyTable(m, true)
					c.value = 6
					baseList[i] = c
				end
			end
		elseif title == "seed of cataclysm" then
			-- post/683: 25-40% increased Critical Hit Chance for Spells (previously 30-50%)
			for i, m in ipairs(baseList) do
				if m and m.name == "CritChance" and m.type == "INC" and type(m.value) == "number" and m.value > 40 then
					local c = copyTable(m, true)
					c.value = 40
					baseList[i] = c
				end
			end
		elseif title == "the ordained" then
			-- post/683: +3-7% base Crit (was +5-8%), 100-150% Physical Damage (was 150-250%)
			for i, m in ipairs(baseList) do
				if m and type(m.value) == "number" then
					if m.name == "CritChance" and m.type == "BASE" and m.value > 7 then
						local c = copyTable(m, true)
						c.value = 7
						baseList[i] = c
					elseif m.name == "PhysicalDamage" and m.type == "INC" and m.value > 150 then
						local c = copyTable(m, true)
						c.value = 150
						baseList[i] = c
					end
				end
			end
		elseif title == "trampletoe" then
			-- post/683: 20% increased Movement Speed (previously 15%)
			for i, m in ipairs(baseList) do
				if m and m.name == "MovementSpeed" and m.type == "INC" and type(m.value) == "number" and m.value > 0 and m.value < 20 then
					local c = copyTable(m, true)
					c.value = 20
					baseList[i] = c
				end
			end
		elseif title == "rondel of fragility" then
			-- post/683: 10% Skill Speed (was 15-30%), 12-15% Crit (was 20-30%), 20-30% Damage (was 30-50%), -10% All Ele Res (was -30%)
			for i, m in ipairs(baseList) do
				if m and type(m.value) == "number" then
					if (m.name == "ElementalResist" or m.name == "FireResist" or m.name == "ColdResist" or m.name == "LightningResist")
						and m.type == "BASE" and m.value < -10 then
						local c = copyTable(m, true)
						c.value = -10
						baseList[i] = c
					elseif m.name == "Speed" and m.type == "INC" and m.value > 10 then
						local c = copyTable(m, true)
						c.value = 10
						baseList[i] = c
					elseif m.name == "CritChance" and m.type == "INC" and m.value > 15 then
						local c = copyTable(m, true)
						c.value = 15
						baseList[i] = c
					elseif m.name == "Damage" and m.type == "INC" and m.value > 30 then
						local c = copyTable(m, true)
						c.value = 30
						baseList[i] = c
					end
				end
			end
		elseif title == "nebuloch" then
			-- post/683: No longer consumes Endurance Charge to Critically Hit; Attacks consume Endurance Charge to Gain 150% Damage as Extra Chaos
			local hasGainChaos = false
			for i = #baseList, 1, -1 do
				local m = baseList[i]
				if m then
					if m.name == "AlwaysCrit" or (m.name == "CritChance" and m.type == "OVERRIDE" and m.value == 100) then
						table.remove(baseList, i)
					elseif m.name == "DamageGainAsChaos" and m.type == "BASE" and m.value == 150 then
						hasGainChaos = true
					end
				end
			end
			if not hasGainChaos then
				baseList:NewMod("DamageGainAsChaos", "BASE", 150, src, ModFlag.Attack, 0, { type = "MultiplierThreshold", var = "EnduranceCharge", threshold = 1 })
			end
		elseif title == "headhunter" then
			-- post/683: +10-20 Strength & +10-20 Dexterity (previously +20-40)
			for i, m in ipairs(baseList) do
				if m and (m.name == "Str" or m.name == "Dex") and m.type == "BASE" and type(m.value) == "number" and m.value > 20 then
					local c = copyTable(m, true)
					c.value = 20
					baseList[i] = c
				end
			end
		elseif title == "reverie" then
			-- post/683: 60-70% less Life Flask Recovery (previously 40-60%)
			for i, m in ipairs(baseList) do
				if m and m.name == "FlaskLifeRecovery" and m.type == "MORE" and type(m.value) == "number" and m.value < 0 and m.value > -60 then
					local c = copyTable(m, true)
					c.value = -60
					baseList[i] = c
				end
			end
		end
	end

	-- Hook Item:BuildModListForSlotNum for:
	--   1. 50% Item Quality Cap (post/683) — clamps item quality > 50 down to 50 when overlay ON; restores unclamped OFF
	--   2. Rune of Liberation (+1 Charm Slot when socketed in Weapon, replacing 0.5.5 Rune of Acrobatics flask charges)
	--   3. Deterministic 1.0 Reworked Meta Uniques overrides (post/683 exact values)
	do
		local origBuildForSlot = common.classes.Item.BuildModListForSlotNum
		if type(origBuildForSlot) == "function" then
			function common.classes.Item:BuildModListForSlotNum(baseList, slotNum)
				local overlayOn = isPatch10OverlayActive(ctx.build)
				local origQuality = self.quality
				local origCraftedQuality = self.craftedQuality
				local didClampQuality = false
				if overlayOn then
					-- 1. 50% Item Quality Cap (applies to on-item quality; external skill quality bonuses are unaffected)
					if self.quality ~= nil then
						local baseQ = self._p10BaseQuality
						if baseQ == nil then
							baseQ = self.quality - (self.craftedQuality or 0)
							self._p10BaseQuality = baseQ
						end
						local craftedQ = 0
						if type(baseList) == "table" then
							for _, m in ipairs(baseList) do
								if m and m.name == "Quality" and m.type == "BASE" and m.flags == 0 and m.keywordFlags == 0
									and (not m[1] or m[1].type == "InSlot") and type(m.value) == "number" then
									craftedQ = craftedQ + m.value
								end
							end
						end
						local unclampedQ = baseQ + craftedQ
						if unclampedQ > 50 then
							self.quality = 50
							self.craftedQuality = craftedQ
							didClampQuality = true
							self._p10QualityClamped = {
								original = unclampedQ,
								clamped = 50,
							}
						else
							self.quality = baseQ
							self.craftedQuality = nil
							self._p10QualityClamped = nil
						end
					else
						self._p10QualityClamped = nil
					end

					-- 2. Rune of Liberation (renamed from Rune of Acrobatics): +1 Charm Slot when socketed in Weapon
					local isWeaponLike = self.base and (
						self.base.weapon
						or (self.base.tags and (self.base.tags.wand or self.base.tags.staff or self.base.tags.sceptre))
					)
					if isWeaponLike and (self._p10HasRuneOfLiberation or itemHasRune(self, "Rune of Liberation") or itemHasRune(self, "Rune of Acrobatics")) then
						for i = #baseList, 1, -1 do
							local m = baseList[i]
							if m and m.name == "FlaskChargesGained" and m.type == "BASE" and m.value == 0.2 then
								table.remove(baseList, i)
							end
						end
						local alreadyCharm = false
						for _, m in ipairs(baseList) do
							if m and m.name == "CharmLimit" and m.type == "BASE" and m.source == "Rune of Liberation (1.0)" then
								alreadyCharm = true
								break
							end
						end
						if not alreadyCharm then
							baseList:NewMod("CharmLimit", "BASE", 1, "Rune of Liberation (1.0)")
						end
					end

					-- 3. Deterministic 1.0 Reworked Meta Unique overrides
					patchUniqueBaseList10(self, baseList)
				else
					self._p10QualityClamped = nil
					if self._p10BaseQuality ~= nil then
						self.quality = self._p10BaseQuality
						self.craftedQuality = nil
					end
				end

				local ok, res = pcall(origBuildForSlot, self, baseList, slotNum)
				if didClampQuality then
					-- Always restore raw unclamped quality so Item:BuildRaw() / XML export / OFF toggle never lose original quality!
					self.quality = origQuality
					self.craftedQuality = origCraftedQuality
				elseif not ok then
					self.quality = origQuality
					self.craftedQuality = origCraftedQuality
				end
				if not ok then
					error(res, 0)
				end
				return res
			end
		end
	end

	-- Hook Item:BuildModList for:
	--   1. Runeseeker's Call: 100% increased Effect of Socketed Runes (was 200%, post/683)
	--   2. Base quality restoration before slot rebuild so toggling ON/OFF is exact
	--   3. Targe (str_dex_shield) implicit Raise Shield -> Parry (ParryPlayer)
	--   4. Ancient Potent Liquid Melancholy: Very Large (4) -> Large (3) + -25% Small Passives in Radius
	do
		local prevBuildModList = common.classes.Item.BuildModList
		function common.classes.Item:BuildModList(...)
			local overlayOn = isPatch10OverlayActive(ctx.build)
			if self.quality ~= nil then
				if self._p10BaseQuality == nil then
					self._p10BaseQuality = self.quality - (self.craftedQuality or 0)
				end
				self.quality = self._p10BaseQuality
				self.craftedQuality = nil
			end

			local savedModLines = nil
			if overlayOn and (self.rarity == "UNIQUE" or self.rarity == "RELIC") then
				local titleLow = normKey(self.title or self.name or "")
				if titleLow == "runeseeker's call" or titleLow:find("^runeseeker's call,") then
					savedModLines = {}
					for _, listName in ipairs({ "explicitModLines", "implicitModLines" }) do
						for _, modLine in ipairs(self[listName] or {}) do
							if type(modLine.modList) == "table" then
								local replaced = nil
								for idx, m in ipairs(modLine.modList) do
									if m and m.name == "SocketedRuneEffect" and m.type == "INC" and type(m.value) == "number" and m.value > 100 then
										if not replaced then
											replaced = copyTable(modLine.modList, true)
										end
										replaced[idx].value = 100
									end
								end
								if replaced then
									savedModLines[modLine] = modLine.modList
									modLine.modList = replaced
								end
							end
						end
					end
				end
			end

			local ok, err = pcall(prevBuildModList, self, ...)
			if savedModLines then
				for modLine, origList in pairs(savedModLines) do
					modLine.modList = origList
				end
			end
			if not ok then
				error(err, 0)
			end
			if not overlayOn then
				return
			end

			-- Targe Parry skill grant
			if self.base and self.base.tags and self.base.tags.str_dex_shield == true and type(self.grantedSkills) == "table" then
				for _, granted in ipairs(self.grantedSkills) do
					if granted.skillId == "ShieldBlockPlayer" then
						granted.skillId = "ParryPlayer"
						if granted.noReservation == nil then
							granted.noReservation = true
						end
					end
				end
			end

			-- Ancient Potent Liquid Melancholy downgrade (Very Large -> Large + -25% small passives)
			if self.type == "Jewel" and self.jewelData and self.jewelData.timeLostJewelRadiusOverride == 4 then
				self.jewelData.timeLostJewelRadiusOverride = 3
				self.jewelRadiusIndex = 3
				self.jewelData.funcList = self.jewelData.funcList or {}
				local alreadyHas = false
				for _, f in ipairs(self.jewelData.funcList) do
					if f.func == melancholy10SmallPassivePenalty then
						alreadyHas = true
						break
					end
				end
				if not alreadyHas then
					table.insert(self.jewelData.funcList, {
						type = "Other",
						func = melancholy10SmallPassivePenalty,
					})
				end
			end
		end
	end

	-- Helper: scale a single mod (scalar BASE/INC/MORE or LIST with keyOfScaledMod / nested mod)
	-- by `factor`, returning a fresh copy without mutating upstream Item modLists.
	local function scaleModByFactor10(m, factor, tagKey)
		if type(m) ~= "table" or (tagKey and m[tagKey]) then
			return m, false
		end
		for _, tag in ipairs(m) do
			if type(tag) == "table" and tag.unscalable then
				return m, false
			end
		end
		if (m.type == "BASE" or m.type == "INC" or m.type == "MORE") and type(m.value) == "number" then
			local cloned = copyTable(m, true)
			cloned.value = cloned.value * factor
			if tagKey then
				cloned[tagKey] = true
			end
			return cloned, true
		elseif type(m.value) == "table" then
			if type(m.value.mod) == "table" and type(m.value.mod.value) == "number" then
				local cloned = copyTable(m, true)
				cloned.value.mod.value = cloned.value.mod.value * factor
				if tagKey then
					cloned[tagKey] = true
				end
				return cloned, true
			elseif m.value.keyOfScaledMod and type(m.value[m.value.keyOfScaledMod]) == "number" then
				local cloned = copyTable(m, true)
				local rawVal = cloned.value[cloned.value.keyOfScaledMod]
				if cloned.value.key == "level" then
					cloned.value[cloned.value.keyOfScaledMod] = math.floor(rawVal * factor)
				else
					cloned.value[cloned.value.keyOfScaledMod] = rawVal * factor
				end
				if tagKey then
					cloned[tagKey] = true
				end
				return cloned, true
			end
		end
		return m, false
	end

	local function cloneAndScaleModList10(srcList, factor, tagKey)
		if type(srcList) ~= "table" then
			return srcList
		end
		local out = {}
		for i, m in ipairs(srcList) do
			local scaled = scaleModByFactor10(m, factor, tagKey)
			out[i] = scaled
		end
		return out
	end

	-- Hook Item:GetActiveModListForSlotNum to:
	--   1. Strip Fox Idol's self-bonded modifier on Body Armour (1.0)
	--   2. Apply 50% halving to Equipped Wand (including socketed Augments & +Levels) under Arcane Archery
	--   3. Apply 50% halving to Equipped Focus (including socketed Augments) when Instruments of Power
	--      is supplied via customMods (outside tree nodesModsList)
	do
		local origGetActive = common.classes.Item.GetActiveModListForSlotNum
		if type(origGetActive) == "function" then
			function common.classes.Item:GetActiveModListForSlotNum(slotNum, canUseBonded)
				local overlayOn = isPatch10OverlayActive(ctx.build)
				local stripFox = (overlayOn or hasNative10Data)
					and self.type == "Body Armour"
					and not canUseBonded
					and self.socketedIdolsUseBondedModifiers
					and itemHasRune(self, "Fox Idol")
				local wantedStateKey = (canUseBonded and "all" or self.socketedIdolsUseBondedModifiers and "idol" or "none")
					.. (stripFox and ":p10_nofox" or "")
				if self._p10BondedCacheKey ~= wantedStateKey then
					self.activeBondedState = nil
					self._p10BondedCacheKey = wantedStateKey
				end
				local res
				if not stripFox then
					res = origGetActive(self, slotNum, canUseBonded)
				else
					local savedLists = {}
					for idx, modLine in ipairs(self.runeModLines or {}) do
						if isFoxIdolSelfBondedLine(modLine) and modLine.bondedModList then
							savedLists[idx] = modLine.bondedModList
							modLine.bondedModList = nil
						end
					end
					local ok, r = pcall(origGetActive, self, slotNum, canUseBonded)
					for idx, origList in pairs(savedLists) do
						self.runeModLines[idx].bondedModList = origList
					end
					if not ok then
						error(r, 0)
					end
					res = r
				end
				if overlayOn and type(res) == "table" and self.base then
					if ctx._p10InitEnvArcaneArchery and not upstreamHandlesArcaneArcheryWand and self.base.type == "Wand" then
						return cloneAndScaleModList10(res, 0.5, "_p10ArcaneArcheryScaled")
					end
					if ctx._p10InitEnvFocusCustomFactor and self.base.type == "Focus" then
						return cloneAndScaleModList10(res, ctx._p10InitEnvFocusCustomFactor, "_p10FocusScaled")
					end
				end
				return res
			end
		end
	end

	-- Scoped data.misc & inevitableCritDamageBonusPerReroll swap with nesting depth guard (zero leak on error or OFF mode).
	local miscDepth = 0
	local function pushAilmentConstants(active)
		if not active or not data or not data.misc then
			return false
		end
		if miscDepth == 0 then
			data.misc.PoisonDurationBase = OVERLAY_1_0_AILMENT_CONSTANTS.PoisonDurationBase
			data.misc.BleedPercentBase = OVERLAY_1_0_AILMENT_CONSTANTS.BleedPercentBase
			data.misc.BleedDurationBase = OVERLAY_1_0_AILMENT_CONSTANTS.BleedDurationBase
			data.misc.IgniteDurationBase = OVERLAY_1_0_AILMENT_CONSTANTS.IgniteDurationBase
			if ORIG_INEVITABLE_CRIT_PER_REROLL ~= nil and ORIG_INEVITABLE_CRIT_PER_REROLL ~= -50 then
				data.inevitableCritDamageBonusPerReroll = -50
			end
		end
		miscDepth = miscDepth + 1
		return true
	end

	local function popAilmentConstants(pushed)
		if not pushed or not data or not data.misc then
			return
		end
		miscDepth = math.max(0, miscDepth - 1)
		if miscDepth == 0 then
			data.misc.PoisonDurationBase = ORIG_AILMENT_CONSTANTS.PoisonDurationBase
			data.misc.BleedPercentBase = ORIG_AILMENT_CONSTANTS.BleedPercentBase
			data.misc.BleedDurationBase = ORIG_AILMENT_CONSTANTS.BleedDurationBase
			data.misc.IgniteDurationBase = ORIG_AILMENT_CONSTANTS.IgniteDurationBase
			if ORIG_INEVITABLE_CRIT_PER_REROLL ~= nil then
				data.inevitableCritDamageBonusPerReroll = ORIG_INEVITABLE_CRIT_PER_REROLL
			end
		end
	end

	-- Helper: read custom mods from the active calculation env first (works during load_build_xml before ctx.build updates).
	local function getEnvCustomModsText(env)
		local parts = {}
		local cfgIn = env and env.configInput
		if type(cfgIn) == "table" and type(cfgIn.customMods) == "string" and cfgIn.customMods ~= "" then
			parts[#parts + 1] = cfgIn.customMods
		end
		local b = env and env.build
		local ct = b and b.configTab
		local activeSet = ct and ct.configSets and ct.configSets[ct.activeConfigSetId]
		if activeSet and type(activeSet.customModsList) == "table" then
			for _, block in ipairs(activeSet.customModsList) do
				if block.enabled ~= false and type(block.text) == "string" and block.text ~= "" then
					parts[#parts + 1] = block.text
				end
			end
		end
		if #parts == 0 and ct and ct.input and type(ct.input.customMods) == "string" and ct.input.customMods ~= "" then
			parts[#parts + 1] = ct.input.customMods
		end
		if #parts == 0 and ctx.getActiveCustomModsText then
			local txt = tostring(ctx.getActiveCustomModsText() or "")
			if txt ~= "" then
				parts[#parts + 1] = txt
			end
		end
		return table.concat(parts, "\n")
	end

	-- Generic Keystone detector (allocated node, ModDB flag, or customMods text line).
	local function hasKeystone10(env, nodeNameLow, flagName, customPatterns)
		local playerDB = (env.player and env.player.modDB) or env.modDB
		if flagName and playerDB and type(playerDB.Flag) == "function" and playerDB:Flag(nil, flagName) then
			return true
		end
		local allocNames = env._p10AllocNodeNamesLow
		if allocNames == nil then
			allocNames = {}
			for _, node in pairs(env.allocNodes or {}) do
				if type(node) == "table" and type(node.dn) == "string"
					and (node.type ~= "Normal" or node.ascendancyName ~= nil) then
					allocNames[node.dn:lower()] = true
				end
			end
			env._p10AllocNodeNamesLow = allocNames
		end
		if allocNames[nodeNameLow] then
			return true
		end
		local customLow = env._p10CustomLow
		if customLow == nil then
			customLow = getEnvCustomModsText(env):lower()
			env._p10CustomLow = customLow
		end
		if customLow ~= "" then
			if customLow:find(nodeNameLow, 1, true) then
				return true
			end
			for _, pat in ipairs(customPatterns or {}) do
				if customLow:find(pat, 1, true) then
					return true
				end
			end
		end
		return false
	end

	-- Helper: detect Withering Disintegration (allocated node, ModDB flag, or Custom Mod line)
	local function hasWitheringDisintegration(env)
		return hasKeystone10(env, "withering disintegration", "WitheringDisintegration", {
			"withered you inflict also increased chaos hit damage taken",
			"withered you inflict also increases chaos hit damage taken",
		})
	end

	-- Helper: detect Blackflame ring equipped
	local function hasBlackflameEquipped(env)
		local itemList = env.player and env.player.itemList
		if type(itemList) ~= "table" then
			return false
		end
		for _, item in pairs(itemList) do
			if type(item) == "table" then
				local title = tostring(item.title or item.name or ""):lower()
				if title == "blackflame" or title:find("^blackflame,") then
					return true
				end
				local rawLow = tostring(item.raw or ""):lower()
				if rawLow:find("withered you inflict also increases fire", 1, true) then
					return true
				end
			end
		end
		return false
	end

	-- Helper: detect Pragmatism body armour ("Charms cannot be used" in 1.0)
	local function hasPragmatismEquipped(env)
		local body = env.player and env.player.itemList and env.player.itemList["Body Armour"]
		if type(body) ~= "table" then
			return false
		end
		local title = tostring(body.title or body.name or ""):lower()
		if title == "pragmatism" or title:find("^pragmatism,") then
			return true
		end
		local rawLow = tostring(body.raw or ""):lower()
		return rawLow:find("charms cannot be used", 1, true) ~= nil
	end

	-- Helper: remove matching mods from a ModStore's single stat bucket (walking `.parent` chain, e.g. cachedEnemyDB).
	local function extractModsByPredicate(store, statName, pred)
		local removed = {}
		local cur = store
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if type(cur.mods) == "table" then
				local bucket = cur.mods[statName]
				if type(bucket) == "table" then
					for i = #bucket, 1, -1 do
						local m = bucket[i]
						if pred(m) then
							removed[#removed + 1] = { mod = m, store = cur }
							table.remove(bucket, i)
						end
					end
				end
			end
			cur = cur.parent
		end
		return removed
	end

	-- Helper: remove all mods matching a predicate across ALL stat buckets of a ModStore (walking `.parent` chain).
	local function removeAllModsMatching(store, pred)
		local cur = store
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if type(cur.mods) == "table" then
				for _, bucket in pairs(cur.mods) do
					if type(bucket) == "table" then
						for i = #bucket, 1, -1 do
							if pred(bucket[i]) then
								table.remove(bucket, i)
							end
						end
					end
				end
			end
			cur = cur.parent
		end
	end

	-- Helper: mirror upstream CalcPerform.lua mergeBuff / calcCharmMods for Charm slots 4..6.
	local function mergeBuffList(src, destTable, destKey)
		if not destTable[destKey] then
			destTable[destKey] = new("ModList"):ModList()
		end
		local dest = destTable[destKey]
		for _, mod in ipairs(src) do
			local match = false
			if mod.type ~= "LIST" then
				for index, destMod in ipairs(dest) do
					if modLib.compareModParams(mod, destMod) then
						if type(destMod.value) == "number" and mod.value > destMod.value then
							dest[index] = mod
						end
						match = true
						break
					end
				end
			end
			if not match then
				table.insert(dest, mod)
			end
		end
	end

	local function applyCharms10(env)
		if env._p10CharmsApplied then
			return
		end
		env._p10CharmsApplied = true
		local modDB = env.player and env.player.modDB
		local output = env.player and env.player.output
		if not modDB or not output then
			return
		end

		local rawLimit = modDB:Override(nil, "CharmLimit") or modDB:Sum("BASE", nil, "CharmLimit") or 0
		local charmLimit = math.max(0, math.min(math.floor(rawLimit), 6))
		output.CharmLimit = charmLimit

		local pragmatism = hasPragmatismEquipped(env) or modDB:Flag(nil, "CharmsCannotBeUsed10")
		if pragmatism then
			local activeCharmSources = {}
			for item in pairs(env.charms or {}) do
				if item and item.modSource then
					activeCharmSources[item.modSource] = true
				end
				if item and item.baseName and modDB.conditions then
					modDB.conditions["Using" .. item.baseName:gsub("%s+", "")] = nil
				end
			end
			if modDB.conditions then
				modDB.conditions["UsingCharm"] = nil
			end
			if next(activeCharmSources) ~= nil then
				removeAllModsMatching(modDB, function(m)
					return m and m.source ~= nil and activeCharmSources[m.source] == true
				end)
			end
			local equippedCharmCount = 0
			local itemsTab = env.build and env.build.itemsTab
			if itemsTab and itemsTab.slots then
				for n = 1, 6 do
					local sCtrl = itemsTab.slots["Charm " .. tostring(n)]
					if sCtrl and (sCtrl.selItemId or 0) ~= 0 then
						equippedCharmCount = equippedCharmCount + 1
					end
				end
			end
			output.EmptyCharms = math.max(0, charmLimit - equippedCharmCount)
			output.PragmatismActive = true
			return
		end

		if not env.mode_combat or not env.charms then
			return
		end

		local slotIndex = env.itemSlotIndex or {}
		local orderedCharms = {}
		for item in pairs(env.charms) do
			orderedCharms[#orderedCharms + 1] = item
		end
		table.sort(orderedCharms, function(a, b)
			local posA = slotIndex[a] or 0
			local posB = slotIndex[b] or 0
			if posA ~= posB then
				return posA < posB
			end
			return (a.id or 0) < (b.id or 0)
		end)

		local upstreamMerged = math.min(#orderedCharms, math.min(charmLimit, 3))
		local totalMerged = math.min(#orderedCharms, charmLimit)
		output.EmptyCharms = math.max(0, charmLimit - totalMerged)

		if totalMerged <= upstreamMerged then
			return
		end

		local effectInc = modDB:Sum("INC", { actor = "player" }, "CharmEffect")
		local effectIncMagic = modDB:Sum("INC", { actor = "player" }, "MagicCharmEffect")
		local charmBuffs = {}
		local charmConditions = {}

		for idx = upstreamMerged + 1, totalMerged do
			local item = orderedCharms[idx]
			if item then
				local charmEffectInc = effectInc + ((item.charmData and item.charmData.effectInc) or 0)
				if item.rarity == "MAGIC" then
					charmEffectInc = charmEffectInc + effectIncMagic
				end
				local effectMod = 1 + charmEffectInc / 100
				charmConditions["UsingCharm"] = true
				if item.baseName then
					charmConditions["Using" .. item.baseName:gsub("%s+", "")] = true
				end
				if item.buffModList and item.buffModList[1] then
					local srcList = new("ModList"):ModList()
					srcList:ScaleAddList(item.buffModList, effectMod)
					mergeBuffList(srcList, charmBuffs, item.baseName or ("Charm" .. tostring(idx)))
				end
				if item.modList and item.modList[1] then
					local srcList = new("ModList"):ModList()
					srcList:ScaleAddList(item.modList, effectMod)
					local key
					if item.rarity == "UNIQUE" or item.rarity == "RELIC" then
						key = item.title or item.name or ("Charm" .. tostring(idx))
					else
						local parts = {}
						for _, m in ipairs(item.modList) do
							parts[#parts + 1] = modLib.formatModParams(m)
						end
						key = table.concat(parts, "&") .. "&"
					end
					mergeBuffList(srcList, charmBuffs, key)
				end
			end
		end

		for condName, status in pairs(charmConditions) do
			modDB.conditions[condName] = status
		end
		for _, buffModList in pairs(charmBuffs) do
			modDB:AddList(buffModList)
		end
	end

	-- Reworked & 6 New Keystones + Radiant Grief Light Radius -> Ignite Magnitude (exact post/683 numbers).
	local function hasForcedOutcome(env)
		local spec = env and env.spec
		if type(spec) == "table" and type(spec.allocNodes) == "table" then
			if spec.allocNodes[55135] then
				return true
			end
			for _, nd in pairs(spec.allocNodes) do
				if type(nd) == "table" and normKey(nd.dn or nd.name) == "forced outcome" then
					return true
				end
			end
		end
		return false
	end

	local function applyKeystones10(env)
		if env._p10KeystonesApplied then
			return
		end
		env._p10KeystonesApplied = true

		local playerDB = env.player and env.player.modDB
		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		local output = env.player and env.player.output
		if not playerDB or not output then
			return
		end

		-- 1. Reworked Pain Attunement (post/683):
		--    Strip obsolete 0.5.5 Full-Life -30% CritMult & Low-Life +30% CritMult.
		--    Apply 1.0: "Deal 20% more Damage for 8 seconds when you are Hit by an Enemy when on Low Life"
		--    and "Hits against you have 50% more Critical Damage Bonus".
		if hasKeystone10(env, "pain attunement", "PainAttunement10", {
			"deal 20% more damage for 8 seconds when you are hit by an enemy when on low life",
		}) then
			removeAllModsMatching(playerDB, function(m)
				if not m then return false end
				if m.source == "Tree:55048" then
					return true
				end
				if m.name == "CritMultiplier" and m.type == "MORE" and (m.value == -30 or m.value == 30) then
					for _, tag in ipairs(m) do
						if type(tag) == "table" and tag.type == "Condition" and (tag.var == "FullLife" or tag.var == "LowLife") then
							return true
						end
					end
				end
				return false
			end)
			playerDB:NewMod("Damage", "MORE", 20, "Pain Attunement (1.0)", { type = "Condition", var = "LowLife" })
			if enemyDB then
				local alreadyEnemyCrit = false
				local bucket = enemyDB.mods and enemyDB.mods["CritMultiplier"]
				for _, m in ipairs(bucket or {}) do
					if m and m.source == "Pain Attunement (1.0)" then
						alreadyEnemyCrit = true
						break
					end
				end
				if not alreadyEnemyCrit then
					local existingInc = enemyDB:Sum("INC", { flags = ModFlag.Hit }, "CritMultiplier")
					enemyDB:NewMod("CritMultiplier", "INC", 50 + 0.5 * existingInc, "Pain Attunement (1.0)", ModFlag.Hit)
				end
			end
			output.PainAttunement10Active = true
		elseif playerDB:Flag(nil, "PainAttunement10EnemyCrit") and enemyDB then
			local existingInc = enemyDB:Sum("INC", { flags = ModFlag.Hit }, "CritMultiplier")
			enemyDB:NewMod("CritMultiplier", "INC", 50 + 0.5 * existingInc, "Pain Attunement (1.0)", ModFlag.Hit)
		end

		-- 2. Reworked Unwavering Stance (post/683):
		--    Keep Cannot be Light Stunned (StunImmune); strip obsolete 0.5.5 CannotDodgeRoll / CannotSprint;
		--    apply "Sprint bonus is halved" (-25% MovementSpeed INC while Sprinting).
		if hasKeystone10(env, "unwavering stance", "UnwaveringStance10", {
			"sprint bonus is halved",
		}) then
			removeAllModsMatching(playerDB, function(m)
				if not m then return false end
				return m.name == "Condition:CannotDodgeRoll" or m.name == "Condition:CannotSprint"
			end)
			if playerDB.conditions then
				playerDB.conditions["CannotDodgeRoll"] = nil
				playerDB.conditions["CannotSprint"] = nil
			end
			playerDB:NewMod("StunImmune", "FLAG", true, "Unwavering Stance (1.0)")
			playerDB:NewMod("MovementSpeed", "INC", -25, "Unwavering Stance (1.0)", { type = "Condition", var = "Sprinting" })
			output.UnwaveringStance10Active = true
		end

		-- 3. Reworked Dance with Death (post/683):
		--    Strip obsolete 0.5.5 "25% more Skill Speed if your Off Hand is empty" (Tree:14226).
		if hasKeystone10(env, "dance with death", "DanceWithDeath10", {}) then
			removeAllModsMatching(playerDB, function(m)
				return m and m.source == "Tree:14226"
			end)
			output.DanceWithDeath10Active = true
		end

		-- 4. New Keystone: Embrace the Night (post/683):
		--    You have no Spirit; Base Maximum Nightguard is 100 + 10 per level.
		if hasKeystone10(env, "embrace the night", "EmbraceTheNight10", {}) then
			playerDB:NewMod("Spirit", "OVERRIDE", 0, "Embrace the Night (1.0)")
			local charLvl = (env.build and tonumber(env.build.characterLevel)) or 1
			output.NightguardMax = 100 + 10 * charLvl
			output.EmbraceTheNightActive = true
		end

		-- 5. New Keystone: Arcane Archery (verbatim GGG 1.0 tree id 55208):
		--    50% less bonuses gained from Equipped Wand (including socketed Augments & +Levels).
		--    Forward-guarded against double-halving once upstream PR #2703 merges.
		if hasKeystone10(env, "arcane archery", "ArcaneArchery10", {
			"50% less bonuses gained from equipped wand",
			"50% reduced bonuses gained from equipped wand",
			"you can equip a wand while wielding a bow",
		}) then
			local wandSources = {}
			local itemList = env.player and env.player.itemList or {}
			for _, slotName in ipairs({ "Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3" }) do
				local it = itemList[slotName]
				if type(it) == "table" and it.base and it.base.type == "Wand" and it.modSource then
					wandSources[it.modSource] = true
				end
			end
			if not upstreamHandlesArcaneArcheryWand and next(wandSources) ~= nil then
				local cur = playerDB
				local visited = {}
				while cur and not visited[cur] do
					visited[cur] = true
					if type(cur.mods) == "table" then
						for _, bucket in pairs(cur.mods) do
							if type(bucket) == "table" then
								for i, m in ipairs(bucket) do
									if m and wandSources[m.source] and not m._p10ArcaneArcheryScaled then
										local scaled, changed = scaleModByFactor10(m, 0.5, "_p10ArcaneArcheryScaled")
										if changed then
											bucket[i] = scaled
										end
									end
								end
							end
						end
					end
					cur = cur.parent
				end
			end
			output.ArcaneArcheryActive = true
		end

		-- 6. New Keystone: Indomitable Will (post/683 & GGG 1.0 tree id 16498):
		--    Modifiers which add a percentage of maximum Energy Shield to your Stun or Ailment Threshold
		--    add a percentage of maximum Mana to your Stun or Ailment Threshold instead.
		if hasKeystone10(env, "indomitable will", "IndomitableWill10", {
			"energy shield to your stun or ailment threshold",
		}) then
			-- (a) Rewrite PercentStat EnergyShield -> Mana on StunThreshold / AilmentThreshold / FreezeThreshold mods
			local cur = playerDB
			local visited = {}
			while cur and not visited[cur] do
				visited[cur] = true
				if type(cur.mods) == "table" then
					for _, statName in ipairs({ "StunThreshold", "AilmentThreshold", "FreezeThreshold" }) do
						local bucket = cur.mods[statName]
						if type(bucket) == "table" then
							for i, m in ipairs(bucket) do
								if type(m) == "table" then
									local needsRewrite = false
									for _, tag in ipairs(m) do
										if type(tag) == "table" and tag.type == "PercentStat" and tag.stat == "EnergyShield" then
											needsRewrite = true
											break
										end
									end
									if needsRewrite then
										local cloned = copyTable(m)
										for _, tag in ipairs(cloned) do
											if type(tag) == "table" and tag.type == "PercentStat" and tag.stat == "EnergyShield" then
												tag.stat = "Mana"
											end
										end
										bucket[i] = cloned
									end
								end
							end
						end
					end
				end
				cur = cur.parent
			end
			-- (b) Convert legacy AddESToStunThreshold / ESToStunThresholdPercent (CalcDefence.lua:2763-2767)
			if playerDB:Flag(nil, "AddESToStunThreshold") then
				local esPct = playerDB:Sum("BASE", nil, "ESToStunThresholdPercent")
				removeAllModsMatching(playerDB, function(m)
					return m and (m.name == "AddESToStunThreshold" or m.name == "ESToStunThresholdPercent")
				end)
				if esPct > 0 then
					playerDB:NewMod("StunThreshold", "BASE", 1, "Indomitable Will (1.0)", { type = "PercentStat", stat = "Mana", percent = esPct })
				end
			end
			output.IndomitableWillActive = true
		end

		-- 7. New Keystones: Emergency Aid & Trarthan Ingenuity (clean customMods/audit flags)
		if hasKeystone10(env, "emergency aid", "EmergencyAid10", {
			"your companions use your life flasks when reaching low life",
		}) then
			output.EmergencyAidActive = true
		end
		if hasKeystone10(env, "trarthan ingenuity", "TrarthanIngenuity10", {
			"grenade skills with any main hand martial weapon",
		}) then
			output.TrarthanIngenuityActive = true
		end

		-- 8. Radiant Grief 1.0: Increases and Reductions to Light Radius also apply to Ignite Magnitude
		if playerDB:Flag(nil, "LightRadiusAppliesToIgniteMagnitude10") then
			local lightInc = playerDB:Sum("INC", nil, "LightRadius")
			if lightInc ~= 0 then
				playerDB:NewMod("AilmentMagnitude", "INC", lightInc, "Radiant Grief (1.0)", 0, KeywordFlag.Ignite)
			end
		end
	end

	local function applyWithered10(env)
		if env._p10WitheredApplied then
			return
		end
		env._p10WitheredApplied = true

		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		local playerDB = env.player and env.player.modDB
		local hasWD = hasWitheringDisintegration(env)
		local hasBF = hasBlackflameEquipped(env)

		if enemyDB then
			local removedEnemy = extractModsByPredicate(enemyDB, "ChaosDamageTaken", function(m)
				return m and m.source == "Withered" and m.type == "INC"
			end)
			local stackTag = { type = "Multiplier", var = "WitheredStack", limit = 10 }
			if #removedEnemy > 0 then
				for _, entry in ipairs(removedEnemy) do
					local m = entry.mod
					local targetDB = entry.store or enemyDB
					local effect = m.value
					targetDB:NewMod("DamageTakenOverTime", "INC", effect, "Withered", stackTag)
					if hasWD then
						targetDB:NewMod("ChaosDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
					end
					if hasBF then
						targetDB:NewMod("FireDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
					end
				end
			elseif hasWD or hasBF then
				-- Upstream PoB2 (2026-12+) already puts Withered on DamageTakenOverTime directly;
				-- mirror its Withered effect onto Chaos Hit (Withering Disintegration) / Fire Hit (Blackflame).
				local cur = enemyDB
				local visited = {}
				local effects = {}
				while cur and not visited[cur] do
					visited[cur] = true
					local bucket = cur.mods and cur.mods["DamageTakenOverTime"]
					if type(bucket) == "table" then
						for _, m in ipairs(bucket) do
							if m and m.source == "Withered" and m.type == "INC" and type(m.value) == "number" then
								effects[#effects + 1] = m.value
							end
						end
					end
					cur = cur.parent
				end
				if #effects == 0 and enemyDB:Sum("BASE", nil, "Multiplier:WitheredStack") > 0 then
					effects[1] = 5
				end
				for _, effect in ipairs(effects) do
					if hasWD and not upstreamHandlesWitheringDisintegration then
						enemyDB:NewMod("ChaosDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
					end
					if hasBF then
						enemyDB:NewMod("FireDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
					end
				end
			end
			if hasWD and not upstreamHandlesWitheringDisintegration then
				if playerDB then
					playerDB:NewMod("Damage", "MORE", -100, "Withering Disintegration", ModFlag.Dot)
				end
				enemyDB:NewMod("DamageTakenOverTime", "MORE", -100, "Withering Disintegration")
			end
		end

		if playerDB then
			local removedSelf = extractModsByPredicate(playerDB, "ChaosDamageTaken", function(m)
				return m and m.source == "Withered" and m.type == "INC"
			end)
			for _, entry in ipairs(removedSelf) do
				local m = entry.mod
				local targetDB = entry.store or playerDB
				targetDB:NewMod("DamageTakenOverTime", "INC", m.value, "Withered", { type = "Multiplier", var = "WitheredStack", limit = 10 })
			end
		end
	end

	local function applyExposure10(env)
		if env._p10ExposureApplied then
			return
		end
		env._p10ExposureApplied = true
		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		if not enemyDB then
			return
		end
		local cur = enemyDB
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if type(cur.mods) == "table" then
				for _, element in ipairs({ "Fire", "Cold", "Lightning" }) do
					local bucket = cur.mods[element .. "Exposure"]
					if type(bucket) == "table" then
						for i, m in ipairs(bucket) do
							if m and m.type == "BASE" and m.value == 20 then
								local cloned = copyTable(m, true)
								cloned.value = 30
								bucket[i] = cloned
							end
						end
					end
				end
			end
			cur = cur.parent
		end
	end

	local function isUpstreamCritWeaknessAlready10()
		local meta = ctx.configMetaByVar and ctx.configMetaByVar["enemyCriticalWeaknessStacks"]
		if type(meta) ~= "table" then
			return false
		end
		if meta.defaultPlaceholderState == 10 then
			return true
		end
		if type(meta.tooltip) == "string" and meta.tooltip:lower():find("total critical hit chance", 1, true) then
			return true
		end
		return false
	end

	local function prepareCritWeakness10(env)
		if env._p10CritWeaknessPrepared then
			return
		end
		env._p10CritWeaknessPrepared = true
		env._p10CritWeaknessFlat = 0

		-- Self-retire when upstream PoB2 already implements 1.0 flat +1%/stack (cap 10) SelfCritChance.
		if isUpstreamCritWeaknessAlready10() then
			return
		end

		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		if not enemyDB then
			return
		end
		local inheritedFlat = nil
		local cur = enemyDB
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if cur._p10CritWeaknessFlat ~= nil then
				inheritedFlat = cur._p10CritWeaknessFlat
				break
			end
			cur = cur.parent
		end
		local removed = extractModsByPredicate(enemyDB, "SelfCritChance", function(m)
			return m and m.source == "Critical Weakness" and m.type == "BASE"
		end)
		if #removed == 0 then
			if inheritedFlat ~= nil then
				env._p10CritWeaknessFlat = inheritedFlat
			end
			return
		end
		local cfgInput = env.configInput or {}
		local rawStacks = cfgInput.enemyCriticalWeaknessStacks
		local stacks
		if rawStacks == nil then
			stacks = 10
		else
			stacks = tonumber(rawStacks) or 0
		end
		stacks = math.min(math.max(stacks, 0), 10)
		local cwFlat = stacks * 1.0
		env._p10CritWeaknessFlat = cwFlat
		if enemyDB.parent then
			enemyDB.parent._p10CritWeaknessFlat = cwFlat
		end
	end

	-- Compute the active skill's exact crit scaling factor `(1 + inc/100) * more` matching CalcOffence.lua:3882-3883.
	local function computeCritScaleForSkill(env, activeSkill)
		if not activeSkill or not activeSkill.skillModList then
			return 1.0
		end
		local skillModList = activeSkill.skillModList
		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		local baseCfg = activeSkill.skillCfg or {}
		local cfg = baseCfg
		local sf = activeSkill.skillFlags or {}
		if sf.weapon1Attack and not sf.weapon2Attack then
			cfg = copyTable(baseCfg, true)
			cfg.slotName = "Weapon 1"
		elseif sf.weapon2Attack and not sf.weapon1Attack then
			cfg = copyTable(baseCfg, true)
			cfg.slotName = "Weapon 2"
		end
		local inc = skillModList:Sum("INC", cfg, "CritChance")
			+ (env.mode_effective and enemyDB and enemyDB:Sum("INC", nil, "SelfCritChance") or 0)
		local more = skillModList:More(cfg, "CritChance")
		return (1 + inc / 100) * more
	end

	local function stripSocketBoundTattoos10(env, build)
		local itemsTab = build and build.itemsTab
		if not itemsTab or type(itemsTab.runeSlots) ~= "table" then
			return
		end
		local rejected = {}
		for slotName, slot in pairs(itemsTab.runeSlots) do
			if slot and type(slot.GetSelValue) == "function" then
				local okR, rune = pcall(slot.GetSelValue, slot)
				if okR and type(rune) == "table" and is10SocketBoundRune(rune.name) then
					rejected[#rejected + 1] = slotName .. ": " .. tostring(rune.name)
					local targetSource = "Rune:" .. tostring(rune.name)
					removeAllModsMatching(env.itemModDB, function(m)
						return m and m.source == targetSource
					end)
					removeAllModsMatching(env.modDB, function(m)
						return m and m.source == targetSource
					end)
				end
			end
		end
		if #rejected > 0 then
			env.itemWarnings = env.itemWarnings or {}
			env.itemWarnings.socketBoundTattooWarning = rejected
		end
		env._p10HasSocketBoundTattoo = (#rejected > 0)
	end

	-- Surface 50% quality cap warnings on env.itemWarnings when any equipped item exceeds 50% quality.
	local function collectQualityCapWarnings10(env, build)
		local itemsTab = build and build.itemsTab
		if not itemsTab or type(itemsTab.orderedSlots) ~= "table" then
			return
		end
		local clamped = {}
		for _, slot in ipairs(itemsTab.orderedSlots) do
			if slot and (slot.selItemId or 0) ~= 0 then
				local item = itemsTab.items and itemsTab.items[slot.selItemId]
				if item and type(item._p10QualityClamped) == "table" then
					clamped[#clamped + 1] = tostring(slot.slotName) .. ": " .. tostring(item.name or item.baseName or "Item")
						.. " (" .. tostring(item._p10QualityClamped.original) .. "% -> 50%)"
				end
			end
		end
		if #clamped > 0 then
			env.itemWarnings = env.itemWarnings or {}
			env.itemWarnings.qualityCap50Warning = clamped
		end
	end

	-- Radius jewel coordinate helper for 1.0 (-30% radius = 0.70x linear, 0.49x squared) without mutating TreeData.
	local overlayRadiusNodesCache = setmetatable({}, { __mode = "k" })
	local function getOverlayNodesInRadius(build, sockNode, radiusIndex)
		if not sockNode or not radiusIndex then
			return {}
		end
		if not isPatch10OverlayActive(build) then
			return (sockNode.nodesInRadius and sockNode.nodesInRadius[radiusIndex]) or {}
		end
		local radInfo = data and data.jewelRadius and data.jewelRadius[radiusIndex]
		if not radInfo or not sockNode.x or not sockNode.y then
			return (sockNode.nodesInRadius and sockNode.nodesInRadius[radiusIndex]) or {}
		end
		local treeNodes = (build and build.spec and build.spec.nodes) or nil
		if type(treeNodes) ~= "table" then
			return {}
		end
		local byTree = overlayRadiusNodesCache[treeNodes]
		if byTree then
			local bySock = byTree[sockNode.id]
			if bySock and bySock[radiusIndex] then
				return bySock[radiusIndex]
			end
		end
		local distMult = (data and data.gameConstants and data.gameConstants["PassiveTreeJewelDistanceMultiplier"]) or 1
		local innerScaled = (radInfo.inner or 0) * 0.70 * distMult
		local outerScaled = (radInfo.outer or 0) * 0.70 * distMult
		local innerSq = innerScaled * innerScaled
		local outerSq = outerScaled * outerScaled
		local minX, maxX = sockNode.x - outerScaled, sockNode.x + outerScaled
		local minY, maxY = sockNode.y - outerScaled, sockNode.y + outerScaled
		-- For solid circles (inner == 0), 0.70x radius is a strict subset of sockNode.nodesInRadius[radiusIndex].
		-- For annular rings (inner > 0), 0.70x inner can include nodes closer than the original inner ring,
		-- so scan treeNodes once and memoize per (treeNodes, sockNode.id, radiusIndex).
		local candidateNodes = (innerScaled <= 0 and sockNode.nodesInRadius and type(sockNode.nodesInRadius[radiusIndex]) == "table")
			and sockNode.nodesInRadius[radiusIndex]
			or treeNodes
		local filtered = {}
		for nid, node in pairs(candidateNodes) do
			if type(nid) == "number" and type(node) == "table" and node.x and node.y and nid ~= sockNode.id
				and node.x >= minX and node.x <= maxX and node.y >= minY and node.y <= maxY then
				local isProxy = node.isProxy or (node.group and node.group.isProxy)
				if not isProxy and not node.isBlighted and not node.isMastery and not node.OnlyImage and not node.isSocket and not node.ascendancyName and node.type ~= "ClassStart" and node.type ~= "Mastery" then
					local dx = node.x - sockNode.x
					local dy = node.y - sockNode.y
					local dSq = dx * dx + dy * dy
					if dSq <= outerSq and dSq >= innerSq then
						filtered[nid] = node
					end
				end
			end
		end
		if not byTree then
			byTree = {}
			overlayRadiusNodesCache[treeNodes] = byTree
		end
		local bySock = byTree[sockNode.id]
		if not bySock then
			bySock = {}
			byTree[sockNode.id] = bySock
		end
		bySock[radiusIndex] = filtered
		return filtered
	end

	-- Filter CalcSetup env.radiusJewelList & env.extraRadiusNodeList through -30% radius in 1.0 (post/683).
	local function shrinkRadiusJewels10(env)
		if not env or not isPatch10OverlayActive(env.build) then
			return
		end
		local radList = env.radiusJewelList
		if type(radList) ~= "table" or #radList == 0 then
			return
		end
		local needsShrink = false
		for _, rad in ipairs(radList) do
			if type(rad) == "table" and not rad._p10RadiusShrunk then
				needsShrink = true
				break
			end
		end
		if not needsShrink then
			return
		end
		local specNodes = env.spec and env.spec.nodes
		if type(specNodes) ~= "table" then
			return
		end
		for _, rad in ipairs(radList) do
			if type(rad) == "table" and not rad._p10RadiusShrunk then
				local sockNode = specNodes[rad.nodeId]
				local rIdx = nil
				if sockNode and type(sockNode.nodesInRadius) == "table" and type(rad.nodes) == "table" then
					for idx, tbl in pairs(sockNode.nodesInRadius) do
						if tbl == rad.nodes then
							rIdx = idx
							break
						end
					end
				end
				if not rIdx and rad.item and rad.item.jewelRadiusIndex then
					rIdx = rad.item.jewelRadiusIndex
				end
				if sockNode and rIdx then
					rad.nodes = getOverlayNodesInRadius(env.build, sockNode, rIdx)
					if rad.jewelHash and not tostring(rad.jewelHash):find(":p10r0.7", 1, true) then
						rad.jewelHash = tostring(rad.jewelHash) .. ":p10r0.7"
					end
				end
				rad._p10RadiusShrunk = true
			end
		end
		if type(env.extraRadiusNodeList) == "table" then
			wipeTable(env.extraRadiusNodeList)
			for _, rad in ipairs(radList) do
				if type(rad) == "table" and rad.type ~= "Self" and type(rad.nodes) == "table" then
					for nodeId in pairs(rad.nodes) do
						if not (env.allocNodes and env.allocNodes[nodeId]) and specNodes[nodeId] then
							env.extraRadiusNodeList[nodeId] = specNodes[nodeId]
						end
					end
				end
			end
		end
	end

	-- Witch Hunter Sorcery Ward 1.0 barrier cap: 32,000 -> 5,000 max Elemental/Shared Aegis (post/683).
	local function applySorceryWardCap10(env)
		if env._p10SorceryWardApplied then
			return
		end
		env._p10SorceryWardApplied = true
		local playerDB = env.player and env.player.modDB
		if not playerDB then
			return
		end
		local cur = playerDB
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if type(cur.mods) == "table" then
				for _, statName in ipairs({ "ElementalAegisValue", "AegisValue" }) do
					local bucket = cur.mods[statName]
					if type(bucket) == "table" then
						for i, m in ipairs(bucket) do
							if type(m) == "table" and m.type == "MAX" then
								local isSorceryWard = false
								local srcStr = tostring(m.source or "")
								if srcStr:find("SorceryWard", 1, true) or srcStr:find("Sorcery Ward", 1, true) then
									isSorceryWard = true
								else
									for _, tag in ipairs(m) do
										if type(tag) == "table" and tag.type == "Condition" and tag.var == "SorceryWard" then
											isSorceryWard = true
											break
										end
									end
								end
								if isSorceryWard then
									local cloned = copyTable(m, true)
									local patchedPercentTag = false
									for _, tag in ipairs(cloned) do
										if type(tag) == "table" and tag.type == "PercentStat" then
											tag.limit = 5000
											tag.limitTotal = true
											patchedPercentTag = true
										end
									end
									if not patchedPercentTag and type(cloned.value) == "number" and cloned.value > 5000 then
										cloned.value = 5000
									end
									bucket[i] = cloned
								end
							end
						end
					end
				end
			end
			cur = cur.parent
		end
	end

	-- Infernalist Beidat's Gaze / Hand / Will 1.0 Life Reservation: 25% -> 33% each (post/683).
	local BEIDAT_NODE_SOURCES_1_0 = {
		["Tree:24039"] = true, -- Beidat's Hand
		["Tree:36564"] = true, -- Beidat's Gaze
		["Tree:46644"] = true, -- Beidat's Will
	}

	local function applyBeidat10(env)
		if env._p10BeidatApplied then
			return
		end
		env._p10BeidatApplied = true
		local playerDB = env.player and env.player.modDB
		if not playerDB then
			return
		end
		local hasExtraLifeReserved = false
		local scan = playerDB
		local seenScan = {}
		while scan and not seenScan[scan] do
			seenScan[scan] = true
			if type(scan.mods) == "table" and type(scan.mods["ExtraLifeReserved"]) == "table" and #scan.mods["ExtraLifeReserved"] > 0 then
				hasExtraLifeReserved = true
				break
			end
			scan = scan.parent
		end
		if not hasExtraLifeReserved then
			return
		end
		local beidatSources = {}
		for src, v in pairs(BEIDAT_NODE_SOURCES_1_0) do
			beidatSources[src] = v
		end
		for nid, node in pairs(env.allocNodes or {}) do
			if type(node) == "table" and type(node.dn) == "string" then
				local dnLow = node.dn:lower()
				if dnLow == "beidat's gaze" or dnLow == "beidat's hand" or dnLow == "beidat's will" then
					beidatSources["Tree:" .. tostring(nid)] = true
				end
			end
		end
		local cur = playerDB
		local visited = {}
		while cur and not visited[cur] do
			visited[cur] = true
			if type(cur.mods) == "table" then
				local bucket = cur.mods["ExtraLifeReserved"]
				if type(bucket) == "table" then
					for i, m in ipairs(bucket) do
						if type(m) == "table" and m.type == "BASE" and m.value == 25 and beidatSources[m.source] then
							local cloned = copyTable(m, true)
							cloned.value = 33
							bucket[i] = cloned
						end
					end
				end
			end
			cur = cur.parent
		end
	end

	-- Purity Sceptre skills 1.0 bugfix: support gems adding Spirit reservation are no longer zeroed out (post/683).
	local PURITY_SKILL_IDS_1_0 = {
		["PurityOfFirePlayer"] = true,
		["PurityOfIcePlayer"] = true,
		["PurityOfLightningPlayer"] = true,
		["ImpurityPlayer"] = true,
	}

	local function applyPuritySupportReservation10(env)
		if env._p10PuritySupportResApplied then
			return
		end
		env._p10PuritySupportResApplied = true
		local activeSkills = env.player and env.player.activeSkillList
		if type(activeSkills) ~= "table" then
			return
		end
		for _, as in ipairs(activeSkills) do
			local ge = as and as.activeEffect and as.activeEffect.grantedEffect
			if ge and PURITY_SKILL_IDS_1_0[ge.id] then
				local modSrc = ge.modSource
				local seenLists = {}
				for _, list in ipairs({ as.skillModList, as.baseSkillModList }) do
					if type(list) == "table" and not seenLists[list] then
						seenLists[list] = true
						for i = #list, 1, -1 do
							local m = list[i]
							if m and m.name == "ReservationMultiplier" and m.type == "MORE" and m.value == -100
								and (modSrc == nil or m.source == modSrc) then
								table.remove(list, i)
							end
						end
					end
				end
			end
		end
	end

	-- Helper: detect Arcane Archery or Instruments of Power (customMods) on a build before initEnv.
	local function buildHasArcaneArchery10(build)
		if not build then
			return false
		end
		if build.spec and type(build.spec.allocNodes) == "table" then
			for _, nd in pairs(build.spec.allocNodes) do
				if type(nd) == "table" and type(nd.dn) == "string" and nd.dn:lower() == "arcane archery" then
					return true
				end
			end
		end
		local customLow = getEnvCustomModsText({ build = build }):lower()
		if customLow ~= "" then
			if customLow:find("arcane archery", 1, true)
				or customLow:find("50% reduced bonuses gained from equipped wand", 1, true)
				or customLow:find("you can equip a wand while wielding a bow", 1, true) then
				return true
			end
		end
		return false
	end

	local function getBuildCustomFocusFactor10(build)
		if not build then
			return nil
		end
		local customLow = getEnvCustomModsText({ build = build }):lower()
		if customLow == ""
			or (not customLow:find("instruments of power", 1, true)
				and not customLow:find("50% reduced bonuses gained from equipped focus", 1, true)) then
			return nil
		end
		-- Only supply customMods scaling when Instruments of Power is NOT already on the passive tree
		-- (upstream CalcSetup.lua:1632 already scales Focus srcList for tree EffectOfBonusesFromFocus).
		if build.spec and type(build.spec.allocNodes) == "table" then
			for _, nd in pairs(build.spec.allocNodes) do
				if type(nd) == "table" and type(nd.dn) == "string" and nd.dn:lower() == "instruments of power" then
					return nil
				end
			end
		end
		return 0.5
	end

	-- Allow equipping a Wand in Weapon 2 alongside a Bow in Weapon 1 when Arcane Archery is active.
	do
		local itemsTabCls = common.classes.ItemsTab
		if type(itemsTabCls) == "table" and type(itemsTabCls.IsItemValidForSlot) == "function" then
			local origIsItemValidForSlot = itemsTabCls.IsItemValidForSlot
			function itemsTabCls:IsItemValidForSlot(item, slotName, itemSet, flagState)
				if origIsItemValidForSlot(self, item, slotName, itemSet, flagState) then
					return true
				end
				if isPatch10OverlayActive(self.build)
					and (slotName == "Weapon 2" or slotName == "Weapon 2 Swap" or slotName == "Weapon 2 Set 3")
					and type(item) == "table" and item.type == "Wand" then
					local targetSet = itemSet or self.activeItemSet
					local w1Key = (slotName == "Weapon 2 Set 3") and "Weapon 1 Set 3"
						or ((slotName == "Weapon 2 Swap") and "Weapon 1 Swap" or "Weapon 1")
					local w1Sel = targetSet and targetSet[w1Key] and targetSet[w1Key].selItemId or 0
					local w1 = self.items and self.items[w1Sel]
					if w1 and w1.base and w1.base.type == "Bow" then
						-- During initial ItemsTab:Load (before ConfigTab/CalcsTab exist), allow provisionally
						-- (matching PoB2's Giant's Blood / Instruments of Power pattern).
						local mainEnv = self.build and self.build.calcsTab and self.build.calcsTab.mainEnv
						if not mainEnv then
							return true
						end
						if (mainEnv.modDB and mainEnv.modDB:Flag(nil, "ArcaneArchery10"))
							or buildHasArcaneArchery10(self.build) then
							return true
						end
					end
				end
				return false
			end
		end
	end

	-- Abyssal Lich Umbral Well 1.0 rewrite (post/683):
	-- Replaces stale 0.5.5 Umbral Well mods (e.g. Frost Mage 35% ES -> 10% Extra Cold; Cleric 30% ES Recharge -> 15% max ES).
	local function applyUmbralWell10(env, calcsModRef)
		if env._p10UmbralWellApplied then
			return
		end
		env._p10UmbralWellApplied = true
		local playerDB = env.player and env.player.modDB
		local output = env.player and env.player.output
		if not playerDB or not playerDB:Flag(nil, "UmbralWell") then
			return
		end

		-- Strip stale 0.5.5 "Umbral Well - ..." buffs injected by CalcPerform.lua:1370-1389
		removeAllModsMatching(playerDB, function(m)
			return type(m) == "table" and type(m.source) == "string" and m.source:sub(1, 14) == "Umbral Well - "
		end)

		local activeSkills = env.player and env.player.activeSkillList or {}
		local mainCfg = env.player and env.player.mainSkill and env.player.mainSkill.skillCfg
		local getCount = calcsModRef and calcsModRef.getActiveSkillCount
		local appliedAny = false
		for _, activeSkill in ipairs(activeSkills) do
			if activeSkill and activeSkill.minion and activeSkill.minion.minionData and activeSkill.minion.minionData.limit
				and activeSkill.activeEffect and activeSkill.activeEffect.gemData then
				local variantId = activeSkill.activeEffect.gemData.variantId
				local buffValue = activeSkill.skillModList and activeSkill.skillModList:Sum("BASE", mainCfg, "UmbralWellBuffValue") or 0
				if buffValue > 0 and variantId then
					local count = (type(getCount) == "function" and getCount(activeSkill)) or 1
					local minionName = activeSkill.activeEffect.gemData.name or tostring(variantId)
					local srcPrefix = "Umbral Well (1.0) - "
					local buffTag = { type = "GlobalEffect", effectType = "Buff" }
					if variantId == "SkeletalFrostMage" then
						playerDB:NewMod("DamageGainAsCold", "BASE", 10 * count, srcPrefix .. "10% Extra Cold per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalCleric" then
						playerDB:NewMod("EnergyShield", "INC", 15 * count, srcPrefix .. "15% max ES per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalWarrior" then
						playerDB:NewMod("BlockChance", "INC", 10 * count, srcPrefix .. "10% inc Block per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalSniper" then
						playerDB:NewMod("PierceChance", "BASE", 25 * count, srcPrefix .. "25% Pierce per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalArsonist" then
						playerDB:NewMod("AilmentMagnitude", "INC", 20 * count, srcPrefix .. "20% Ignite Mag per " .. minionName, 0, KeywordFlag.Ignite, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalStormMage" then
						playerDB:NewMod("ManaRegen", "INC", 20 * count, srcPrefix .. "20% Mana Regen per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalBrute" then
						playerDB:NewMod("EnemyImmobilisationBuildup", "INC", 25 * count, srcPrefix .. "25% Immob buildup per " .. minionName, buffTag)
						appliedAny = true
					elseif variantId == "SkeletalReaver" then
						playerDB:NewMod("ImpaleEffect", "INC", 20 * count, srcPrefix .. "20% Impale Mag per " .. minionName, buffTag)
						appliedAny = true
					end
				end
			end
		end
		if appliedAny and output then
			output.UmbralWell10Active = true
		end
	end

	-- Invoker Unbound Avatar 1.0 upgrade (post/683):
	-- 50% more Elemental Damage while Unbound (was 40%) + all damage contributes to Shock, Ignite, Chill and Freeze
	-- (removed old 80% more ailment chance / 40% more ailment buildup).
	local function modHasUnboundCondition(m)
		if type(m) ~= "table" then
			return false
		end
		for _, tag in ipairs(m) do
			if type(tag) == "table" and tag.type == "Condition" and tag.var == "Unbound" then
				return true
			end
		end
		return false
	end

	local function applyUnboundAvatar10(env)
		if env._p10UnboundAvatarApplied then
			return
		end
		env._p10UnboundAvatarApplied = true
		local playerDB = env.player and env.player.modDB
		local output = env.player and env.player.output
		if not playerDB then
			return
		end

		local hasUnboundSource = hasKeystone10(env, "...and i shall rage", "UnboundAvatar10", {
			"unbound avatar",
			"more elemental damage while unbound",
		})
		if not hasUnboundSource then
			for _, as in ipairs(env.player and env.player.activeSkillList or {}) do
				local ge = as and as.activeEffect and as.activeEffect.grantedEffect
				if ge and (ge.id == "UnboundAvatarPlayer" or normKey(ge.name) == "unbound avatar") then
					hasUnboundSource = true
					break
				end
			end
		end
		if not hasUnboundSource then
			return
		end

		local isUnbound = playerDB:Flag(nil, "Condition:Unbound")
			or (type(env.configInput) == "table" and env.configInput.Unbound == true)
		if not isUnbound then
			return
		end

		-- Strip stale 0.5.5 Unbound elemental damage (40%) and old ailment chance/buildup mods
		removeAllModsMatching(playerDB, function(m)
			if not modHasUnboundCondition(m) then
				return false
			end
			if m.source == "Unbound Avatar (1.0)" then
				return false
			end
			return (m.name == "ElementalDamage" and m.type == "MORE")
				or m.name == "EnemyFreezeChance"
				or m.name == "EnemyShockChance"
				or m.name == "EnemyIgniteChance"
				or m.name == "ElementalAilmentChance"
		end)

		local condTag = { type = "Condition", var = "Unbound" }
		playerDB:NewMod("Condition:Unbound", "FLAG", true, "Unbound Avatar (1.0)")
		playerDB:NewMod("ElementalDamage", "MORE", 50, "Unbound Avatar (1.0)", condTag)
		playerDB:NewMod("CanShock", "FLAG", true, "Unbound Avatar (1.0)", condTag)
		playerDB:NewMod("CanIgnite", "FLAG", true, "Unbound Avatar (1.0)", condTag)
		playerDB:NewMod("CanChill", "FLAG", true, "Unbound Avatar (1.0)", condTag)
		playerDB:NewMod("CanFreeze", "FLAG", true, "Unbound Avatar (1.0)", condTag)
		if output then
			output.UnboundAvatar10Active = true
		end
	end

	-- Disciple of Varashta Instruments of Power 1.0 local Focus armourData halving helper (post/683 Bug Fix):
	-- Ensures Focus Energy Shield (including local defence augments like Iron Rune) is scaled by
	-- EffectOfBonusesFromFocus during calcs.defence, without mutating Item.armourData permanently.
	local function pushFocusArmourDataScale10(env, actor)
		local playerDB = env and env.player and env.player.modDB
		if not playerDB or not actor or type(actor.itemList) ~= "table" then
			return nil
		end
		local focusInc = playerDB:Sum("INC", nil, "EffectOfBonusesFromFocus")
		if focusInc == 0 then
			return nil
		end
		local factor = math.max(0, 1 + focusInc / 100)
		if math.abs(factor - 1.0) < 1e-6 then
			return nil
		end
		local saved = {}
		for _, slotName in ipairs({ "Weapon 2", "Weapon 3" }) do
			local item = actor.itemList[slotName]
			if type(item) == "table" and item.type == "Focus" and type(item.armourData) == "table" then
				saved[item] = item.armourData
				local scaledData = copyTable(item.armourData, false)
				for _, field in ipairs({
					"EnergyShield",
					"Armour",
					"Evasion",
					"Ward",
					"BlockChance",
				}) do
					if type(scaledData[field]) == "number" then
						scaledData[field] = math.floor(scaledData[field] * factor + 0.5)
					end
				end
				for _, field in ipairs({
					"EnergyShieldPerLevel",
					"EvasionPerLevel",
					"WardPerLevel",
				}) do
					if type(scaledData[field]) == "number" then
						scaledData[field] = scaledData[field] * factor
					end
				end
				item.armourData = scaledData
			end
		end
		return next(saved) ~= nil and saved or nil
	end

	local function popFocusArmourDataScale10(saved)
		if type(saved) ~= "table" then
			return
		end
		for item, origData in pairs(saved) do
			item.armourData = origData
		end
	end

	-- Install surgical wrappers on PoB2's shared `calcs` module table (zero file mutation).
	local calcsMod = package.loaded["Modules.CalcBase"] or require("Modules.Calcs")
	if type(calcsMod) == "table" then
		local origBuildModListForNodeList = calcsMod.buildModListForNodeList
		if type(origBuildModListForNodeList) == "function" then
			function calcsMod.buildModListForNodeList(env, nodeList, finishJewels, includeKeystoneMods)
				shrinkRadiusJewels10(env)
				return origBuildModListForNodeList(env, nodeList, finishJewels, includeKeystoneMods)
			end
		end

		local origInitEnv = calcsMod.initEnv
		if type(origInitEnv) == "function" then
			function calcsMod.initEnv(build, mode, override, specEnv)
				local active = isPatch10OverlayActive(build)
				if useSixCharmSlots() and build and build.itemsTab then
					ensureOverlayCharmSlots(build.itemsTab)
				end
				local prevAA = ctx._p10InitEnvArcaneArchery
				local prevFocusCustom = ctx._p10InitEnvFocusCustomFactor
				if active then
					ctx._p10InitEnvArcaneArchery = (not upstreamHandlesArcaneArcheryWand) and buildHasArcaneArchery10(build) or false
					ctx._p10InitEnvFocusCustomFactor = getBuildCustomFocusFactor10(build)
				else
					ctx._p10InitEnvArcaneArchery = false
					ctx._p10InitEnvFocusCustomFactor = nil
				end
				local ok, env, cachedPlayerDB, cachedEnemyDB, cachedMinionDB = pcall(origInitEnv, build, mode, override, specEnv)
				ctx._p10InitEnvArcaneArchery = prevAA
				ctx._p10InitEnvFocusCustomFactor = prevFocusCustom
				if not ok then
					error(env, 0)
				end
				if env then
					-- Reset per-pass overlay guards so reused fastEnv instances (CalcSetup wipeEnv)
					-- re-apply 1.0 overlays on freshly wiped modDB/enemyDB tables.
					env._p10CharmsApplied = nil
					env._p10KeystonesApplied = nil
					env._p10WitheredApplied = nil
					env._p10ExposureApplied = nil
					env._p10CritWeaknessPrepared = nil
					env._p10CritWeaknessFlat = nil
					env._p10SorceryWardApplied = nil
					env._p10BeidatApplied = nil
					env._p10PuritySupportResApplied = nil
					env._p10UmbralWellApplied = nil
					env._p10UnboundAvatarApplied = nil
					env._p10AllocNodeNamesLow = nil
					env._p10CustomLow = nil
				end
				if env and active then
					local accelItems = specEnv and specEnv.accelerate and specEnv.accelerate.requirementsItems
					shrinkRadiusJewels10(env)
					if not accelItems or env._p10HasSocketBoundTattoo ~= false then
						stripSocketBoundTattoos10(env, build)
					end
					if not accelItems then
						collectQualityCapWarnings10(env, build)
					end
				end
				return env, cachedPlayerDB, cachedEnemyDB, cachedMinionDB
			end
		end

		local origPerform = calcsMod.perform
		if type(origPerform) == "function" then
			function calcsMod.perform(env, skipEHP)
				local active = isPatch10OverlayActive(env and env.build)
				local pushed = pushAilmentConstants(active)
				local ok, res = pcall(origPerform, env, skipEHP)
				popAilmentConstants(pushed)
				if not ok then
					error(res, 0)
				end
				return res
			end
		end

		local origDefence = calcsMod.defence
		if type(origDefence) == "function" then
			function calcsMod.defence(env, actor)
				local savedFocusArmour = nil
				if actor == env.player and threeCharmCap and useSixCharmSlots() then
					applyCharms10(env)
				end
				if actor == env.player and useUmbralWell10() then
					applyUmbralWell10(env, calcsMod)
				end
				if actor == env.player and isPatch10OverlayActive(env and env.build) then
					applyKeystones10(env)
					applySorceryWardCap10(env)
					applyBeidat10(env)
					applyPuritySupportReservation10(env)
					applyUmbralWell10(env, calcsMod)
					applyUnboundAvatar10(env)
					applyWithered10(env)
					applyExposure10(env)
					prepareCritWeakness10(env)
					savedFocusArmour = pushFocusArmourDataScale10(env, actor)
				end
				local ok, res = pcall(origDefence, env, actor)
				popFocusArmourDataScale10(savedFocusArmour)
				if not ok then
					error(res, 0)
				end
				return res
			end
		end

		local origOffence = calcsMod.offence
		if type(origOffence) == "function" then
			function calcsMod.offence(env, actor, activeSkill)
				-- CalcOffence multiplies corpse life by one of these two values.
				local skillData = activeSkill and activeSkill.skillData
				if skillData and skillData.explodeCorpse and skillData.corpseExplosionLifeMultiplier == nil
					and skillData.selfFireExplosionLifeMultiplier == nil then
					skillData.corpseExplosionLifeMultiplier = 0
				end
				local active = isPatch10OverlayActive(env and env.build)
				if not active then
					if actor == env.player and useUmbralWell10() then
						applyUmbralWell10(env, calcsMod)
					end
					return origOffence(env, actor, activeSkill)
				end
				local pushed = pushAilmentConstants(true)
				-- Idempotent guards in case direct calcs.offence fast-path was invoked without calcs.defence
				applyKeystones10(env)
				applyUmbralWell10(env, calcsMod)
				applyUnboundAvatar10(env)
				applyWithered10(env)
				applyExposure10(env)
				prepareCritWeakness10(env)

				local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
				local cwFlat = env._p10CritWeaknessFlat or 0
				local injectedMod = nil
				if cwFlat > 0 and env.mode_effective and enemyDB and activeSkill and activeSkill.skillModList then
					local scale = computeCritScaleForSkill(env, activeSkill)
					if scale > 1e-6 then
						local preIncBase = cwFlat / scale
						enemyDB:NewMod("SelfCritChance", "BASE", preIncBase, "Critical Weakness (1.0 Flat)", { type = "Condition", var = "ApplyCriticalWeakness" })
						local bucket = enemyDB.mods and enemyDB.mods["SelfCritChance"]
						if type(bucket) == "table" and #bucket > 0 then
							injectedMod = bucket[#bucket]
						end
					end
				end

				-- Legacy fallback for pre-#2692 engines where data.inevitableCritDamageBonusPerReroll is absent
				-- (on #2692/#2707+, pushAilmentConstants swaps data.inevitableCritDamageBonusPerReroll = -50 directly).
				local origSkillNewMod = nil
				local interceptedModList = nil
				if ORIG_INEVITABLE_CRIT_PER_REROLL == nil
					and actor == env.player and env.mode_effective and activeSkill and activeSkill.skillModList
					and hasForcedOutcome(env)
					and activeSkill.skillModList:Flag(activeSkill.skillCfg, "InevitableCriticalHits") then
					local sml = activeSkill.skillModList
					origSkillNewMod = sml.NewMod
					if type(origSkillNewMod) == "function" then
						interceptedModList = sml
						sml.NewMod = function(selfList, modName, modType, modVal, modSource, ...)
							if modName == "CritMultiplier" and modType == "MORE" and modSource == "Tree:55135"
								and type(modVal) == "number" and type(actor.output) == "table" then
								local rawCrit = tonumber(actor.output.CritChance) or 0
								if rawCrit > 0 and rawCrit < 100 then
									local p = rawCrit / 100.0
									local q = 1.0 - p
									local m30 = p * (1.0 + 0.7 * q + 0.4 * q * q + 0.1 * q * q * q)
									local m50 = p * (1.0 + 0.5 * q)
									if selfList:Flag(activeSkill.skillCfg, "BifurcateCrit") then
										local preBif = tonumber(actor.output.PreBifurcateCritChance) or 0
										if preBif > 0 then
											local bifFactor = 2.0 * preBif / rawCrit
											m30 = m30 * bifFactor
											m50 = m50 * bifFactor
										end
									end
									local expected30 = math.floor((1.0 - m30) * -100.0 + 0.5)
									local expected50 = math.floor((1.0 - m50) * -100.0 + 0.5)
									-- Only adjust if upstream still emitted the old 30% roll-down value (auto-retires when PoB2 updates).
									if math.abs(modVal - expected30) <= 1 and expected50 ~= modVal then
										modVal = expected50
									end
								end
							end
							return origSkillNewMod(selfList, modName, modType, modVal, modSource, ...)
						end
					end
				end

				local ok, res = pcall(origOffence, env, actor, activeSkill)

				if interceptedModList and origSkillNewMod then
					interceptedModList.NewMod = origSkillNewMod
				end

				if injectedMod and enemyDB and enemyDB.mods and type(enemyDB.mods["SelfCritChance"]) == "table" then
					local bucket = enemyDB.mods["SelfCritChance"]
					for i = #bucket, 1, -1 do
						if bucket[i] == injectedMod then
							table.remove(bucket, i)
							break
						end
					end
				end
				popAilmentConstants(pushed)
				if not ok then
					error(res, 0)
				end
				return res
			end
		end
	end

	-- =========================================================================
	-- 1.0 Import Resilience Hooks (Gems, Classes/Ascendancies, Tree, GGG/XML)
	-- =========================================================================

	-- 1. Renamed gem alias bridge across ctx.findGemDataByIdentifier, SkillsTab:FindSkillGem, SkillsTab:LoadSkill.
	do
		local origFindGem = ctx.findGemDataByIdentifier
		if type(origFindGem) == "function" then
			ctx.findGemDataByIdentifier = function(ident, isSupportHint)
				local found = origFindGem(ident)
				if found then
					return found
				end
				if isPatch10OverlayActive(ctx.build) and type(ident) == "string" then
					local mapped = resolveRenamedGem10(ident, isSupportHint == true)
					if mapped then
						local mappedGem = origFindGem(mapped)
						if mappedGem then
							recordPendingRenamedGem(ident, mappedGem.name or mapped)
							return mappedGem
						end
					end
				end
				return nil
			end
		end

		local skillsTabCls = common.classes.SkillsTab
		if type(skillsTabCls) == "table" then
			local origFindSkillGem = skillsTabCls.FindSkillGem
			if type(origFindSkillGem) == "function" then
				function skillsTabCls:FindSkillGem(nameSpec)
					local err, found = origFindSkillGem(self, nameSpec)
					if found then
						return err, found
					end
					if isPatch10OverlayActive(self.build) and type(nameSpec) == "string" then
						local mapped = resolveRenamedGem10(nameSpec, true)
						if mapped then
							local err2, found2 = origFindSkillGem(self, mapped)
							if found2 then
								recordPendingRenamedGem(nameSpec, found2.name or mapped)
								return err2, found2
							end
						end
					end
					return err, found
				end
			end

			local origLoadSkill = skillsTabCls.LoadSkill
			if type(origLoadSkill) == "function" then
				function skillsTabCls:LoadSkill(node, skillSetId)
					local overlayOn = isPatch10OverlayActive(self.build)
					if overlayOn and type(node) == "table" and node.elem == "Skill" then
						local sawActive = false
						for idx, child in ipairs(node) do
							if type(child) == "table" and type(child.attrib) == "table" then
								local rawSpec = tostring(child.attrib.nameSpec or "")
								local rawGemId = tostring(child.attrib.gemId or "")
								local isSupportHint = sawActive or idx > 1
									or rawGemId:lower():find("support", 1, true) ~= nil
									or rawSpec:lower():match("%s+support$") ~= nil
								local hasKnownGameId = rawGemId ~= "" and self.build and self.build.data
									and self.build.data.gemsByGameId and self.build.data.gemsByGameId[rawGemId] ~= nil
								local mapped = resolveRenamedGem10(rawSpec, isSupportHint)
								if mapped and not hasKnownGameId then
									child.attrib.nameSpec = mapped
									if rawGemId ~= "" then
										child.attrib.gemId = nil
									end
									if child.attrib.skillId and self.build and self.build.data and self.build.data.skills
										and not self.build.data.skills[child.attrib.skillId] then
										child.attrib.skillId = nil
									end
									recordPendingRenamedGem(rawSpec, mapped)
								elseif rawGemId ~= "" and not hasKnownGameId then
									-- Clear unrecognized 1.0 gameId so PoB2 resolves by nameSpec cleanly instead of ignoring it
									child.attrib.gemId = nil
								end
								if not isSupportHint and rawSpec ~= "" then
									sawActive = true
								end
							end
						end
					end
					local res = origLoadSkill(self, node, skillSetId)
					if type(self.skillSets) == "table" then
						local targetSet = self.skillSets[skillSetId or self.activeSkillSetId]
						local grpList = targetSet and targetSet.socketGroupList or self.socketGroupList
						local grp = type(grpList) == "table" and grpList[#grpList] or nil
						if type(grp) == "table" and type(grp.gemList) == "table" then
							for _, g in ipairs(grp.gemList) do
								if type(g) == "table" and not g.gemData and not g.grantedEffect and type(g.nameSpec) == "string" and g.nameSpec ~= "" then
									recordPendingUnmodeled("unknown_gem:" .. g.nameSpec)
								end
							end
						end
					end
					return res
				end
			end
		end
	end

	-- 2. PassiveSpec & TreeTab resilience (guard unknown classId/ascendClassId, unknown treeVersion >= 1_0, unknown 1.0 passive node IDs).
	do
		local specCls = common.classes.PassiveSpec
		if type(specCls) == "table" then
			local origSelectClass = specCls.SelectClass
			if type(origSelectClass) == "function" then
				function specCls:SelectClass(classId)
					if self.tree and self.tree.classes and not self.tree.classes[classId] then
						local fallbackId = findTreeClassIdByName(self.tree, "Mercenary")
						recordPendingUnmodeled("unknown_class_id:" .. tostring(classId) .. " -> fallback_id:" .. tostring(fallbackId))
						classId = fallbackId
					end
					return origSelectClass(self, classId)
				end
			end

			local origSpecLoad = specCls.Load
			if type(origSpecLoad) == "function" then
				function specCls:Load(xml, dbFileName)
					if type(xml) == "table" and type(xml.attrib) == "table" and self.tree then
						-- Sanitize unknown classId / classInternalId / ascendClassId / ascendancyInternalId
						local rawClassId = tonumber(xml.attrib.classId)
						local rawInternalClass = tonumber(xml.attrib.classInternalId)
						local resolvedClassId = nil
						if rawInternalClass and self.tree.classIntegerIdMap and self.tree.classIntegerIdMap[rawInternalClass] ~= nil then
							resolvedClassId = self.tree.classIntegerIdMap[rawInternalClass]
						elseif rawClassId and self.tree.classes and self.tree.classes[rawClassId] then
							resolvedClassId = rawClassId
						elseif rawClassId and legacyClassIdMap and legacyClassIdMap[self.treeVersion] and legacyClassIdMap[self.treeVersion][rawClassId] then
							resolvedClassId = legacyClassIdMap[self.treeVersion][rawClassId]
						end
						if xml.attrib.nodes and resolvedClassId == nil then
							local fallbackId = findTreeClassIdByName(self.tree, "Mercenary")
							recordPendingUnmodeled("unknown_class_id:" .. tostring(xml.attrib.classInternalId or xml.attrib.classId or "nil") .. " -> fallback:Mercenary")
							xml.attrib.classId = tostring(fallbackId)
							xml.attrib.classInternalId = nil
							xml.attrib.ascendClassId = "0"
							xml.attrib.ascendancyInternalId = nil
							resolvedClassId = fallbackId
						end

						if resolvedClassId ~= nil and self.tree.classes and self.tree.classes[resolvedClassId] then
							local ascInternal = xml.attrib.ascendancyInternalId
							if ascInternal and ascInternal ~= "" and not (self.tree.internalAscendNameMap and self.tree.internalAscendNameMap[ascInternal]) then
								recordPendingUnmodeled("ascendancy:" .. tostring(ascInternal) .. " -> unmodeled in 0.5.5")
								xml.attrib.ascendancyInternalId = nil
								xml.attrib.ascendClassId = "0"
							end
							local rawAscId = tonumber(xml.attrib.ascendClassId)
							if rawAscId and rawAscId > 0 then
								local clsEntry = self.tree.classes[resolvedClassId]
								if not (clsEntry and clsEntry.classes and clsEntry.classes[rawAscId]) then
									recordPendingUnmodeled("unknown_ascend_id:" .. tostring(rawAscId) .. " -> 0")
									xml.attrib.ascendClassId = "0"
								end
							end
						end

						-- Filter unknown 1.0 passive node IDs cleanly and record count
						if type(xml.attrib.nodes) == "string" and xml.attrib.nodes ~= "" and type(self.tree.nodes) == "table" then
							local kept = {}
							local dropped = 0
							for nidStr in xml.attrib.nodes:gmatch("%d+") do
								local nid = tonumber(nidStr)
								if nid and self.tree.nodes[nid] then
									kept[#kept + 1] = nidStr
								else
									dropped = dropped + 1
								end
							end
							if dropped > 0 then
								xml.attrib.nodes = table.concat(kept, ",")
								recordPendingUnmodeled("unknown_passive_nodes:" .. tostring(dropped))
							end
						end

						-- Filter unknown 1.0 jewel socket nodeIds & WeaponSet nodeIds & AttributeOverride nodeIds
						if type(self.tree.nodes) == "table" then
							local droppedSockets = 0
							for _, child in ipairs(xml) do
								if type(child) == "table" then
									if child.elem == "Sockets" then
										for i = #child, 1, -1 do
											local sock = child[i]
											if type(sock) == "table" and sock.elem == "Socket" and sock.attrib and sock.attrib.nodeId then
												local snid = tonumber(sock.attrib.nodeId)
												if not (snid and self.tree.nodes[snid]) then
													table.remove(child, i)
													droppedSockets = droppedSockets + 1
												end
											end
										end
									elseif child.elem and child.elem:match("^WeaponSet") and child.attrib and type(child.attrib.nodes) == "string" then
										local wsKept = {}
										for nidStr in child.attrib.nodes:gmatch("%d+") do
											local nid = tonumber(nidStr)
											if nid and self.tree.nodes[nid] then
												wsKept[#wsKept + 1] = nidStr
											end
										end
										child.attrib.nodes = table.concat(wsKept, ",")
									elseif child.elem == "Overrides" then
										for _, ov in ipairs(child) do
											if type(ov) == "table" and ov.elem == "AttributeOverride" and ov.attrib then
												for _, attrKey in ipairs({ "strNodes", "dexNodes", "intNodes" }) do
													if type(ov.attrib[attrKey]) == "string" then
														local aKept = {}
														for nidStr in ov.attrib[attrKey]:gmatch("%d+") do
															local nid = tonumber(nidStr)
															if nid and self.tree.nodes[nid] then
																aKept[#aKept + 1] = nidStr
															end
														end
														ov.attrib[attrKey] = table.concat(aKept, ",")
													end
												end
											end
										end
									end
								end
							end
							if droppedSockets > 0 then
								recordPendingUnmodeled("unknown_jewel_sockets:" .. tostring(droppedSockets))
							end
						end
					end
					return origSpecLoad(self, xml, dbFileName)
				end
			end
		end

		local treeTabCls = common.classes.TreeTab
		if type(treeTabCls) == "table" then
			local origTreeLoad = treeTabCls.Load
			if type(origTreeLoad) == "function" then
				function treeTabCls:Load(xml, dbFileName)
					if type(xml) == "table" then
						for _, node in pairs(xml) do
							if type(node) == "table" and node.elem == "Spec" and type(node.attrib) == "table" then
								local tv = node.attrib.treeVersion
								if tv and not (treeVersions and treeVersions[tv]) then
									recordPendingUnmodeled("tree_version:" .. tostring(tv) .. " -> " .. tostring(latestTreeVersion or "0_5"))
									node.attrib.treeVersion = latestTreeVersion or defaultTreeVersion
								end
							end
						end
					end
					return origTreeLoad(self, xml, dbFileName)
				end
			end
		end
	end

	-- 3. ImportTab resilience for GGG character JSON (guard ImportItem against unknown 1.0 items & handle renamed gems).
	do
		local importTabCls = common.classes.ImportTab
		if type(importTabCls) == "table" then
			local origImportItem = importTabCls.ImportItem
			if type(origImportItem) == "function" then
				function importTabCls:ImportItem(itemData, slotName)
					if type(itemData) ~= "table" then
						return
					end
					local origTypeLine = itemData.typeLine
					local origBaseType = itemData.baseType
					if isPatch10OverlayActive(self.build) and itemData.inventoryId ~= "Chakra" then
						local lookupBase = tostring(itemData.typeLine or itemData.baseType or ""):gsub("^Synthesised ", "")
						if lookupBase ~= "" and self.build and self.build.data
							and not hasItemBaseName(self.build.data, lookupBase) then
							local proxyBase, isExactRename = resolveProxyBase10(itemData.baseType, lookupBase)
							if proxyBase then
								itemData.typeLine = proxyBase
								if not isExactRename then
									recordPendingUnmodeled("unknown_base:" .. lookupBase .. " -> proxy:" .. proxyBase)
								end
							end
						end
					end
					local hasDescriptor = (type(origTypeLine) == "string" and origTypeLine ~= "")
						or (type(origBaseType) == "string" and origBaseType ~= "")
					local ok, err = pcall(origImportItem, self, itemData, slotName)
					itemData.typeLine = origTypeLine
					itemData.baseType = origBaseType
					if not ok then
						if hasDescriptor then
							recordPendingUnmodeled("unimported_item:" .. tostring(itemData.name or origTypeLine or origBaseType or slotName or "unknown") .. " (" .. tostring(err) .. ")")
						else
							error(err, 0)
						end
					end
				end
			end

			local origImportSkills = importTabCls.ImportItemsAndSkills
			if type(origImportSkills) == "function" then
				function importTabCls:ImportItemsAndSkills(charData)
					if type(charData) == "table" then
						local overlayOn = isPatch10OverlayActive(self.build)
						local function sanitizeGemNode(gemObj, isSupport)
							if type(gemObj) ~= "table" then return end
							-- Upstream ImportTab.lua:1224 iterates pairs(skillData.properties) without nil guard
							if type(gemObj.properties) ~= "table" then
								gemObj.properties = {}
							end
							if overlayOn then
								for _, key in ipairs({ "baseType", "typeLine", "name" }) do
									local val = gemObj[key]
									if type(val) == "string" and val ~= "" then
										local mapped = resolveRenamedGem10(val, isSupport)
										if mapped then
											gemObj[key] = mapped
											recordPendingRenamedGem(val, mapped)
										end
									end
								end
							end
						end
						for _, sk in ipairs(charData.skills or {}) do
							if type(sk) == "table" then
								sanitizeGemNode(sk, false)
								if type(sk.socketedItems) ~= "table" then
									sk.socketedItems = {}
								end
								for _, sup in ipairs(sk.socketedItems) do
									sanitizeGemNode(sup, true)
								end
							end
						end
						for _, eq in ipairs(charData.equipment or {}) do
							if type(eq) == "table" and type(eq.socketedItems) == "table" then
								for idx, sock in ipairs(eq.socketedItems) do
									sanitizeGemNode(sock, idx > 1 or sock.support == true)
								end
							end
						end
					end
					return origImportSkills(self, charData)
				end
			end
		end
	end

	-- 4. Wrap methods.load_build_xml, methods.import_ggg_character_json, and methods.load_ggg_build
	--    for Duelist/Shadow class fallback, unknown passive node counting, and Poe2Brain meta persistence.
	local function flushPendingImportMeta(pending, slotName)
		if type(pending) ~= "table" or not ctx.build or not ctx.setPoe2BrainMeta then
			return
		end
		local cur = (ctx.build.savers and ctx.build.savers.Poe2Brain) or {}
		local unmodeled = {}
		for _, v in ipairs(cur.unmodeled10Elements or {}) do
			appendUnique(unmodeled, v)
		end
		for _, v in ipairs(pending.unmodeled or {}) do
			appendUnique(unmodeled, v)
		end
		local renamed = {}
		for _, v in ipairs(cur.renamedGems10 or {}) do
			appendUnique(renamed, v)
		end
		for _, v in ipairs(pending.renamedGems or {}) do
			appendUnique(renamed, v)
		end
		if #unmodeled > 0 or #renamed > 0 then
			ctx.setPoe2BrainMeta({
				unmodeled10Elements = (#unmodeled > 0) and unmodeled or nil,
				renamedGems10 = (#renamed > 0) and renamed or nil,
			})
			local targetSlot = slotName or ctx.activeSlot
			if targetSlot and ctx.slots and ctx.slots[targetSlot] and ctx.setSlotXml and ctx.saveEngineToXML then
				ctx.setSlotXml(ctx.slots[targetSlot], ctx.saveEngineToXML(), ctx.slots[targetSlot].syncTag)
			end
		end
	end

	do
		local origLoadBuildXml = methods.load_build_xml
		if type(origLoadBuildXml) == "function" then
			methods.load_build_xml = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" and type(params.xml) == "string" and params.xml ~= "" then
					local doc = common.xml.ParseXML(params.xml)
					if type(doc) == "table" and doc[1] and doc[1].elem == "PathOfBuilding2" then
						local function lookupAscInTree(t, name)
							if not (t and type(t.ascendNameMap) == "table" and type(name) == "string" and name ~= "") then
								return nil
							end
							local stripped = name:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(stripped)
							if want == "" or want == "none" then
								return nil
							end
							if t.ascendNameMap[name] then
								return t.ascendNameMap[name]
							end
							if t.ascendNameMap[stripped] then
								return t.ascendNameMap[stripped]
							end
							for k, v in pairs(t.ascendNameMap) do
								if normKey(k) == want then
									return v
								end
							end
							return nil
						end

						local function lookupClassInTree(t, name)
							if not (t and type(t.classNameMap) == "table" and type(name) == "string" and name ~= "") then
								return nil
							end
							if t.classNameMap[name] ~= nil then
								return t.classNameMap[name], name
							end
							local want = normKey(name)
							for k, cid in pairs(t.classNameMap) do
								if normKey(k) == want then
									return cid, k
								end
							end
							return nil, nil
						end

						-- Resolve the exact tree version referenced by incoming XML (defaulting to latestTreeVersion).
						local specTreeVersion = nil
						for _, sec in ipairs(doc[1]) do
							if type(sec) == "table" and sec.elem == "Tree" then
								for _, sp in ipairs(sec) do
									if type(sp) == "table" and sp.elem == "Spec" and type(sp.attrib) == "table" then
										local tv = sp.attrib.treeVersion
										if type(tv) == "string" and tv ~= "" and treeVersions and treeVersions[tv] then
											specTreeVersion = tv
											break
										end
									end
								end
							end
							if specTreeVersion then break end
						end
						local effectiveTreeVersion = specTreeVersion or latestTreeVersion
						local isTargetTree10 = type(effectiveTreeVersion) == "string"
							and (tonumber(effectiveTreeVersion:match("^(%d+)_")) or 0) >= 1
							and treeVersions and treeVersions[effectiveTreeVersion] ~= nil
						local targetTreeVersion = isTargetTree10 and effectiveTreeVersion or nil

						local modified = false
						local fallbackClass = nil
						local targetTree = (effectiveTreeVersion and ctx.mainObj and ctx.mainObj.LoadTree and ctx.mainObj:LoadTree(effectiveTreeVersion))
							or (ctx.build and ctx.build.latestTree)

						if targetTreeVersion and targetTree then
							local resolvedClassId, resolvedAscId, resolvedClassName, resolvedAscName
							for _, sec in ipairs(doc[1]) do
								if type(sec) == "table" and sec.elem == "Build" and type(sec.attrib) == "table" then
									local rawClass = sec.attrib.className
									local rawAsc = sec.attrib.ascendClassName
									local ascEntry = lookupAscInTree(targetTree, rawAsc)
									local cid, cname = lookupClassInTree(targetTree, rawClass)
									if ascEntry then
										resolvedClassId = ascEntry.classId
										resolvedAscId = ascEntry.ascendClassId
										resolvedClassName = ascEntry.class and ascEntry.class.name or cname
										resolvedAscName = ascEntry.ascendClass and ascEntry.ascendClass.name or rawAsc
										if resolvedClassName and sec.attrib.className ~= resolvedClassName then
											sec.attrib.className = resolvedClassName
											modified = true
										end
										if resolvedAscName and sec.attrib.ascendClassName ~= resolvedAscName then
											sec.attrib.ascendClassName = resolvedAscName
											modified = true
										end
									elseif cid ~= nil then
										resolvedClassId = cid
										resolvedClassName = cname
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											resolvedAscId = 0
											sec.attrib.ascendClassName = "None"
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unknown in " .. targetTreeVersion)
											modified = true
										end
									elseif rawClass and rawClass ~= "" then
										fallbackClass = "Mercenary"
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass) .. " -> fallback:Mercenary")
										sec.attrib.className = "Mercenary"
										sec.attrib.ascendClassName = "None"
										modified = true
									end
								end
							end
							if resolvedClassId ~= nil and not fallbackClass then
								for _, sec in ipairs(doc[1]) do
									if type(sec) == "table" and sec.elem == "Tree" then
										for _, sp in ipairs(sec) do
											if type(sp) == "table" and sp.elem == "Spec" and type(sp.attrib) == "table" then
												local curCid = tonumber(sp.attrib.classId)
												if curCid ~= resolvedClassId then
													sp.attrib.classId = tostring(resolvedClassId)
													sp.attrib.classInternalId = nil
													modified = true
												end
												if resolvedAscId ~= nil then
													if tonumber(sp.attrib.ascendClassId) ~= resolvedAscId then
														sp.attrib.ascendClassId = tostring(resolvedAscId)
														modified = true
													end
													if sp.attrib.ascendancyInternalId and sp.attrib.ascendancyInternalId ~= "" then
														local expectedInternal = targetTree.classes
															and targetTree.classes[resolvedClassId]
															and targetTree.classes[resolvedClassId].classes
															and targetTree.classes[resolvedClassId].classes[resolvedAscId]
															and targetTree.classes[resolvedClassId].classes[resolvedAscId].internalId
														if sp.attrib.ascendancyInternalId ~= expectedInternal then
															sp.attrib.ascendancyInternalId = nil
															modified = true
														end
													end
												end
											end
										end
									end
								end
							end
						else
							local tree = targetTree
							for _, sec in ipairs(doc[1]) do
								if type(sec) == "table" and sec.elem == "Build" and type(sec.attrib) == "table" then
									local rawClass = sec.attrib.className
									local rawAsc = sec.attrib.ascendClassName
									local fb = resolveClass10Fallback(rawAsc) or resolveClass10Fallback(rawClass)
									if fb then
										fallbackClass = fb.fallbackClass
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass or fb.canonicalClass) .. " -> fallback:" .. fb.fallbackClass)
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unmodeled in 0.5.5")
										end
										sec.attrib.className = fb.fallbackClass
										sec.attrib.ascendClassName = "None"
										modified = true
									elseif rawClass and rawClass ~= "" and tree and tree.classNameMap and tree.classNameMap[rawClass] == nil then
										fallbackClass = "Mercenary"
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass) .. " -> fallback:Mercenary")
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unmodeled in 0.5.5")
										end
										sec.attrib.className = "Mercenary"
										sec.attrib.ascendClassName = "None"
										modified = true
									end
								end
							end
						end
						if fallbackClass then
							local fbClassId = findTreeClassIdByName(targetTree, fallbackClass)
							for _, sec in ipairs(doc[1]) do
								if type(sec) == "table" and sec.elem == "Tree" then
									for _, sp in ipairs(sec) do
										if type(sp) == "table" and sp.elem == "Spec" and type(sp.attrib) == "table" then
											if fbClassId ~= nil then
												sp.attrib.classId = tostring(fbClassId)
											end
											sp.attrib.classInternalId = nil
											sp.attrib.ascendClassId = "0"
											sp.attrib.ascendancyInternalId = nil
											modified = true
										end
									end
								end
							end
						end
						if modified then
							local newXml = common.xml.ComposeXML(doc[1])
							if newXml then
								effectiveParams = copyTable(params, false)
								effectiveParams.xml = newXml
							end
						end
					end
				end

				local ok, res = pcall(origLoadBuildXml, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				flushPendingImportMeta(pending, params and params.slot)
				if #pending.unmodeled > 0 then
					res.unmodeled10Elements = pending.unmodeled
				end
				if #pending.renamedGems > 0 then
					res.renamedGems10 = pending.renamedGems
				end
				return res
			end
		end

		local origImportGgg = methods.import_ggg_character_json
		if type(origImportGgg) == "function" then
			methods.import_ggg_character_json = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" and type(params.characterJson) == "string" and params.characterJson ~= "" then
					local decoded = ctx.dkjson.decode(params.characterJson)
					if type(decoded) == "table" then
						local charData = type(decoded.character) == "table" and decoded.character or decoded
						local tree = ctx.build and ctx.build.latestTree
						local modified = false
						if type(charData.class) == "string" then
							local rawClass = charData.class
							local strippedClass = rawClass:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(strippedClass)
							local nativeMatch = nil
							if tree and want ~= "" and want ~= "none" then
								if tree.classNameMap and tree.classNameMap[rawClass] ~= nil then
									nativeMatch = rawClass
								elseif tree.ascendNameMap and tree.ascendNameMap[rawClass] ~= nil then
									nativeMatch = rawClass
								elseif tree.ascendNameMap and tree.ascendNameMap[strippedClass] ~= nil then
									nativeMatch = strippedClass
								elseif tree.classNameMap and tree.classNameMap[strippedClass] ~= nil then
									nativeMatch = strippedClass
								else
									for k in pairs(tree.ascendNameMap or {}) do
										if normKey(k) == want then
											nativeMatch = k
											break
										end
									end
									if not nativeMatch then
										for k in pairs(tree.classNameMap or {}) do
											if normKey(k) == want then
												nativeMatch = k
												break
											end
										end
									end
								end
							end
							if nativeMatch then
								if nativeMatch ~= rawClass then
									charData.class = nativeMatch
									modified = true
								end
							else
								local fb = resolveClass10Fallback(rawClass)
								if fb then
									appendUnique(pending.unmodeled, "class:" .. rawClass .. " -> fallback:" .. fb.fallbackClass)
									if fb.canonicalAsc then
										appendUnique(pending.unmodeled, "ascendancy:" .. rawClass .. " -> unmodeled in 0.5.5")
									end
									charData.class = fb.fallbackClass
									modified = true
								else
									appendUnique(pending.unmodeled, "class:" .. rawClass .. " -> fallback:Mercenary")
									charData.class = "Mercenary"
									modified = true
								end
							end
						end
						-- Filter unknown 1.0 passive hashes & specialisations cleanly
						if type(charData.passives) == "table" and tree and type(tree.nodes) == "table" then
							local dropped = 0
							if type(charData.passives.hashes) == "table" then
								local kept = {}
								for _, nid in ipairs(charData.passives.hashes) do
									if tree.nodes[tonumber(nid)] then
										kept[#kept + 1] = nid
									else
										dropped = dropped + 1
									end
								end
								if dropped > 0 then
									charData.passives.hashes = kept
									modified = true
								end
							end
							if type(charData.passives.specialisations) == "table" then
								for setName, list in pairs(charData.passives.specialisations) do
									if type(list) == "table" then
										local kept = {}
										for _, nid in ipairs(list) do
											if tree.nodes[tonumber(nid)] then
												kept[#kept + 1] = nid
											else
												dropped = dropped + 1
											end
										end
										charData.passives.specialisations[setName] = kept
									end
								end
							end
							if dropped > 0 then
								appendUnique(pending.unmodeled, "unknown_passive_nodes:" .. tostring(dropped))
								modified = true
							end
						end
						if modified then
							effectiveParams = copyTable(params, false)
							effectiveParams.characterJson = ctx.dkjson.encode(decoded)
						end
					end
				end

				local ok, res = pcall(origImportGgg, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				flushPendingImportMeta(pending, params and params.slot)
				if type(res) == "table" then
					if #pending.unmodeled > 0 then
						res.unmodeled10Elements = pending.unmodeled
					end
					if #pending.renamedGems > 0 then
						res.renamedGems10 = pending.renamedGems
					end
				end
				return res
			end
		end

		local origLoadGggBuild = methods.load_ggg_build
		if type(origLoadGggBuild) == "function" then
			methods.load_ggg_build = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" then
					local doc = params.build
					if type(doc) ~= "table" and type(params.json) == "string" then
						doc = ctx.dkjson.decode(params.json)
					end
					if type(doc) == "table" then
						local clonedDoc = copyTable(doc)
						local clonedParams = copyTable(params, true)
						local modified = false
						local tree = ctx.build and ctx.build.latestTree
						local function resolveNativeAscOrClass(rawName)
							if not (tree and type(rawName) == "string" and rawName ~= "") then
								return nil, nil
							end
							local stripped = rawName:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(stripped)
							if want == "" or want == "none" then
								return nil, nil
							end
							for k, v in pairs(tree.ascendNameMap or {}) do
								if normKey(k) == want then
									return (v.class and v.class.name) or nil, (v.ascendClass and v.ascendClass.name) or k
								end
							end
							for k in pairs(tree.classNameMap or {}) do
								if normKey(k) == want then
									return k, nil
								end
							end
							return nil, nil
						end
						local nativeCls, nativeAsc = resolveNativeAscOrClass(clonedDoc.ascendancy)
						if not nativeCls then
							nativeCls, nativeAsc = resolveNativeAscOrClass(clonedParams.className)
						end
						if nativeCls then
							if nativeAsc and clonedDoc.ascendancy ~= nativeAsc then
								clonedDoc.ascendancy = nativeAsc
								modified = true
							end
							if clonedParams.className and clonedParams.className ~= nativeCls then
								clonedParams.className = nativeCls
								modified = true
							end
						else
							local fb = resolveClass10Fallback(clonedDoc.ascendancy) or resolveClass10Fallback(clonedParams.className)
							if fb then
								if clonedDoc.ascendancy and clonedDoc.ascendancy ~= "" then
									appendUnique(pending.unmodeled, "ascendancy:" .. tostring(clonedDoc.ascendancy) .. " -> unmodeled in 0.5.5")
									clonedDoc.ascendancy = ""
								end
								appendUnique(pending.unmodeled, "class:" .. tostring(clonedParams.className or fb.canonicalClass) .. " -> fallback:" .. fb.fallbackClass)
								clonedParams.className = fb.fallbackClass
								modified = true
							end
						end
						if modified then
							clonedParams.build = clonedDoc
							clonedParams.json = nil
							effectiveParams = clonedParams
						end
					end
				end

				local ok, res = pcall(origLoadGggBuild, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				flushPendingImportMeta(pending, params and params.slot)
				if type(res) == "table" then
					if #pending.unmodeled > 0 then
						res.unmodeled10Elements = pending.unmodeled
					end
					if #pending.renamedGems > 0 then
						res.renamedGems10 = pending.renamedGems
					end
				end
				return res
			end
		end
	end

	-- Collect active quality-clamped items & 1.0 import resilience metadata for get_build_summary / audit_build.
	local function collectOverlay10Report(build)
		local meta = build and build.savers and build.savers.Poe2Brain
		local unmodeled = {}
		local renamed = {}
		if type(meta) == "table" then
			for _, v in ipairs(meta.unmodeled10Elements or {}) do
				appendUnique(unmodeled, v)
			end
			for _, v in ipairs(meta.renamedGems10 or {}) do
				appendUnique(renamed, v)
			end
		end
		-- Also hydrate from xmlSectionList when ensureSlot reloaded a slot directly via local loadEngineFromXML
		if build and type(build.xmlSectionList) == "table" then
			for _, node in ipairs(build.xmlSectionList) do
				if type(node) == "table" and node.elem == "Poe2Brain" and type(node.attrib) == "table" then
					for _, v in ipairs(ctx.splitPipeList(node.attrib.unmodeled10Elements) or {}) do
						appendUnique(unmodeled, v)
					end
					for _, v in ipairs(ctx.splitPipeList(node.attrib.renamedGems10) or {}) do
						appendUnique(renamed, v)
					end
				end
			end
			if (#unmodeled > 0 or #renamed > 0) and (not meta or not meta.unmodeled10Elements) and ctx.setPoe2BrainMeta then
				ctx.setPoe2BrainMeta({
					unmodeled10Elements = (#unmodeled > 0) and unmodeled or nil,
					renamedGems10 = (#renamed > 0) and renamed or nil,
				})
			end
		end
		local clamped = {}
		local itemsTab = build and build.itemsTab
		if itemsTab and type(itemsTab.orderedSlots) == "table" then
			for _, slot in ipairs(itemsTab.orderedSlots) do
				if slot and (slot.selItemId or 0) ~= 0 then
					local item = itemsTab.items and itemsTab.items[slot.selItemId]
					if item then
						if type(item._p10QualityClamped) == "table" then
							clamped[#clamped + 1] = {
								slot = slot.slotName,
								name = item.name or item.baseName or "",
								originalQuality = item._p10QualityClamped.original,
								clampedQuality = item._p10QualityClamped.clamped,
							}
						end
						if type(item._p10ProxyBaseFrom) == "string" and item._p10ProxyBaseFrom ~= "" then
							appendUnique(unmodeled, "unknown_base:" .. item._p10ProxyBaseFrom .. " -> proxy:" .. tostring(item.baseName or ""))
						end
					end
				end
			end
		end
		return unmodeled, renamed, clamped
	end

	-- Intercept methods.get_build_summary and methods.audit_build when stats.lua registers them later,
	-- without modifying stats.lua.
	do
		local existingMt = getmetatable(methods) or {}
		local prevNewIndex = existingMt.__newindex
		existingMt.__newindex = function(tbl, key, val)
			if (key == "get_build_summary" or key == "audit_build") and type(val) == "function" then
				local wrapped = function(params)
					local out = val(params)
					if type(out) == "table" and ctx.build then
						local unmodeled, renamed, clamped = collectOverlay10Report(ctx.build)
						out.unmodeled10Elements = unmodeled
						out.renamedGems10 = renamed
						out.qualityClampedItems = clamped
					end
					return out
				end
				rawset(tbl, key, wrapped)
				return
			end
			if type(prevNewIndex) == "function" then
				prevNewIndex(tbl, key, val)
			else
				rawset(tbl, key, val)
			end
		end
		setmetatable(methods, existingMt)
	end

	-- Rebuild items whose parsed state depends on 1.0 overlay (quality > 50, reworked uniques,
	-- Targes, Body Armour with Fox Idol, Rune of Liberation, Melancholy Jewels).
	local function rebuildOverlayAffectedItems(build)
		if not build or not build.itemsTab or type(build.itemsTab.items) ~= "table" then
			return
		end
		for _, item in pairs(build.itemsTab.items) do
			if type(item) == "table" and item.base then
				local isTarge = item.base.tags and item.base.tags.str_dex_shield == true
				local isBody = item.type == "Body Armour"
				local isTimeLostJewel = item.type == "Jewel" and type(item.raw) == "string" and item.raw:lower():find("upgrades radius to very large", 1, true) ~= nil
				local isUnique = item.rarity == "UNIQUE" or item.rarity == "RELIC"
				local isHighQuality = (item._p10BaseQuality ~= nil and item._p10BaseQuality > 50)
					or (item.quality ~= nil and item.quality > 50)
					or item._p10QualityClamped ~= nil
				local hasLibRune = item._p10HasRuneOfLiberation == true
					or itemHasRune(item, "Rune of Liberation")
					or itemHasRune(item, "Rune of Acrobatics")
				if isTarge or isBody or isTimeLostJewel or isUnique or isHighQuality or hasLibRune then
					item._p10BondedCacheKey = nil
					item.activeBondedState = nil
					if isTimeLostJewel and item.ParseRaw and item.raw then
						pcall(item.ParseRaw, item, item.raw)
					elseif item.BuildModList then
						pcall(item.BuildModList, item)
					end
				end
			end
		end
	end

	local function applyPatchOverlayMode(newMode, opts)
		local requested = parseOverlayMode(newMode)
		local prevRequested = ctx.patchOverlayRequested
		ctx.patchOverlayRequested = requested
		local build = ctx.build
		local effective = getEffectivePatchOverlay()
		local changed = (prevRequested ~= requested)
		if useSixCharmSlots() and build and build.itemsTab then
			ensureOverlayCharmSlots(build.itemsTab)
		end
		if changed or (opts and opts.forceRefresh) then
			if GlobalCache and GlobalCache.cachedData then
				wipeGlobalCache()
			end
			syncAllLoadedTrees10(build)
			if build and build.configTab and type(build.configTab.BuildModList) == "function" then
				pcall(build.configTab.BuildModList, build.configTab)
			end
			rebuildOverlayAffectedItems(build)
			if not (opts and opts.skipRefresh) and build then
				ctx.refreshBuild()
			end
		end
		return {
			requested = requested,
			effective = effective,
			changed = changed,
			treeVersion = getTreeVersion(build),
			hasNative10Data = hasNative10Data,
			autoDisabledByNativeData = hasNative10Data and requested == "1.0",
		}
	end

	methods.set_patch_overlay = function(params)
		params = params or {}
		local slotName = ctx.normalizeSlotName(params, "slot")
		if ctx.slots[slotName] then
			ctx.ensureSlot(slotName, false)
		end
		local rawMode = params.mode
		if rawMode == nil then rawMode = params.patchOverlay end
		if rawMode == nil then rawMode = params.overlay end
		if rawMode == nil and params.enabled ~= nil then rawMode = params.enabled end
		local info = applyPatchOverlayMode(rawMode, { forceRefresh = params.forceRefresh == true })
		return {
			ok = true,
			slot = slotName,
			requested = info.requested,
			patchOverlay = info.effective,
			changed = info.changed,
			treeVersion = info.treeVersion,
			hasNative10Data = info.hasNative10Data,
			autoDisabledByNativeData = info.autoDisabledByNativeData,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.REMOVED_SUPPORTS_1_0 = REMOVED_SUPPORTS_1_0
	ctx.parseOverlayMode = parseOverlayMode
	ctx.getEffectivePatchOverlay = getEffectivePatchOverlay
	ctx.isPatch10OverlayActive = isPatch10OverlayActive
	ctx.is10SocketBoundRune = is10SocketBoundRune
	ctx.useSixCharmSlots = useSixCharmSlots
	ctx.ensureOverlayCharmSlots = ensureOverlayCharmSlots
	ctx.getOverlayNodesInRadius = getOverlayNodesInRadius
	ctx.applyPatchOverlayMode = applyPatchOverlayMode
end
