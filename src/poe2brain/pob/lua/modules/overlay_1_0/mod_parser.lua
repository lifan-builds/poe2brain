-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Extend mod parsing and combat options, then synchronize loaded and future trees.

return function(ctx, core)
	local common = ctx.common
	local normKey = core.normKey
	local makeMod = core.makeMod
	local isPatch10OverlayActive = core.isPatch10OverlayActive
	local origParseMod = core.origParseMod
	local upstreamHandlesArcaneArcheryWand = core.upstreamHandlesArcaneArcheryWand
	local upstreamHandlesWitheringDisintegration = core.upstreamHandlesWitheringDisintegration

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

	return syncAllLoadedTrees10
end
