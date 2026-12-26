-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Shared helpers, mode and import metadata, charm slots and upstream capabilities.

return function(ctx, catalog)
	local common = ctx.common
	local data = ctx.data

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
		catalog.ORIG_INEVITABLE_CRIT_PER_REROLL == -50
		or catalog.ORIG_AILMENT_CONSTANTS.IgniteDurationBase == 5
		or (catalog.ORIG_AILMENT_CONSTANTS.PoisonDurationBase == 4 and catalog.ORIG_AILMENT_CONSTANTS.BleedDurationBase == 8)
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
		local mapped = catalog.RENAMED_GEMS_1_0_TO_0_5[k] or catalog.RENAMED_GEMS_1_0_TO_0_5[stripped]
		if not mapped and (isSupportHint or hadSupportSuffix) then
			mapped = catalog.RENAMED_SUPPORT_ONLY_1_0_TO_0_5[k] or catalog.RENAMED_SUPPORT_ONLY_1_0_TO_0_5[stripped]
		end
		if not mapped then
			return nil
		end
		if not hasGemNameInData(mapped) and catalog.GEM_TARGET_FALLBACKS_0_5[mapped] then
			mapped = catalog.GEM_TARGET_FALLBACKS_0_5[mapped]
		end
		return mapped
	end

	local function resolveClass10Fallback(name)
		if type(name) ~= "string" or name == "" then
			return nil
		end
		return catalog.CLASS_1_0_FALLBACKS[normKey(name)]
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
			if catalog.RENAMED_BASES_1_0_TO_0_5[lowBase] and hasItemBaseName(data, catalog.RENAMED_BASES_1_0_TO_0_5[lowBase]) then
				return catalog.RENAMED_BASES_1_0_TO_0_5[lowBase], true
			end
			for _, rule in ipairs(catalog.PROXY_BASE_SUFFIX_RULES) do
				if lowBase:find(rule[1], 1, true) then
					if hasItemBaseName(data, rule[2]) then
						return rule[2], false
					end
				end
			end
		end
		if type(itemClass) == "string" and itemClass ~= "" then
			local lowCls = normKey(itemClass)
			local mapped = catalog.PROXY_BASE_BY_ITEM_CLASS[lowCls]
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
		local lookupName = catalog.RENAMED_RUNES_1_0_TO_0_5[low] or runeName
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

	-- Boot-time capability probes for 1.0 calculation rules not yet updated in PoB2 868135ae.
	-- Each auto-retires as soon as upstream PoB2 lands the corresponding rule, and stays off
	-- when legacy_bridge explicitly runs set_patch_overlay("off").
	local legacyExposure20 = false
	do
		local f = io.open("Modules/ConfigOptions.lua", "r")
		if f then
			local txt = f:read("*a") or ""
			f:close()
			if txt:find('"FireExposure", "BASE", 20', 1, true) then
				legacyExposure20 = true
			end
		end
	end

	local legacySorceryWardCap = true
	do
		local sw = data and data.skills and data.skills["SorceryWardPlayer"]
		local sm = sw and sw.statSets and sw.statSets[1] and sw.statSets[1].statMap
		local list = sm and sm["aegis_unique_shield_max_value_from_%_armour_evasion"]
		if type(list) == "table" and type(list[1]) == "table" then
			for _, tag in ipairs(list[1]) do
				if type(tag) == "table" and tag.type == "PercentStat" and type(tag.limit) == "number" and tag.limit <= 5000 then
					legacySorceryWardCap = false
					break
				end
			end
		end
	end

	local calcDefenceScalesFocus = false
	do
		local f = io.open("Modules/CalcDefence.lua", "r")
		if f then
			local txt = f:read("*a") or ""
			f:close()
			if txt:find("EffectOfBonusesFromFocus", 1, true) then
				calcDefenceScalesFocus = true
			end
		end
	end

	local itemHasQualityCap50 = false
	do
		local f = io.open("Classes/Item.lua", "r")
		if f then
			local txt = f:read("*a") or ""
			f:close()
			if txt:find("m_min(self.quality, 50)", 1, true) or txt:find("math.min(self.quality, 50)", 1, true) then
				itemHasQualityCap50 = true
			end
		end
	end

	local legacyUniquesData = false
	do
		local f = io.open("Data/Uniques/sceptre.lua", "r")
		if f then
			local txt = f:read("*a") or ""
			f:close()
			if txt:find("Palm of the Dreamer", 1, true) and not txt:find("100%% reduced Spirit") then
				legacyUniquesData = true
			end
		end
	end

	local function useExposure30()
		return legacyExposure20 and (hasNative10Data or isPatch10OverlayActive())
	end

	local function useSorceryWardCap10()
		return legacySorceryWardCap and (hasNative10Data or isPatch10OverlayActive())
	end

	local function useFocusArmourScale10()
		return (not calcDefenceScalesFocus) and (hasNative10Data or isPatch10OverlayActive())
	end

	local function useQualityCap50()
		return (not itemHasQualityCap50) and (hasNative10Data or isPatch10OverlayActive())
	end

	local function useSocketBoundTattoos10()
		return hasNative10Data or isPatch10OverlayActive()
	end

	local function useUniqueFixes10()
		return legacyUniquesData and (hasNative10Data or isPatch10OverlayActive())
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

	-- Probe the original parser before installing the 1.0 parsing hook.
	local origParseMod = (type(modLib) == "table" and type(modLib.parseMod) == "function") and modLib.parseMod or nil

	-- Forward-guards: detect which 1.0 keystones upstream PoB2 ModParser already parses cleanly
	-- so our hooks never double-apply once upstream merges individual keystone handlers.
	local function origParsesCleanly(line)
		if not origParseMod then
			return false
		end
		local list, extra = origParseMod(line)
		return type(list) == "table" and #list > 0 and not extra
	end

	local upstreamHandlesArcaneArcheryWand = origParsesCleanly("50% less bonuses gained from Equipped Wand")
	local upstreamHandlesWitheringDisintegration = origParsesCleanly("Withered you inflict also increases Chaos Hit Damage Taken")
	local upstreamHandlesPainAttunement = hasNative10Data and origParsesCleanly("Deal 20% more Damage for 8 seconds when you are Hit by an Enemy when on Low Life")
	local upstreamHandlesUnwaveringStance = origParsesCleanly("Movement Speed bonus from Sprinting is halved")
	-- A modern parser can load a legacy tree where the keystone only
	-- exists as a custom overlay modifier, without native Spirit removal.
	local upstreamHandlesEmbraceTheNight = hasNative10Data and origParsesCleanly("+10 to Maximum Nightguard per Level")
	local upstreamHandlesIndomitableWill = hasNative10Data and origParsesCleanly(
		"Modifiers which add a percentage of maximum Energy Shield to your Stun or Ailment Threshold add a percentage of maximum Mana to your Stun or Ailment Threshold instead"
	)

	local function useKeystoneFixes10(build)
		local anyMissing = not (
			upstreamHandlesPainAttunement
			and upstreamHandlesUnwaveringStance
			and upstreamHandlesEmbraceTheNight
			and upstreamHandlesIndomitableWill
		)
		if not anyMissing then
			return false
		end
		if isPatch10OverlayActive() then
			return true
		end
		return hasNative10Data and getTreeVersion(build) ~= "0_5"
	end

	return {
		normKey = normKey,
		makeMod = makeMod,
		appendUnique = appendUnique,
		recordPendingUnmodeled = recordPendingUnmodeled,
		recordPendingRenamedGem = recordPendingRenamedGem,
		parseOverlayMode = parseOverlayMode,
		hasNative10Data = hasNative10Data,
		getTreeVersion = getTreeVersion,
		getEffectivePatchOverlay = getEffectivePatchOverlay,
		isPatch10OverlayActive = isPatch10OverlayActive,
		resolveRenamedGem10 = resolveRenamedGem10,
		resolveClass10Fallback = resolveClass10Fallback,
		findTreeClassIdByName = findTreeClassIdByName,
		hasItemBaseName = hasItemBaseName,
		resolveProxyBase10 = resolveProxyBase10,
		is10SocketBoundRune = is10SocketBoundRune,
		threeCharmCap = threeCharmCap,
		useSixCharmSlots = useSixCharmSlots,
		useUmbralWell10 = useUmbralWell10,
		useExposure30 = useExposure30,
		useSorceryWardCap10 = useSorceryWardCap10,
		useFocusArmourScale10 = useFocusArmourScale10,
		useQualityCap50 = useQualityCap50,
		useSocketBoundTattoos10 = useSocketBoundTattoos10,
		useUniqueFixes10 = useUniqueFixes10,
		useKeystoneFixes10 = useKeystoneFixes10,
		ensureOverlayCharmSlots = ensureOverlayCharmSlots,
		origParseMod = origParseMod,
		upstreamHandlesArcaneArcheryWand = upstreamHandlesArcaneArcheryWand,
		upstreamHandlesWitheringDisintegration = upstreamHandlesWitheringDisintegration,
		upstreamHandlesPainAttunement = upstreamHandlesPainAttunement,
		upstreamHandlesUnwaveringStance = upstreamHandlesUnwaveringStance,
		upstreamHandlesEmbraceTheNight = upstreamHandlesEmbraceTheNight,
		upstreamHandlesIndomitableWill = upstreamHandlesIndomitableWill,
	}
end
