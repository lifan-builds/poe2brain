-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Scoped calculation constants and hooks for the shared PoB2 calculation engine.

return function(ctx, catalog, core, items)
	local common = ctx.common
	local data = ctx.data
	-- Misc.lua exports the base trap limit under gameConstants, while
	-- CalcSetup looks it up in characterConstants before applying bonuses.
	data.characterConstants.TrapBaseLimit = data.gameConstants.TrapBaseLimit
	-- CalcOffence inherits a bolt's cost from its ammo effect. In native 1.0
	-- some gems store it only on the bolt, so the first calculation erases it.
	if core.hasNative10Data then
		for _, gem in pairs(data.gems) do
			local ammo = gem.grantedEffect
			if ammo.skillTypes and ammo.skillTypes[SkillType.CrossbowAmmoSkill] then
				for _, bolt in ipairs(gem.additionalGrantedEffects) do
					if bolt.skillTypes[SkillType.CrossbowSkill] then
						for level, row in pairs(ammo.levels) do
							local shot = bolt.levels[level]
							if not row.cost and shot then
								row.cost = shot.cost
							end
						end
					end
				end
			end
		end
	end

	local ORIG_AILMENT_CONSTANTS = catalog.ORIG_AILMENT_CONSTANTS
	local ORIG_INEVITABLE_CRIT_PER_REROLL = catalog.ORIG_INEVITABLE_CRIT_PER_REROLL
	local OVERLAY_1_0_AILMENT_CONSTANTS = catalog.OVERLAY_1_0_AILMENT_CONSTANTS
	local normKey = core.normKey
	local isPatch10OverlayActive = core.isPatch10OverlayActive
	local is10SocketBoundRune = core.is10SocketBoundRune
	local threeCharmCap = core.threeCharmCap
	local useSixCharmSlots = core.useSixCharmSlots
	local useUmbralWell10 = core.useUmbralWell10
	local useExposure30 = core.useExposure30
	local useSorceryWardCap10 = core.useSorceryWardCap10
	local useFocusArmourScale10 = core.useFocusArmourScale10
	local useQualityCap50 = core.useQualityCap50
	local useSocketBoundTattoos10 = core.useSocketBoundTattoos10
	local useUniqueFixes10 = core.useUniqueFixes10
	local useKeystoneFixes10 = core.useKeystoneFixes10
	local ensureOverlayCharmSlots = core.ensureOverlayCharmSlots
	local upstreamHandlesArcaneArcheryWand = core.upstreamHandlesArcaneArcheryWand
	local upstreamHandlesWitheringDisintegration = core.upstreamHandlesWitheringDisintegration
	local upstreamHandlesPainAttunement = core.upstreamHandlesPainAttunement
	local upstreamHandlesUnwaveringStance = core.upstreamHandlesUnwaveringStance
	local upstreamHandlesEmbraceTheNight = core.upstreamHandlesEmbraceTheNight
	local upstreamHandlesIndomitableWill = core.upstreamHandlesIndomitableWill
	local scaleModByFactor10 = items.scaleModByFactor10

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

	-- Helper: mirror upstream CalcPerform.lua mergeBuff / calcCharmMods across all six slots.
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

		local totalMerged = math.min(#orderedCharms, charmLimit)
		output.EmptyCharms = math.max(0, charmLimit - totalMerged)

		if totalMerged <= 3 then
			return
		end

		-- Replace the upstream three-slot merge so duplicates share one strongest buff.
		local mergedSources = {}
		for idx = 1, 3 do
			mergedSources[orderedCharms[idx].modSource] = true
		end
		removeAllModsMatching(modDB, function(mod) return mergedSources[mod.source] end)

		local effectInc = modDB:Sum("INC", { actor = "player" }, "CharmEffect")
		local effectIncMagic = modDB:Sum("INC", { actor = "player" }, "MagicCharmEffect")
		local charmBuffs = {}
		local charmConditions = {}

		for idx = 1, totalMerged do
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
		if not upstreamHandlesPainAttunement and hasKeystone10(env, "pain attunement", "PainAttunement10", {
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
			playerDB:NewMod("Damage", "MORE", 20, "Pain Attunement (1.0)", { type = "Condition", var = "LowLife" }, { type = "Condition", var = "BeenHitRecently" })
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
		if not upstreamHandlesUnwaveringStance and hasKeystone10(env, "unwavering stance", "UnwaveringStance10", {
			"sprint bonus is halved",
			"movement speed bonus from sprinting is halved",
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
		if isPatch10OverlayActive(env.build) and hasKeystone10(env, "dance with death", "DanceWithDeath10", {}) then
			removeAllModsMatching(playerDB, function(m)
				return m and m.source == "Tree:14226"
			end)
			output.DanceWithDeath10Active = true
		end

		-- 4. New Keystone: Embrace the Night (post/683):
		--    You have no Spirit; Base Maximum Nightguard is 100 + 10 per level.
		if not upstreamHandlesEmbraceTheNight and hasKeystone10(env, "embrace the night", "EmbraceTheNight10", {
			"base maximum nightguard is 100",
			"+10 to maximum nightguard per level",
		}) then
			playerDB:NewMod("Spirit", "OVERRIDE", 0, "Embrace the Night (1.0)")
			local charLvl = (env.build and tonumber(env.build.characterLevel)) or 1
			output.NightguardMax = 100 + 10 * charLvl
			output.EmbraceTheNightActive = true
		end

		-- 5. New Keystone: Arcane Archery (verbatim GGG 1.0 tree id 55208):
		--    50% less bonuses gained from Equipped Wand (including socketed Augments & +Levels).
		--    Forward-guarded against double-halving once upstream PR #2703 merges.
		if isPatch10OverlayActive(env.build) and hasKeystone10(env, "arcane archery", "ArcaneArchery10", {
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
		if not upstreamHandlesIndomitableWill and hasKeystone10(env, "indomitable will", "IndomitableWill10", {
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
	end

	local function applyRadiantGrief10(env)
		if env._p10RadiantGriefApplied then
			return
		end
		env._p10RadiantGriefApplied = true
		local playerDB = env.player and env.player.modDB
		if playerDB and playerDB:Flag(nil, "LightRadiusAppliesToIgniteMagnitude10") then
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
		-- CalcDefence caps damage at remaining Life before spending Runic Ward.
		-- With loss prevention it records overkill while leaving the actor alive
		-- at 1 Life. Spend the post-prevention remainder against Ward, then Life.
		local reducePools = calcsMod.reducePoolsByDamage
		function calcsMod.reducePoolsByDamage(pools, damage, actor)
			local left = reducePools(pools, damage, actor)
			local out = actor.output
			if left.Life == 1 and left.OverkillDamage > 0 and out.preventedLifeLossTotal > 0 then
				local taken = 1 - (out.preventedLifeLoss + out.preventedLifeLossBelowHalf) / 100
				local pool = left.Ward + left.Life
				local spent = math.min(left.OverkillDamage * taken, pool)
				left.OverkillDamage = math.max(0, left.OverkillDamage - pool / taken)
				left.Life = math.min(1, pool - spent)
				left.Ward = pool - spent - left.Life
				left.hitPoolRemaining = math.max(0, left.hitPoolRemaining - spent)
			end
			return left
		end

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
				else
					ctx._p10InitEnvArcaneArchery = false
				end
				if active or useFocusArmourScale10() then
					ctx._p10InitEnvFocusCustomFactor = getBuildCustomFocusFactor10(build)
				else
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
					env._p10RadiantGriefApplied = nil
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
				if env then
					local accelItems = specEnv and specEnv.accelerate and specEnv.accelerate.requirementsItems
					if active then
						shrinkRadiusJewels10(env)
					end
					if (active or useSocketBoundTattoos10()) and (not accelItems or env._p10HasSocketBoundTattoo ~= false) then
						stripSocketBoundTattoos10(env, build)
					end
					if (active or useQualityCap50()) and not accelItems then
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
				if actor == env.player then
					if threeCharmCap and useSixCharmSlots() then
						applyCharms10(env)
					end
					if useUmbralWell10() then
						applyUmbralWell10(env, calcsMod)
					end
					if useKeystoneFixes10(env and env.build) then
						applyKeystones10(env)
					end
					if useUniqueFixes10() or isPatch10OverlayActive(env and env.build) then
						applyRadiantGrief10(env)
					end
					if useSorceryWardCap10() then
						applySorceryWardCap10(env)
					end
					if useExposure30() then
						applyExposure10(env)
					end
					if isPatch10OverlayActive(env and env.build) then
						applyKeystones10(env)
						applySorceryWardCap10(env)
						applyBeidat10(env)
						applyPuritySupportReservation10(env)
						applyUmbralWell10(env, calcsMod)
						applyUnboundAvatar10(env)
						applyWithered10(env)
						applyExposure10(env)
						prepareCritWeakness10(env)
					end
					if isPatch10OverlayActive(env and env.build) or useFocusArmourScale10() then
						savedFocusArmour = pushFocusArmourDataScale10(env, actor)
					end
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
				local active = isPatch10OverlayActive(env and env.build)
				if not active then
					if actor == env.player then
						if useKeystoneFixes10(env and env.build) then
							applyKeystones10(env)
						end
						if useUniqueFixes10() then
							applyRadiantGrief10(env)
						end
						if useUmbralWell10() then
							applyUmbralWell10(env, calcsMod)
						end
						if useExposure30() then
							applyExposure10(env)
						end
					end
					return origOffence(env, actor, activeSkill)
				end
				local pushed = pushAilmentConstants(true)
				-- Idempotent guards in case direct calcs.offence fast-path was invoked without calcs.defence
				applyKeystones10(env)
				applyRadiantGrief10(env)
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

	return getOverlayNodesInRadius
end
