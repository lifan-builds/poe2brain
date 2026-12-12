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

	-- Probe the original parser before installing the 1.0 parsing hook.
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
		ensureOverlayCharmSlots = ensureOverlayCharmSlots,
		origParseMod = origParseMod,
		upstreamHandlesArcaneArcheryWand = upstreamHandlesArcaneArcheryWand,
		upstreamHandlesWitheringDisintegration = upstreamHandlesWitheringDisintegration,
	}
end
