-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/optimizers.lua
-- Support gem ranking, passive/anoint ranking, passive tree search/mutation,
-- radius jewel socket ranking, trade stat weights & resistance floors,
-- and non-destructive single/batch candidate item evaluation.

return function(ctx)
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods
	local safeNum = ctx.safeNum
	local minElementalMaxHit = ctx.minElementalMaxHit
	local actorDpsStat = ctx.actorDpsStat
	local stripPobColorCodes = ctx.stripPobColorCodes
	local checkParentAlive = ctx.checkParentAlive

	-- Native pathfinding checks access, but direct calculator overrides and
	-- disconnected allocations bypass it. Use the loaded spec for both.
	local function lockedReason(spec, node, changed)
		local function allocated(id)
			if changed and changed[id] ~= nil then return changed[id] end
			return spec.allocNodes[id] ~= nil
		end
		local rule = node.unlockConstraint
		if rule then
			if rule.ascendancy and rule.ascendancy ~= spec.curAscendClassName then
				return "requires " .. rule.ascendancy .. " ascendancy"
			end
			for _, id in ipairs(rule.nodes) do
				if not allocated(id) then return "requires passive " .. id end
			end
		end
		local variant = node.variantRequirement
		if variant then
			local override = spec.hashOverrides[variant.nodeId]
			if not variant.effectId or not allocated(variant.nodeId) or not override
				or override.variantEffectId ~= variant.effectId then
				return "requires matching variant of passive " .. variant.nodeId
			end
		end
	end
	ctx.lockedReason = lockedReason

	-- Validate the whole request before touching the slot or its undo stack.
	function ctx.orderPassives(spec, additions, removals)
		local changed, pending, ordered = {}, {}, {}
		for _, id in ipairs(removals or {}) do changed[tonumber(id)] = false end
		for _, raw in ipairs(additions) do
			local id = tonumber(raw)
			if not id or not spec.nodes[id] then error("Unknown passive nodeId " .. tostring(raw), 0) end
			pending[id] = true
		end
		local function visit(id)
			local node = spec.nodes[id]
			pending[id] = nil
			local rule = node.unlockConstraint
			if rule then
				for _, parent in ipairs(rule.nodes) do
					if pending[parent] then visit(parent) end
				end
			end
			local variant = node.variantRequirement
			if variant and pending[variant.nodeId] then visit(variant.nodeId) end
			local reason = lockedReason(spec, node, changed)
			if reason then error("Passive " .. id .. " " .. reason, 0) end
			ordered[#ordered + 1] = id
			changed[id] = true
		end
		for _, raw in ipairs(additions) do
			local id = tonumber(raw)
			if pending[id] then visit(id) end
		end
		return ordered
	end

	local function buildStatComparisonFromBefore(baseOut, before, newOut, extraFields)
		local after = ctx.extractStatsTable(newOut, extraFields)

		local function pct(beforeVal, afterVal)
			if beforeVal <= 0 then
				return afterVal > 0 and 100.0 or 0.0
			end
			return ((afterVal - beforeVal) / beforeVal) * 100.0
		end

		return {
			before = before,
			after = after,
			delta = {
				EffectiveDPS = after.EffectiveDPS - before.EffectiveDPS,
				FullDPS = after.FullDPS - before.FullDPS,
				TotalDPS = after.TotalDPS - before.TotalDPS,
				CombinedDPS = after.CombinedDPS - before.CombinedDPS,
				TotalEHP = after.TotalEHP - before.TotalEHP,
				Life = safeNum(newOut.Life, 0) - safeNum(baseOut.Life, 0),
				EnergyShield = safeNum(newOut.EnergyShield, 0) - safeNum(baseOut.EnergyShield, 0),
				Mana = safeNum(newOut.Mana, 0) - safeNum(baseOut.Mana, 0),
				Spirit = safeNum(newOut.Spirit, 0) - safeNum(baseOut.Spirit, 0),
				SpiritUnreserved = safeNum(newOut.SpiritUnreserved, 0) - safeNum(baseOut.SpiritUnreserved, 0),
				FireResist = safeNum(newOut.FireResist, 0) - safeNum(baseOut.FireResist, 0),
				ColdResist = safeNum(newOut.ColdResist, 0) - safeNum(baseOut.ColdResist, 0),
				LightningResist = safeNum(newOut.LightningResist, 0) - safeNum(baseOut.LightningResist, 0),
				ChaosResist = safeNum(newOut.ChaosResist, 0) - safeNum(baseOut.ChaosResist, 0),
				PhysicalMaximumHitTaken = safeNum(newOut.PhysicalMaximumHitTaken, 0) - safeNum(baseOut.PhysicalMaximumHitTaken, 0),
				ElementalMaximumHitTaken = minElementalMaxHit(newOut) - minElementalMaxHit(baseOut),
				ChaosMaximumHitTaken = safeNum(newOut.ChaosMaximumHitTaken, 0) - safeNum(baseOut.ChaosMaximumHitTaken, 0),
				Armour = safeNum(newOut.Armour, 0) - safeNum(baseOut.Armour, 0),
				Evasion = safeNum(newOut.Evasion, 0) - safeNum(baseOut.Evasion, 0),
				DeflectChance = safeNum(newOut.DeflectChance, 0) - safeNum(baseOut.DeflectChance, 0),
				EffectiveBlockChance = safeNum(newOut.EffectiveBlockChance, 0) - safeNum(baseOut.EffectiveBlockChance, 0),
			},
			pctChange = {
				EffectiveDPS = pct(before.EffectiveDPS, after.EffectiveDPS),
				FullDPS = pct(before.FullDPS, after.FullDPS),
				TotalDPS = pct(before.TotalDPS, after.TotalDPS),
				TotalEHP = pct(before.TotalEHP, after.TotalEHP),
			},
		}
	end

	local function buildStatComparison(baseOut, newOut, extraFields)
		return buildStatComparisonFromBefore(baseOut, ctx.extractStatsTable(baseOut, extraFields), newOut, extraFields)
	end

	local function extractScalarStat(out, statName)
		if type(out) ~= "table" then return 0 end
		if statName == "EffectiveDPS" then
			local fullDps = safeNum(out.FullDPS, 0)
			if fullDps > 0 then return fullDps end
			local playerDps = safeNum(out[actorDpsStat(out)], 0)
			if out.Minion then
				local minionDps = safeNum(out.Minion[actorDpsStat(out.Minion)], 0)
				if minionDps > playerDps then return minionDps end
			end
			return playerDps
		end
		if statName == "FullDPS" then
			local fullDps = safeNum(out.FullDPS, 0)
			if fullDps > 0 then return fullDps end
			return extractScalarStat(out, "EffectiveDPS")
		end
		if statName == "CombinedDPS" or statName == "TotalDPS" then
			local v = safeNum(out[statName], 0)
			if v > 0 then return v end
			return extractScalarStat(out, "EffectiveDPS")
		end
		return safeNum(out[statName], 0)
	end

	local function resolveSpiritModSourceLabel(mod, targetBuild)
		local rawSrc = tostring((mod and mod.source) or "")
		local srcType = rawSrc:match("^([^:]+)") or "Unknown"
		local label = rawSrc
		if srcType == "Item" then
			local itemId = tonumber(rawSrc:match("^Item:(%d+)"))
			local item = itemId and targetBuild.itemsTab and targetBuild.itemsTab.items[itemId]
			local slotStr = (mod and mod.sourceSlot) and (" (" .. tostring(mod.sourceSlot) .. ")") or ""
			if item then
				label = stripPobColorCodes(item.name or item.baseName or ("Item #" .. tostring(itemId))) .. slotStr
			else
				label = stripPobColorCodes(rawSrc:match("^Item:%d+:(.+)") or rawSrc) .. slotStr
			end
		elseif srcType == "Tree" then
			local nodeId = tonumber(rawSrc:match("^Tree:(%d+)"))
			local node = nodeId and targetBuild.spec and (
				targetBuild.spec.nodes[nodeId]
				or (targetBuild.spec.switchableNodes and targetBuild.spec.switchableNodes[nodeId])
				or (targetBuild.spec.tree and targetBuild.spec.tree.nodes[nodeId])
			)
			if node and node.dn then
				label = stripPobColorCodes(node.dn) .. " (#" .. tostring(nodeId) .. ")"
			end
		elseif srcType == "Skill" then
			local skillId = rawSrc:match("^Skill:(.+)")
			local sk = skillId and targetBuild.data and targetBuild.data.skills and targetBuild.data.skills[skillId]
			label = (sk and sk.name) or skillId or rawSrc
		elseif srcType == "Rune" or srcType == "Custom" or srcType == "Config" or srcType == "Many Sources" then
			label = stripPobColorCodes(rawSrc:match("^[^:]+:(.+)") or rawSrc)
		end
		return srcType, label
	end

	local function extractSpiritSourcesFromEnv(targetBuild, env)
		local actor = env and env.player
		if not actor or not actor.modDB or not actor.modDB.Tabulate then
			return nil
		end
		local cfg = {}
		local mainSkill = actor.mainSkill
		if mainSkill and mainSkill.skillCfg then
			for k, v in pairs(mainSkill.skillCfg) do cfg[k] = v end
		end
		cfg.ignoreSourceInCheckConditions = true
		local stores = {}
		if mainSkill and mainSkill.skillModList and mainSkill.skillModList.Tabulate then
			stores[#stores + 1] = mainSkill.skillModList
		end
		stores[#stores + 1] = actor.modDB

		local rows = {}
		local seen = {}
		for _, store in ipairs(stores) do
			local okTab, tab = pcall(function() return store:Tabulate(nil, cfg, "Spirit") end)
			if okTab and type(tab) == "table" then
				for _, r in ipairs(tab) do
					local mod = r.mod
					local val = r.value
					if mod and type(val) == "number" then
						local numVal = safeNum(val, 0)
						if numVal ~= 0 then
							local srcType, srcLabel = resolveSpiritModSourceLabel(mod, targetBuild)
							local sig = table.concat({
								tostring(mod.name or "Spirit"),
								tostring(mod.type or "BASE"),
								tostring(numVal),
								tostring(mod.source or ""),
							}, "|")
							if not seen[sig] then
								seen[sig] = true
								rows[#rows + 1] = {
									sourceType = srcType,
									sourceLabel = srcLabel,
									amount = math.floor(numVal * 100 + 0.5) / 100,
									modType = tostring(mod.type or "BASE"),
								}
							end
						end
					end
				end
			end
		end
		table.sort(rows, function(a, b)
			local aa, ba = math.abs(a.amount), math.abs(b.amount)
			if aa ~= ba then return aa > ba end
			if a.sourceLabel ~= b.sourceLabel then return a.sourceLabel < b.sourceLabel end
			return a.modType < b.modType
		end)
		return rows
	end

	local SPECIAL_NODE_MODS = {
		PassiveSkillHasNoEffect = true,
		AllocatedPassiveSkillHasNoEffect = true,
		PassiveSkillHasOtherEffect = true,
		ExtraSkill = true,
		CanExplode = true,
		SmallPassiveSkillEffect = true,
		GiantsBlood = true,
		InstrumentsOfPower = true,
		LordOfTheWilds = true,
		AdditionalRingSlot = true,
		SocketRunesOnCharacter = true,
		CannotGainSpiritFromEquipment = true,
		EffectOfBonusesFromFocus = true,
		GemlingQuality = true,
		CanUseBonded = true,
		CanNotUseHelm = true,
	}

	local function isNodeSafeForIncremental(node, radiusAffectedIds)
		if not node or not node.id or node.type == "Keystone" or node.isKeystone then
			return false
		end
		if radiusAffectedIds and radiusAffectedIds[node.id] then
			return false
		end
		if node.grantedSkills and #node.grantedSkills > 0 then
			return false
		end
		local ml = node.modList
		if type(ml) ~= "table" then
			return false
		end
		for i = 1, #ml do
			local m = ml[i]
			if m and SPECIAL_NODE_MODS[m.name] then
				return false
			end
		end
		return true
	end

	local function installIncrementalNodeModCache(calcs)
		local origBuildNodes = calcs.buildModListForNodeList
		local cache = {}
		local activeAddNodes = nil
		local enabled = true

		calcs.buildModListForNodeList = function(env, nodeList, finishJewels, includeKeystoneMods)
			if not enabled or not env or nodeList ~= env.allocNodes then
				return origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
			end
			local radList = env.radiusJewelList
			local radCount = type(radList) == "table" and #radList or 0
			local key = tostring(env.weaponSet)
				.. ":" .. tostring(finishJewels == true)
				.. ":" .. tostring(includeKeystoneMods == true)
				.. ":" .. tostring(radCount)

			if activeAddNodes == nil then
				local entry = cache[key]
				if entry ~= nil then
					return entry.baseModList
				end
				local built = origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
				local baseAllocIds = {}
				local baseInc = 0
				for nid, nd in pairs(nodeList) do
					baseAllocIds[nid] = true
					if nd and nd.modList then
						baseInc = baseInc + nd.modList:Sum("INC", nil, "SmallPassiveSkillEffect")
					end
				end
				local radiusAffectedIds = {}
				local baseRadiusShrunk = false
				if type(radList) == "table" then
					for _, rad in pairs(radList) do
						if type(rad) == "table" then
							if rad._p10RadiusShrunk then
								baseRadiusShrunk = true
							end
							if type(rad.nodes) == "table" then
								for rId, _ in pairs(rad.nodes) do
									radiusAffectedIds[rId] = true
								end
							end
						end
					end
				end
				local resCopy = new("ModList"):ModList()
				local baseLen = #built
				for i = 1, baseLen do
					resCopy[i] = built[i]
				end
				cache[key] = {
					baseModList = built,
					resModList = resCopy,
					baseLen = baseLen,
					baseAllocIds = baseAllocIds,
					baseInc = baseInc,
					baseRadiusShrunk = baseRadiusShrunk,
					radiusAffectedIds = radiusAffectedIds,
					scratch = new("ModList"):ModList(),
				}
				return built
			end

			local entry = cache[key]
			if entry == nil then
				return origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
			end
			if entry.baseRadiusShrunk and type(radList) == "table" then
				for i = 1, #radList do
					if type(radList[i]) == "table" and not radList[i]._p10RadiusShrunk then
						return origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
					end
				end
			end
			local addedList = {}
			for nd, _ in pairs(activeAddNodes) do
				if type(nd) == "table" and nd.id and not entry.baseAllocIds[nd.id] then
					if not nodeList[nd.id] or not isNodeSafeForIncremental(nd, entry.radiusAffectedIds) then
						return origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
					end
					addedList[#addedList + 1] = nd
				end
			end
			if #addedList == 0 then
				return entry.baseModList
			end
			local res = entry.resModList
			local baseLen = entry.baseLen
			for i = #res, baseLen + 1, -1 do
				res[i] = nil
			end
			local idx = baseLen
			for _, nd in ipairs(addedList) do
				local nm = calcs.buildModListForNode(env, nd, entry.scratch, entry.baseInc, includeKeystoneMods)
				for i = 1, #nm do
					idx = idx + 1
					res[idx] = nm[i]
				end
			end
			return res
		end

		return {
			setActiveAddNodes = function(addSet) activeAddNodes = addSet end,
			setEnabled = function(flag) enabled = (flag == true) end,
			restore = function() calcs.buildModListForNodeList = origBuildNodes end,
		}
	end

	local function collectExtraJewelFuncs(baseEnv)
		local ejfList = new("ModList"):ModList()
		if baseEnv and baseEnv.modDB then
			for _, mod in ipairs(baseEnv.modDB:Tabulate("LIST", nil, "ExtraJewelFunc")) do
				ejfList:AddMod(mod.mod)
			end
		end
		return ejfList
	end

	local function shallowCopyTable(t)
		local r = {}
		if type(t) == "table" then
			for k, v in pairs(t) do r[k] = v end
		end
		return r
	end

	local function nodeNeedsExactPerform(node)
		if not node or node.type == "Keystone" or node.isKeystone then
			return true
		end
		if node.grantedSkills and #node.grantedSkills > 0 then
			return true
		end
		local ml = node.modList
		if type(ml) ~= "table" or #ml == 0 then
			return false
		end
		for i = 1, #ml do
			local m = ml[i]
			if m then
				local mn = m.name
				if SPECIAL_NODE_MODS[mn] or mn == "GemLevel" or mn == "GemProperty" or mn == "SocketProperty" then
					return true
				end
			end
		end
		return false
	end

	local PURE_NON_OFFENCE_MODS = {
		FireResist = true, ColdResist = true, LightningResist = true, ChaosResist = true, ElementalResist = true,
		FireResistMax = true, ColdResistMax = true, LightningResistMax = true, ChaosResistMax = true,
		Armour = true, Evasion = true, Defences = true, Ward = true, EnergyShield = true, Life = true, Mana = true,
		BlockChance = true, SpellBlockChance = true, ProjectileBlockChance = true, BlockChanceMax = true,
		DeflectionRating = true, DeflectChance = true, DeflectEffect = true,
		StunThreshold = true, AilmentThreshold = true, FreezeThreshold = true, StunRecovery = true,
		LifeRegen = true, LifeRegenPercent = true, LifeRecoveryRate = true,
		EnergyShieldRecharge = true, EnergyShieldRechargeFaster = true, EnergyShieldRegen = true, EnergyShieldRegenPercent = true,
		ManaRegen = true, ManaRegenPercent = true, ManaRecoveryRate = true,
		FlaskChargesGained = true, FlaskChargesUsed = true, FlaskLifeRecovery = true, FlaskManaRecovery = true,
		FlaskDuration = true, CharmChargesGained = true, CharmChargesUsed = true,
		MovementSpeed = true, PresenceRadius = true, LightRadius = true,
		ItemQuantity = true, ItemRarity = true, GoldFound = true, ExperienceGain = true,
		PhysicalDamageReduction = true, DamageTakenGainedAsLife = true, DamageTakenGainedAsMana = true,
		MinionLife = true, MinionResist = true, TotemLife = true, TotemResist = true,
		Str = true, Dex = true, Int = true, AllAttributes = true,
	}

	local function buildIncompatibleFlagMask(skillFlags)
		if not ModFlag or type(skillFlags) ~= "number" then return 0 end
		local strictFlags = {
			ModFlag.Attack, ModFlag.Spell, ModFlag.Melee,
			ModFlag.Weapon, ModFlag.Weapon1H, ModFlag.Weapon2H, ModFlag.WeaponMelee, ModFlag.WeaponRanged,
			ModFlag.Bow, ModFlag.Crossbow, ModFlag.Mace, ModFlag.Axe, ModFlag.Sword,
			ModFlag.Claw, ModFlag.Dagger, ModFlag.Staff, ModFlag.Wand, ModFlag.Unarmed,
			ModFlag.Projectile, ModFlag.Area,
		}
		local mask = 0
		for _, flagBit in ipairs(strictFlags) do
			if type(flagBit) == "number" and flagBit ~= 0 then
				if AND64(skillFlags, flagBit) == 0 then
					mask = OR64(mask, flagBit)
				end
			end
		end
		return mask
	end

	local function nodeCanAffectDirectOffence(node, incompatMask)
		local ml = node and node.modList
		if type(ml) ~= "table" or #ml == 0 then return false end
		for i = 1, #ml do
			local m = ml[i]
			if m then
				local mn = m.name
				if mn == "EnemyModifier" then
					return true
				end
				if not PURE_NON_OFFENCE_MODS[mn] then
					local mf = tonumber(m.flags) or 0
					if mf == 0 or incompatMask == 0 or AND64(mf, incompatMask) == 0 then
						return true
					end
				end
			end
		end
		return false
	end

	local function initFastCalcSession(build, opts)
		opts = opts or {}
		local calcs = build.calcsTab.calcs
		local origOffence = calcs.offence
		local nodeHook = (opts.cacheNodes ~= false) and installIncrementalNodeModCache(calcs) or nil

		local mainOut = build.calcsTab and build.calcsTab.mainOutput
		local mainEnv = build.calcsTab and build.calcsTab.mainEnv
		local mainHasFullDps = mainOut ~= nil and safeNum(mainOut.FullDPS, 0) > 0
		local wantFullDps = (opts.useFullDPS == true) and mainHasFullDps

		local baseOut, baseEnv, miscCalcFunc
		local preOffOut = nil
		local preEjf = collectExtraJewelFuncs(mainEnv)

		if mainOut ~= nil and not wantFullDps and not opts.needDirectOffence then
			baseOut = mainOut
			baseEnv = mainEnv
		elseif not wantFullDps and opts.needDirectOffence then
			calcs.offence = function(env, actor, sk)
				if preOffOut == nil and actor == env.player and sk == actor.mainSkill then
					preOffOut = shallowCopyTable(actor.output)
				end
				return origOffence(env, actor, sk)
			end
			local okInit, envOrErr = pcall(function()
				local e = calcs.initEnv(build, "CALCULATOR", { extraJewelFuncs = preEjf })
				calcs.perform(e, opts.skipEHP == true)
				return e
			end)
			calcs.offence = origOffence
			if not okInit then
				if nodeHook then nodeHook.restore() end
				error(envOrErr, 0)
			end
			baseEnv = envOrErr
			baseOut = (mainOut ~= nil) and mainOut or baseEnv.player.output
		else
			calcs.offence = function(env, actor, sk)
				if baseEnv == nil and actor == env.player then
					baseEnv = env
				end
				if preOffOut == nil and actor == env.player and sk == actor.mainSkill then
					preOffOut = shallowCopyTable(actor.output)
				end
				return origOffence(env, actor, sk)
			end
			local okBase, cf, bo = pcall(calcs.getMiscCalculator, build)
			calcs.offence = origOffence
			if not okBase then
				if nodeHook then nodeHook.restore() end
				error(cf, 0)
			end
			miscCalcFunc = cf
			baseOut = bo
		end

		local baseStats = ctx.extractStatsTable(baseOut)
		local useFull = (opts.useFullDPS == true) and (safeNum(baseStats.FullDPS, 0) > 0)
		local extraJewelFuncs = collectExtraJewelFuncs(baseEnv or mainEnv)
		local optOverride = {
			extraJewelFuncs = extraJewelFuncs,
		}

		local function evalExact(ovr, skipEhp, wantFull)
			local runFull = (wantFull == true) and useFull
			local e, cPlayerDB, cEnemyDB, cMinionDB = calcs.initEnv(build, "CALCULATOR", ovr)
			e.override = ovr
			calcs.perform(e, skipEhp == true)
			if runFull then
				local fullDPS = calcs.calcFullDPS(build, "CALCULATOR", ovr, {
					cachedPlayerDB = cPlayerDB,
					cachedEnemyDB = cEnemyDB,
					cachedMinionDB = cMinionDB,
					env = nil,
				})
				e.player.output.SkillDPS = fullDPS.skills
				e.player.output.FullDPS = fullDPS.combinedDPS
				e.player.output.FullDotDPS = fullDPS.TotalDotDPS
			end
			return e.player.output
		end

		local directOffenceCtx = nil
		if opts.needDirectOffence and baseEnv and preOffOut and baseEnv.player and baseEnv.player.mainSkill then
			local ms = baseEnv.player.mainSkill
			if ms.activeEffect and ms.baseSkillModList and not ms.minion then
				local origPMDB = baseEnv.player.modDB
				local origEMDB = baseEnv.enemy.modDB
				local origBaseParent = ms.baseSkillModList.parent
				local origSkillModList = ms.skillModList
				local origPOut = baseEnv.player.output
				local origEOut = baseEnv.enemy.output or {}
				local origEOutCopy = shallowCopyTable(origEOut)

				local function runDirectModList(modList, statKey)
					local cDB = new("ModDB"):ModDB(origPMDB)
					cDB.actor = baseEnv.player
					cDB.conditions = shallowCopyTable(origPMDB.conditions)
					cDB.multipliers = shallowCopyTable(origPMDB.multipliers)
					local cEDB = origEMDB
					if modList then
						for i = 1, #modList do
							local m = modList[i]
							cDB:AddMod(m)
							if m.name == "EnemyModifier" and type(m.value) == "table" and m.value.mod then
								if cEDB == origEMDB then
									cEDB = new("ModDB"):ModDB(origEMDB)
									cEDB.actor = baseEnv.enemy
									cEDB.conditions = shallowCopyTable(origEMDB.conditions)
									cEDB.multipliers = shallowCopyTable(origEMDB.multipliers)
								end
								cEDB:AddMod(m.value.mod)
							end
						end
					end
					local tmpOut = shallowCopyTable(preOffOut)
					baseEnv.player.modDB = cDB
					baseEnv.modDB = cDB
					baseEnv.enemy.modDB = cEDB
					baseEnv.enemyDB = cEDB
					baseEnv.player.output = tmpOut
					baseEnv.enemy.output = shallowCopyTable(origEOutCopy)
					ms.baseSkillModList.parent = cDB
					ms.skillModList = new("ModList"):ModList(ms.baseSkillModList)
					origOffence(baseEnv, baseEnv.player, ms)
					return extractScalarStat(tmpOut, statKey)
				end

				local fastBaseCache = {}
				local skillFlags = (ms.skillCfg and ms.skillCfg.flags) or 0
				local incompatMask = buildIncompatibleFlagMask(skillFlags)
				directOffenceCtx = {
					evalNodeDelta = function(node, statKey)
						if not nodeCanAffectDirectOffence(node, incompatMask) then
							return 0
						end
						local fb = fastBaseCache[statKey]
						if fb == nil then
							fb = runDirectModList(nil, statKey)
							fastBaseCache[statKey] = fb
						end
						local val = runDirectModList(node.modList, statKey)
						return val - fb
					end,
					restore = function()
						ms.baseSkillModList.parent = origBaseParent
						ms.skillModList = origSkillModList
						baseEnv.player.modDB = origPMDB
						baseEnv.modDB = origPMDB
						baseEnv.enemy.modDB = origEMDB
						baseEnv.enemyDB = origEMDB
						baseEnv.player.output = origPOut
						baseEnv.enemy.output = origEOut
					end,
				}
			end
		end

		return {
			baseOut = baseOut,
			baseEnv = baseEnv,
			baseStats = baseStats,
			useFull = useFull,
			optOverride = optOverride,
			evalExact = evalExact,
			directOffence = directOffenceCtx,
			setActiveAddNodes = nodeHook and nodeHook.setActiveAddNodes or function() end,
			setNodeCacheEnabled = nodeHook and nodeHook.setEnabled or function() end,
			cleanup = function()
				if directOffenceCtx then directOffenceCtx.restore() end
				if nodeHook then nodeHook.restore() end
			end,
		}
	end

	local function collectSwapWarnings(baseOut, newOut, item)
		local warnings = {}
		local baseSpiritUnres = safeNum(baseOut and baseOut.SpiritUnreserved, 0)
		local newSpiritUnres = safeNum(newOut.SpiritUnreserved, 0)
		if newSpiritUnres < 0 and (baseSpiritUnres >= 0 or newSpiritUnres < baseSpiritUnres) then
			warnings[#warnings + 1] = string.format("Insufficient Spirit after swap (SpiritUnreserved = %.0f)", newSpiritUnres)
		end
		local attrSpecs = {
			{ key = "Str", itemKey = "str", label = "Strength" },
			{ key = "Dex", itemKey = "dex", label = "Dexterity" },
			{ key = "Int", itemKey = "int", label = "Intelligence" },
		}
		for _, spec in ipairs(attrSpecs) do
			local newHave = safeNum(newOut[spec.key], 0)
			local itemReq = 0
			if item and item.requirements then
				itemReq = tonumber(item.requirements[spec.itemKey .. "Mod"] or item.requirements[spec.itemKey]) or 0
			end
			if itemReq > newHave then
				warnings[#warnings + 1] = string.format(
					"Unmet %s requirement for item (%d required, %.0f available)",
					spec.label, itemReq, newHave
				)
			end
			local baseHave = safeNum(baseOut and baseOut[spec.key], 0)
			local baseReq = safeNum(baseOut and baseOut["Req" .. spec.key], 0)
			local newReq = safeNum(newOut["Req" .. spec.key], 0)
			local baseDeficit = math.max(0, baseReq - baseHave)
			local newDeficit = math.max(0, newReq - newHave)
			if newDeficit > 0 and (baseDeficit == 0 or newDeficit > baseDeficit) and (itemReq <= newHave or newReq > itemReq) then
				warnings[#warnings + 1] = string.format(
					"Unmet build %s requirement after swap (%.0f required, %.0f available, was %.0f/%.0f)",
					spec.label, newReq, newHave, baseHave, baseReq
				)
			end
		end
		for _, elem in ipairs({ "Fire", "Cold", "Lightning" }) do
			local r = safeNum(newOut[elem .. "Resist"], 0)
			if r < 75 then
				warnings[#warnings + 1] = string.format("%s Resistance uncapped (%.0f%% < 75%%)", elem, r)
			end
		end
		return warnings
	end

	local function measureEquippedReplacement(slotName, item, weaponSet)
		local saved, name = ctx.saveEngineToXML(), ctx.build.buildName
		local skillReport
		local ok, result = pcall(function()
			local build = ctx.build
			if weaponSet then ctx.setActiveWeaponSet(build, weaponSet) end
			local mainSkill = ctx.captureMainSkill()
			build.itemsTab:AddItem(item, true)
			ctx.equipWithGrants(build.itemsTab.slots[slotName], item)
			ctx.refreshBuild()
			skillReport = ctx.restoreMainSkill(mainSkill)
			return ctx.build.calcsTab.mainOutput
		end)
		ctx.loadEngineFromXML(saved, name)
		if not ok then error(result, 0) end
		return result, skillReport
	end

	local function selectedStats(out, fields)
		local result = {}
		for _, key in ipairs(fields) do
			if key == "EffectiveDPS" then
				result[key] = extractScalarStat(out, key)
			else
				result[key] = safeNum(out[key], dkjson.null)
			end
		end
		return result
	end

	methods.eval_uniques = function(params)
		ctx.ensureSlot(params.slot, false)
		local target = ctx.activeSharedWeaponSlot(params.targetSlot)
		local weaponSet = ctx.slotWeaponSetNumber(target)
		-- Each replacement gets a fresh CALCULATOR environment from PoB. Never
		-- select an item or change the active weapon set on the source build.
		local calc, base = ctx.build.calcsTab:GetMiscCalculator()
		if weaponSet then base = calc({ weaponSet = weaponSet }, false) end
		local results = {}
		local function lookupUniqueRaw(name, baseType)
			if type(baseType) == "string" and baseType ~= "" then
				local compKey = name .. "|" .. baseType
				local compositeHit = (ctx.uniqueTextByComposite and ctx.uniqueTextByComposite[compKey])
					or (ctx.uniqueText and ctx.uniqueText[compKey])
				if compositeHit then return compositeHit end
			end
			return ctx.uniqueText and ctx.uniqueText[name] or nil
		end
		local function evaluate(name, baseType)
			local raw = lookupUniqueRaw(name, baseType)
			if not raw then return { error = "missing_template" } end
			local item = new("Item"):Item(raw, "UNIQUE", true)
			if not item.base then return { error = "unknown_base" } end
			if not ctx.build.itemsTab:IsItemValidForSlot(item, target) then
				return { error = "incompatible_slot" }
			end
			local out = calc({ repSlotName = target, repItem = item, weaponSet = weaponSet }, false)
			return { after = selectedStats(out, params.fields) }
		end
		local items = params.candidates or params.names or {}
		for _, entry in ipairs(items) do
			checkParentAlive()
			local name, baseType, resKey
			if type(entry) == "table" then
				name = tostring(entry.name or "")
				baseType = type(entry.baseType) == "string" and entry.baseType or nil
				resKey = (type(entry.key) == "string" and entry.key ~= "") and entry.key
					or (baseType and (name .. "|" .. baseType) or name)
			else
				name = tostring(entry or "")
				baseType = nil
				resKey = name
			end
			local ok, row = pcall(evaluate, name, baseType)
			results[resKey] = ok and row or { error = "calculation_failed" }
		end
		return { before = selectedStats(base, params.fields), results = results }
	end

	local function itemMentionsAllocates(item)
		local raw = item and item.raw
		return type(raw) == "string" and raw:find("Allocates ", 1, true) ~= nil
	end

	local function evalSingleCandidateItem(entry, index, batchCtx, fields)
		local build = ctx.build
		if type(entry) ~= "table" or type(entry.itemText) ~= "string" or entry.itemText == "" then
			return {
				ok = false,
				index = index,
				id = (type(entry) == "table" and entry.id) or tostring(index),
				error = "itemText is required",
			}
		end
		local okParse, item = pcall(function() return new("Item"):Item(entry.itemText) end)
		if not okParse or not item or not item.base then
			return {
				ok = false,
				index = index,
				id = entry.id or tostring(index),
				label = entry.label or dkjson.null,
				error = "Could not parse PoE2 item base or text: " .. tostring(not okParse and item or "unknown base"),
			}
		end
		local okSlot, targetSlot = pcall(ctx.resolveCompatibleSlot, item, entry.targetSlot)
		if not okSlot then
			return {
				ok = false,
				index = index,
				id = entry.id or tostring(index),
				label = entry.label or dkjson.null,
				itemName = item.name,
				baseName = item.baseName,
				error = tostring(targetSlot),
			}
		end

		targetSlot = ctx.activeSharedWeaponSlot(targetSlot)
		local slotCtrl = build.itemsTab.slots[targetSlot]
		local curItem = (slotCtrl and slotCtrl.selItemId and slotCtrl.selItemId ~= 0) and build.itemsTab.items[slotCtrl.selItemId] or nil

		-- The tooltip treats unlisted weapon types as two-handed, including one-handed sceptres.
		local weaponType = data.weaponTypeInfo[item.type]
		local losesOffhand = targetSlot:match("^Weapon 1") and item.base.tags.onehand and not (weaponType and weaponType.oneHand)
		-- A swap that changes the granted skills needs a real equip: the quick override
		-- keeps the old item's granted skill (its level, or the skill itself).
		local grantsSkills = ctx.grantedSkillsDiffer(curItem, item)
		local equip = (slotCtrl.nodeId and curItem) or losesOffhand or grantsSkills
		local weaponSet = ctx.slotWeaponSetNumber(targetSlot)
		local activeSet = ctx.getActiveWeaponSet(build)
		local alternate = weaponSet and (weaponSet ~= activeSet or weaponSet ~= build.calcsTab.mainEnv.weaponSet)
		local calcFunc, baseOut, baseStats, newOut, skillReport
		local savedMainGroup, mainIdx
		if alternate then
			-- Full DPS resolves shared socket groups from the item tab, independently of the override.
			ctx.setActiveWeaponSet(build, weaponSet)
			-- A main skill granted by a weapon of another set does not exist in this set; measure
			-- the same skill from this set's weapon instead (or the first group usable here).
			savedMainGroup = build.mainSocketGroup
			mainIdx = ctx.mainGroupForWeaponSet(build, weaponSet)
			if mainIdx then build.mainSocketGroup = mainIdx end
			-- The quick override re-creates the replaced weapon's granted skill in this set, which
			-- moves the main skill; measure with a real equip that keeps the same skill instead.
			if mainIdx and (ctx.itemGrantsSkills(curItem) or ctx.itemGrantsSkills(item)) then
				equip = true
			end
			local ok, err = pcall(function()
				calcFunc = build.calcsTab:GetMiscCalculator()
				baseOut = calcFunc({ weaponSet = weaponSet }, true)
				if not equip then
					newOut = calcFunc({ weaponSet = weaponSet, repSlotName = targetSlot, repItem = item }, true)
				end
			end)
			build.mainSocketGroup = savedMainGroup
			ctx.setActiveWeaponSet(build, activeSet)
			ctx.refreshBuild()
			if not ok then error(err, 0) end
			baseStats = ctx.extractStatsTable(baseOut)
		elseif batchCtx then
			baseOut = batchCtx.baseOut
			baseStats = batchCtx.baseStats
		else
			calcFunc, baseOut = build.calcsTab:GetMiscCalculator()
			baseStats = ctx.extractStatsTable(baseOut)
		end
		if equip then
			if batchCtx and batchCtx.setNodeCacheEnabled then
				batchCtx.setNodeCacheEnabled(false)
			end
			if mainIdx then build.mainSocketGroup = mainIdx end
			local okMeasure, measured, report = pcall(measureEquippedReplacement, targetSlot, item, weaponSet)
			if mainIdx then
				build.mainSocketGroup = savedMainGroup
				ctx.refreshBuild()
			end
			if not okMeasure then error(measured, 0) end
			newOut, skillReport = measured, report
			if batchCtx then
				batchCtx.invalidated = true
			end
		elseif not alternate and batchCtx then
			local affectsTree = (slotCtrl.nodeId ~= nil)
				or itemMentionsAllocates(curItem)
				or itemMentionsAllocates(item)
			local ovr = { repSlotName = targetSlot, repItem = item }
			if batchCtx.optOverride then
				if batchCtx.optOverride.extraJewelFuncs then
					ovr.extraJewelFuncs = batchCtx.optOverride.extraJewelFuncs
				end
				if batchCtx.optOverride.skipWeaponSetContexts then
					ovr.skipWeaponSetContexts = true
				end
			end
			if affectsTree then
				batchCtx.setNodeCacheEnabled(false)
				newOut = batchCtx.evalExact(ovr, false, true)
				batchCtx.setNodeCacheEnabled(true)
			else
				newOut = batchCtx.evalExact(ovr, false, true)
			end
		elseif not alternate then
			newOut = calcFunc({ repSlotName = targetSlot, repItem = item }, true)
		end
		local comp = buildStatComparisonFromBefore(baseOut, baseStats, newOut)
		if fields then
			comp.before = selectedStats(baseOut, fields)
			comp.after = selectedStats(newOut, fields)
		end
		local warnings = (batchCtx and batchCtx.skipWarnings) and {} or collectSwapWarnings(baseOut, newOut, item)
		if skillReport and skillReport.mainSkillLost then
			warnings[#warnings + 1] = string.format(
				"Main skill %s comes from the replaced item and the new item does not grant it; DPS after the swap is another skill's",
				skillReport.mainSkillLost
			)
		end
		local grantedSkill = skillReport and skillReport.grantedSkill
		if grantedSkill and grantedSkill.levelBefore and grantedSkill.levelAfter and grantedSkill.levelBefore ~= grantedSkill.levelAfter then
			warnings[#warnings + 1] = string.format(
				"Granted skill %s: level %d -> %d (the level this character can use)",
				tostring(grantedSkill.name), grantedSkill.levelBefore, grantedSkill.levelAfter
			)
		end

		return {
			ok = true,
			index = index,
			id = entry.id or tostring(index),
			label = entry.label or item.name or tostring(index),
			targetSlot = targetSlot,
			candidate = {
				name = item.name or "",
				baseName = item.baseName or "",
				type = item.type or "",
				rarity = item.rarity or "RARE",
			},
			equipped = curItem and {
				name = curItem.name or "",
				baseName = curItem.baseName or "",
				rarity = curItem.rarity or "NORMAL",
			} or dkjson.null,
			before = (batchCtx and batchCtx.omitBefore) and nil or comp.before,
			after = comp.after,
			delta = comp.delta,
			pctChange = comp.pctChange,
			warnings = warnings,
			grantedSkill = grantedSkill or dkjson.null,
			mainSkillLost = (skillReport and skillReport.mainSkillLost) or dkjson.null,
		}
	end

	local function supportNeedsExactEval(gd, famIdx)
		if famIdx ~= nil then
			return true
		end
		local ge = gd and gd.grantedEffect
		if not ge then
			return true
		end
		if ge.hasGlobalEffect or ge.addGlobalFlags or ge.fromItem or ge.plusVersionOf then
			return true
		end
		if type(ge.levels) == "table" then
			local lv1 = ge.levels[1]
			if type(lv1) == "table" and (
				lv1.spiritReservationFlat or lv1.spiritReservationPercent
				or lv1.manaReservationFlat or lv1.manaReservationPercent
			) then
				return true
			end
		end
		local function modNameNeedsExact(mn)
			return mn:find("Level", 1, true) ~= nil
				or mn:find("Quality", 1, true) ~= nil
				or mn:find("Spirit", 1, true) ~= nil
				or mn:find("Reservation", 1, true) ~= nil
				or mn:find("GemProperty", 1, true) ~= nil
				or mn:find("ExtraSkill", 1, true) ~= nil
				or mn:find("Trigger", 1, true) ~= nil
				or mn:find("SocketProperty", 1, true) ~= nil
		end
		local function statNameNeedsExact(sn)
			return sn:find("gem_level", 1, true) ~= nil
				or sn:find("gem_quality", 1, true) ~= nil
				or sn:find("spirit", 1, true) ~= nil
				or sn:find("reservation", 1, true) ~= nil
				or sn:find("skill_level", 1, true) ~= nil
				or sn:find("triggered", 1, true) ~= nil
		end
		for _, mod in ipairs(ge.baseMods or {}) do
			if modNameNeedsExact(tostring(mod.name or "")) then
				return true
			end
		end
		for _, ss in ipairs(ge.statSets or {}) do
			for _, mod in ipairs(ss.baseMods or {}) do
				if modNameNeedsExact(tostring(mod.name or "")) then
					return true
				end
			end
			for _, st in ipairs(ss.stats or {}) do
				if statNameNeedsExact(tostring(st):lower()) then
					return true
				end
			end
			for _, cs in ipairs(ss.constantStats or {}) do
				if statNameNeedsExact(tostring(cs[1] or ""):lower()) then
					return true
				end
			end
		end
		return false
	end

	local function supportResult(name, status, requirement, fix)
		return {
			name = name, status = status, compatible = status == "compatible",
			failed_requirement = requirement or dkjson.null, fix = fix or dkjson.null,
		}
	end

	local function skillTypeExpression(types)
		local names, expression = {}, {}
		for name, id in pairs(SkillType) do names[id] = name end
		for _, id in ipairs(types) do
			if id == SkillType.NOT then
				expression[#expression] = "not " .. expression[#expression]
			elseif id == SkillType.AND or id == SkillType.OR then
				local right = table.remove(expression)
				local op = id == SkillType.AND and " and " or " or "
				expression[#expression] = "(" .. expression[#expression] .. op .. right .. ")"
			else
				expression[#expression + 1] = names[id] or tostring(id)
			end
		end
		return table.concat(expression, " or ")
	end

	local function isLineageGem(gd)
		if not gd then
			return false
		end
		return (gd.tags and gd.tags.lineage == true)
			or (gd.grantedEffect and gd.grantedEffect.isLineage == true)
			or false
	end

	local function isKalguuranSupport(gd)
		return gd.grantedEffect.support and gd.Tier == 0 and gd.grantedEffect.color == 4
			and not isLineageGem(gd)
	end

	local function checkSocketRequirements(build, group, replaceIdx, gd)
		-- PoB2 CalcSetup counts support colours across enabled groups, separately from gear.
		local count = 0
		local colour = gd.grantedEffect.color
		local kalguuran = isKalguuranSupport(gd)
		for _, grp in ipairs(build.skillsTab.socketGroupList) do
			if grp.enabled then
				for i, gem in ipairs(grp.gemList) do
					local other = gem.gemData
					if gem.enabled and other and other.grantedEffect.support and not other.grantedEffect.hidden
						and (grp ~= group or i ~= replaceIdx) and other.grantedEffect.color == colour
						and (not kalguuran or isKalguuranSupport(other)) then
						count = count + 1
					end
				end
			end
		end
		if kalguuran then
			-- GGG keyword KalguuranSupportGemLimit, by character level.
			local limit = 0
			for _, level in ipairs({1, 17, 33, 45, 65, 80}) do
				if build.characterLevel >= level then limit = limit + 1 end
			end
			if count >= limit then
				return supportResult(gd.name, "kalguuran_limit",
					"Level " .. build.characterLevel .. " allows " .. limit .. " Kalguuran supports.",
					"Replace an equipped Kalguuran support or choose a regular support.")
			end
		else
			local attr = ({"Str", "Dex", "Int"})[colour]
			local env = build.calcsTab.mainEnv
			if attr and not env.modDB:Flag(nil, "IgnoreAttributeRequirements") then
				local out = env.player.output
				local have = out[attr]
				if env.modDB:Flag(nil, "GemAttributeRequirementsSatisfiedByHighestAttribute") then
					have = math.max(out.Str, out.Dex, out.Int)
					attr = "highest attribute"
				end
				local need = (count + 1) * 5
				if have < need then
					return supportResult(gd.name, "attribute_deficit",
						"Socketed supports require " .. need .. " " .. attr .. " (have " .. have .. ").",
						"Gain " .. (need - have) .. " " .. attr .. " or replace a same-colour support.")
				end
			end
		end
		return supportResult(gd.name, "compatible")
	end

	ctx.checkSocketRequirements = checkSocketRequirements

	methods.list_valid_supports = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local dewater = (params and params.dewater == true)

		local function runListValidSupports()
			local build = ctx.build
			local rawGroupIdx = params and params.groupIndex ~= nil and tonumber(params.groupIndex) or nil
			local gIdx = (rawGroupIdx and rawGroupIdx >= 1) and math.floor(rawGroupIdx) or build.mainSocketGroup or 1
			local group = build.skillsTab.socketGroupList[gIdx]
			if not group then
				error("Unknown socket group index " .. tostring(gIdx), 0)
			end
			local activeSkill = group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
			local activeSkillName = (activeSkill and activeSkill.activeEffect and activeSkill.activeEffect.grantedEffect and activeSkill.activeEffect.grantedEffect.name)
				or group.label
				or ("Group " .. tostring(gIdx))
			if not activeSkill then
				return {
					slot = slotName,
					groupIndex = gIdx,
					activeSkillName = activeSkillName,
					supportCheck = params.checkSupport and supportResult(params.checkSupport, "unsupported_skill_type",
						"No active skill in this group.", "Select a group with an enabled active skill."),
					socketedGems = {},
					currentSupportImpacts = {},
					supports = {},
				}
			end

			local rawTier = params and params.tier ~= nil and tonumber(params.tier) or nil
			local tierFilter = (rawTier and rawTier >= 1) and math.floor(rawTier) or nil
			local rawMaxTier = params and params.maxTier ~= nil and tonumber(params.maxTier) or nil
			local maxTierFilter = (rawMaxTier and rawMaxTier >= 1) and math.floor(rawMaxTier) or nil
			local includeLineage = (params == nil or params.includeLineage ~= false)
			local excludeLineageConflicts = (params and params.excludeLineageConflicts == true)
			local rankByDps = (params and params.rankByDps == true)
			local rawTopN = params and params.topN ~= nil and tonumber(params.topN) or nil
			local topN = (rawTopN and rawTopN >= 1) and math.floor(rawTopN) or nil
			local rawGemSlot = params and params.gemSlot ~= nil and tonumber(params.gemSlot) or nil
			local explicitGemSlot = (rawGemSlot and rawGemSlot >= 1) and math.floor(rawGemSlot) or nil
			local replaceGemQuery = (params and type(params.replaceGem) == "string" and params.replaceGem ~= "") and params.replaceGem:lower() or nil
			local explicitUserReplace = (explicitGemSlot ~= nil) or (replaceGemQuery ~= nil)
			local bestSwap = (params and params.bestSwap == true)
			local overlayActive = (ctx.isPatch10OverlayActive and ctx.isPatch10OverlayActive(build)) or false
			local excludeGemSet = {}
			if params and type(params.excludeGems) == "table" then
				for _, rawEx in ipairs(params.excludeGems) do
					local exLow = tostring(rawEx or ""):lower():match("^%s*(.-)%s*$")
					if exLow ~= "" then
						excludeGemSet[exLow] = true
					end
				end
			end
			-- Enforce REMOVED_SUPPORTS_1_0 on native PoB2 v0.26.0+ OR active 1.0 overlay
			-- (respecting explicit overlay="off" on legacy 0.5 PoB2), unless caller opts in.
			local isNativePatch10 = (ctx.hasNative10Data == true)
			local includeUnobtainable = (params and params.includeUnobtainable == true)
				or (params and params.includeRemoved10 == true)
			local excludeRemoved10 = (overlayActive or isNativePatch10) and not includeUnobtainable
			local removed10Map = (excludeRemoved10 and ctx.REMOVED_SUPPORTS_1_0) or nil
			local excludedRemoved10Count = 0
			local warnings = {}

			-- Scan ALL socket groups on character to enforce PoE2 Lineage Support max_copies_per_char = 1
			local lineageElsewhereById = {}
			for otherIdx, otherGrp in ipairs(build.skillsTab.socketGroupList or {}) do
				if otherIdx ~= gIdx and otherGrp.enabled ~= false then
					local otherAct = otherGrp.displaySkillList and otherGrp.displaySkillList[otherGrp.mainActiveSkill or 1]
					local otherLabel = (otherAct and otherAct.activeEffect and otherAct.activeEffect.grantedEffect and otherAct.activeEffect.grantedEffect.name)
						or (otherGrp.label and otherGrp.label ~= "" and otherGrp.label)
						or ("Group " .. tostring(otherIdx))
					for _, g in ipairs(otherGrp.gemList or {}) do
						local gd = g.gemData
						if g.enabled ~= false and gd and gd.id and isLineageGem(gd) then
							lineageElsewhereById[gd.id] = otherLabel
						end
					end
				end
			end

			local equippedById = {}
			local equippedIdxByFamily = {}
			local socketedGems = {}
			local socketedEntryByGemIdx = {}
			local resolvedReplaceIdx = nil
			local supportOrdinal = 0
			for idx, g in ipairs(group.gemList or {}) do
				local gd = g.gemData
				local isSup = (gd and gd.grantedEffect and gd.grantedEffect.support) and true or false
				local gName = (gd and gd.name) or g.nameSpec or ("Gem " .. tostring(idx))
				if isSup then
					supportOrdinal = supportOrdinal + 1
					if explicitGemSlot and supportOrdinal == explicitGemSlot then
						resolvedReplaceIdx = idx
					end
					if replaceGemQuery and not resolvedReplaceIdx and gName:lower():find(replaceGemQuery, 1, true) then
						resolvedReplaceIdx = idx
					end
				end
				local sgRow = {
					gemIndex = idx,
					supportSlot = isSup and supportOrdinal or dkjson.null,
					name = gName,
					isSupport = isSup,
					supportTier = (gd and tonumber(gd.Tier)) or 0,
					isLineage = isLineageGem(gd),
					enabled = g.enabled ~= false,
				}
				socketedGems[#socketedGems + 1] = sgRow
				socketedEntryByGemIdx[idx] = sgRow
				if gd then
					if gd.id then equippedById[gd.id] = idx end
					if gd.gemFamily and isSup then
						if type(gd.gemFamily) == "table" then
							for _, fam in ipairs(gd.gemFamily) do
								equippedIdxByFamily[fam] = idx
							end
						else
							equippedIdxByFamily[gd.gemFamily] = idx
						end
					end
				end
			end

			if explicitGemSlot and not resolvedReplaceIdx then
				error("Support slot #" .. tostring(explicitGemSlot) .. " does not exist in socket group " .. tostring(gIdx) .. " (found " .. tostring(supportOrdinal) .. " supports)", 0)
			end

			local function lookupFamilyIdx(gd)
				if not gd or not gd.gemFamily then return nil end
				if type(gd.gemFamily) == "table" then
					for _, fam in ipairs(gd.gemFamily) do
						if equippedIdxByFamily[fam] then return equippedIdxByFamily[fam] end
					end
					return nil
				end
				return equippedIdxByFamily[gd.gemFamily]
			end

			local query = params.checkSupport and params.checkSupport:lower():match("^%s*(.-)%s*$")
			local checkedGem, checkedUnavailable
			local rawPartIndex = params and params.partIndex ~= nil and tonumber(params.partIndex) or nil
			local filterPartIndex = (rawPartIndex and rawPartIndex >= 1) and math.floor(rawPartIndex) or nil
			local rawOnlyPart = params and params.onlyPart ~= nil and tonumber(params.onlyPart) or nil
			local filterOnlyPart = (rawOnlyPart and rawOnlyPart >= 1) and math.floor(rawOnlyPart) or nil
			local rawExcludePart = params and params.excludePart ~= nil and tonumber(params.excludePart) or nil
			local filterExcludePart = (rawExcludePart and rawExcludePart >= 1) and math.floor(rawExcludePart) or nil

			local selectedParts = {}
			for _, skill in ipairs(group.displaySkillList) do
				if skill.activeEffect.srcInstance == activeSkill.activeEffect.srcInstance then
					selectedParts[#selectedParts + 1] = skill
				end
			end

			-- A trap throw and its triggered hit share one gem. A cooldown
			-- support can apply to the throw even when the hit is selected.
			local function supportsSelectedGem(effect)
				local anyMatched = false
				local onlyMatched = (filterOnlyPart ~= nil)
				local partMatched = (filterPartIndex == nil)
				for partIdx, skill in ipairs(selectedParts) do
					local okPart = calcLib.canGrantedEffectSupportActiveSkill(effect, skill)
					if okPart then
						anyMatched = true
						if filterExcludePart and partIdx == filterExcludePart then
							return false
						end
						if filterPartIndex and partIdx == filterPartIndex then
							partMatched = true
						end
						if filterOnlyPart and partIdx ~= filterOnlyPart then
							onlyMatched = false
						end
					elseif filterOnlyPart and partIdx == filterOnlyPart then
						onlyMatched = false
					end
				end
				if not anyMatched then
					return false
				end
				if filterPartIndex and not partMatched then
					return false
				end
				if filterOnlyPart and not onlyMatched then
					return false
				end
				return true
			end

			local function diagnoseSupport()
				local removed = ctx.REMOVED_SUPPORTS_1_0
				local gd = checkedGem
				if removed[query] or (gd and (removed[gd.name:lower()] or removed[gd.id:lower()])) then
					return supportResult(params.checkSupport, "removed_in_1_0",
						"This support was removed in 1.0.", "Use a current support from the ranking.")
				end
				if not gd or checkedUnavailable then
					return supportResult(params.checkSupport, "not_found",
						"No matching obtainable support.", "Use a current support name including tier, or its gem ID.")
				end
				local ge = gd.grantedEffect
				if not supportsSelectedGem(ge) then
					local skill = activeSkill.summonSkill or activeSkill
					if calcLib.doesTypeExpressionMatch(ge.excludeSkillTypes, skill.skillTypes) then
						local excluded = skillTypeExpression(ge.excludeSkillTypes)
						return supportResult(gd.name, "excluded_skill_type",
							activeSkillName .. " matches the exclusion " .. excluded .. ".",
							"Link to a skill outside that exclusion or choose a ranked support.")
					end
					local requirement = skillTypeExpression(ge.requireSkillTypes)
					if activeSkill.activeEffect.grantedEffect.cannotBeSupported then
						requirement = "a skill that accepts supports"
					elseif ge.supportGemsOnly and not activeSkill.activeEffect.gemData then
						requirement = "a socketed skill gem"
					elseif ge.isTrigger and activeSkill.actor.enemy.player ~= activeSkill.actor then
						requirement = "a player skill"
					end
					return supportResult(gd.name, "unsupported_skill_type",
						activeSkillName .. " does not meet the requirement for " .. requirement .. ".",
						"Link to a matching skill or select a ranked support for " .. activeSkillName .. ".")
				end
				local conflict = lookupFamilyIdx(gd) or equippedById[gd.id]
				if conflict and conflict ~= resolvedReplaceIdx then
					return supportResult(gd.name, "duplicate_family",
						socketedGems[conflict].name .. " already occupies this support family.",
						"Replace support slot " .. socketedGems[conflict].supportSlot .. " instead of adding another copy.")
				end
				local other = lineageElsewhereById[gd.id]
				if other then
					return supportResult(gd.name, "lineage_conflict",
						"Only one copy per character. Already linked to " .. other .. ".",
						"Remove it from " .. other .. " before linking it here.")
				end
				return checkSocketRequirements(build, group, resolvedReplaceIdx, gd)
			end

			local supports = {}
			for gemId, gemData in pairs(build.data.gems or {}) do
				local ge = gemData.grantedEffect
				local matches = query and (query == (gemData.name or ""):lower() or query == gemId:lower()
					or query == (gemData.gameId or ""):lower())
				if ge and ge.support and (not params.checkOnly or matches)
					and (not params.supportNames or params.supportNames[gemData.name]) then
					local isLineage = isLineageGem(gemData)
					local sTier = tonumber(gemData.Tier) or 0
					local isKalguuran = isKalguuranSupport(gemData)
					local isUnavailable = (ge.hidden == true)
						or (ge.fromItem == true)
						or (ge.fromTree == true)
						or (
							not includeUnobtainable
							and ((ge.legacy == true) or (sTier <= 0 and not isLineage and not isKalguuran))
						)
					local gemNameLow = tostring(gemData.name or gemId):lower()
					local gemIdLow = tostring(gemId):lower()
					if matches
						and (not checkedGem or not isUnavailable) then
						checkedGem, checkedUnavailable = gemData, isUnavailable
					end
					local excludedBy10 = removed10Map ~= nil and (removed10Map[gemNameLow] == true or removed10Map[gemIdLow] == true)
					local excludedByCaller = excludeGemSet[gemNameLow] == true or excludeGemSet[gemIdLow] == true
					if excludedBy10 then
						excludedRemoved10Count = excludedRemoved10Count + 1
					end
					local conflictSkill = isLineage and lineageElsewhereById[gemId] or nil
					local keep = not params.checkOnly and (not isUnavailable) and (not excludedBy10) and (not excludedByCaller)
					if keep and not includeLineage and isLineage then
						keep = false
					elseif keep and excludeLineageConflicts and conflictSkill ~= nil then
						keep = false
					elseif keep and tierFilter ~= nil then
						keep = (sTier == tierFilter) or (includeLineage and isLineage)
					elseif keep and maxTierFilter ~= nil then
						keep = (sTier >= 1 and sTier <= maxTierFilter) or (includeLineage and isLineage)
					end
					if keep then
						local okS, canSup = pcall(supportsSelectedGem, ge)
						if okS and canSup then
							supports[#supports + 1] = {
								_gemData = gemData,
								gemId = gemId,
								gameId = gemData.gameId or dkjson.null,
								name = gemData.name or gemId,
								supportTier = sTier,
								isLineage = isLineage,
								maxCopiesPerChar = isLineage and 1 or dkjson.null,
								lineageConflictSkill = conflictSkill or dkjson.null,
								gemFamily = gemData.gemFamily or dkjson.null,
								families = params.forOptimization and (ge.gemFamily or gemData.gemFamily),
								description = params.forOptimization and ge.description,
								reqStr = tonumber(gemData.reqStr) or 0,
								reqDex = tonumber(gemData.reqDex) or 0,
								reqInt = tonumber(gemData.reqInt) or 0,
								alreadySocketed = equippedById[gemId] ~= nil,
							}
						end
					end
				end
			end

			local baseDpsOut = 0
			local baseManaCost = 0
			local baseSpiritUnres = 0
			local currentSupportImpacts = {}
			local baselineVerified = true
			local baselineDrift = {}

			if rankByDps and #supports > 0 then
				local calcs = build.calcsTab.calcs
				local origOffence = calcs.offence
				local origBuildNodes = calcs.buildModListForNodeList
				local override = (gIdx ~= (build.mainSocketGroup or 1)) and { mainSocketGroup = gIdx } or nil
				local capturedBaseEnv = nil
				local preOffenceOut = nil
				local calcFunc, calcBase

				local function restoreCalcHooks()
					calcs.offence = origOffence
					calcs.buildModListForNodeList = origBuildNodes
				end

				local okRank, rankErr = pcall(function()
					-- Capture baseEnv + pre-offence defence/attribute output in the same pass as GetMiscCalculator.
					if override == nil then
						calcs.offence = function(env, actor, sk)
							if capturedBaseEnv == nil and actor == env.player then
								capturedBaseEnv = env
								preOffenceOut = copyTable(actor.output, true)
							end
							return origOffence(env, actor, sk)
						end
					end
					calcFunc, calcBase = calcs.getMiscCalculator(build)
					calcs.offence = origOffence

					if override ~= nil then
						calcs.offence = function(env, actor, sk)
							if capturedBaseEnv == nil and actor == env.player then
								capturedBaseEnv = env
								preOffenceOut = copyTable(actor.output, true)
							end
							return origOffence(env, actor, sk)
						end
						local envO = calcs.initEnv(build, "CALCULATOR", override)
						calcs.perform(envO, true)
						calcs.offence = origOffence
					end

					local baseOut = override and (capturedBaseEnv and capturedBaseEnv.player and capturedBaseEnv.player.output or calcFunc(override, false)) or calcBase
					local baseStats = ctx.extractStatsTable(baseOut)
					local useFull = (override == nil) and (group.includeInFullDPS == true) and (safeNum(baseStats.FullDPS, 0) > 0)
					-- EffectiveDPS includes other groups' FullDPS even when this group is excluded.
					local function rankingDps(stats)
						if useFull then return safeNum(stats.FullDPS, 0) end
						return math.max(stats.PlayerSkillDPS, stats.MinionSkillDPS or 0)
					end
					local baseDps = rankingDps(baseStats)
					baseDpsOut = baseDps
					baseManaCost = safeNum(baseStats.ManaCost, 0)
					baseSpiritUnres = safeNum(baseStats.SpiritUnreserved, 0)
					local fastOpts = { nodeAlloc = true, requirementsItems = true, skipEHP = true }

					-- Memoize passive tree + radius jewel mod lists (tree & items never change while swapping supports).
					local nodeModCache = {}
					calcs.buildModListForNodeList = function(env, nodeList, finishJewels, includeKeystoneMods)
						if env and nodeList == env.allocNodes then
							local cacheKey = tostring(env.weaponSet) .. ":" .. tostring(finishJewels == true) .. ":" .. tostring(includeKeystoneMods == true)
							local cached = nodeModCache[cacheKey]
							if cached ~= nil then
								return cached
							end
							local built = origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
							nodeModCache[cacheKey] = built
							return built
						end
						return origBuildNodes(env, nodeList, finishJewels, includeKeystoneMods)
					end

					-- Pre-collect ExtraJewelFunc once so CalcSetup never triggers a second recursive initEnv pass.
					local optOverride = {}
					if override then
						for k, v in pairs(override) do optOverride[k] = v end
					end
					local ejfList = new("ModList"):ModList()
					if capturedBaseEnv and capturedBaseEnv.modDB then
						for _, mod in ipairs(capturedBaseEnv.modDB:Tabulate("LIST", nil, "ExtraJewelFunc")) do
							ejfList:AddMod(mod.mod)
						end
					end
					optOverride.extraJewelFuncs = ejfList

					local function matchesBaseSnapshot(out)
						if not out then return false end
						local pStats = ctx.extractStatsTable(out)
						local pDps = rankingDps(pStats)
						local dpsTol = math.max(1e-2, math.abs(baseDps) * 1e-6)
						return math.abs(pDps - baseDps) <= dpsTol
							and math.abs(safeNum(pStats.ManaCost, 0) - baseManaCost) <= 1e-2
							and math.abs(safeNum(pStats.Spirit, 0) - safeNum(baseStats.Spirit, 0)) <= 1e-2
							and math.abs(safeNum(pStats.SpiritUnreserved, 0) - baseSpiritUnres) <= 1e-2
							and math.abs(safeNum(pStats.Str, 0) - safeNum(baseStats.Str, 0)) <= 1e-2
							and math.abs(safeNum(pStats.Dex, 0) - safeNum(baseStats.Dex, 0)) <= 1e-2
							and math.abs(safeNum(pStats.Int, 0) - safeNum(baseStats.Int, 0)) <= 1e-2
					end

					-- Self-verify whether skipping auxiliary other-weapon-set contexts preserves exact
					-- DPS/Mana/Spirit/Attributes (skipEHP=true avoids ~1s EHP cost and leaves fastEnv clean).
					if not useFull then
						local probeOverride = {}
						for k, v in pairs(optOverride) do probeOverride[k] = v end
						probeOverride.skipWeaponSetContexts = true
						local okProbe, probeEnv = pcall(function()
							local envP = calcs.initEnv(build, "CALCULATOR", probeOverride)
							calcs.perform(envP, true)
							return envP
						end)
						if okProbe and probeEnv and probeEnv.player and matchesBaseSnapshot(probeEnv.player.output) then
							optOverride.skipWeaponSetContexts = true
						end
					end

					-- Self-verify whether upstream PoB2's `accelerate.requirementsItems = true` preserves
					-- exact Spirit/DPS/Attributes on call #2 (upstream CalcSetup writes some item-derived
					-- Spirit/Charm multipliers directly into env.modDB instead of env.itemModDB).
					local okWarm1 = pcall(calcFunc, optOverride, useFull, fastOpts)
					local okWarm2, warmOut2 = false, nil
					if okWarm1 then
						okWarm2, warmOut2 = pcall(calcFunc, optOverride, useFull, fastOpts)
					end
					if not (okWarm2 and matchesBaseSnapshot(warmOut2)) then
						fastOpts = { nodeAlloc = true, skipEHP = true }
					end

					local gemList = group.gemList
					local savedDisplayGemList = group.displayGemList
					local appendIdx = #gemList + 1
					local preGemCount = #gemList
					local preGemSnap = {}
					for i = 1, preGemCount do
						local gItem = gemList[i]
						preGemSnap[i] = { gem = gItem, enabled = gItem and gItem.enabled }
					end

					-- Evaluate per-slot DPS contribution for currently socketed supports (also identifies weakest for --best-swap).
					if supportOrdinal > 0 then
						local weakestIdx = nil
						local weakestOrdinal = nil
						local weakestName = nil
						local highestRemDps = -1
						local supOrd = 0
						for idxG, g in ipairs(gemList) do
							local ggd = g.gemData
							local isSup = (ggd and ggd.grantedEffect and ggd.grantedEffect.support) and true or false
							if isSup then
								supOrd = supOrd + 1
								local sName = (ggd and ggd.name) or g.nameSpec or ("Support #" .. tostring(supOrd))
								if g.enabled ~= false then
									local wasEnabled = g.enabled
									local okRem, remOut = pcall(function()
										g.enabled = false
										return calcFunc(optOverride, useFull, fastOpts)
									end)
									g.enabled = wasEnabled
									group.displayGemList = savedDisplayGemList
									if okRem and remOut then
										local remStats = ctx.extractStatsTable(remOut)
										local remDps = rankingDps(remStats)
										local dpsLossPct = baseDps > 0 and ((remDps - baseDps) / baseDps * 100.0) or 0.0
										local dpsContribPct = remDps > 0 and ((baseDps - remDps) / remDps * 100.0) or (baseDps > 0 and 100.0 or 0.0)
										local impRow = {
											gemIndex = idxG,
											supportSlot = supOrd,
											name = sName,
											dpsBefore = baseDps,
											dpsWithout = remDps,
											dpsLossPct = dpsLossPct,
											dpsContributionPct = dpsContribPct,
											isWeakest = false,
										}
										currentSupportImpacts[#currentSupportImpacts + 1] = impRow
										local sgRow = socketedEntryByGemIdx[idxG]
										if sgRow then
											sgRow.dpsWithout = remDps
											sgRow.dpsLossPct = dpsLossPct
											sgRow.dpsContributionPct = dpsContribPct
											sgRow.isWeakest = false
										end
										if remDps > highestRemDps then
											highestRemDps = remDps
											weakestIdx = idxG
											weakestOrdinal = supOrd
											weakestName = sName
										end
									end
								end
							end
						end
						if weakestIdx then
							for _, imp in ipairs(currentSupportImpacts) do
								if imp.gemIndex == weakestIdx then
									imp.isWeakest = true
								end
							end
							local wSg = socketedEntryByGemIdx[weakestIdx]
							if wSg then wSg.isWeakest = true end
						end
						if bestSwap and not resolvedReplaceIdx and supportOrdinal >= 5 and weakestIdx then
							resolvedReplaceIdx = weakestIdx
							explicitGemSlot = weakestOrdinal
							warnings[#warnings + 1] = "Auto-selected weakest socketed support (#"
								.. tostring(weakestOrdinal) .. " " .. tostring(weakestName)
								.. ") for legal 6-link --best-swap replacement."
						elseif supportOrdinal >= 5 and not resolvedReplaceIdx then
							warnings[#warnings + 1] = "Active skill already has " .. tostring(supportOrdinal)
								.. "/5 support sockets filled (PoE2 6-link max); unreplaced candidates simulate "
								.. "a hypothetical extra socket. Pass --replace-slot / --replace-gem or --best-swap "
								.. "for legal 6-link replacements."
						end
					elseif supportOrdinal >= 5 and not resolvedReplaceIdx then
						warnings[#warnings + 1] = "Active skill already has " .. tostring(supportOrdinal)
							.. "/5 support sockets filled (PoE2 6-link max); unreplaced candidates simulate "
							.. "a hypothetical extra socket. Pass --replace-slot / --replace-gem or --best-swap "
							.. "for legal 6-link replacements."
					end

					local function resolveTargetIdx(famIdx)
						if explicitUserReplace then
							return resolvedReplaceIdx or famIdx or appendIdx
						end
						return famIdx or resolvedReplaceIdx or appendIdx
					end

					local function populateCandidateFromOutput(entry, out, replacedName)
						local afterStats = ctx.extractStatsTable(out)
						local newDps = rankingDps(afterStats)
						local delta = newDps - baseDps
						local mCost = safeNum(afterStats.ManaCost, 0)
						local mPerSec = safeNum(afterStats.ManaPerSecondCost, 0)
						local mRegen = safeNum(afterStats.ManaRegenRecovery, 0)
						local mUnres = safeNum(afterStats.ManaUnreserved, 0)
						local spUnres = safeNum(afterStats.SpiritUnreserved, 0)
						entry.dpsBefore = baseDps
						entry.dpsAfter = newDps
						entry.dpsDelta = delta
						entry.dpsPct = baseDps > 0 and (delta / baseDps * 100.0) or 0.0
						entry.replacesGem = replacedName
						entry.manaCostBefore = baseManaCost
						entry.manaCostAfter = mCost
						entry.manaPerSecondAfter = mPerSec
						entry.manaRegenAfter = mRegen
						entry.manaSustainableAfter = (mUnres >= mCost) and (mPerSec <= 0 or mRegen >= mPerSec * 0.8)
						entry.spiritUnreservedBefore = baseSpiritUnres
						entry.spiritUnreservedAfter = spUnres
						entry.spiritAlreadyOverflowing = (baseSpiritUnres < 0)
						entry.spiritOverflow = (spUnres < 0) and (spUnres < baseSpiritUnres)
						entry.attributesMetAfter = (safeNum(afterStats.Str, 0) >= safeNum(afterStats.ReqStr, 0))
							and (safeNum(afterStats.Dex, 0) >= safeNum(afterStats.ReqDex, 0))
							and (safeNum(afterStats.Int, 0) >= safeNum(afterStats.ReqInt, 0))
					end

					local function populateNeutralCandidate(entry)
						entry.dpsBefore = baseDps
						entry.dpsAfter = baseDps
						entry.dpsDelta = 0
						entry.dpsPct = 0
						entry.replacesGem = dkjson.null
						entry.manaCostBefore = baseManaCost
						entry.manaCostAfter = baseManaCost
						entry.manaSustainableAfter = (safeNum(baseStats.ManaRegenRecovery, 0) >= safeNum(baseStats.ManaPerSecondCost, 0))
							and (safeNum(baseStats.ManaUnreserved, 0) >= baseManaCost)
						entry.spiritUnreservedBefore = baseSpiritUnres
						entry.spiritUnreservedAfter = baseSpiritUnres
						entry.spiritAlreadyOverflowing = (baseSpiritUnres < 0)
						entry.spiritOverflow = false
						entry.attributesMetAfter = (safeNum(baseStats.Str, 0) >= safeNum(baseStats.ReqStr, 0))
							and (safeNum(baseStats.Dex, 0) >= safeNum(baseStats.ReqDex, 0))
							and (safeNum(baseStats.Int, 0) >= safeNum(baseStats.ReqInt, 0))
					end

					local hasSupportColorScaling = false
					if build.spec and build.spec.allocNodes then
						for _, nd in pairs(build.spec.allocNodes) do
							local dn = nd and nd.dn
							if dn == "Crystallised Immunity" or dn == "Crystallised Immunities" or dn == "Crystal Immunities" or dn == "Gem Studded" then
								hasSupportColorScaling = true
								break
							end
						end
					end

					local origMainSkill = capturedBaseEnv and capturedBaseEnv.player and capturedBaseEnv.player.mainSkill or nil
					local origBaseOut = capturedBaseEnv and capturedBaseEnv.player and capturedBaseEnv.player.output or nil
					local baseMainSkillDps = origBaseOut and safeNum(origBaseOut[actorDpsStat(origBaseOut)], 0) or 0
					local canUseFastScreen = (#supports > 25)
						and capturedBaseEnv ~= nil
						and preOffenceOut ~= nil
						and origMainSkill ~= nil
						and origMainSkill.activeEffect ~= nil
						and origMainSkill.effectList ~= nil
						and not origMainSkill.minion
						and not origMainSkill.triggeredBy
						and not hasSupportColorScaling
						and (not useFull or (group.includeInFullDPS == true and baseMainSkillDps > 0))

					local exactQueue = {}
					local fastPool = {}

					if canUseFastScreen then
						local origEnemyOut = copyTable(capturedBaseEnv.enemy.output or {}, true)
						local origPlayerModDB = capturedBaseEnv.player.modDB
						local origEnemyModDB = capturedBaseEnv.enemy.modDB
						local baseEffect = origMainSkill.activeEffect
						local baseSupports = origMainSkill.effectList
						local groupCountMult = tonumber(group.groupCount) or 1
						local fastScreenOk, fastScreenErr = pcall(function()
							for idxSup, entry in ipairs(supports) do
								if idxSup % 32 == 0 then checkParentAlive() end
								if entry.alreadySocketed then
									populateNeutralCandidate(entry)
								else
									local gd = entry._gemData
									local famIdx = lookupFamilyIdx(gd)
									local targetIdx = resolveTargetIdx(famIdx)
									entry._targetIdx = targetIdx
									if supportNeedsExactEval(gd, famIdx) then
										exactQueue[#exactQueue + 1] = entry
									else
										local oldSlot = gemList[targetIdx]
										local replacedName = (oldSlot and oldSlot.gemData and oldSlot.gemData.name) or dkjson.null
										local lvl = (build.skillsTab.ProcessGemLevel and build.skillsTab:ProcessGemLevel(gd)) or gd.naturalMaxLevel or 1
										local fakeGem = {
											level = lvl,
											quality = 0,
											count = 1,
											enabled = true,
											enableGlobal1 = true,
											enableGlobal2 = true,
											gemId = gd.id,
											nameSpec = gd.name,
											skillId = gd.grantedEffectId,
											gemData = gd,
										}
										local newSupList = {}
										for j = 2, #baseSupports do
											local eff = baseSupports[j]
											if eff.srcInstance ~= oldSlot then
												newSupList[#newSupList + 1] = eff
											end
										end
										newSupList[#newSupList + 1] = {
											grantedEffect = gd.grantedEffect,
											level = lvl,
											quality = 0,
											srcInstance = fakeGem,
											gemData = gd,
											superseded = false,
											isSupporting = {},
										}

										local childPlayerDB = new("ModDB"):ModDB(origPlayerModDB)
										childPlayerDB.actor = capturedBaseEnv.player
										childPlayerDB.conditions = copyTable(origPlayerModDB.conditions, true)
										childPlayerDB.multipliers = copyTable(origPlayerModDB.multipliers, true)
										local childEnemyDB = new("ModDB"):ModDB(origEnemyModDB)
										childEnemyDB.actor = capturedBaseEnv.enemy
										childEnemyDB.conditions = copyTable(origEnemyModDB.conditions, true)
										childEnemyDB.multipliers = copyTable(origEnemyModDB.multipliers, true)

										local tmpOut = copyTable(preOffenceOut, true)
										capturedBaseEnv.player.modDB = childPlayerDB
										capturedBaseEnv.modDB = childPlayerDB
										capturedBaseEnv.enemy.modDB = childEnemyDB
										capturedBaseEnv.enemyDB = childEnemyDB
										capturedBaseEnv.player.output = tmpOut
										capturedBaseEnv.enemy.output = copyTable(origEnemyOut, true)

										local okOff = pcall(function()
											local sk = calcs.createActiveSkill(baseEffect, newSupList, capturedBaseEnv, capturedBaseEnv.player, group)
											sk.slotName = origMainSkill.slotName
											calcs.buildActiveSkillModList(capturedBaseEnv, sk)
											sk.skillModList = new("ModList"):ModList(sk.baseSkillModList)
											capturedBaseEnv.player.mainSkill = sk
											origOffence(capturedBaseEnv, capturedBaseEnv.player, sk)
										end)

										if okOff then
											local candSkillDps = safeNum(tmpOut[actorDpsStat(tmpOut)], 0)
											local fastDps = useFull
												and (baseDps + (candSkillDps - baseMainSkillDps) * groupCountMult)
												or candSkillDps
											local delta = fastDps - baseDps
											local mCost = safeNum(tmpOut.ManaCost, 0)
											local mPerSec = safeNum(tmpOut.ManaPerSecondCost, 0)
											local mRegen = safeNum(tmpOut.ManaRegenRecovery, 0)
											local mUnres = safeNum(tmpOut.ManaUnreserved, 0)
											entry.dpsBefore = baseDps
											entry.dpsAfter = fastDps
											entry.dpsDelta = delta
											entry.dpsPct = baseDps > 0 and (delta / baseDps * 100.0) or 0.0
											entry.replacesGem = replacedName
											entry.manaCostBefore = baseManaCost
											entry.manaCostAfter = mCost
											entry.manaPerSecondAfter = mPerSec
											entry.manaRegenAfter = mRegen
											entry.manaSustainableAfter = (mUnres >= mCost) and (mPerSec <= 0 or mRegen >= mPerSec * 0.8)
											entry.spiritUnreservedBefore = baseSpiritUnres
											entry.spiritUnreservedAfter = baseSpiritUnres
											entry.spiritAlreadyOverflowing = (baseSpiritUnres < 0)
											entry.spiritOverflow = false
											entry.attributesMetAfter = (safeNum(tmpOut.Str, 0) >= safeNum(tmpOut.ReqStr, 0))
												and (safeNum(tmpOut.Dex, 0) >= safeNum(tmpOut.ReqDex, 0))
												and (safeNum(tmpOut.Int, 0) >= safeNum(tmpOut.ReqInt, 0))
											fastPool[#fastPool + 1] = entry
										else
											exactQueue[#exactQueue + 1] = entry
										end
									end
								end
							end
						end)
						capturedBaseEnv.player.output = origBaseOut
						capturedBaseEnv.enemy.output = origEnemyOut
						capturedBaseEnv.player.mainSkill = origMainSkill
						capturedBaseEnv.player.modDB = origPlayerModDB
						capturedBaseEnv.modDB = origPlayerModDB
						capturedBaseEnv.enemy.modDB = origEnemyModDB
						capturedBaseEnv.enemyDB = origEnemyModDB
						if not fastScreenOk then
							-- Fallback cleanly to full exact pass if fast screen hit an unexpected skill shape.
							exactQueue = {}
							fastPool = {}
							for _, entry in ipairs(supports) do
								if not entry.alreadySocketed then
									local famIdx = lookupFamilyIdx(entry._gemData)
									entry._targetIdx = resolveTargetIdx(famIdx)
									exactQueue[#exactQueue + 1] = entry
								end
							end
						else
							table.sort(fastPool, function(a, b)
								if math.abs((a.dpsDelta or 0) - (b.dpsDelta or 0)) > 1e-4 then
									return (a.dpsDelta or 0) > (b.dpsDelta or 0)
								end
								return a.name < b.name
							end)
							local refineLimit = math.min(#fastPool, math.max((topN or 15) + 6, 22))
							for i = 1, refineLimit do
								exactQueue[#exactQueue + 1] = fastPool[i]
							end
						end
					else
						for _, entry in ipairs(supports) do
							if entry.alreadySocketed then
								populateNeutralCandidate(entry)
							else
								local famIdx = lookupFamilyIdx(entry._gemData)
								entry._targetIdx = resolveTargetIdx(famIdx)
								exactQueue[#exactQueue + 1] = entry
							end
						end
					end

					-- Phase 2: Exact full PoB2 verification for all top candidates + special/level/spirit/family supports.
					for idxEx, entry in ipairs(exactQueue) do
						if idxEx % 16 == 0 then checkParentAlive() end
						local gd = entry._gemData
						local targetIdx = entry._targetIdx or resolveTargetIdx(lookupFamilyIdx(gd))
						local oldSlot = gemList[targetIdx]
						local replacedName = (oldSlot and oldSlot.gemData and oldSlot.gemData.name) or dkjson.null
						local lvl = (build.skillsTab.ProcessGemLevel and build.skillsTab:ProcessGemLevel(gd)) or gd.naturalMaxLevel or 1
						local okCalc, out = pcall(function()
							gemList[targetIdx] = {
								level = lvl,
								quality = 0,
								count = 1,
								enabled = true,
								enableGlobal1 = true,
								enableGlobal2 = true,
								gemId = gd.id,
								nameSpec = gd.name,
								skillId = gd.grantedEffectId,
								gemData = gd,
							}
							return calcFunc(optOverride, useFull, fastOpts)
						end)
						gemList[targetIdx] = oldSlot
						group.displayGemList = savedDisplayGemList

						if okCalc and out then
							populateCandidateFromOutput(entry, out, replacedName)
						else
							populateNeutralCandidate(entry)
						end
					end

					-- Post-ranking baseline drift verification: ensure gemList, CoW references,
					-- and baseline calc output match pre-ranking state with zero leaked mutations.
					if #gemList ~= preGemCount then
						baselineVerified = false
						baselineDrift[#baselineDrift + 1] = "gemList_length_drift:" .. tostring(#gemList) .. "!=" .. tostring(preGemCount)
						for i = preGemCount + 1, #gemList do
							gemList[i] = nil
						end
					end
					for i = 1, preGemCount do
						local snap = preGemSnap[i]
						if gemList[i] ~= snap.gem then
							baselineVerified = false
							baselineDrift[#baselineDrift + 1] = "gemList_slot_drift:" .. tostring(i)
							gemList[i] = snap.gem
						end
						if gemList[i] and gemList[i].enabled ~= snap.enabled then
							baselineVerified = false
							baselineDrift[#baselineDrift + 1] = "gemList_enabled_drift:" .. tostring(i)
							gemList[i].enabled = snap.enabled
						end
					end
					if group.displayGemList ~= savedDisplayGemList then
						baselineVerified = false
						baselineDrift[#baselineDrift + 1] = "displayGemList_drift"
						group.displayGemList = savedDisplayGemList
					end
					local hasUnrestoredDrift = false
					local okPostBase, postBaseOut = pcall(calcFunc, optOverride, useFull, fastOpts)
					if not (okPostBase and matchesBaseSnapshot(postBaseOut)) then
						baselineVerified = false
						hasUnrestoredDrift = true
						baselineDrift[#baselineDrift + 1] = "baseline_stats_drift"
					end
					if hasUnrestoredDrift then
						baselineDrift._hasUnrestored = true
					end
				end)

				restoreCalcHooks()
				if calcs.offence ~= origOffence or calcs.buildModListForNodeList ~= origBuildNodes then
					baselineVerified = false
					baselineDrift[#baselineDrift + 1] = "calc_hook_not_restored"
					calcs.offence = origOffence
					calcs.buildModListForNodeList = origBuildNodes
				end
				if not baselineVerified then
					local hasUnrestored = baselineDrift._hasUnrestored == true
					baselineDrift._hasUnrestored = nil
					local driftPrefix = hasUnrestored
						and "Optimizer baseline drift detected: "
						or "Optimizer baseline drift detected and restored: "
					warnings[#warnings + 1] = driftPrefix .. table.concat(baselineDrift, ", ")
				end
				for _, entry in ipairs(supports) do
					entry._gemData = nil
					entry._targetIdx = nil
				end
				calcFunc, calcBase = nil, nil
				capturedBaseEnv, preOffenceOut = nil, nil
				collectgarbage("collect")
				if not okRank then
					error(rankErr, 0)
				end

				local isSwapMode = (bestSwap or resolvedReplaceIdx ~= nil)
				table.sort(supports, function(a, b)
					if isSwapMode then
						local aEq = a.alreadySocketed == true
						local bEq = b.alreadySocketed == true
						if aEq ~= bEq then
							return not aEq
						end
					end
					local aBlocked = a.spiritOverflow == true
					local bBlocked = b.spiritOverflow == true
					if aBlocked ~= bBlocked then
						return not aBlocked
					end
					if math.abs((a.dpsDelta or 0) - (b.dpsDelta or 0)) > 1e-4 then
						return (a.dpsDelta or 0) > (b.dpsDelta or 0)
					end
					return a.name < b.name
				end)
			else
				for _, entry in ipairs(supports) do
					entry._gemData = nil
					entry._targetIdx = nil
				end
				table.sort(supports, function(a, b) return a.name < b.name end)
			end

			local totalValidSupports = #supports
			if topN and topN > 0 and #supports > topN then
				local trimmed = {}
				for i = 1, topN do trimmed[i] = supports[i] end
				supports = trimmed
			end

			return {
				slot = slotName,
				groupIndex = gIdx,
				activeSkillName = activeSkillName,
				supportCheck = query and diagnoseSupport(),
				checkedGemId = checkedGem and checkedGem.id,
				supportCountSocketed = supportOrdinal,
				supportsFull = (supportOrdinal >= 5),
				hypotheticalExtraSocket = (supportOrdinal >= 5 and resolvedReplaceIdx == nil),
				replacedSupportSlot = explicitGemSlot or dkjson.null,
				baseDps = baseDpsOut,
				baseManaCost = baseManaCost,
				baseSpiritUnreserved = baseSpiritUnres,
				socketedGems = socketedGems,
				currentSupportImpacts = currentSupportImpacts,
				totalValid = totalValidSupports,
				count = #supports,
				patchOverlay = (ctx.getEffectivePatchOverlay and ctx.getEffectivePatchOverlay(build)) or "off",
				excludedRemoved10Count = excludedRemoved10Count,
				baselineVerified = baselineVerified,
				baselineDrift = baselineDrift,
				supports = supports,
				warnings = warnings,
			}
		end

		if dewater then
			return ctx.withDewateredBuild({ pinnacleBoss = true }, runListValidSupports)
		end
		return runListValidSupports()
	end

	methods.measure_budget_combination = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local original = ctx.getSlotXml(entry)
		local ok, result = pcall(function()
			local build = ctx.build
			local tabs = build.itemsTab
			local expected, purchased, details = {}, {}, {}
			for _, ctrl in ipairs(tabs.orderedSlots) do
				if ctrl.selItemId ~= 0 then expected[ctrl.slotName] = ctrl.selItemId end
			end
			local mainSkill = ctx.captureMainSkill()
			for _, offer in ipairs(params.items) do
				local ctrl = tabs.slots[offer.slot]
				if not ctrl then return { rejection = "incompatible_slot" } end
				local parsed, item = pcall(function() return new("Item"):Item(offer.itemText) end)
				if not parsed or not item.base then return { rejection = "invalid_item" } end
				local level = math.max(item.requirements.level or 0, offer.requiredLevel or 0)
				if level > build.characterLevel then return { rejection = "level_requirement" } end
				tabs:AddItem(item, true)
				ctx.equipWithGrants(ctrl, item)
				expected[offer.slot], purchased[offer.slot] = item.id, item
				details[offer.slot] = { requiredLevel = level, label = item.name }
			end
			ctx.refreshBuild()
			ctx.restoreMainSkill(mainSkill)
			build = ctx.build
			tabs = build.itemsTab
			local env = build.calcsTab.mainEnv
			for name, item in pairs(purchased) do
				local ctrl = tabs.slots[name]
				if not ctrl or not tabs:IsItemValidForSlot(item, name) then
					return { rejection = "incompatible_slot" }
				end
				local utility = item.type == "Flask" or item.type == "Charm"
				if (ctrl.weaponSet and ctrl.weaponSet ~= env.weaponSet)
					or (utility and not env.itemSlotIndex[item])
					or (not utility and not env.player.itemList[(name:gsub(" Swap", ""))]) then
					return { rejection = "inactive_slot" }
				end
			end
			for name, id in pairs(expected) do
				local ctrl = tabs.slots[name]
				if not ctrl or ctrl.selItemId ~= id then return { rejection = "displaced_equipment" } end
			end
			return { items = details, stats = ctx.extractStatsTable(), character = ctx.extractCharacterInfo(),
				skills = ctx.extractSkillsInfo(), tree = ctx.extractTreeInfo() }
		end)
		ctx.loadEngineFromXML(original, slotName)
		if not ok then error(result, 0) end
		return result
	end

	methods.diff_item = function(params)
		if not params or type(params.itemText) ~= "string" then
			error("params.itemText is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		checkParentAlive()
		local res = evalSingleCandidateItem(params, 1)
		if not res.ok then
			error(res.error, 0)
		end
		res.slot = slotName
		return res
	end

	methods.diff_items_batch = function(params)
		if not params or type(params.items) ~= "table" then
			error("params.items (array of {id?, label?, targetSlot?, itemText}) is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local t0 = os.clock()
		local results = {}
		local validRanked = {}
		local sortMetric = (params.sortBy and tostring(params.sortBy)) or "EffectiveDPS"
		local itemsArr = params.items

		local session = nil
		if #itemsArr > 0 then
			session = initFastCalcSession(ctx.build, {
				useFullDPS = true,
				cacheNodes = true,
				trySkipWeaponSet = (#itemsArr >= 4),
				skipEHP = false,
			})
			session.omitBefore = (params.omitBefore == true)
			session.skipWarnings = (params.skipWarnings == true)
		end

		local okLoop, loopErr = pcall(function()
			for i, entry in ipairs(itemsArr) do
				checkParentAlive()
				if session and session.invalidated then
					session.cleanup()
					session = initFastCalcSession(ctx.build, {
						useFullDPS = true,
						cacheNodes = true,
						trySkipWeaponSet = (#itemsArr >= 4),
						skipEHP = false,
					})
					session.omitBefore = (params.omitBefore == true)
					session.skipWarnings = (params.skipWarnings == true)
				end
				local r = evalSingleCandidateItem(entry, i, session, params.fields)
				results[#results + 1] = r
				if r.ok then
					validRanked[#validRanked + 1] = {
						id = r.id,
						index = r.index,
						label = r.label,
						targetSlot = r.targetSlot,
						score = safeNum(r.delta[sortMetric], safeNum(r.delta.EffectiveDPS, 0)),
						effectiveDpsDelta = r.delta.EffectiveDPS,
						effectiveDpsPct = r.pctChange.EffectiveDPS,
						totalEhpDelta = r.delta.TotalEHP,
						totalEhpPct = r.pctChange.TotalEHP,
						warningCount = #r.warnings,
					}
				end
			end
		end)
		if session then
			session.cleanup()
			session = nil
		end
		if #itemsArr > 20 then
			collectgarbage("collect")
		end
		if not okLoop then
			error(loopErr, 0)
		end

		table.sort(validRanked, function(a, b) return a.score > b.score end)
		local elapsedMs = (os.clock() - t0) * 1000.0
		return {
			slot = slotName,
			count = #results,
			sortBy = sortMetric,
			elapsedMs = elapsedMs,
			results = results,
			ranking = validRanked,
		}
	end

	methods.probe_spirit_impacts = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local t0 = os.clock()

		local equippedGroups = (params and type(params.equippedGroups) == "table") and params.equippedGroups or {}
		local candidateSkills = (params and type(params.candidateSkills) == "table") and params.candidateSkills or {}
		local wantSources = (params and params.includeSpiritSources == true)

		local spiritSources = nil
		if wantSources and build.calcsTab and build.calcsTab.mainEnv then
			spiritSources = extractSpiritSourcesFromEnv(build, build.calcsTab.mainEnv)
		end

		local impacts = {}
		if #equippedGroups == 0 and #candidateSkills == 0 then
			return {
				slot = slotName,
				impacts = impacts,
				spiritSources = spiritSources,
				elapsedMs = (os.clock() - t0) * 1000.0,
			}
		end

		local function pctDelta(beforeVal, afterVal)
			if beforeVal > 0 then
				return math.floor((((afterVal - beforeVal) / beforeVal) * 100.0) * 100 + 0.5) / 100
			end
			return afterVal > 0 and 100.0 or 0.0
		end

		local session = initFastCalcSession(build, {
			useFullDPS = true,
			cacheNodes = true,
			trySkipWeaponSet = true,
			skipEHP = false,
		})

		local okRun, runErr = pcall(function()
			if wantSources and spiritSources == nil and session.baseEnv then
				spiritSources = extractSpiritSourcesFromEnv(build, session.baseEnv)
			end
			local baseOut = session.baseOut
			local baseDps = extractScalarStat(baseOut, "EffectiveDPS")
			local baseEhp = safeNum(baseOut.TotalEHP, 0)
			local baseManaRegen = safeNum(baseOut.ManaRegenRecovery, 0)
			local baseLifeRegen = safeNum(baseOut.LifeRegenRecovery, 0)
			local evalExact = session.evalExact
			local optOverride = session.optOverride

			local sgList = build.skillsTab.socketGroupList or {}
			for _, eq in ipairs(equippedGroups) do
				checkParentAlive()
				local skName = type(eq) == "table" and tostring(eq.skillName or "") or ""
				local gIdx = type(eq) == "table" and tonumber(eq.groupIndex) or nil
				local key = skName:lower():match("^%s*(.-)%s*$")
				local grp = gIdx and sgList[math.floor(gIdx)] or nil
				if key and key ~= "" and grp and grp.enabled ~= false then
					local wasEnabled = grp.enabled
					local savedDisplay = grp.displayGemList
					local okEval, offOut = pcall(function()
						grp.enabled = false
						return evalExact(optOverride, false, true)
					end)
					grp.enabled = wasEnabled
					grp.displayGemList = savedDisplay
					if okEval and offOut then
						local offDps = extractScalarStat(offOut, "EffectiveDPS")
						local offEhp = safeNum(offOut.TotalEHP, 0)
						local offMana = safeNum(offOut.ManaRegenRecovery, 0)
						local offLife = safeNum(offOut.LifeRegenRecovery, 0)
						impacts[key] = {
							dpsPct = pctDelta(offDps, baseDps),
							ehpPct = pctDelta(offEhp, baseEhp),
							manaRegenPct = pctDelta(offMana, baseManaRegen),
							lifeRegenPct = pctDelta(offLife, baseLifeRegen),
						}
					end
				end
			end

			if #candidateSkills > 0 then
				local gemByLower = {}
				for _, gd in pairs(build.data.gems or {}) do
					if gd and gd.name and gd.grantedEffect and not gd.grantedEffect.support then
						local low = tostring(gd.name):lower()
						if not gemByLower[low] then
							gemByLower[low] = gd
						end
					end
				end
				local appendIdx = #sgList + 1
				for _, cand in ipairs(candidateSkills) do
					checkParentAlive()
					local cName = type(cand) == "table" and tostring(cand.skillName or "") or tostring(cand or "")
					local key = cName:lower():match("^%s*(.-)%s*$")
					local gd = key and gemByLower[key] or nil
					if key and key ~= "" and not impacts[key] and gd then
						local lvl = math.min(20, tonumber(gd.naturalMaxLevel) or 20)
						local fakeGroup = {
							label = gd.name,
							enabled = true,
							includeInFullDPS = false,
							groupCount = 1,
							set1 = true,
							set2 = true,
							set3 = true,
							mainActiveSkill = 1,
							mainActiveSkillCalcs = 1,
							gemList = {
								{
									level = lvl,
									quality = 0,
									count = 1,
									enabled = true,
									enableGlobal1 = true,
									enableGlobal2 = true,
									gemId = gd.id,
									nameSpec = gd.name,
									skillId = gd.grantedEffectId,
									gemData = gd,
								},
							},
						}
						local okCand, onOut = pcall(function()
							sgList[appendIdx] = fakeGroup
							return evalExact(optOverride, false, true)
						end)
						sgList[appendIdx] = nil
						if okCand and onOut then
							local onDps = extractScalarStat(onOut, "EffectiveDPS")
							local onEhp = safeNum(onOut.TotalEHP, 0)
							local onMana = safeNum(onOut.ManaRegenRecovery, 0)
							local onLife = safeNum(onOut.LifeRegenRecovery, 0)
							impacts[key] = {
								dpsPct = pctDelta(baseDps, onDps),
								ehpPct = pctDelta(baseEhp, onEhp),
								manaRegenPct = pctDelta(baseManaRegen, onMana),
								lifeRegenPct = pctDelta(baseLifeRegen, onLife),
							}
						end
					end
				end
			end
		end)
		session.cleanup()
		session = nil
		if not okRun then
			error(runErr, 0)
		end

		return {
			slot = slotName,
			impacts = impacts,
			spiritSources = spiritSources,
			elapsedMs = (os.clock() - t0) * 1000.0,
		}
	end

	methods.rank_anoint_candidates = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local t0 = os.clock()

		local statName = (params and params.stat) or "FullDPS"
		local rawIds = (params and type(params.nodeIds) == "table") and params.nodeIds or {}
		local topN = math.max(1, math.min(45, tonumber(params and params.topN) or 15))
		if #rawIds == 0 then
			return { slot = slotName, stat = statName, baseValue = 0, results = {}, elapsedMs = 0 }
		end

		local isOffenceOnly = (
			statName == "FullDPS"
			or statName == "EffectiveDPS"
			or statName == "CombinedDPS"
			or statName == "TotalDPS"
		)
		local skipEhp = isOffenceOnly or (statName ~= "TotalEHP")

		local session = initFastCalcSession(build, {
			useFullDPS = (statName == "FullDPS" or statName == "EffectiveDPS"),
			skipEHP = skipEhp,
			cacheNodes = true,
			trySkipWeaponSet = true,
			needDirectOffence = isOffenceOnly,
		})

		local outResults = {}
		local resolvedStat = statName
		local baseVal = 0

		local okRun, runErr = pcall(function()
			local baseOut = session.baseOut
			if (resolvedStat == "FullDPS" or resolvedStat == "EffectiveDPS") then
				if safeNum(baseOut.FullDPS, 0) > 0 then
					resolvedStat = "FullDPS"
				else
					resolvedStat = "EffectiveDPS"
				end
			end
			baseVal = extractScalarStat(baseOut, resolvedStat)
			local evalExact = session.evalExact
			local optOverride = session.optOverride
			local directOff = session.directOffence
			local useFull = (resolvedStat == "FullDPS") and (safeNum(baseOut.FullDPS, 0) > 0)
			local prepassStat = (useFull and safeNum(baseOut.CombinedDPS, 0) > 0) and "CombinedDPS" or resolvedStat
			local nodesTbl = build.spec.nodes or {}

			local function evalNodeExact(node)
				local addSet = { [node] = true }
				local ovr = { addNodes = addSet }
				if optOverride.extraJewelFuncs then ovr.extraJewelFuncs = optOverride.extraJewelFuncs end
				if optOverride.skipWeaponSetContexts then ovr.skipWeaponSetContexts = true end
				session.setActiveAddNodes(addSet)
				local okC, newOut = pcall(evalExact, ovr, skipEhp, useFull)
				session.setActiveAddNodes(nil)
				if okC and newOut then
					local afterVal = extractScalarStat(newOut, resolvedStat)
					local delta = afterVal - baseVal
					local pct = baseVal > 0 and (delta / baseVal * 100.0) or (afterVal > 0 and 100.0 or 0.0)
					return true, afterVal, delta, pct
				end
				return false, baseVal, 0, 0
			end

			if directOff and isOffenceOnly and #rawIds > 10 then
				-- Phase 1: Fast directOffence screening (~2ms/node) on pure-offence notables.
				local fastPool = {}
				local exactIndices = {}
				local exactSeen = {}
				for idx, rawId in ipairs(rawIds) do
					if idx % 16 == 0 then checkParentAlive() end
					local nid = tonumber(rawId)
					local node = nid and nodesTbl[nid] or nil
					outResults[idx] = { nodeId = nid or rawId, ok = false }
					if node and not lockedReason(build.spec, node) then
						if nodeNeedsExactPerform(node, false) then
							exactSeen[idx] = true
							exactIndices[#exactIndices + 1] = idx
						else
							local okF, fDelta = pcall(directOff.evalNodeDelta, node, prepassStat)
							if okF and type(fDelta) == "number" then
								local fPct = baseVal > 0 and (fDelta / baseVal * 100.0) or (fDelta > 0 and 100.0 or 0.0)
								outResults[idx] = {
									nodeId = nid,
									ok = true,
									after = baseVal + fDelta,
									delta = fDelta,
									pct = fPct,
								}
								fastPool[#fastPool + 1] = { idx = idx, delta = fDelta }
							else
								exactSeen[idx] = true
								exactIndices[#exactIndices + 1] = idx
							end
						end
					end
				end

				-- Phase 2: Exact PoB2 verification on top candidates so returned top-N values are 100% exact.
				table.sort(fastPool, function(a, b) return a.delta > b.delta end)
				local refineLimit = math.min(#fastPool, math.max(topN + 2, 10))
				for i = 1, refineLimit do
					local idx = fastPool[i].idx
					if not exactSeen[idx] then
						exactSeen[idx] = true
						exactIndices[#exactIndices + 1] = idx
					end
				end
				for _, idx in ipairs(exactIndices) do
					checkParentAlive()
					local nid = tonumber(rawIds[idx])
					local node = nid and nodesTbl[nid] or nil
					if node and not lockedReason(build.spec, node) then
						local okE, afterVal, delta, pct = evalNodeExact(node)
						if okE then
							outResults[idx] = {
								nodeId = nid,
								ok = true,
								after = afterVal,
								delta = delta,
								pct = pct,
							}
						end
					end
				end
			else
				for idx, rawId in ipairs(rawIds) do
					if idx % 16 == 0 then checkParentAlive() end
					local nid = tonumber(rawId)
					local node = nid and nodesTbl[nid] or nil
					if node and not lockedReason(build.spec, node) then
						local okE, afterVal, delta, pct = evalNodeExact(node)
						if okE then
							outResults[idx] = {
								nodeId = nid,
								ok = true,
								after = afterVal,
								delta = delta,
								pct = pct,
							}
						else
							outResults[idx] = { nodeId = nid, ok = false }
						end
					else
						outResults[idx] = { nodeId = nid or rawId, ok = false }
					end
				end
			end
		end)
		session.setActiveAddNodes(nil)
		session.cleanup()
		session = nil
		if not okRun then
			error(runErr, 0)
		end

		return {
			slot = slotName,
			stat = resolvedStat,
			baseValue = baseVal,
			elapsedMs = (os.clock() - t0) * 1000.0,
			results = outResults,
		}
	end

	-- Use the loaded tree version, including transformed nodes and jewel-granted access.
	methods.leveling_graph = function(params)
		ctx.ensureSlot(ctx.normalizeSlotName(params, "slot"), false)
		local spec = ctx.build.spec
		spec:BuildAllDependsAndPaths()
		local nodes = {}
		for id, node in pairs(spec.allocNodes) do
			-- Campaign rewards remain active but never spend a passive point.
			if not node.isQuestReward then
				local links, grants = {}, {}
				for _, other in ipairs(node.linked) do
					if other.alloc and spec:CanPathThroughAllocMode(other.allocMode or 0, node) then
						links[#links + 1] = other.id
					end
				end
				for _, source in ipairs(node.intuitiveLeapLikesAffecting) do
					grants[#grants + 1] = source.id
				end
				nodes[#nodes + 1] = {
					id = id, name = node.dn, type = node.type, links = links, grants = grants,
					ascendancy = node.ascendancyName ~= nil, weaponSet = node.allocMode or 0,
					freeEntry = node.isFreeAllocate or false,
					free = node.isFreeAllocate or node.isMultipleChoiceOption or false,
				}
			end
		end
		return { nodes = nodes }
	end

	methods.diff_passive_nodes = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		if params.includePath or params.includeDependents then
			build.spec:BuildAllDependsAndPaths()
		end
		local calcFunc, baseOut = build.calcsTab:GetMiscCalculator()

		local addSet = {}
		local remSet = {}
		local addedDetails = {}
		local removedDetails = {}

		for _, rawId in ipairs(ctx.orderPassives(build.spec, params.addNodeIds or {}, params.removeNodeIds)) do
			local nid = tonumber(rawId)
			local node = nid and build.spec.nodes[nid]
			if not node then
				error("Unknown passive nodeId " .. tostring(rawId), 0)
			end
			if params.includePath and node.path and not node.alloc then
				for _, pNode in ipairs(node.path) do
					if not pNode.alloc and not addSet[pNode] then
						addSet[pNode] = true
						addedDetails[#addedDetails + 1] = { id = pNode.id, name = pNode.dn or "", type = pNode.type or "Normal" }
					end
				end
			elseif not addSet[node] then
				addSet[node] = true
				addedDetails[#addedDetails + 1] = { id = node.id, name = node.dn or "", type = node.type or "Normal" }
			end
		end

		for _, rawId in ipairs((params and params.removeNodeIds) or {}) do
			local nid = tonumber(rawId)
			local node = nid and build.spec.nodes[nid]
			if not node then
				error("Unknown passive nodeId " .. tostring(rawId), 0)
			end
			if params.includeDependents and node.depends and node.alloc then
				for _, dNode in ipairs(node.depends) do
					if dNode.alloc and not remSet[dNode] then
						remSet[dNode] = true
						removedDetails[#removedDetails + 1] = { id = dNode.id, name = dNode.dn or "", type = dNode.type or "Normal" }
					end
				end
			elseif not remSet[node] then
				remSet[node] = true
				removedDetails[#removedDetails + 1] = { id = node.id, name = node.dn or "", type = node.type or "Normal" }
			end
		end

		local calcParams = {}
		if next(addSet) ~= nil then calcParams.addNodes = addSet end
		if next(remSet) ~= nil then calcParams.removeNodes = remSet end

		local newOut = calcFunc(calcParams, true)
		local comp = buildStatComparison(baseOut, newOut, params and params.extraFields)
		return {
			slot = slotName,
			addedNodes = addedDetails,
			removedNodes = removedDetails,
			netPointDelta = #addedDetails - #removedDetails,
			before = comp.before,
			after = comp.after,
			delta = comp.delta,
			pctChange = comp.pctChange,
		}
	end

	-- Pure defence/resource/attribute stats finalized in CalcPerform before calcs.triggers/calcs.offence
	-- (CalcPerform.lua:3525-3581). Skipping triggers+offence for these stats avoids 6x nested trigger
	-- initEnv/perform passes per candidate while keeping defence output bit-for-bit identical.
	local DEFENCE_ONLY_RANK_STATS = {
		TotalEHP = true,
		Life = true,
		LifeUnreserved = true,
		LifeRegenRecovery = true,
		EnergyShield = true,
		EnergyShieldRecharge = true,
		EnergyShieldRegenRecovery = true,
		Mana = true,
		ManaUnreserved = true,
		ManaRegenRecovery = true,
		Ward = true,
		Armour = true,
		PhysicalDamageReduction = true,
		Evasion = true,
		EvadeChance = true,
		MeleeEvadeChance = true,
		ProjectileEvadeChance = true,
		SpellEvadeChance = true,
		DeflectionRating = true,
		DeflectChance = true,
		DeflectEffect = true,
		BlockChance = true,
		EffectiveBlockChance = true,
		SpellBlockChance = true,
		EffectiveSpellBlockChance = true,
		ProjectileBlockChance = true,
		EffectiveProjectileBlockChance = true,
		PhysicalMaximumHitTaken = true,
		FireMaximumHitTaken = true,
		ColdMaximumHitTaken = true,
		LightningMaximumHitTaken = true,
		ChaosMaximumHitTaken = true,
		SecondMinimalMaximumHitTaken = true,
		FireResist = true,
		ColdResist = true,
		LightningResist = true,
		ChaosResist = true,
		StunThreshold = true,
		AilmentThreshold = true,
		Spirit = true,
		SpiritUnreserved = true,
		Str = true,
		Dex = true,
		Int = true,
		TotalAttr = true,
		MovementSpeedMod = true,
		EffectiveMovementSpeedMod = true,
	}

	methods.rank_passive_notables = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		build.spec:BuildAllDependsAndPaths()

		local statName = (params and params.stat) or "EffectiveDPS"
		local maxPathDist = tonumber(params and params.maxPathDist) or 8
		local topN = tonumber(params and params.topN) or 15
		local includeKeystones = (params and params.includeKeystones) == true
		local sortBy = (params and params.sortBy) or "perPoint" -- "perPoint" | "total" | "anoint"

		local isDefenceOnly = (DEFENCE_ONLY_RANK_STATS[statName] == true)
		local calcs = build.calcsTab.calcs
		local nodeHook = installIncrementalNodeModCache(calcs)
		local origTriggers = calcs.triggers
		local origOffence = calcs.offence
		if isDefenceOnly then
			calcs.triggers = function() end
			calcs.offence = function() end
		end

		local function restoreHooks()
			if isDefenceOnly then
				calcs.triggers = origTriggers
				calcs.offence = origOffence
				if GlobalCache and GlobalCache.cachedData and GlobalCache.cachedData.CALCULATOR then
					wipeTable(GlobalCache.cachedData.CALCULATOR)
				end
			end
			nodeHook.restore()
		end

		local okRun, runResult = pcall(function()
			local calcFunc, baseOut = build.calcsTab:GetMiscCalculator()
			local baseStats = ctx.extractStatsTable(baseOut)
			if (statName == "FullDPS" or statName == "EffectiveDPS") and safeNum(baseStats.FullDPS, 0) <= 0 and safeNum(baseStats.EffectiveDPS, 0) > 0 then
				statName = "EffectiveDPS"
			end
			local baseVal = safeNum(baseStats[statName], baseStats.EffectiveDPS)
			local useFullDPS = (not isDefenceOnly) and (statName == "FullDPS") and (safeNum(baseStats.FullDPS, 0) > 0)

			local t0 = os.clock()
			local singleCache = {}
			local candidates = {}
			local fastAnointPrepass = (sortBy == "anoint" and useFullDPS)
			local prepassStat = fastAnointPrepass and "CombinedDPS" or statName
			local basePrepassVal = safeNum(baseStats[prepassStat], baseVal)
			local isOffenceOnly = (
				statName == "FullDPS"
				or statName == "EffectiveDPS"
				or statName == "CombinedDPS"
				or statName == "TotalDPS"
			)
			local fastNodeFastSkillsOpts = {
				requirementsItems = true,
				requirementsGems = true,
				skills = true,
				skipEHP = isOffenceOnly,
			}
			local fastNodeRebuildSkillsOpts = {
				requirementsItems = true,
				requirementsGems = true,
				skipEHP = isOffenceOnly,
			}
			local fastFullDpsOnlyOpts = {
				requirementsItems = true,
				requirementsGems = true,
				skills = true,
				skipEHP = true,
				fullDPSOnly = true,
			}
			local grantedPassives = (build.calcsTab and build.calcsTab.mainEnv and build.calcsTab.mainEnv.grantedPassives) or {}
			local loopCounter = 0

			for nodeId, node in pairs(build.spec.nodes or {}) do
				loopCounter = loopCounter + 1
				if loopCounter % 32 == 0 then checkParentAlive() end
				local isTargetType = (node.type == "Notable") or (includeKeystones and node.type == "Keystone")
				local canAnoint = (sortBy ~= "anoint") or (type(node.recipe) == "table" and #node.recipe > 0 and not grantedPassives[nodeId])
				if isTargetType and canAnoint and not lockedReason(build.spec, node) and not node.ascendancyName and not node.alloc and node.modKey and node.modKey ~= "" then
					local dist = tonumber(node.pathDist) or 1000
					if sortBy == "anoint" or dist <= maxPathDist then
						if not singleCache[node.modKey] then
							checkParentAlive()
							local nOpts = node.grantedSkills and fastNodeRebuildSkillsOpts or fastNodeFastSkillsOpts
							local addSet = { [node] = true }
							nodeHook.setActiveAddNodes(addSet)
							local singleOut = calcFunc({ addNodes = addSet }, not fastAnointPrepass and useFullDPS, nOpts)
							nodeHook.setActiveAddNodes(nil)
							singleCache[node.modKey] = ctx.extractStatsTable(singleOut)
						end
						local singleStats = singleCache[node.modKey]
						local singleVal = safeNum(singleStats[prepassStat], singleStats.EffectiveDPS)
						local singleDelta = singleVal - basePrepassVal

						local fullPathDelta = singleDelta
						local pathIds = {}
						if singleDelta > 0.001 and sortBy ~= "anoint" and dist <= maxPathDist and node.path and #node.path > 0 then
							local pathSet = {}
							local pathHasGrantedSkill = false
							for _, pNode in ipairs(node.path) do
								if not pNode.alloc then
									pathSet[pNode] = true
									pathIds[#pathIds + 1] = pNode.id
									if pNode.grantedSkills then pathHasGrantedSkill = true end
								end
							end
							if dist > 1 and next(pathSet) ~= nil then
								checkParentAlive()
								local pOpts = pathHasGrantedSkill and fastNodeRebuildSkillsOpts or fastNodeFastSkillsOpts
								nodeHook.setActiveAddNodes(pathSet)
								local pathOut = calcFunc({ addNodes = pathSet }, useFullDPS, pOpts)
								nodeHook.setActiveAddNodes(nil)
								local pathStats = ctx.extractStatsTable(pathOut)
								fullPathDelta = safeNum(pathStats[statName], pathStats.EffectiveDPS) - baseVal
							end
						end

						local effectiveDist = (dist > 0 and dist < 1000) and dist or 1
						local perPointDelta = (dist < 1000) and (fullPathDelta / effectiveDist) or 0

						if singleDelta > 0.001 or fullPathDelta > 0.001 then
							candidates[#candidates + 1] = {
								_nodeRef = node,
								nodeId = nodeId,
								stringId = node.stringId or dkjson.null,
								name = node.dn or "",
								type = node.type or "Notable",
								stats = node.sd or {},
								recipe = node.recipe or {},
								pathDist = dist < 1000 and dist or dkjson.null,
								pathNodeIds = pathIds,
								singleNodeDelta = singleDelta,
								singleNodePct = basePrepassVal > 0 and (singleDelta / basePrepassVal * 100.0) or 0.0,
								fullPathDelta = fullPathDelta,
								fullPathPct = baseVal > 0 and (fullPathDelta / baseVal * 100.0) or 0.0,
								perPointDelta = perPointDelta,
								perPointPct = baseVal > 0 and (perPointDelta / baseVal * 100.0) or 0.0,
							}
						end
					end
				end
			end

			-- Refine top anoint candidates with exact FullDPS multi-skill pass
			if fastAnointPrepass and #candidates > 0 then
				table.sort(candidates, function(a, b) return a.singleNodeDelta > b.singleNodeDelta end)
				local refineLimit = math.min(#candidates, math.max(topN * 2, 16))
				local refined = {}
				local exactCache = {}
				for i = 1, refineLimit do
					checkParentAlive()
					local c = candidates[i]
					local nd = c._nodeRef
					if not exactCache[nd.modKey] then
						local rOpts = nd.grantedSkills and fastNodeRebuildSkillsOpts or fastFullDpsOnlyOpts
						local addSet = { [nd] = true }
						nodeHook.setActiveAddNodes(addSet)
						local exOut = calcFunc({ addNodes = addSet }, true, rOpts)
						nodeHook.setActiveAddNodes(nil)
						exactCache[nd.modKey] = ctx.extractStatsTable(exOut)
					end
					local exVal = safeNum(exactCache[nd.modKey][statName], exactCache[nd.modKey].EffectiveDPS)
					local exDelta = exVal - baseVal
					c.singleNodeDelta = exDelta
					c.singleNodePct = baseVal > 0 and (exDelta / baseVal * 100.0) or 0.0
					c.fullPathDelta = exDelta
					c.fullPathPct = c.singleNodePct
					c._nodeRef = nil
					if exDelta > 0.001 then
						refined[#refined + 1] = c
					end
				end
				candidates = refined
			else
				for _, c in ipairs(candidates) do c._nodeRef = nil end
			end
			singleCache, calcFunc, baseOut = nil, nil, nil
			collectgarbage("collect")

			table.sort(candidates, function(a, b)
				if sortBy == "anoint" then
					return a.singleNodeDelta > b.singleNodeDelta
				elseif sortBy == "total" then
					return a.fullPathDelta > b.fullPathDelta
				end
				if math.abs(a.perPointDelta - b.perPointDelta) > 1e-6 then
					return a.perPointDelta > b.perPointDelta
				end
				return a.singleNodeDelta > b.singleNodeDelta
			end)

			local top = {}
			for i = 1, math.min(topN, #candidates) do
				top[i] = candidates[i]
			end

			return {
				slot = slotName,
				stat = statName,
				baseValue = baseVal,
				maxPathDist = maxPathDist,
				sortBy = sortBy,
				evaluatedCount = #candidates,
				elapsedMs = (os.clock() - t0) * 1000.0,
				notables = top,
			}
		end)
		restoreHooks()
		if not okRun then
			error(runResult, 0)
		end
		return runResult
	end

	methods.alloc_nodes = function(params)
		if not params or type(params.nodeIds) ~= "table" or #params.nodeIds == 0 then
			error("params.nodeIds (non-empty array of passive node IDs) is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		local allocated = ctx.orderPassives(build.spec, params.nodeIds)
		local mode = tonumber(params.weaponSet) or 0
		if mode ~= 0 and mode ~= 1 and mode ~= 2 and mode ~= 3 then
			error("weaponSet must be 1, 2 or 3", 0)
		end
		for _, nid in ipairs(allocated) do
			if build.spec.nodes[nid].isOnlyWeaponSet and mode == 0 then
				error("Passive " .. nid .. " requires a weapon set", 0)
			end
		end
		ctx.pushUndoSnapshot(entry)
		build.spec:BuildAllDependsAndPaths()
		for _, nid in ipairs(allocated) do
			local node = build.spec.nodes[nid]
			if params.connectPath ~= false and node.path and #node.path > 0 then
				local previous = build.spec.allocMode
				build.spec.allocMode = mode
				build.spec:AllocNode(node)
				build.spec.allocMode = previous
			else
				node.alloc = true
				node.allocMode = node.isQuestReward and 0 or mode
				build.spec.allocNodes[nid] = node
				build.spec:BuildAllDependsAndPaths()
			end
		end
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			allocated = allocated,
			tree = ctx.extractTreeInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.dealloc_nodes = function(params)
		if not params or type(params.nodeIds) ~= "table" or #params.nodeIds == 0 then
			error("params.nodeIds (non-empty array of passive node IDs) is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local build = ctx.build
		ctx.pushUndoSnapshot(entry)
		for _, rawId in ipairs(params.nodeIds) do
			local nid = tonumber(rawId)
			local node = nid and build.spec.nodes[nid]
			if node and node.alloc then
				build.spec:DeallocNode(node)
			end
		end
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			tree = ctx.extractTreeInfo(),
			stats = ctx.extractStatsTable(),
		}
	end

	methods.search_nodes = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		if not (params and params.skipPaths == true) then
			build.spec:BuildAllDependsAndPaths()
		end
		local q = tostring((params and params.query) or ""):lower()
		local onlyType = params and params.nodeType -- "Notable" | "Keystone" | "Normal"
		local anointableOnly = (params and params.anointableOnly == true)
		local limit = tonumber(params and params.limit) or 25
		local matches = {}
		for nodeId, node in pairs(build.spec.nodes or {}) do
			if type(nodeId) == "number" and node.dn and node.dn ~= "" then
				if (not node.isQuestReward or onlyType == "QuestReward") and not lockedReason(build.spec, node) and (not onlyType or node.type == onlyType or (onlyType == "QuestReward" and node.isQuestReward))
					and (not anointableOnly or (not node.alloc and not node.ascendancyName and type(node.recipe) == "table" and #node.recipe > 0)) then
					local hit = (q == "") or (node.dn:lower():find(q, 1, true) ~= nil)
					if not hit and node.sd then
						for _, line in ipairs(node.sd) do
							if line:lower():find(q, 1, true) then
								hit = true
								break
							end
						end
					end
					if hit then
						matches[#matches + 1] = {
							id = nodeId,
							stringId = node.stringId or dkjson.null,
							name = node.dn,
							type = node.type or "Normal",
							ascendancyName = node.ascendancyName or dkjson.null,
							allocated = node.alloc == true,
							weaponSetOnly = node.isOnlyWeaponSet or nil,
							pathDist = node.pathDist or dkjson.null,
							stats = node.sd or {},
							recipe = node.recipe or {},
						}
					end
				end
			end
		end
		if not anointableOnly then
			table.sort(matches, function(a, b)
				if a.allocated ~= b.allocated then return a.allocated end
				local da = type(a.pathDist) == "number" and a.pathDist or 9999
				local db = type(b.pathDist) == "number" and b.pathDist or 9999
				if da ~= db then return da < db end
				return a.id < b.id
			end)
		end
		local out = {}
		for i = 1, math.min(limit, #matches) do out[i] = matches[i] end
		return { slot = slotName, total = #matches, nodes = out }
	end

	methods.slot_resistance_floors = function(params)
		ctx.ensureSlot(ctx.normalizeSlotName(params, "slot"), false)
		local calc, equipped = ctx.build.calcsTab:GetMiscCalculator()
		local empty = calc({ repSlotName = params.targetSlot })
		local floors = {}
		for _, element in ipairs({ "Fire", "Cold", "Lightning", "Chaos" }) do
			local stat = element .. "Resist"
			local floor = empty[stat] < equipped[stat] and equipped[stat] - empty[stat .. "Total"] or 0
			floors[element:lower()] = math.max(0, floor)
		end
		return floors
	end

	methods.slot_stat_weights = function(params)
		if not params or not params.targetSlot then
			error("params.targetSlot (e.g. 'Weapon 1', 'Ring 1', 'Body Armour', 'Amulet') is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build

		local targetSlot = ctx.activeSharedWeaponSlot(tostring(params.targetSlot))
		local slotCtrl = build.itemsTab.slots[targetSlot]
		if not slotCtrl then
			error("Unknown equipment slot '" .. targetSlot .. "'", 0)
		end

		local targetWeaponSet = ctx.slotWeaponSetNumber(targetSlot)
		local origWeaponSet = ctx.getActiveWeaponSet(build)
		local switchedWeaponSet = false
		if targetWeaponSet and targetWeaponSet ~= origWeaponSet then
			ctx.setActiveWeaponSet(build, targetWeaponSet)
			ctx.refreshBuild()
			switchedWeaponSet = true
		end

		local mainOut = build.calcsTab and build.calcsTab.mainOutput
		local hasFullDps = safeNum(mainOut and mainOut.FullDPS, 0) > 0
		local getStat = data.powerStatList.GetFromOutput
		local mainStats = ctx.extractStatsTable(mainOut)
		local actor = mainStats.EffectiveDPSSource == "minion" and mainOut.Minion or mainOut
		local fallbackDpsStat = actorDpsStat(actor)
		local dpsStat = { stat = hasFullDps and "FullDPS" or fallbackDpsStat }
		local statWeights = {}
		if type(params.statWeights) == "table" and #params.statWeights > 0 then
			for _, sw in ipairs(params.statWeights) do
				local st = tostring(sw.stat or "FullDPS")
				if st == "EffectiveDPS" then st = "FullDPS" end
				if st == "FullDPS" and not hasFullDps then st = fallbackDpsStat end
				statWeights[#statWeights + 1] = {
					stat = st,
					weightMult = tonumber(sw.weightMult or sw.weight) or 1.0,
				}
			end
		else
			statWeights[1] = { stat = hasFullDps and "FullDPS" or fallbackDpsStat, weightMult = 1.0 }
		end

		-- If targetSlot is currently empty, temporarily insert a zero-mod white item so
		-- TradeQueryGenerator:StartQuery resolves itemCategory cleanly, then remove it after!
		local tempItemObj = nil
		local origSelItemId = slotCtrl.selItemId or 0
		if origSelItemId == 0 and not targetSlot:find("^Jewel") then
			local baseName = params.baseName or ctx.DEFAULT_SLOT_BASES[targetSlot]
			if not baseName then
				error("Slot '" .. targetSlot .. "' is empty; pass params.baseName (e.g. 'Gold Ring')", 0)
			end
			local tempItem = new("Item"):Item("Rarity: NORMAL\nSlot Probe\n" .. baseName .. "\nImplicits: 0")
			if not tempItem or not tempItem.base then
				error("Invalid params.baseName '" .. tostring(baseName) .. "'", 0)
			end
			build.itemsTab:AddItem(tempItem, true)
			tempItemObj = tempItem
			slotCtrl.selItemId = tempItem.id
		end

		local t0 = os.clock()
		local capturedQuery, capturedErr
		local qg

		local okRun, runErr = pcall(function()
			qg = new("TradeQueryGenerator"):TradeQueryGenerator({ itemsTab = build.itemsTab })
			local statusMap = { securable = 1, available = 2, onlineleague = 3, online = 4, any = 5 }
			qg.tradeTypeIndex = statusMap[tostring(params.statusOption or "securable")] or 1
			qg.requesterCallback = function(_, qTable, errMsg)
				capturedQuery = qTable
				capturedErr = errMsg
			end

			local options = {
				statWeights = statWeights,
				jewelType = params.jewelType or "Base",
				includeCorrupted = params.includeCorrupted == true,
				includeRunes = params.includeRunes == true,
				includeMirrored = params.includeMirrored == true,
				sockets = tonumber(params.sockets) or 0,
				maxLevel = tonumber(params.maxLevel) or build.characterLevel,
				maxPrice = tonumber(params.maxPrice) or nil,
				maxPriceType = (type(params.maxPriceType) == "string" and params.maxPriceType ~= "") and params.maxPriceType or nil,
			}
			qg:StartQuery(slotCtrl, options)
			if qg.calcContext and type(qg.calcContext.calcFunc) == "function" then
				local context = qg.calcContext
				local rawCalcFunc = context.calcFunc
				local blank = rawCalcFunc({ repSlotName = slotCtrl.slotName, repItem = context.testItem })
				local blankDps, blankEhp = getStat(blank, dpsStat, true), blank.TotalEHP
				local buildDps, buildEhp = getStat(context.baseOutput, dpsStat, true), context.baseOutput.TotalEHP
				local dpsDelta, ehpDelta
				-- PoB marks a trade ID immediately after probing it and appending its accepted weight.
				setmetatable(qg.alreadyWeightedMods, { __newindex = function(marked, id, value)
					local weight = qg.modWeights[#qg.modWeights]
					if weight and weight.tradeModId == id then
						local roll = weight.meanStatDiff / weight.weight
						weight.dpsPerUnit = dpsDelta / roll
						weight.ehpPerUnit = ehpDelta / roll
					end
					rawset(marked, id, value)
				end })
				local fastAmuletNodeOpts = { requirementsItems = true, requirementsGems = true, skills = true }
				qg.calcContext.calcFunc = function(override, useFullDPS, fastOpts)
					if fastOpts == nil and type(override) == "table" and override.addNodes and not override.repSlotName then
						local anyGrantedSkill = false
						for nd, _ in pairs(override.addNodes) do
							if type(nd) == "table" and nd.grantedSkills then
								anyGrantedSkill = true
								break
							end
						end
						if not anyGrantedSkill then
							fastOpts = fastAmuletNodeOpts
						end
					end
					local output = rawCalcFunc(override, useFullDPS, fastOpts)
					dpsDelta = getStat(output, dpsStat, true) - (override.addNodes and buildDps or blankDps)
					ehpDelta = safeNum(output.TotalEHP) - safeNum(override.addNodes and buildEhp or blankEhp)
					return output
				end
			end
			while qg.calcContext and qg.calcContext.co do
				checkParentAlive()
				qg:OnFrame()
			end
			ctx.closeAllPopups()
		end)

		if tempItemObj then
			slotCtrl.selItemId = origSelItemId
			build.itemsTab:DeleteItem(tempItemObj, true)
			ctx.closeAllPopups()
		end

		local equipped = build.itemsTab.items[origSelItemId]
		local weapon = equipped and equipped.base.weapon and equipped.weaponData[slotCtrl.slotNum]
		local eqPhysDps = weapon and weapon.PhysicalDPS
		local eqEleDps = weapon and weapon.ElementalDPS
		local eqTotalDps = weapon and weapon.TotalDPS
		local targetMainHitDamageType = nil
		do
			local envPlayer = build.calcsTab and build.calcsTab.mainEnv and build.calcsTab.mainEnv.player
			local outNow = envPlayer and envPlayer.output
			if outNow then
				local curStats = ctx.extractStatsTable(outNow)
				local act = curStats.EffectiveDPSSource == "minion" and outNow.Minion or outNow
				local hit = act and (act.MainHand or act)
				local bestAvg = 0
				if hit then
					for _, kind in ipairs({ "Physical", "Fire", "Cold", "Lightning", "Chaos" }) do
						local avg = hit[kind .. "HitAverage"]
						if avg and avg > bestAvg then
							bestAvg = avg
							targetMainHitDamageType = kind
						end
					end
				end
			end
		end

		if switchedWeaponSet then
			ctx.setActiveWeaponSet(build, origWeaponSet)
			ctx.refreshBuild()
		end

		if not okRun then
			qg = nil
			collectgarbage("collect")
			error("TradeQueryGenerator failed: " .. tostring(runErr), 0)
		end

		local statTextMap = ctx.getTradeStatTextMap()
		local topN = tonumber(params.topN) or 35
		local weightsOut = {}
		local rawWeights = (qg and qg.modWeights) or {}
		-- Preserve PoB's ranking and resolve identical gains before truncating.
		-- An implicit cold level and explicit spell level can tie on 1.0 amulets.
		table.sort(rawWeights, function(a, b)
			if a.meanStatDiff ~= b.meanStatDiff then return a.meanStatDiff > b.meanStatDiff end
			if math.abs(a.weight) ~= math.abs(b.weight) then return math.abs(a.weight) > math.abs(b.weight) end
			return a.tradeModId < b.tradeModId
		end)
		local totalWeightedMods = #rawWeights
		local itemCategoryStr = qg and qg.calcContext and qg.calcContext.itemCategoryQueryStr or dkjson.null
		for i = 1, math.min(topN, totalWeightedMods) do
			local w = rawWeights[i]
			local signedWeight = (w.invert == true) and (-1 * w.weight) or w.weight
			local hash = w.tradeModId:match("^explicit%.stat_(%d+)$")
			local explicitMod = hash and qg.modData.Explicit[hash]
			local roll = explicitMod and explicitMod[qg.calcContext.itemCategory]
			weightsOut[#weightsOut + 1] = {
				rank = i,
				tradeModId = w.tradeModId,
				text = statTextMap[w.tradeModId] or w.tradeModId,
				weight = signedWeight,
				meanStatDiff = w.meanStatDiff,
				rollMin = roll and roll.min,
				rollMax = roll and roll.max,
				dpsPerUnit = w.dpsPerUnit,
				ehpPerUnit = w.ehpPerUnit,
			}
		end
		qg, rawWeights = nil, nil
		collectgarbage("collect")

		local tradePayload = capturedQuery and {
			query = capturedQuery,
			sort = { ["statgroup.0"] = "desc" },
		} or dkjson.null

		return {
			slot = slotName,
			targetSlot = targetSlot,
			itemCategory = itemCategoryStr,
			equippedPhysicalDps = eqPhysDps,
			equippedElementalDps = eqEleDps,
			equippedTotalDps = eqTotalDps,
			mainHitDamageType = targetMainHitDamageType,
			totalWeightedMods = totalWeightedMods,
			elapsedMs = (os.clock() - t0) * 1000.0,
			warning = capturedErr or dkjson.null,
			weights = weightsOut,
			trade2Payload = tradePayload,
		}
	end

	local CONTROLLED_METAMORPHOSIS_RINGS = {
		{ radiusIndex = 5, ringIndex = 1, label = "Very Small Ring (650-950)" },
		{ radiusIndex = 6, ringIndex = 2, label = "Small Ring (800-1100)" },
		{ radiusIndex = 7, ringIndex = 3, label = "Medium-Small Ring (950-1250)" },
		{ radiusIndex = 8, ringIndex = 4, label = "Medium Ring (1100-1400)" },
		{ radiusIndex = 9, ringIndex = 5, label = "Medium-Large Ring (1250-1550)" },
		{ radiusIndex = 10, ringIndex = 6, label = "Large Ring (1400-1700)" },
		{ radiusIndex = 11, ringIndex = 7, label = "Very Large Ring (1650-1950)" },
		{ radiusIndex = 12, ringIndex = 8, label = "Massive Ring (1800-2100)" },
	}

	-- Equal gains are common for overlapping rings. Prefer saving travel points,
	-- then use the same stable socket and ring order before and after refinement.
	local function betterRadiusCandidate(a, b)
		if math.abs(a.perPointDelta - b.perPointDelta) > 1e-4 then
			return a.perPointDelta > b.perPointDelta
		end
		if a.delta ~= b.delta then return a.delta > b.delta end
		if a.normalPointsSaved ~= b.normalPointsSaved then return a.normalPointsSaved > b.normalPointsSaved end
		if a.socketNodeId ~= b.socketNodeId then return a.socketNodeId < b.socketNodeId end
		return a.ringIndex < b.ringIndex
	end

	methods.rank_radius_jewel_sockets = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		build.spec:BuildAllDependsAndPaths()

		local statName = (params and params.stat) or "FullDPS"
		local topN = math.max(1, math.min(30, tonumber(params and params.topN) or 10))
		local maxSocketDist = tonumber(params and params.maxPathDist) or 10
		local jewelQuery = tostring((params and params.jewelName) or "Controlled Metamorphosis")
		local jLow = jewelQuery:lower()
		local overlayActive = (ctx.isPatch10OverlayActive and ctx.isPatch10OverlayActive(build)) or false
		local radiusScale = overlayActive and 0.70 or 1.0
		local isAgainstDarkness = jLow == "against the darkness" or jLow == "darkness" or jLow == "against"
		local isHeroicTragedy = jLow == "heroic tragedy"
		local isUndyingHate = jLow == "undying hate"
		local isLiquidMelancholy = jLow == "ancient potent liquid melancholy" or jLow == "liquid melancholy" or jLow == "potent liquid melancholy"
		local isTimeless = isHeroicTragedy or isUndyingHate
		if not isAgainstDarkness and not isTimeless and not isLiquidMelancholy and jLow ~= "controlled metamorphosis" then
			error("Unsupported radius jewel '" .. jewelQuery .. "'. Choose Controlled Metamorphosis, Against the Darkness, Heroic Tragedy, Undying Hate, or Ancient Potent Liquid Melancholy.", 0)
		end
		local sampleRolls = nil
		local sampleJewel, sampleText
		local timelessVariants = nil
		if isAgainstDarkness then
			sampleRolls = {
				"Small Passive Skills in Radius also grant 1% increased maximum Life",
				"Notable Passive Skills in Radius also grant Gain 4% of Damage as Extra Lightning Damage",
			}
			sampleText = "Rarity: UNIQUE\nAgainst the Darkness\nTime-Lost Diamond\nRadius: Small\nImplicits: 0\n" .. table.concat(sampleRolls, "\n")
			sampleJewel = new("Item"):Item(sampleText)
		elseif isLiquidMelancholy then
			if overlayActive then
				sampleRolls = {
					"Upgrades Radius to Large (1.0 downgrade from Very Large; -30% global radius)",
					"25% reduced Effect of Small Passive Skills in Radius",
					"Notable Passive Skills in Radius also grant 8% increased Damage",
				}
				sampleText = "Rarity: RARE\nMelancholy Time-Lost\nTime-Lost Sapphire\nRadius: Small\nImplicits: 0\nUpgrades Radius to Very Large\nNotable Passive Skills in Radius also grant 8% increased Damage"
			else
				sampleRolls = {
					"Upgrades Radius to Very Large",
					"Notable Passive Skills in Radius also grant 8% increased Damage",
				}
				sampleText = "Rarity: RARE\nMelancholy Time-Lost\nTime-Lost Sapphire\nRadius: Small\nImplicits: 0\nUpgrades Radius to Very Large\nNotable Passive Skills in Radius also grant 8% increased Damage"
			end
			sampleJewel = new("Item"):Item(sampleText)
		elseif isHeroicTragedy then
			sampleRolls = { "Vorana (Circular Teachings)", "Medved (Vorana/Medved/Olroth Kalguuran Conquest)", "Olroth (Knightly Tenets)" }
			timelessVariants = {}
			for vIdx, leader in ipairs({ "Vorana", "Medved", "Olroth" }) do
				local txt = string.format(
					"Rarity: UNIQUE\nHeroic Tragedy\nTimeless Jewel\nRadius: Very Large\nImplicits: 0\nRemembrancing 1000 songworthy deeds by the line of %s\nPassives in radius are Conquered by the Kalguur",
					leader
				)
				timelessVariants[#timelessVariants + 1] = { index = vIdx, leader = leader, text = txt, item = new("Item"):Item(txt) }
			end
		elseif isUndyingHate then
			sampleRolls = { "Amanamu", "Kulemak", "Kurgal", "Tecrod", "Ulaman" }
			timelessVariants = {}
			for vIdx, leader in ipairs({ "Amanamu", "Kulemak", "Kurgal", "Tecrod", "Ulaman" }) do
				local txt = string.format(
					"Rarity: UNIQUE\nUndying Hate\nTimeless Jewel\nRadius: Very Large\nImplicits: 0\nGlorifying the defilement of 1000 souls in tribute to %s\nPassives in radius are Conquered by the Abyssals",
					leader
				)
				timelessVariants[#timelessVariants + 1] = { index = vIdx, leader = leader, text = txt, item = new("Item"):Item(txt) }
			end
		end

		local isOffenceOnly = (statName == "FullDPS" or statName == "EffectiveDPS" or statName == "CombinedDPS" or statName == "TotalDPS")
		local isCM = (not isAgainstDarkness and not isTimeless and not isLiquidMelancholy)
		local session = initFastCalcSession(build, {
			useFullDPS = (statName == "FullDPS" or statName == "EffectiveDPS"),
			skipEHP = isOffenceOnly,
			cacheNodes = isCM,
			trySkipWeaponSet = true,
			needDirectOffence = (isCM and isOffenceOnly),
		})

		local baseStats = session.baseStats
		local evalExact = session.evalExact
		local directOff = session.directOffence
		if (statName == "FullDPS" or statName == "EffectiveDPS") and safeNum(baseStats.FullDPS, 0) <= 0 and safeNum(baseStats.EffectiveDPS, 0) > 0 then
			statName = "EffectiveDPS"
		end
		if type(baseStats[statName]) ~= "number" then
			session.cleanup()
			error("Unknown PoB2 stat: " .. statName, 0)
		end
		local baseVal = baseStats[statName]
		local useFullDPS = (statName == "FullDPS") and (safeNum(baseStats.FullDPS, 0) > 0)
		local prepassStat = (useFullDPS and safeNum(baseStats.CombinedDPS, 0) > 0) and "CombinedDPS" or statName
		local basePrepassVal = safeNum(baseStats[prepassStat], baseVal)
		local optOverride = session.optOverride

		local singleDeltaCache = {}
		local candidates = {}

		local okScan, scanErr = pcall(function()
		local specNodes = build.spec.nodes or {}
		local qualifyingSockets = {}
		for nodeId, sockNode in pairs(specNodes) do
			local isSocket = (sockNode.type == "Socket" or sockNode.isJewelSocket == true) and not sockNode.ascendancyName
			if isSocket and not lockedReason(build.spec, sockNode) and type(sockNode.nodesInRadius) == "table" then
				local sockAlloc = sockNode.alloc == true
				local sockDist = sockAlloc and 0 or (tonumber(sockNode.pathDist) or 1000)
				if sockDist <= maxSocketDist then
					qualifyingSockets[#qualifyingSockets + 1] = {
						nodeId = nodeId,
						sockNode = sockNode,
						sockAlloc = sockAlloc,
						sockDist = sockDist,
					}
				end
			end
		end

		local function makeNodeOverride(addSet, repSlotName, repItem)
			local ovr = { addNodes = addSet }
			if repSlotName then ovr.repSlotName = repSlotName end
			if repItem then ovr.repItem = repItem end
			if optOverride.extraJewelFuncs then ovr.extraJewelFuncs = optOverride.extraJewelFuncs end
			if optOverride.skipWeaponSetContexts then ovr.skipWeaponSetContexts = true end
			return ovr
		end

		for _, sockInfo in ipairs(qualifyingSockets) do
			local nodeId = sockInfo.nodeId
			local sockNode = sockInfo.sockNode
			local sockAlloc = sockInfo.sockAlloc
			local sockDist = sockInfo.sockDist
			checkParentAlive()
			if isAgainstDarkness or isLiquidMelancholy then
				local targetRadiusIdx = sampleJewel.jewelRadiusIndex or (isLiquidMelancholy and (overlayActive and 3 or 4) or 1)
				if isLiquidMelancholy and overlayActive and targetRadiusIdx == 4 then
					targetRadiusIdx = 3
				end
				local inRadius = (ctx.getOverlayNodesInRadius and ctx.getOverlayNodesInRadius(build, sockNode, targetRadiusIdx))
					or sockNode.nodesInRadius[targetRadiusIdx]
					or {}
				local pathNodeIds = {}
				if not sockAlloc and sockNode.path then
					for _, pNode in ipairs(sockNode.path) do
						if pNode.id then pathNodeIds[pNode.id] = true end
					end
				end
				local allocNotables = {}
				local pathNotables = {}
				local allocSmalls = 0
				local nearUnallocNotables = {}
				for rId, rawNode in pairs(inRadius) do
					local rNode = specNodes[rId] or rawNode
					if not rNode.ascendancyName and not lockedReason(build.spec, rNode) then
						if rNode.alloc then
							if rNode.type == "Notable" then
								allocNotables[#allocNotables + 1] = stripPobColorCodes(rNode.dn or tostring(rNode.id))
							elseif rNode.type == "Normal" then
								allocSmalls = allocSmalls + 1
							end
						elseif pathNodeIds[rNode.id] then
							if rNode.type == "Notable" then
								pathNotables[#pathNotables + 1] = stripPobColorCodes(rNode.dn or tostring(rNode.id))
							elseif rNode.type == "Normal" then
								allocSmalls = allocSmalls + 1
							end
						elseif rNode.type == "Notable" then
							nearUnallocNotables[#nearUnallocNotables + 1] = stripPobColorCodes(rNode.dn or tostring(rNode.id))
						end
					end
				end
				table.sort(allocNotables)
				table.sort(pathNotables)
				table.sort(nearUnallocNotables)
				local effectiveNotables = #allocNotables + #pathNotables
				if effectiveNotables > 0 or allocSmalls > 0 then
					local addSet = {}
					if not sockAlloc and sockNode.path then
						for _, pNode in ipairs(sockNode.path) do
							if not pNode.alloc then addSet[pNode] = true end
						end
					end
					local calcArgs = makeNodeOverride(addSet, "Jewel " .. tostring(nodeId), sampleJewel)
					local simOut = evalExact(calcArgs, isOffenceOnly, useFullDPS)
					local newVal = extractScalarStat(simOut, statName)
					local delta = newVal - baseVal
					local pct = baseVal > 0 and (delta / baseVal * 100.0) or 0.0
					local totalSpent = sockDist
					local pts = math.max(1, totalSpent)
					local activeRingNotables = {}
					for _, nm in ipairs(allocNotables) do activeRingNotables[#activeRingNotables + 1] = nm end
					for _, nm in ipairs(pathNotables) do activeRingNotables[#activeRingNotables + 1] = nm end
					local radLbl
					if isLiquidMelancholy then
						radLbl = overlayActive and "Large Radius (1.0 -30%, -25% Small Passives)" or "Very Large Radius"
					else
						radLbl = overlayActive and "Small Radius (1.0 -30%)" or "Small Radius"
					end
					candidates[#candidates + 1] = {
						jewelName = isLiquidMelancholy and "Ancient Potent Liquid Melancholy" or "Against the Darkness",
						socketNodeId = nodeId,
						socketName = stripPobColorCodes(sockNode.dn or ("Jewel Socket #" .. tostring(nodeId))),
						socketAllocated = sockAlloc,
						socketPathDist = sockDist,
						ringIndex = targetRadiusIdx,
						ringLabel = radLbl,
						allocatedNotablesInRadius = #allocNotables + #pathNotables,
						allocatedSmallsInRadius = allocSmalls,
						ringNotables = activeRingNotables,
						nearbyUnallocatedNotables = nearUnallocNotables,
						totalPointsSpent = totalSpent,
						normalPointsSaved = 0,
						stat = statName,
						before = baseVal,
						after = newVal,
						delta = delta,
						pct = pct,
						perPointDelta = delta / pts,
						perPointPct = pct / pts,
					}
				end
			elseif isTimeless and timelessVariants then
				local rIndex = timelessVariants[1].item.jewelRadiusIndex or 4
				local inRadius = (ctx.getOverlayNodesInRadius and ctx.getOverlayNodesInRadius(build, sockNode, rIndex))
					or sockNode.nodesInRadius[rIndex]
					or {}
				local keystonesInRad = {}
				local allocNotables = {}
				local allocSmalls = 0
				for rId, rawNode in pairs(inRadius) do
					local rNode = specNodes[rId] or rawNode
					if not rNode.ascendancyName and not lockedReason(build.spec, rNode) then
						if rNode.type == "Keystone" then
							keystonesInRad[#keystonesInRad + 1] = rNode
						elseif rNode.alloc then
							if rNode.type == "Notable" then
								allocNotables[#allocNotables + 1] = stripPobColorCodes(rNode.dn or tostring(rNode.id))
							elseif rNode.type == "Normal" then
								allocSmalls = allocSmalls + 1
							end
						end
					end
				end
				if #keystonesInRad > 0 or #allocNotables > 0 or allocSmalls > 0 then
					local baseAddSet = {}
					if not sockAlloc and sockNode.path then
						for _, pNode in ipairs(sockNode.path) do
							if not pNode.alloc then baseAddSet[pNode] = true end
						end
					end
					local ksTargets = { { ks = nil, extraPts = 0 } }
					for _, ksNode in ipairs(keystonesInRad) do
						if not ksNode.alloc and ksNode.path and (tonumber(ksNode.pathDist) or 100) <= 6 then
							ksTargets[#ksTargets + 1] = { ks = ksNode, extraPts = tonumber(ksNode.pathDist) or 1 }
						end
					end
					for _, vInfo in ipairs(timelessVariants) do
						for _, kt in ipairs(ksTargets) do
							local addSet = {}
							for nRef, _ in pairs(baseAddSet) do addSet[nRef] = true end
							local extraCnt = 0
							if kt.ks and kt.ks.path then
								for _, pNode in ipairs(kt.ks.path) do
									if not pNode.alloc and not addSet[pNode] then
										addSet[pNode] = true
										extraCnt = extraCnt + 1
									end
								end
							end
							local calcArgs = makeNodeOverride(addSet, "Jewel " .. tostring(nodeId), vInfo.item)
							local simOut = evalExact(calcArgs, isOffenceOnly, useFullDPS)
							local newVal = extractScalarStat(simOut, statName)
							local delta = newVal - baseVal
							local pct = baseVal > 0 and (delta / baseVal * 100.0) or 0.0
							local spent = sockDist + extraCnt
							local pts = math.max(1, spent)
							local ksSuffix = kt.ks and (" + Keystone: " .. stripPobColorCodes(kt.ks.dn or "")) or ""
							candidates[#candidates + 1] = {
								jewelName = isHeroicTragedy and "Heroic Tragedy" or "Undying Hate",
								socketNodeId = nodeId,
								socketName = stripPobColorCodes(sockNode.dn or ("Jewel Socket #" .. tostring(nodeId))),
								socketAllocated = sockAlloc,
								socketPathDist = sockDist,
								ringIndex = vInfo.index,
								ringLabel = "Tribute: " .. vInfo.leader .. ksSuffix,
								allocatedNotablesInRadius = #allocNotables,
								allocatedSmallsInRadius = allocSmalls,
								ringNotables = allocNotables,
								nearbyUnallocatedNotables = {},
								totalPointsSpent = spent,
								normalPointsSaved = 0,
								stat = statName,
								before = baseVal,
								after = newVal,
								delta = delta,
								pct = pct,
								perPointDelta = delta / pts,
								perPointPct = pct / pts,
							}
						end
					end
				end
			else
				local nodeEvalCount = 0
				for _, ringInfo in ipairs(CONTROLLED_METAMORPHOSIS_RINGS) do
					local inRing = (ctx.getOverlayNodesInRadius and ctx.getOverlayNodesInRadius(build, sockNode, ringInfo.radiusIndex))
						or sockNode.nodesInRadius[ringInfo.radiusIndex]
					if inRing then
						local posNodes = {}
						local notableNames = {}
						local sumSingleDelta = 0
						local savedTravelPts = 0
						for rId, rawNode in pairs(inRing) do
							local rNode = specNodes[rId] or rawNode
							if rNode.type == "Notable" and not rNode.ascendancyName and not lockedReason(build.spec, rNode) and not rNode.alloc and rNode.modKey and rNode.modKey ~= "" then
								local sDelta = singleDeltaCache[rNode.modKey]
								if sDelta == nil then
									nodeEvalCount = nodeEvalCount + 1
									if nodeEvalCount % 32 == 0 then checkParentAlive() end
									if directOff and not nodeNeedsExactPerform(rNode, false) then
										local okF, fDelta = pcall(directOff.evalNodeDelta, rNode, prepassStat)
										if okF and type(fDelta) == "number" then
											sDelta = fDelta
										end
									end
									if sDelta == nil then
										local addSet = { [rNode] = true }
										session.setActiveAddNodes(addSet)
										local sOut = evalExact(makeNodeOverride(addSet), isOffenceOnly, false)
										session.setActiveAddNodes(nil)
										sDelta = extractScalarStat(sOut, prepassStat) - basePrepassVal
									end
									singleDeltaCache[rNode.modKey] = sDelta
								end
								if sDelta > 0 then
									posNodes[#posNodes + 1] = { node = rNode, delta = sDelta }
									sumSingleDelta = sumSingleDelta + sDelta
									local normalDist = tonumber(rNode.pathDist) or 4
									if normalDist < 500 and normalDist > 1 then
										savedTravelPts = savedTravelPts + (normalDist - 1)
									end
								end
							end
						end
						if #posNodes > 0 then
							table.sort(posNodes, function(a, b) return a.delta > b.delta end)
							for _, pn in ipairs(posNodes) do
								notableNames[#notableNames + 1] = stripPobColorCodes(pn.node.dn or tostring(pn.node.id))
							end
							local totalPts = sockDist + #posNodes
							candidates[#candidates + 1] = {
								_posNodes = posNodes,
								_sockNode = sockNode,
								jewelName = "Controlled Metamorphosis",
								socketNodeId = nodeId,
								socketName = stripPobColorCodes(sockNode.dn or ("Jewel Socket #" .. tostring(nodeId))),
								socketAllocated = sockAlloc,
								socketPathDist = sockDist,
								ringIndex = ringInfo.ringIndex,
								ringLabel = overlayActive and (ringInfo.label .. " (1.0 -30% radius)") or ringInfo.label,
								allocatedNotablesInRadius = 0,
								allocatedSmallsInRadius = 0,
								ringNotables = notableNames,
								nearbyUnallocatedNotables = notableNames,
								totalPointsSpent = totalPts,
								normalPointsSaved = math.max(0, savedTravelPts - sockDist),
								stat = statName,
								before = baseVal,
								after = baseVal + sumSingleDelta,
								delta = sumSingleDelta,
								pct = baseVal > 0 and (sumSingleDelta / baseVal * 100.0) or 0.0,
								perPointDelta = sumSingleDelta / math.max(1, totalPts),
								perPointPct = (baseVal > 0 and (sumSingleDelta / baseVal * 100.0) or 0.0) / math.max(1, totalPts),
							}
						end
					end
				end
			end
		end

		table.sort(candidates, betterRadiusCandidate)

		local refineCount = math.min(#candidates, topN)
		for i = 1, refineCount do
			local c = candidates[i]
			if c._posNodes then
				local addSet = {}
				if not c.socketAllocated and c._sockNode.path then
					for _, pNode in ipairs(c._sockNode.path) do
						if not pNode.alloc then addSet[pNode] = true end
					end
				end
				for _, pn in ipairs(c._posNodes) do
					addSet[pn.node] = true
				end
				session.setActiveAddNodes(addSet)
				local exactOut = evalExact(makeNodeOverride(addSet), isOffenceOnly, useFullDPS)
				session.setActiveAddNodes(nil)
				local exactAfter = extractScalarStat(exactOut, statName)
				local exactDelta = exactAfter - baseVal
				local exactPct = baseVal > 0 and (exactDelta / baseVal * 100.0) or 0.0
				local pts = math.max(1, c.totalPointsSpent)
				c.after = exactAfter
				c.delta = exactDelta
				c.pct = exactPct
				c.perPointDelta = exactDelta / pts
				c.perPointPct = exactPct / pts
				c._posNodes = nil
				c._sockNode = nil
			end
		end
		end)
		session.setActiveAddNodes(nil)
		session.cleanup()
		session = nil
		if not okScan then
			error(scanErr, 0)
		end

		if isAgainstDarkness or isLiquidMelancholy then
			for _, c in ipairs(candidates) do
				local jewelSlotName = "Jewel " .. tostring(c.socketNodeId)
				local slot = ctx.build.itemsTab.slots[jewelSlotName]
				if c.socketAllocated and slot and slot.selItemId ~= 0 then
					-- Replacing a socketed jewel can change passive connectivity and conquered nodes.
					local measured = ctx.extractStatsTable(measureEquippedReplacement(jewelSlotName, new("Item"):Item(sampleText)))
					c.after = measured[statName]
					c.delta = c.after - baseVal
					c.pct = baseVal > 0 and c.delta / baseVal * 100 or 0
					c.perPointDelta, c.perPointPct = c.delta, c.pct
				end
			end
			table.sort(candidates, betterRadiusCandidate)
		end

		local trimmed = {}
		for i = 1, math.min(#candidates, topN) do
			local c = candidates[i]
			c._posNodes = nil
			c._sockNode = nil
			trimmed[i] = c
		end

		table.sort(trimmed, betterRadiusCandidate)

		collectgarbage("collect")

		local canonicalJewelName = "Controlled Metamorphosis"
		if isAgainstDarkness then
			canonicalJewelName = "Against the Darkness"
		elseif isLiquidMelancholy then
			canonicalJewelName = "Ancient Potent Liquid Melancholy"
		elseif isHeroicTragedy then
			canonicalJewelName = "Heroic Tragedy"
		elseif isUndyingHate then
			canonicalJewelName = "Undying Hate"
		end

		return {
			slot = slotName,
			jewelName = canonicalJewelName,
			stat = statName,
			baseValue = baseVal,
			patchOverlay = (ctx.getEffectivePatchOverlay and ctx.getEffectivePatchOverlay(build)) or "off",
			radiusScale = radiusScale,
			sampleRolls = (isAgainstDarkness or isLiquidMelancholy or isTimeless) and sampleRolls or nil,
			count = #trimmed,
			candidates = trimmed,
		}
	end

	methods.search_passive_tree = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		build.spec:BuildAllDependsAndPaths()

		local rawQuery = tostring((params and params.query) or ""):lower()
		if rawQuery == "" then
			error("params.query is required for search_passive_tree", 0)
		end
		local maxDist = tonumber(params and params.maxPathDist) or 30
		local topN = math.max(1, math.min(30, tonumber(params and params.topN) or 12))
		local budgetPoints = tonumber(params and params.budgetPoints) or 0

		local calcFunc, baseOut = build.calcsTab:GetMiscCalculator()
		local baseStats = ctx.extractStatsTable(baseOut)
		local baseDps = safeNum(baseStats.EffectiveDPS, 0)
		local baseEhp = safeNum(baseStats.TotalEHP, 0)

		local qTokens = {}
		for tok in rawQuery:gmatch("%S+") do
			qTokens[#qTokens + 1] = tok
		end

		local matches = {}
		for nodeId, node in pairs(build.spec.nodes or {}) do
			if (node.type == "Notable" or node.type == "Keystone") and not node.ascendancyName and not node.alloc and not lockedReason(build.spec, node) then
				local dist = tonumber(node.pathDist) or 1000
				if dist <= maxDist then
					local hay = ((node.dn or "") .. "\n" .. table.concat(node.sd or {}, "\n")):lower()
					local okMatch = true
					for _, tok in ipairs(qTokens) do
						if not hay:find(tok, 1, true) then
							okMatch = false
							break
						end
					end
					if okMatch then
						checkParentAlive()
						local pathIds = {}
						local pathSet = {}
						for _, pNode in ipairs(node.path or {}) do
							if not pNode.alloc then
								pathSet[pNode] = true
								pathIds[#pathIds + 1] = pNode.id
							end
						end
						local pStats = next(pathSet) and ctx.extractStatsTable(calcFunc({ addNodes = pathSet }, false)) or baseStats
						local dpsDelta = safeNum(pStats.EffectiveDPS, 0) - baseDps
						local ehpDelta = safeNum(pStats.TotalEHP, 0) - baseEhp
						local effDist = math.max(1, dist)
						matches[#matches + 1] = {
							_node = node,
							nodeId = nodeId,
							stringId = node.stringId or dkjson.null,
							name = node.dn or "",
							type = node.type or "Notable",
							stats = node.sd or {},
							recipe = node.recipe or {},
							pathDist = dist,
							pathNodeIds = pathIds,
							singleNodeDelta = dpsDelta,
							singleNodePct = baseDps > 0 and (dpsDelta / baseDps * 100.0) or 0.0,
							fullPathDelta = dpsDelta,
							fullPathPct = baseDps > 0 and (dpsDelta / baseDps * 100.0) or 0.0,
							ehpPathDelta = ehpDelta,
							perPointDelta = dpsDelta / effDist,
							perPointPct = baseDps > 0 and ((dpsDelta / effDist) / baseDps * 100.0) or 0.0,
						}
					end
				end
			end
		end

		table.sort(matches, function(a, b)
			if a.pathDist ~= b.pathDist then return a.pathDist < b.pathDist end
			return (a.fullPathDelta + a.ehpPathDelta) > (b.fullPathDelta + b.ehpPathDelta)
		end)

		local plannedNotables, plannedIds = {}, {}
		local planDpsDelta, planEhpDelta, pointsUsed = 0, 0, 0
		if budgetPoints > 0 and #matches > 0 then
			local chosenSet = {}
			for _, m in ipairs(matches) do
				local addList = {}
				for _, pNode in ipairs(m._node.path or {}) do
					if not pNode.alloc and not chosenSet[pNode] then
						addList[#addList + 1] = pNode
					end
				end
				if #addList > 0 and (pointsUsed + #addList) <= budgetPoints then
					for _, pNode in ipairs(addList) do
						chosenSet[pNode] = true
						plannedIds[#plannedIds + 1] = pNode.id
					end
					pointsUsed = pointsUsed + #addList
					plannedNotables[#plannedNotables + 1] = m.name
				end
			end
			if next(chosenSet) then
				local finStats = ctx.extractStatsTable(calcFunc({ addNodes = chosenSet }, false))
				planDpsDelta = safeNum(finStats.EffectiveDPS, 0) - baseDps
				planEhpDelta = safeNum(finStats.TotalEHP, 0) - baseEhp
			end
		end

		local outMatches = {}
		for i = 1, math.min(#matches, topN) do
			matches[i]._node = nil
			outMatches[i] = matches[i]
		end
		calcFunc, baseOut = nil, nil
		collectgarbage("collect")

		return {
			slot = slotName,
			query = rawQuery,
			matches = outMatches,
			plannedNotables = plannedNotables,
			plannedPathNodeIds = plannedIds,
			pointsUsed = pointsUsed,
			dpsDelta = planDpsDelta,
			ehpDelta = planEhpDelta,
		}
	end

	ctx.buildStatComparison = buildStatComparison
	ctx.collectSwapWarnings = collectSwapWarnings
	ctx.measureEquippedReplacement = measureEquippedReplacement
	ctx.evalSingleCandidateItem = evalSingleCandidateItem
end
