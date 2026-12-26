-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Extend mod parsing and combat options, then synchronize loaded and future trees.

return function(ctx, core, parseOverlay10ModLine)
	local common = ctx.common
	local normKey = core.normKey
	local makeMod = core.makeMod
	local isPatch10OverlayActive = core.isPatch10OverlayActive
	local origParseMod = core.origParseMod

	-- Native grant parsing can select a same-name support (Crater) or miss a hidden
	-- effect entirely. Exclude both primary and secondary effects of socketable gems.
	local itemTriggers = {}
	if core.hasNative10Data then
		local gemEffects = {}
		for _, gem in pairs(ctx.data.gems) do
			gemEffects[gem.grantedEffectId] = true
			for _, effect in ipairs(gem.additionalGrantedEffects or {}) do
				gemEffects[effect.id] = true
			end
		end
		for id, effect in pairs(ctx.data.skills) do
			if id:match("^Triggered.+Player$") and not gemEffects[id] and not effect.support then
				itemTriggers[effect.name] = id
			end
		end
	end

	local function parseTriggeredGrant(line, native)
		local level, name = line:match("^Grants Skill: Level (%d+) (.+)$")
		local id = itemTriggers[name or line:match("^Grants Skill: (.+)$")]
		if not id then return end
		-- Preserve real native actives like Ice Fragments.
		if native and native.name == "ExtraSkill" and not ctx.data.skills[native.value.skillId].support then
			return
		end
		return { makeMod("ExtraSkill", "LIST", { skillId = id, level = tonumber(level) or 1 }) }
	end

	-- Minimal self-retiring 1.0 mod-line fallback for native 1.0 data (zero dependency on legacy_mods.lua).
	-- Runs ONLY after origParseMod fails to parse a line cleanly, so upstream ModParser always wins first.
	local function parseNative10GapLine(line)
		if type(line) ~= "string" or line == "" then
			return nil
		end
		local low = normKey(line)
		local trapLimit = low:match("^([%+%-]%d+) to trap limit$")
		if trapLimit then
			return { makeMod("ActiveTrapLimit", "BASE", tonumber(trapLimit), 0, 0) }
		end
		local lifePct = low:match("^attacks gain added physical damage equal to (%d+)%% of their life cost$")
		if lifePct then
			local cost = { type = "PercentStat", stat = "LifeCost", percent = tonumber(lifePct), floor = true }
			return {
				makeMod("PhysicalMin", "BASE", 1, ModFlag.Attack, 0, cost),
				makeMod("PhysicalMax", "BASE", 1, ModFlag.Attack, 0, cost),
			}
		end
		local castTime = low:match("^spells have %+([%d%.]+) seconds? to total cast time$")
		if castTime then
			return { makeMod("TotalCastTime", "BASE", tonumber(castTime), ModFlag.Spell, 0) }
		end
		if low == "charms cannot be used" then
			return { makeMod("CharmsCannotBeUsed10", "FLAG", true, 0, 0) }
		end
		if low == "increases and reductions to light radius also apply to ignite magnitude" then
			return { makeMod("LightRadiusAppliesToIgniteMagnitude10", "FLAG", true, 0, 0) }
		end
		if low == "chaos resistance of enemies in your presence is 0"
			or low == "chaos resistance of enemies in your presence is 0%" then
			return {
				makeMod(
					"EnemyModifier",
					"LIST",
					{ mod = makeMod("ChaosResist", "OVERRIDE", 0, 0, 0) },
					0,
					0,
					{ type = "Condition", var = "EnemyInPresence" }
				),
			}
		end
		if low == "pain attunement"
			or low == "deal 20% more damage for 8 seconds when you are hit by an enemy when on low life" then
			return { makeMod("PainAttunement10", "FLAG", true, 0, 0) }
		end
		if low == "hits against you have 50% more critical damage bonus" then
			return { makeMod("PainAttunement10EnemyCrit", "FLAG", true, 0, 0) }
		end
		if low == "unwavering stance"
			or low == "movement speed bonus from sprinting is halved"
			or low == "sprint bonus is halved" then
			return { makeMod("UnwaveringStance10", "FLAG", true, 0, 0) }
		end
		if low == "hits taken while sprinting only cause 35% heavy stun buildup" then
			return { makeMod("UnwaveringStance10SprintStun", "FLAG", true, 0, 0) }
		end
		if low == "embrace the night"
			or low == "base maximum nightguard is 100"
			or low == "+10 to maximum nightguard per level" then
			return { makeMod("EmbraceTheNight10", "FLAG", true, 0, 0) }
		end
		if low == "if you would lose energy shield or life from taking damage, reserve that much nightguard instead if able"
			or low == "nightguard reservation lasts for 5 seconds" then
			return { makeMod("EmbraceTheNight10Reservation", "FLAG", true, 0, 0) }
		end
		if low == "indomitable will"
			or low == "modifiers which add a percentage of maximum energy shield to your stun or ailment threshold add a percentage of maximum mana to your stun or ailment threshold instead" then
			return { makeMod("IndomitableWill10", "FLAG", true, 0, 0) }
		end
		return nil
	end

	do
		if type(modLib) == "table" and type(origParseMod) == "function" then
			modLib.parseMod = function(line, isComb)
				if core.upstreamHandlesIndomitableWill then
					line = line:gsub("^Gain additional Stun Threshold equal to (%d+)%% of maximum Energy Shield$", "Add %1%% of maximum Energy Shield to your Stun Threshold")
				end
				if isPatch10OverlayActive(ctx.build) and parseOverlay10ModLine then
					local customList = parseOverlay10ModLine(line)
					if customList then
						return copyTable(customList), nil
					end
				end
				local list, extra = origParseMod(line, isComb)
				if core.hasNative10Data and line:sub(1, 14) == "Grants Skill: " then
					local grant = parseTriggeredGrant(line, list and list[1])
					if grant then return grant, nil end
				end
				if core.hasNative10Data and (not list or #list == 0 or extra ~= nil) then
					local gapList = parseNative10GapLine(line)
					if gapList then
						return copyTable(gapList), nil
					end
				end
				return list, extra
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

	local activeTreeLineParser = parseOverlay10ModLine or (core.hasNative10Data and parseNative10GapLine) or nil

	local function nodeHasOverlay10Lines(node)
		if not activeTreeLineParser or type(node) ~= "table" or type(node.sd) ~= "table" or #node.sd == 0 then
			return false
		end
		for i, line in ipairs(node.sd) do
			if activeTreeLineParser(line) ~= nil then
				return true
			end
			if node.sd[i + 1] then
				local comb = tostring(line) .. " " .. tostring(node.sd[i + 1])
				if activeTreeLineParser(comb) ~= nil then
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
					if activeTreeLineParser and nodeHasOverlay10Lines(node) then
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
								if activeTreeLineParser and nodeHasOverlay10Lines(sw) then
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

	return syncAllLoadedTrees10
end
