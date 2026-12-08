-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/patch_1_0_overlay.lua
-- Path of Exile 2 1.0.0 ("Conquerors of Wraeclast") calculation overlay.
-- Official reference: https://pathofexile2.com/community/post/683
--
-- Strictly non-invasive: never mutates cached upstream PathOfBuilding-PoE2 files.
-- Default mode is "1.0" ON whenever loaded PoB2 treeVersion < 1_0; auto-disables cleanly
-- once upstream PoB2 ships TreeData/1_0 (set_patch_overlay("off") remains callable for A/B diffs).

return function(ctx)
	local common = ctx.common
	local data = ctx.data
	local methods = ctx.methods
	local safeNum = ctx.safeNum

	-- Save upstream 0.5.5 baseline ailment constants so OFF mode and cleanup always restore them.
	local ORIG_AILMENT_CONSTANTS = {
		PoisonDurationBase = data and data.misc and data.misc.PoisonDurationBase or 2,
		BleedPercentBase = data and data.misc and data.misc.BleedPercentBase or 0.15,
		BleedDurationBase = data and data.misc and data.misc.BleedDurationBase or 5,
		IgniteDurationBase = data and data.misc and data.misc.IgniteDurationBase or 4,
	}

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

	local function getTreeVersion(build)
		local b = build or ctx.build
		return (b and b.spec and b.spec.treeVersion) or latestTreeVersion or "0_5"
	end

	local function isTreeAtLeast10(build)
		local tv = tostring(getTreeVersion(build) or "0_5")
		local maj = tonumber(tv:match("^(%d+)_")) or 0
		return maj >= 1
	end

	local function getEffectivePatchOverlay(build)
		if isTreeAtLeast10(build) then
			return "off"
		end
		return ctx.patchOverlayRequested == "off" and "off" or "1.0"
	end

	local function isPatch10OverlayActive(build)
		return getEffectivePatchOverlay(build) == "1.0"
	end

	local function is10SocketBoundRune(runeName)
		if type(runeName) ~= "string" or runeName == "" or runeName == "None" then
			return false
		end
		local low = runeName:lower()
		if low == "astrid's creativity" or low:sub(1, 10) == "legacy of " then
			return true
		end
		local runeData = data and data.itemMods and data.itemMods.Runes and data.itemMods.Runes[runeName]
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

	-- Ensure Charm 4..6 slots exist on an ItemsTab instance (preserving orderedSlots order).
	local function ensureOverlayCharmSlots(itemsTab)
		if not itemsTab or type(itemsTab.slots) ~= "table" then
			return false
		end
		local added = false
		local charm3 = itemsTab.slots["Charm 3"]
		if not charm3 then
			return false
		end
		local prevSlot = charm3
		-- Locate insertion point right after Charm 3 in orderedSlots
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

	-- Hook ItemsTab.New / CreateItemSet / Load so builds created or loaded from XML while 1.0 overlay is active natively expose Charm 4..6.
	do
		local itemsTabCls = common.classes.ItemsTab
		if type(itemsTabCls) == "table" then
			local origItemsTabNew = itemsTabCls.New
			if type(origItemsTabNew) == "function" then
				function itemsTabCls:New(...)
					local res = origItemsTabNew(self, ...)
					if ctx.patchOverlayRequested ~= "off" and not isTreeAtLeast10(self.build) then
						ensureOverlayCharmSlots(self)
					end
					return res
				end
			end
			local origCreateItemSet = itemsTabCls.CreateItemSet
			if type(origCreateItemSet) == "function" then
				function itemsTabCls:CreateItemSet(...)
					if ctx.patchOverlayRequested ~= "off" and not isTreeAtLeast10(self.build) then
						ensureOverlayCharmSlots(self)
					end
					return origCreateItemSet(self, ...)
				end
			end
			local origItemsTabLoad = itemsTabCls.Load
			if type(origItemsTabLoad) == "function" then
				function itemsTabCls:Load(...)
					if ctx.patchOverlayRequested ~= "off" and not isTreeAtLeast10(self.build) then
						ensureOverlayCharmSlots(self)
					end
					return origItemsTabLoad(self, ...)
				end
			end
		end
	end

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
		for _, rn in ipairs(item.runes) do
			if rn == targetName then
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

	-- Hook Item:BuildModList for:
	--   1. Targe (str_dex_shield) implicit Raise Shield -> Parry (ParryPlayer)
	--   2. Ancient Potent Liquid Melancholy: Very Large (4) -> Large (3) + -25% Small Passives in Radius
	do
		local prevBuildModList = common.classes.Item.BuildModList
		function common.classes.Item:BuildModList(...)
			prevBuildModList(self, ...)
			if not isPatch10OverlayActive(ctx.build) then
				return
			end
			-- 1. Targe Parry skill grant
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
			-- 2. Ancient Potent Liquid Melancholy downgrade (Very Large -> Large + -25% small passives)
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

	-- Hook Item:GetActiveModListForSlotNum to strip Fox Idol's self-bonded modifier on Body Armour.
	do
		local origGetActive = common.classes.Item.GetActiveModListForSlotNum
		if type(origGetActive) == "function" then
			function common.classes.Item:GetActiveModListForSlotNum(slotNum, canUseBonded)
				local overlayOn = isPatch10OverlayActive(ctx.build)
				local stripFox = overlayOn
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
				if not stripFox then
					return origGetActive(self, slotNum, canUseBonded)
				end
				local savedLists = {}
				for idx, modLine in ipairs(self.runeModLines or {}) do
					if isFoxIdolSelfBondedLine(modLine) and modLine.bondedModList then
						savedLists[idx] = modLine.bondedModList
						modLine.bondedModList = nil
					end
				end
				local ok, res = pcall(origGetActive, self, slotNum, canUseBonded)
				for idx, origList in pairs(savedLists) do
					self.runeModLines[idx].bondedModList = origList
				end
				if not ok then
					error(res, 0)
				end
				return res
			end
		end
	end

	-- Scoped data.misc swap with nesting depth guard (zero leak on error or OFF mode).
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

	-- Helper: detect Withering Disintegration (allocated node, ModDB flag, or Custom Mod line)
	local function hasWitheringDisintegration(env)
		if env.modDB and type(env.modDB.Flag) == "function" and env.modDB:Flag(nil, "WitheringDisintegration") then
			return true
		end
		for _, node in pairs(env.allocNodes or {}) do
			if type(node) == "table" and type(node.dn) == "string" then
				if node.dn:lower() == "withering disintegration" then
					return true
				end
			end
		end
		local customLow = getEnvCustomModsText(env):lower()
		if customLow ~= "" then
			if customLow:find("withering disintegration", 1, true)
				or customLow:find("withered you inflict also increased chaos hit damage taken", 1, true)
				or customLow:find("withered you inflict also increases chaos hit damage taken", 1, true) then
				return true
			end
		end
		return false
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

		local pragmatism = hasPragmatismEquipped(env)
		if pragmatism then
			-- 1.0 Pragmatism: "Charms cannot be used" (grants passive Wildwood Empowerment instead).
			-- Strip any active charm buffs merged by upstream CalcPerform.lua and clear UsingCharm conditions.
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

	local function applyWithered10(env)
		if env._p10WitheredApplied then
			return
		end
		env._p10WitheredApplied = true

		local enemyDB = env.enemyDB or (env.enemy and env.enemy.modDB)
		local playerDB = env.player and env.player.modDB
		local hasWD = hasWitheringDisintegration(env)
		local hasBF = hasBlackflameEquipped(env)

		-- 1. Rewrite enemy-side Withered (ChaosDamageTaken -> DamageTakenOverTime)
		if enemyDB then
			local removedEnemy = extractModsByPredicate(enemyDB, "ChaosDamageTaken", function(m)
				return m and m.source == "Withered" and m.type == "INC"
			end)
			for _, entry in ipairs(removedEnemy) do
				local m = entry.mod
				local targetDB = entry.store or enemyDB
				local effect = m.value
				local stackTag = { type = "Multiplier", var = "WitheredStack", limit = 10 }
				targetDB:NewMod("DamageTakenOverTime", "INC", effect, "Withered", stackTag)
				if hasWD then
					targetDB:NewMod("ChaosDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
				end
				if hasBF then
					targetDB:NewMod("FireDamageTaken", "INC", effect, "Withered", ModFlag.Hit, stackTag)
				end
			end
			if hasWD then
				-- "You deal no Damage over Time" (applies even if Withered stacks are 0)
				if playerDB then
					playerDB:NewMod("Damage", "MORE", -100, "Withering Disintegration", ModFlag.Dot)
				end
				enemyDB:NewMod("DamageTakenOverTime", "MORE", -100, "Withering Disintegration")
			end
		end

		-- 2. Rewrite self-side Withered on player (ChaosDamageTaken -> DamageTakenOverTime)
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
								-- Clone mod entry instead of mutating shared configTab/skill mod tables in-place.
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

	local function prepareCritWeakness10(env)
		if env._p10CritWeaknessPrepared then
			return
		end
		env._p10CritWeaknessPrepared = true
		env._p10CritWeaknessFlat = 0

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
		-- Persist onto parent (cachedEnemyDB) so calcs.calcFullDPS reusing cachedEnemyDB gets exact flat crit!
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
	end

	-- Install surgical wrappers on PoB2's shared `calcs` module table (zero file mutation).
	local calcsMod = package.loaded["Modules.CalcBase"] or require("Modules.Calcs")
	if type(calcsMod) == "table" then
		local origInitEnv = calcsMod.initEnv
		if type(origInitEnv) == "function" then
			function calcsMod.initEnv(build, mode, override, specEnv)
				if isPatch10OverlayActive(build) and build and build.itemsTab then
					ensureOverlayCharmSlots(build.itemsTab)
				end
				local env, cachedPlayerDB, cachedEnemyDB, cachedMinionDB = origInitEnv(build, mode, override, specEnv)
				if env and isPatch10OverlayActive(build) then
					stripSocketBoundTattoos10(env, build)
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
				if actor == env.player and isPatch10OverlayActive(env and env.build) then
					applyCharms10(env)
					applyWithered10(env)
					applyExposure10(env)
					prepareCritWeakness10(env)
				end
				return origDefence(env, actor)
			end
		end

		local origOffence = calcsMod.offence
		if type(origOffence) == "function" then
			function calcsMod.offence(env, actor, activeSkill)
				local active = isPatch10OverlayActive(env and env.build)
				if not active then
					return origOffence(env, actor, activeSkill)
				end
				local pushed = pushAilmentConstants(true)
				-- Idempotent guards in case direct calcs.offence fast-path was invoked without calcs.defence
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

				local ok, res = pcall(origOffence, env, actor, activeSkill)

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

	-- Rebuild items whose parsed state depends on 1.0 overlay (Targes, Body Armour with Fox Idol, Melancholy Jewels).
	local function rebuildOverlayAffectedItems(build)
		if not build or not build.itemsTab or type(build.itemsTab.items) ~= "table" then
			return
		end
		for _, item in pairs(build.itemsTab.items) do
			if type(item) == "table" and item.base then
				local isTarge = item.base.tags and item.base.tags.str_dex_shield == true
				local isBody = item.type == "Body Armour"
				local isTimeLostJewel = item.type == "Jewel" and type(item.raw) == "string" and item.raw:lower():find("upgrades radius to very large", 1, true) ~= nil
				if isTarge or isBody or isTimeLostJewel then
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

	-- Radius jewel coordinate helper for 1.0 (-30% radius = 0.70x linear, 0.49x squared) without mutating TreeData.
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
		local distMult = (data and data.gameConstants and data.gameConstants["PassiveTreeJewelDistanceMultiplier"]) or 1
		local innerScaled = (radInfo.inner or 0) * 0.70 * distMult
		local outerScaled = (radInfo.outer or 0) * 0.70 * distMult
		local innerSq = innerScaled * innerScaled
		local outerSq = outerScaled * outerScaled
		local filtered = {}
		local treeNodes = (build and build.spec and build.spec.nodes) or {}
		-- Scan all nodes within the unscaled outer radius (or full spec if inner ring shifted inward below unscaled inner)
		for nid, node in pairs(treeNodes) do
			if type(nid) == "number" and type(node) == "table" and node.x and node.y and nid ~= sockNode.id then
				local isProxy = node.group and node.group.isProxy
				if not isProxy and not node.OnlyImage and not node.isSocket and not node.ascendancyName and node.type ~= "ClassStart" and node.type ~= "Mastery" then
					local dx = node.x - sockNode.x
					local dy = node.y - sockNode.y
					local dSq = dx * dx + dy * dy
					if dSq <= outerSq and dSq >= innerSq then
						filtered[nid] = node
					end
				end
			end
		end
		return filtered
	end

	local function applyPatchOverlayMode(newMode, opts)
		local requested = parseOverlayMode(newMode)
		local prevRequested = ctx.patchOverlayRequested
		ctx.patchOverlayRequested = requested
		local build = ctx.build
		local effective = getEffectivePatchOverlay(build)
		local changed = (prevRequested ~= requested)
		if effective == "1.0" and build and build.itemsTab then
			ensureOverlayCharmSlots(build.itemsTab)
		end
		if changed or (opts and opts.forceRefresh) then
			if GlobalCache and GlobalCache.cachedData then
				wipeGlobalCache()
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
			autoDisabledByTree = isTreeAtLeast10(build) and (requested == "1.0"),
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
			autoDisabledByTree = info.autoDisabledByTree,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.REMOVED_SUPPORTS_1_0 = REMOVED_SUPPORTS_1_0
	ctx.parseOverlayMode = parseOverlayMode
	ctx.isTreeAtLeast10 = isTreeAtLeast10
	ctx.getEffectivePatchOverlay = getEffectivePatchOverlay
	ctx.isPatch10OverlayActive = isPatch10OverlayActive
	ctx.is10SocketBoundRune = is10SocketBoundRune
	ctx.ensureOverlayCharmSlots = ensureOverlayCharmSlots
	ctx.rebuildOverlayAffectedItems = rebuildOverlayAffectedItems
	ctx.getOverlayNodesInRadius = getOverlayNodesInRadius
	ctx.applyPatchOverlayMode = applyPatchOverlayMode
end
