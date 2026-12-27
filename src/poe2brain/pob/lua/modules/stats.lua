-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/stats.lua
-- Stat extraction, build summary, weapon-swap checks, character/config editors,
-- and dewatering / PoB-warrior audit.

return function(ctx)
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods
	local safeNum = ctx.safeNum
	local minElementalMaxHit = ctx.minElementalMaxHit
	local actorDpsStat = ctx.actorDpsStat
	local checkParentAlive = ctx.checkParentAlive

	local CORE_STAT_KEYS = {
		"FullDPS", "FullDotDPS", "TotalDPS", "CombinedDPS", "TotalDot", "TotalDotDPS",
		"BleedDPS", "IgniteDPS", "PoisonDPS",
		"BleedDuration", "IgniteDuration", "PoisonDuration",
		"WithBleedDPS", "WithIgniteDPS", "WithPoisonDPS", "AverageDamage", "AverageBurstDamage",
		"Speed", "HitChance", "AccuracyHitChance", "CritChance", "CritMultiplier",
		"CharmLimit",
		"ManaCost", "ManaPerSecondCost", "ManaPercentCost", "ManaPercentPerSecondCost", "ManaCostWarning",
		"LifeCost", "LifePerSecondCost", "ESCost", "ESPerSecondCost", "RageCost", "RagePerSecondCost",
		"ActiveTrapLimit", "ActiveMineLimit", "ActiveTotemLimit", "TotemPlacementTime", "IceCrystalLife",
		"TotalEHP", "Life", "LifeUnreserved", "LifeUnreservedPercent", "LifeReserved", "LifeReservedPercent",
		"LifeRegenRecovery", "LifeLeechGainRate",
		"EnergyShield", "EnergyShieldRecharge", "EnergyShieldRechargeDelay", "EnergyShieldRegenRecovery",
		"Mana", "ManaUnreserved", "ManaUnreservedPercent", "ManaReserved", "ManaReservedPercent",
		"Nightguard", "ReservedNightguard", "UnreservedNightguard",
		"ManaRegenRecovery", "Ward", "sharedElementalAegis", "sharedAegis",
		"Rage", "MaximumRage", "RageRegenRecovery", "InherentRageLoss",
		"ChaosInoculation", "EnergyShieldProtectsMana",
		"Spirit", "SpiritReserved", "SpiritUnreserved", "SpiritReservedPercent", "SpiritUnreservedPercent",
		"MissingFireResist", "MissingColdResist", "MissingLightningResist",
		"FireResist", "FireResistOverCap", "ColdResist", "ColdResistOverCap",
		"LightningResist", "LightningResistOverCap", "ChaosResist", "ChaosResistOverCap",
		"Armour", "PhysicalDamageReduction",
		"Evasion", "EvadeChance", "MeleeEvadeChance", "ProjectileEvadeChance", "SpellEvadeChance",
		"DeflectionRating", "DeflectChance", "DeflectEffect",
		"BlockChance", "BlockChanceMax", "BlockChanceOverCap", "EffectiveBlockChance",
		"SpellBlockChance", "SpellBlockChanceMax", "EffectiveSpellBlockChance",
		"ProjectileBlockChance", "EffectiveProjectileBlockChance",
		"PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken",
		"LightningMaximumHitTaken", "ChaosMaximumHitTaken", "SecondMinimalMaximumHitTaken",
		"StunThreshold", "AilmentThreshold",
		"Str", "Dex", "Int", "TotalAttr", "ReqStr", "ReqDex", "ReqInt",
		"ReqStrString", "ReqDexString", "ReqIntString",
		"MovementSpeedMod", "EffectiveMovementSpeedMod", "MovementSpeedWhileUsingSkill",
		"EffectiveLootRarityMod",
	}

	local function isCountableWeaponSetNode(node)
		return type(node) == "table"
			and node.type ~= "ClassStart"
			and node.type ~= "AscendClassStart"
			and not node.isFreeAllocate
			and not node.ascendancyName
	end

	local function computeWeaponSet2Flags(build)
		if type(build) ~= "table" then
			return false, false
		end
		local hasSwapWeapon = false
		local itemsTab = build.itemsTab
		if type(itemsTab) == "table" and type(itemsTab.slots) == "table" then
			for _, slotKey in ipairs({ "Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3" }) do
				local sl = itemsTab.slots[slotKey]
				if sl and (sl.selItemId or 0) ~= 0 then
					hasSwapWeapon = true
					break
				end
			end
		end

		local hasWs2ExclusiveSkill = false
		local skillsTab = build.skillsTab
		if type(skillsTab) == "table" and type(skillsTab.socketGroupList) == "table" then
			for _, grp in ipairs(skillsTab.socketGroupList) do
				if type(grp) == "table" and grp.enabled ~= false then
					local isWs2Only = false
					if type(skillsTab.GetSocketGroupWeaponSetLabel) == "function" then
						local okLbl, wsLbl = pcall(skillsTab.GetSocketGroupWeaponSetLabel, skillsTab, grp)
						if okLbl and (wsLbl == "Set 2" or wsLbl == "Set 3" or wsLbl == "Sets 2, 3") then
							isWs2Only = true
						end
					end
					if not isWs2Only and grp.set1 == false and (grp.set2 ~= false or grp.set3 == true) then
						isWs2Only = true
					end
					if not isWs2Only and (
						grp.slot == "Weapon 1 Swap"
						or grp.slot == "Weapon 2 Swap"
						or grp.slot == "Weapon 1 Set 3"
						or grp.slot == "Weapon 2 Set 3"
					) then
						isWs2Only = true
					end
					if isWs2Only then
						local hasActive = false
						if type(grp.displaySkillList) == "table" and #grp.displaySkillList > 0 then
							hasActive = true
						else
							for _, g in ipairs(grp.gemList or {}) do
								if type(g) == "table" and g.enabled ~= false then
									local gd = g.gemData
									local gr = (gd and gd.grantedEffect) or g.grantedEffect
									if not (gr and gr.support) then
										hasActive = true
										break
									end
								end
							end
						end
						if hasActive then
							hasWs2ExclusiveSkill = true
							break
						end
					end
				end
			end
		end

		local hasWs2TreeOverrides = false
		local spec = build.spec
		if type(spec) == "table" then
			if type(spec.CountAllocNodes) == "function" then
				local okCnt, _, _, _, _, _, c2, c3 = pcall(function() return spec:CountAllocNodes() end)
				if okCnt and ((tonumber(c2) or 0) > 0 or (tonumber(c3) or 0) > 0) then
					hasWs2TreeOverrides = true
				end
			end
			if not hasWs2TreeOverrides and type(spec.allocNodes) == "table" then
				for _, node in pairs(spec.allocNodes) do
					if isCountableWeaponSetNode(node) and (node.allocMode == 2 or node.allocMode == 3) then
						hasWs2TreeOverrides = true
						break
					end
				end
			end
		end

		local ws2Populated = hasSwapWeapon or hasWs2ExclusiveSkill
		local ws2TreeConfigured = (not ws2Populated) and hasWs2TreeOverrides
		return ws2Populated, ws2TreeConfigured
	end

	local function extractStatsTable(out, extraFields, env, diagnose)
		local build = ctx.build
		if not out then
			env = build and build.calcsTab and build.calcsTab.mainEnv
			out = (env and env.player and env.player.output) or {}
		end
		local res = {}
		if env then
			local group = build.skillsTab.socketGroupList[env.mainSocketGroup]
			if group and not group.noDamageSkill then
				res.CalculatedSkillGroup = env.mainSocketGroup
				res.CalculatedSkillName = env.player.mainSkill.activeEffect.grantedEffect.name
			end
			res.CalculatedWeaponSet = env.weaponSet
			res.BleedImmune = env.modDB:Flag(nil, "BleedImmune")
			res.PoisonImmune = env.modDB:Flag(nil, "PoisonImmune")
			res.SpiritCalculated = env.weaponSet ~= nil and type(out.Spirit) == "number"
				and type(out.SpiritReserved) == "number" and type(out.SpiritUnreserved) == "number"
		end
		for _, k in ipairs(CORE_STAT_KEYS) do
			local v = out[k]
			if k == "ActiveTrapLimit" or k == "ActiveMineLimit" then
				res[k] = safeNum(v, dkjson.null)
			elseif type(v) == "number" then
				res[k] = safeNum(v, 0)
			elseif type(v) == "boolean" or type(v) == "string" then
				res[k] = v
			else
				res[k] = 0
			end
		end
		-- Upstream PoB2 (`CalcPerform.lua:1950`) applies `GemAttributeRequirementsSatisfiedByHighestAttribute`
		-- (Gemling `Adaptive Capability`) to `source == "Gem"` only and misses `source == "Support Gems"`.
		-- Recompute effective per-attribute requirements when `Adaptive Capability` is active.
		if env and env.modDB and type(env.modDB.Flag) == "function" and env.requirementsTable and env.modDB:Flag(nil, "GemAttributeRequirementsSatisfiedByHighestAttribute") and not env.modDB:Flag(nil, "IgnoreAttributeRequirements") then
			local highestAttr = math.max(safeNum(out.Str, 0), safeNum(out.Dex, 0), safeNum(out.Int, 0))
			local reqMultItem = safeNum(out.GlobalItemAttributeRequirements, 1)
			local reqMultGem = safeNum(out.GlobalGemAttributeRequirements, 1)
			local reqMultWeapon = safeNum(out.GlobalWeaponAttributeRequirements, 1)
			local strSatisfiesMelee = env.modDB:Flag(nil, "StrengthSatisfiesMeleeWeaponsAndSkills")
			for _, attr in ipairs({"Str", "Dex", "Int"}) do
				local effReq = 0
				for _, reqSource in ipairs(env.requirementsTable) do
					local rawReq = reqSource[attr]
					if rawReq and rawReq > 0 then
						local req = 0
						local isGemSource = (reqSource.source == "Gem" or reqSource.source == "Support Gems")
						if reqSource.source == "Item" then
							req = math.floor(rawReq * (reqSource.sourceItem and reqSource.sourceItem.base and reqSource.sourceItem.base.weapon and reqMultWeapon or reqMultItem))
						elseif reqSource.source == "Gem" then
							req = math.floor(rawReq * reqMultGem)
						elseif reqSource.source == "Support Gems" then
							req = math.floor(rawReq)
						end
						local meleeStrOk = strSatisfiesMelee and attr ~= "Str" and safeNum(out.Str, 0) >= req and (
							(reqSource.source == "Item" and reqSource.sourceItem and reqSource.sourceItem.base and reqSource.sourceItem.base.weapon and env.data and env.data.weaponTypeInfo and env.data.weaponTypeInfo[reqSource.sourceItem.base.type] and env.data.weaponTypeInfo[reqSource.sourceItem.base.type].melee)
							or (reqSource.source == "Gem" and reqSource.sourceGem and reqSource.sourceGem.gemData and reqSource.sourceGem.gemData.tags and reqSource.sourceGem.gemData.tags.melee)
						)
						local highestGemOk = isGemSource and highestAttr >= req
						if not meleeStrOk and not highestGemOk and req > effReq then
							effReq = req
						end
					end
				end
				res["Req" .. attr] = effReq
				res["Req" .. attr .. "String"] = tostring(effReq)
			end
		end
		res.ElementalMaximumHitTaken = minElementalMaxHit(out)
		-- Ensure CharmLimit is always reported (upstream CalcPerform only populates output.CharmLimit in breakdown mode)
		if out.CharmLimit == nil and env and env.modDB and type(env.modDB.Sum) == "function" then
			local rawCL = env.modDB:Override(nil, "CharmLimit") or env.modDB:Sum("BASE", nil, "CharmLimit") or 0
			local maxCL = ctx.useSixCharmSlots() and 6 or 3
			res.CharmLimit = math.max(0, math.min(math.floor(safeNum(rawCL, 0)), maxCL))
		end
		-- Reconcile SpiritReserved when over-reserved (PoB2 caps SpiritReserved at Spirit while SpiritUnreserved goes negative)
		if res.SpiritUnreserved < 0 and res.Spirit >= 0 then
			res.SpiritReserved = math.max(res.SpiritReserved, res.Spirit - res.SpiritUnreserved)
		end
		-- Engine-backed per-skill Spirit breakdown & Weapon Set 2 occupancy flags
		local ws2Pop, ws2Tree = computeWeaponSet2Flags(build)
		res.ws2Populated = ws2Pop
		res.ws2TreeConfigured = ws2Tree
		if env and type(ctx.extractSpiritBreakdown) == "function" then
			local okSb, sb = pcall(ctx.extractSpiritBreakdown, env, out)
			res.spiritBreakdown = (okSb and type(sb) == "table") and sb or {}
		else
			res.spiritBreakdown = {}
		end
		-- Effective primary DPS convenience field (FullDPS if > 0 else CombinedDPS/TotalDPS, with Minion fallback)
		local fullDps = safeNum(out.FullDPS, 0)
		local playerEff = safeNum(out[actorDpsStat(out)], 0)
		res.PlayerSkillDPS = playerEff

		local minionEff = 0
		if type(out.Minion) == "table" then
			local mFull = safeNum(out.Minion.FullDPS, 0)
			local mComb = safeNum(out.Minion.CombinedDPS, 0)
			local mTot = safeNum(out.Minion.TotalDPS, 0)
			minionEff = (mFull > 0 and mFull) or safeNum(out.Minion[actorDpsStat(out.Minion)], 0)
			res.MinionSkillDPS = minionEff
			res.Minion = {
				TotalDPS = mTot,
				FullDPS = mFull,
				CombinedDPS = mComb,
				Life = safeNum(out.Minion.Life, 0),
				EnergyShield = safeNum(out.Minion.EnergyShield, 0),
				TotalEHP = safeNum(out.Minion.TotalEHP, 0),
			}
		end
		if env and fullDps > 0 and type(out.SkillDPS) == "table" then
			-- PoB2 lists a minion's share of Full DPS as "<minion name>: <attack>".
			local prefixes = {}
			for _, skill in ipairs(env.player.activeSkillList or {}) do
				local data = skill.minion and skill.minion.minionData
				if data and data.name then prefixes[data.name .. ": "] = true end
			end
			local total, minionSkills = 0, {}
			for _, entry in ipairs(out.SkillDPS) do
				for prefix in pairs(prefixes) do
					if tostring(entry.skillPart):sub(1, #prefix) == prefix then
						total = total + safeNum(entry.dps, 0) * safeNum(entry.count, 1)
						minionSkills[entry.name] = true
						break
					end
				end
			end
			-- Poison, ignite and bleed are listed on their own, with the skill they come from.
			for _, entry in ipairs(out.SkillDPS) do
				if entry.source and minionSkills[entry.source] then
					total = total + safeNum(entry.dps, 0) * safeNum(entry.count, 1)
				end
			end
			res.MinionFullDPS = total
		end
		res.EffectiveDPS = (fullDps > 0 and fullDps) or math.max(playerEff, minionEff)
		res.EffectiveDPSSource = fullDps > 0 and "full_dps"
			or minionEff > playerEff and "minion"
			or playerEff > 0 and "player"
			or "none"

		if type(extraFields) == "table" then
			for _, k in ipairs(extraFields) do
				local v = out[k]
				if type(v) == "number" then
					res[k] = safeNum(v, 0)
				elseif type(v) == "boolean" or type(v) == "string" then
					res[k] = v
				end
			end
		end
		if diagnose then
			-- The regular bridge includes zero placeholders. Only compare actual outputs.
			local trigger = env.player.mainSkill and env.player.mainSkill.triggeredBy
			res.TriggeredBy = trigger and trigger.grantedEffect and trigger.grantedEffect.name or nil
			res.SkillTriggerRate = safeNum(out.SkillTriggerRate, dkjson.null)
			res.LifeLeechRateTotal = safeNum(out.LifeLeechRateTotal, dkjson.null)
			res.MissingChaosResist = out.MissingChaosResist
			for _, k in ipairs({"TotalEHP", "Life", "EnergyShield", "FireResist", "ColdResist",
				"LightningResist", "ChaosResist", "Str", "Dex", "Int", "ManaUnreserved", "ManaCost"}) do
				res[k] = safeNum(out[k], dkjson.null)
			end
			res.PlayerSkillDPS = safeNum(out[actorDpsStat(out)], dkjson.null)
			if out.Minion and safeNum(out.Minion.FullDPS, 0) <= 0 then
				res.MinionSkillDPS = safeNum(out.Minion[actorDpsStat(out.Minion)], dkjson.null)
			end
		end
		return res
	end

	local function extractCharacterInfo()
		local build = ctx.build
		local spec = build.spec
		local usedPoints, ascUsedPoints, ws1Used, ws2Used, ws3Used = 0, 0, 0, 0, 0
		if spec and spec.CountAllocNodes then
			local rawUsed, rawAsc, _, _, c1, c2, c3 = spec:CountAllocNodes()
			usedPoints = tonumber(rawUsed) or 0
			ascUsedPoints = tonumber(rawAsc) or 0
			ws1Used = tonumber(c1) or 0
			ws2Used = tonumber(c2) or 0
			ws3Used = tonumber(c3) or 0
		end
		-- Mirror PoB2 Build.lua EstimatePlayerProgress(): weapon-set passives share one pool,
		-- so only the largest set costs net passive points.
		local wsShared = (ws1Used + ws2Used + ws3Used) - math.max(ws1Used, ws2Used, ws3Used)
		local netPassivePointsUsed = math.max(0, usedPoints - wsShared)
		local lvl = math.max(1, math.min(100, math.floor(tonumber(build.characterLevel) or 1)))
		local respecTbl = (data and data.goldRespecPrices) or (build.data and build.data.goldRespecPrices) or {}
		local goldPerPt = tonumber(respecTbl[lvl]) or 0
		return {
			name = build.buildName or "Unnamed Build",
			level = build.characterLevel or 1,
			classId = spec and spec.curClassId or 0,
			className = spec and spec.curClassName or "Scion",
			ascendClassId = spec and spec.curAscendClassId or 0,
			ascendancyName = spec and spec.curAscendClassName or "None",
			treeVersion = spec and spec.treeVersion or latestTreeVersion,
			passivePointsUsed = netPassivePointsUsed,
			ascendancyPointsUsed = ascUsedPoints,
			goldRespecPerPoint = goldPerPt,
			ascendancyRespecPerPoint = goldPerPt * 5,
		}
	end

	local function extractTreeInfo()
		local spec = ctx.build.spec
		local allocIds, alternateStarts, freeIds = {}, {}, {}
		local jewelSocketIds = {}
		local ws1Ids = {}
		local ws2Ids = {}
		local ws3Ids = {}
		local notables = {}
		local keystones = {}
		local ascendancyNodes = {}
		local variantOverrides = {}
		if spec and spec.allocNodes then
			for nodeId, node in pairs(spec.allocNodes) do
				if type(nodeId) == "number" then
					allocIds[#allocIds + 1] = nodeId
					-- Exclusions used by the pinned PoB2 TreeTab refund tooltip + free Master at Arms nodes.
					if nodeId >= 65536 or node.type == "ClassStart" or node.type == "AscendClassStart"
						or node.isFreeAllocate
						or (spec.tree.clusterNodeMap[node.dn] and not node.isKeystone and not node.isJewelSocket) then
						freeIds[#freeIds + 1] = nodeId
					end
					if node.isJewelSocket then
						jewelSocketIds[#jewelSocketIds + 1] = nodeId
					end
					local jewel = spec:GetJewel(spec.jewels[nodeId])
					local class = jewel and jewel.jewelData.alternateClassStart
					local startId = class and spec.tree.classStartNodeNameMap[class]
					if startId then alternateStarts[#alternateStarts + 1] = startId end
					local mode = node.allocMode or 0
					if mode == 1 then
						ws1Ids[#ws1Ids + 1] = nodeId
					elseif mode == 2 then
						ws2Ids[#ws2Ids + 1] = nodeId
					elseif mode == 3 then
						ws3Ids[#ws3Ids + 1] = nodeId
					end
					local entry = {
						id = nodeId,
						stringId = node.stringId or dkjson.null,
						name = node.dn or "",
						type = node.type or "Normal",
						stats = node.sd or {},
						weaponSet = mode,
					}
					local hashOv = spec.hashOverrides and spec.hashOverrides[nodeId]
					local effId = node.variantEffectId or (hashOv and hashOv.variantEffectId)
					if node.isMultipleChoiceVariant or effId ~= nil then
						entry.isMultipleChoiceVariant = true
						if effId ~= nil then
							entry.variantEffectId = effId
							variantOverrides[#variantOverrides + 1] = {
								nodeId = nodeId,
								effectId = effId,
								name = node.dn or "",
								stringId = node.stringId or dkjson.null,
							}
						end
					end
					if node.ascendancyName then
						entry.ascendancyName = node.ascendancyName
						entry.isMultipleChoiceOption = node.isMultipleChoiceOption
						ascendancyNodes[#ascendancyNodes + 1] = entry
					elseif node.type == "Keystone" then
						keystones[#keystones + 1] = entry
					elseif node.type == "Notable" then
						notables[#notables + 1] = entry
					end
				end
			end
		end
		table.sort(allocIds)
		table.sort(jewelSocketIds)
		table.sort(freeIds)
		table.sort(alternateStarts)
		table.sort(ws1Ids)
		table.sort(ws2Ids)
		table.sort(ws3Ids)
		table.sort(notables, function(a, b) return a.id < b.id end)
		table.sort(keystones, function(a, b) return a.id < b.id end)
		table.sort(ascendancyNodes, function(a, b) return a.id < b.id end)
		table.sort(variantOverrides, function(a, b) return a.nodeId < b.nodeId end)
		return {
			treeVersion = spec and spec.treeVersion or latestTreeVersion,
			allocatedCount = #allocIds,
			allocatedNodeIds = allocIds,
			allocatedJewelSocketIds = jewelSocketIds,
			nonRefundableNodeIds = freeIds,
			alternateClassStartNodeIds = alternateStarts,
			weaponSet1NodeIds = ws1Ids,
			weaponSet2NodeIds = ws2Ids,
			weaponSet3NodeIds = ws3Ids,
			notables = notables,
			keystones = keystones,
			ascendancyNodes = ascendancyNodes,
			variantOverrides = variantOverrides,
		}
	end

	local function extractItemsInfo(includeRaw, diagnose)
		local build = ctx.build
		local equipped = {}
		for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
			local slotName = slotCtrl.slotName
			local itemId = slotCtrl.selItemId or 0
			if itemId ~= 0 and build.itemsTab.items[itemId] then
				local item = build.itemsTab.items[itemId]
				local runesList = {}
				if type(item.runes) == "table" then
					for _, rName in ipairs(item.runes) do
						if type(rName) == "string" and rName ~= "" and rName ~= "None" then
							runesList[#runesList + 1] = rName
						end
					end
				end
				local entry = {
					slot = slotName,
					itemId = itemId,
					requiredLevel = item.requirements.level or dkjson.null,
					name = item.name or "",
					title = item.title or "",
					baseName = item.baseName or "",
					type = item.type or "",
					rarity = item.rarity or "NORMAL",
					active = slotCtrl.active == true,
					corrupted = item.corrupted == true,
					runeSockets = item.itemSocketCount or 0,
					runes = runesList,
				}
				if slotName == "Helmet" and item.armourData then
					entry.armour = item:GetArmourDataValue("Armour", build.characterLevel)
					entry.evasion = item:GetArmourDataValue("Evasion", build.characterLevel)
				end
				if diagnose then
					entry.validForSlot = not not build.itemsTab:IsItemValidForSlot(item, slotName)
				end
				if includeRaw then
					entry.raw = item:BuildRaw()
					-- Follow Item:BuildRaw order. Multi-line mods cannot be ablated one line at a time.
					local index = 0
					local activeModLines = {}
					for _, group in ipairs({ item.runeModLines, item.enchantModLines,
						item.classRequirementModLines, item.implicitModLines, item.explicitModLines }) do
						for _, mod in ipairs(group) do
							local _, breaks = mod.line:gsub("\n", "")
							local isActive = (not mod.disabled) and item:CheckModLineVariant(mod)
							if isActive and type(mod.line) == "string" and mod.line ~= "" then
								activeModLines[#activeModLines + 1] = mod.line
							end
							if breaks > 0 or mod.extra or mod.disabled or not item:CheckModLineVariant(mod) then
								entry.unmodeledLines = entry.unmodeledLines or {}
								for n = index + 1, index + breaks + 1 do
									table.insert(entry.unmodeledLines, n)
								end
							elseif mod.range and mod.line:find("%(%-?[%d%.]+%-%-?[%d%.]+%)") then
								entry.rolledLines = entry.rolledLines or {}
								entry.rolledLines[tostring(index + 1)] = itemLib.applyRange(mod.line, mod.range)
							end
							index = index + breaks + 1
						end
					end
					entry.activeModLines = activeModLines
				end
				equipped[#equipped + 1] = entry
			end
		end
		return equipped
	end

	-- From 0.27 the tree stores campaign rewards. Keep the legacy keys on the
	-- public API, but persist allocations and variant choices in the native spec.
	local questKeys = dkjson.decode(os.getenv("POE2BRAIN_QUEST_KEYS"))
	local function choiceText(lines)
		local parts = {}
		local separated = lines:lower():gsub("  +", ";"):gsub("(%a)%+", "%1;+")
		for part in separated:gmatch("[^;\r\n]+") do
			parts[#parts+1] = part:gsub("global ", ""):match("^%s*(.-)%s*$")
		end
		table.sort(parts)
		return table.concat(parts, ";")
	end

	-- The pinned engine removed Config rewards for every tree, including 0.x.
	-- Reapply its historical inputs only for specs without native quest nodes.
	local legacyFile = assert(io.open(ctx.bridgeDir .. "/modules/legacy_quests.json", "rb"))
	local legacyQuests = dkjson.decode(legacyFile:read("*a")).rewards
	legacyFile:close()
	local function legacySpec(spec)
		return spec and spec.treeVersion:match("^0_") and not data.questRewards
	end
	local function questKey(q)
		return "quest" .. q.Description .. q.Area .. q.Info
	end
	local questMetadata = {}
	for _, q in ipairs(legacyQuests) do questMetadata[questKey(q)] = q end
	local configClass = ctx.common.classes.ConfigTab
	local buildMods = configClass.BuildModList
	function configClass:BuildModList(...)
		buildMods(self, ...)
		if not legacySpec(self.build.spec) then return end
		local input = self.configSets[self.activeConfigSetId].input
		for _, q in ipairs(legacyQuests) do
			local value = input[questKey(q)]
			local text
			if q.Stat and value ~= false then
				text = q.Stat
			elseif q.Options and value and value ~= "None" then
				for _, option in ipairs(q.Options) do
					if choiceText(option) == choiceText(value) then text = option break end
				end
			end
			if text then
				for line in text:gmatch("[^\r\n]+") do
					local mods, extra = modLib.parseMod(line:match("^%s*(.-)%s*$"))
					if not extra then
						for _, mod in ipairs(mods or {}) do
							self.modList:AddMod(modLib.setSource(mod, "Quest:" .. q.Description .. ": " .. q.Area))
						end
					end
				end
			end
		end
	end

	local function applyQuestInputs(inputs, preserve)
		local spec = ctx.build.spec
		if legacySpec(spec) then
			ctx.build.configTab:BuildModList()
			return true
		end
		local changed = false
		for _, pair in ipairs(questKeys) do
			local id, key = pair[1], pair[2]
			local node, value = spec.nodes[id], inputs[key]
			if node and node.isQuestReward and value ~= nil then
				if not (preserve and node.alloc) then
					if value == false or value == dkjson.null or value == "None" or value == "" then
						spec:DeallocSingleNode(node)
					else
						if node.isMultipleChoiceVariant then
							local chosen
							for _, option in ipairs(spec.tree.nodes[id].options) do
								-- XML attribute normalization can concatenate translated lines.
								if table.concat(option.sd) == value or choiceText(table.concat(option.sd, ";")) == choiceText(value) then
									chosen = option.effectId
									break
								end
							end
							if not chosen then error("Unknown reward for " .. key .. ": " .. tostring(value), 0) end
							spec:SwitchVariantNode(id, chosen)
						end
						node.alloc, node.allocMode, spec.allocNodes[id] = true, 0, node
					end
					changed = true
				end
				ctx.build.configTab.input[key] = nil
			end
		end
		if changed then spec:BuildAllDependsAndPaths() end
		return changed
	end
	ctx.applyQuestInputs = applyQuestInputs

	local function extractQuestRewardsInfo()
		local build = ctx.build
		local quests = {}
		local unselected = {}
		local questList = legacySpec(build.spec) and legacyQuests or data.questRewards or {}
		local cfgInput = (build and build.configTab and build.configTab.input) or {}
		local spec = build.spec
		for _, pair in ipairs(questKeys) do
			local id, key = pair[1], pair[2]
			local node = spec.tree.nodes[id]
			if node and node.isQuestReward then
				local metadata = questMetadata[key]
				local options, reward = {}, nil
				if node.isMultipleChoiceVariant then
					local override = spec.hashOverrides[id]
					for i, opt in ipairs(node.options) do
						options[i] = table.concat(opt.sd, "; ")
						if override and override.variantEffectId == opt.effectId then reward = options[i] end
					end
				else
					reward = table.concat(node.sd, "; ")
				end
				local row = {
					nodeId = id, key = key, act = metadata.Description, area = metadata.Area, source = metadata.Info,
					kind = node.isMultipleChoiceVariant and "choice" or "fixed",
					selected = spec.allocNodes[id] ~= nil, reward = reward or dkjson.null, options = options,
				}
				quests[#quests + 1] = row
				if not row.selected then unselected[#unselected + 1] = row end
			end
		end
		if #quests > 0 then return quests, unselected end
		for _, q in ipairs(questList) do
			if q.useConfig ~= false and (q.Stat or q.Options) then
				local key = questKey(q)
				local curVal = cfgInput[key]
				if q.Stat then
					local active = (curVal ~= false)
					local row = {
						key = key,
						act = q.Description or "",
						area = q.Area or "",
						source = q.Info or "",
						kind = "fixed",
						selected = active,
						reward = q.Stat,
						options = {},
					}
					quests[#quests + 1] = row
					if not active then
						unselected[#unselected + 1] = row
					end
				elseif q.Options then
					local chosen = (type(curVal) == "string" and curVal ~= "" and curVal ~= "None") and curVal or nil
					local opts = {}
					for i, opt in ipairs(q.Options) do
						opts[i] = opt
					end
					local row = {
						key = key,
						act = q.Description or "",
						area = q.Area or "",
						source = q.Info or "",
						kind = "choice",
						selected = chosen ~= nil,
						reward = chosen or dkjson.null,
						options = opts,
					}
					quests[#quests + 1] = row
					if not chosen then
						unselected[#unselected + 1] = row
					end
				end
			end
		end
		return quests, unselected
	end

	local function extractConfigInfo()
		local build = ctx.build
		local input, invalidFlaskInputs = {}, {}
		for k, v in pairs(build.configTab.input or {}) do
			if k ~= "customMods" and v ~= nil then
				input[k] = v
				if k:lower():find("flask", 1, true) and not ctx.configMetaByVar[k] then
					invalidFlaskInputs[#invalidFlaskInputs + 1] = k
				end
			end
		end
		table.sort(invalidFlaskInputs)
		local customMods, unparsed = ctx.getActiveCustomModsText(), {}
		for line in customMods:gmatch("[^\r\n]+") do
			local trimmed = StripEscapes(line):match("^%s*(.-)%s*$")
			if trimmed ~= "" then
				local mods, extra = modLib.parseMod(trimmed)
				if not mods or extra then
					unparsed[#unparsed + 1] = trimmed
				end
			end
		end
		local quests, unselected = extractQuestRewardsInfo()
		local boons = {}
		for id, node in pairs(build.spec.tree.nodes) do
			if node.isQuestReward and node.stringId:find("LogbookQuestRune", 1, true) then
				boons[#boons+1] = { nodeId = id, name = node.dn, stats = node.sd, selected = build.spec.allocNodes[id] ~= nil }
			end
		end
		table.sort(boons, function(a,b) return a.nodeId < b.nodeId end)
		return {
			logbookBoons = boons,
			input = ctx.jsonObj(input),
			customMods = customMods,
			invalidFlaskInputs = invalidFlaskInputs,
			unparsedCustomMods = unparsed,
			questRewards = quests,
			unselectedQuestRewards = unselected,
			campaignRewardWarning = build.configTab.campaignRewardWarning,
		}
	end

	-- Config variables that are permanent character state and should NOT be stripped
	-- unless overridden in a PoB-warrior direction (handled explicitly below).
	local PERMANENT_CONFIG_VARS = {
		resistancePenalty = true,
		enemyIsBoss = true,
		enemyLevel = true,
		detonateDeadCorpseLife = true,
		ailmentMode = true,
		cooldownMode = true,
		physMode = true,
		lifeRegenMode = true,
		resourceGainMode = true,
		EHPUnluckyWorstOf = true,
		DisableEHPGainOnBlock = true,
		armourCalculationMode = true,
		warcryMode = true,
		enemySizePreset = true,
		presetBossSkills = true,
	}

	local ENEMY_FAVORABLE_OVERRIDE_VARS = {
		enemyPhysicalReduction = true,
		enemyLightningResist = true,
		enemyColdResist = true,
		enemyFireResist = true,
		enemyChaosResist = true,
		enemyArmour = true,
		enemyEvasion = true,
		enemyDamageRollRange = true,
	}

	local function isQuestVar(varName)
		if type(varName) ~= "string" then return false end
		if varName:sub(1, 5) == "quest" then return true end
		local meta = ctx.configMetaByVar[varName]
		return meta and meta.section == "Quest Rewards"
	end

	local function computeChargeSkipPct(chargeKind)
		local build = ctx.build
		local env = build and build.calcsTab and build.calcsTab.mainEnv
		if not env or not build then return 0 end
		local total = 0
		local kindLow = tostring(chargeKind or ""):lower()

		local function accumulateLine(line)
			local l = tostring(line or ""):lower()
			local pct = l:match("(%d+)%%%s+chance to not remove charges")
			if pct then
				total = total + (tonumber(pct) or 0)
				return
			end
			if kindLow ~= "" then
				local kpct = l:match("(%d+)%%%s+chance to not remove a?n?%s*" .. kindLow .. " charges?")
				if kpct then
					total = total + (tonumber(kpct) or 0)
				end
			end
		end

		local activeSet = ctx.getActiveWeaponSet(build)
		for _, slot in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slot.slotName or "")
			local inactiveWeapon = ctx.isInactiveWeaponSlot(sName, activeSet)
			if not inactiveWeapon and (slot.selItemId or 0) ~= 0 then
				local item = build.itemsTab.items[slot.selItemId]
				if item and item.raw then
					for ln in tostring(item.raw):gmatch("[^\r\n]+") do
						accumulateLine(ln)
					end
				end
			end
		end

		for _, node in pairs((build.spec and build.spec.allocNodes) or {}) do
			for _, sd in ipairs(node.sd or {}) do
				accumulateLine(sd)
			end
		end

		local hasGemlingQual = env.modDB and env.modDB:Flag(nil, "GemlingQuality")
		local function addActiveSkillSkip(actSkill)
			if not actSkill or not actSkill.activeEffect then return 0 end
			local bonus = 0
			local ge = actSkill.activeEffect.grantedEffect
			local qual = safeNum(actSkill.activeEffect.quality, 0)
			if ge then
				for _, qrow in ipairs(ge.qualityStats or {}) do
					if qrow[1] == "charge_skip_consume_chance_%" or (kindLow ~= "" and qrow[1] == ("base_" .. kindLow .. "_charge_skip_consume_chance_%")) then
						bonus = bonus + math.floor((tonumber(qrow[2]) or 0) * qual)
					end
				end
				if hasGemlingQual then
					for _, aqrow in ipairs(ge.altQualityStats or {}) do
						if aqrow[1] == "charge_skip_consume_chance_%" or (kindLow ~= "" and aqrow[1] == ("base_" .. kindLow .. "_charge_skip_consume_chance_%")) then
							bonus = bonus + math.floor((tonumber(aqrow[2]) or 0) * qual)
						end
					end
				end
			end
			for _, eff in ipairs(actSkill.effectList or {}) do
				local sge = eff.grantedEffect
				if sge and sge.support and sge.statSets then
					for _, sset in pairs(sge.statSets) do
						for _, cs in ipairs(sset.constantStats or {}) do
							if cs[1] == "charge_skip_consume_chance_%" then
								bonus = bonus + (tonumber(cs[2]) or 0)
							end
						end
					end
				end
			end
			return bonus
		end

		local bestSkillBonus = addActiveSkillSkip(env.player and env.player.mainSkill)
		if kindLow == "frenzy" and env.player and env.player.activeSkillList then
			for _, sk in ipairs(env.player.activeSkillList) do
				if sk.activeEffect and sk.activeEffect.grantedEffect and sk.activeEffect.grantedEffect.name == "Barrage" then
					bestSkillBonus = math.max(bestSkillBonus, addActiveSkillSkip(sk))
				end
			end
		end
		return total + bestSkillBonus
	end

	local function isRageSustainable(val, rawOut)
		local build = ctx.build
		local regen = safeNum(rawOut.RageRegenRecovery, 0)
		local drainPerSec = safeNum(rawOut.RagePerSecondCost, 0)
		local rageCostPerUse = safeNum(rawOut.RageCost, 0)
		local speed = safeNum(rawOut.Speed, 0)
		local totalDrainPerSec = drainPerSec + (rageCostPerUse > 0 and (rageCostPerUse * math.max(speed, 1.0)) or 0)
		if regen > totalDrainPerSec then
			return true
		end

		local env = build and build.calcsTab and build.calcsTab.calcs and build.calcsTab.calcs.buildOutput(build, "CALCULATOR") or nil
		if not env or not env.modDB then
			return false
		end

		local configured = tonumber(val) or 0
		local minRage = safeNum(env.modDB:Sum("BASE", nil, "MinimumRage"), 0)
		if minRage > 0 and configured <= minRage then
			return true
		end

		local ragePerHit = 0
		local hasWarcryOrHitSource = false
		local hasFontOfRage = false
		local hasKillOnlyLine = false

		local function scanRageLine(line)
			local l = tostring(line or ""):lower()
			if not l:find("rage", 1, true) then return end
			if l:find("when you kill", 1, true) or l:find("on kill", 1, true) then
				hasKillOnlyLine = true
				return
			end
			local nHit = l:match("grants?%s+(%d+)%s+rage%s+on%s+.-hit") or l:match("gain%s+(%d+)%s+rage%s+on%s+.-hit")
			if nHit then
				ragePerHit = ragePerHit + (tonumber(nHit) or 0)
				hasWarcryOrHitSource = true
				return
			end
			if l:find("rage when you use a warcry", 1, true) or l:find("rage when you warcry", 1, true) or l:find("rage when hit by an enemy", 1, true) then
				hasWarcryOrHitSource = true
			end
		end

		local activeSet = ctx.getActiveWeaponSet(build)
		for _, slot in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slot.slotName or "")
			local inactiveWeapon = ctx.isInactiveWeaponSlot(sName, activeSet)
			if not inactiveWeapon and (slot.selItemId or 0) ~= 0 then
				local item = build.itemsTab.items[slot.selItemId]
				if item and item.raw then
					for ln in tostring(item.raw):gmatch("[^\r\n]+") do
						scanRageLine(ln)
					end
				end
			end
		end

		for _, node in pairs((build.spec and build.spec.allocNodes) or {}) do
			for _, sd in ipairs(node.sd or {}) do
				scanRageLine(sd)
			end
		end

		for _, sk in ipairs((env.player and env.player.activeSkillList) or {}) do
			for _, eff in ipairs(sk.effectList or {}) do
				local ge = eff.grantedEffect
				if ge then
					local nm = tostring(ge.name or "")
					if nm:find("^Font of Rage") then
						hasFontOfRage = true
					end
					if ge.statSets then
						for _, sset in pairs(ge.statSets) do
							for _, cs in ipairs(sset.constantStats or {}) do
								local statId = tostring(cs[1] or "")
								if statId:find("rage_on_.*hit") or statId:find("gain_.*rage.*hit") then
									ragePerHit = ragePerHit + (tonumber(cs[2]) or 0)
									hasWarcryOrHitSource = true
								end
							end
						end
					end
				end
			end
		end

		local canGainFlag = env.modDB:Flag(nil, "Condition:CanGainRage")
		local hasSustainedSource = hasWarcryOrHitSource or hasFontOfRage or (canGainFlag and not hasKillOnlyLine)
		if not hasSustainedSource then
			return false
		end
		if totalDrainPerSec <= 0 then
			return true
		end
		local estGainPerSec = regen + ragePerHit * math.max(speed, 1.0) + (hasFontOfRage and 3.0 or 0.0)
		return estGainPerSec >= totalDrainPerSec
	end

	local function isSuspectConfigEntry(varName, val, rawOut)
		if val == nil or val == false or val == "" or val == "None" then
			return false
		end
		if ENEMY_FAVORABLE_OVERRIDE_VARS[varName] then
			return true
		end
		if val == 0 then return false end
		if isQuestVar(varName) or PERMANENT_CONFIG_VARS[varName] then
			return false
		end
		-- Keep conditionLowLife if character genuinely reserves >= 65% life; keep conditionFullLife if CI!
		if varName == "conditionLowLife" and safeNum(rawOut.LifeUnreservedPercent, 100) <= safeNum(rawOut.LowLifePercentage, 35) then
			return false
		end
		if varName == "conditionFullLife" and safeNum(rawOut.ChaosResist, 0) >= 100 and safeNum(rawOut.Life, 100) == 1 then
			return false
		end
		-- Keep multiplierRage when the build has boss-sustainable Rage generation covering drain
		if varName == "multiplierRage" and isRageSustainable(val, rawOut) then
			return false
		end
		-- Keep Power/Frenzy/Endurance charges when skill + gear + Gemling quality reach >= 100% chance not to remove Charges
		if (varName == "usePowerCharges" or varName == "overridePowerCharges") and computeChargeSkipPct("power") >= 100 then
			return false
		end
		if (varName == "useFrenzyCharges" or varName == "overrideFrenzyCharges") and computeChargeSkipPct("frenzy") >= 100 then
			return false
		end
		if (varName == "useEnduranceCharges" or varName == "overrideEnduranceCharges") and computeChargeSkipPct("endurance") >= 100 then
			return false
		end
		local ct = ctx.build and ctx.build.configTab
		if ct and ct.defaultState and ct.defaultState[varName] ~= nil and val == ct.defaultState[varName] then
			return false
		end
		local meta = ctx.configMetaByVar[varName]
		if meta then
			-- Skip neutral defaults (e.g. multiplierCurrentManaPercentage=100, companionInPresence=true)
			if meta.defaultState ~= nil and val == meta.defaultState then
				return false
			end
			if meta.defaultIndex ~= nil and meta.list and meta.list[meta.defaultIndex] and val == meta.list[meta.defaultIndex].val then
				return false
			end
			-- Use PoB2's own ConfigTab visibility predicate (`ifNode`/`ifCond`/`ifMult`/`ifSkill`/`ifFlag`/`ifMod`)
			-- to skip stale/exported config keys that have zero active modifiers on this build!
			local varCtrl = ct and ct.varControls and ct.varControls[varName]
			if varCtrl and type(varCtrl.IsShown) == "function" then
				local showAllCtrl = ct.controls and ct.controls.showAllConfigurations
				local savedShowAll = showAllCtrl and showAllCtrl.state
				if showAllCtrl then showAllCtrl.state = false end
				local okShown, isShown = pcall(varCtrl.IsShown, varCtrl)
				if showAllCtrl then showAllCtrl.state = savedShowAll end
				if okShown and not isShown then
					return false
				end
			end
			if meta.section == "When In Combat" or meta.section == "For Effective DPS" or meta.section == "Skill Options" or meta.section == "General" then
				return true
			end
		end
		return true
	end

	local function unparsedBuildModifiers(unparsedCustomMods)
		local build = ctx.build
		local lines = {}
		for _, slot in ipairs(build.itemsTab.orderedSlots) do
			local item = build.itemsTab.items[slot.selItemId]
			if item then
				local groups = {
					item.buffModLines, item.enchantModLines, item.runeModLines,
					item.implicitModLines, item.explicitModLines,
				}
				for _, group in ipairs(groups) do
					for _, mod in ipairs(group) do
						if mod.extra and not mod.disabled and item:CheckModLineVariant(mod) then
							lines[#lines + 1] = {source = slot.slotName, item_name = item.name, line = mod.line}
						end
					end
				end
			end
		end
		local meta = build.savers.Poe2Brain
		if meta and meta.unplacedChakraRunes then
			for _, runeName in ipairs(meta.unplacedChakraRunes) do
				lines[#lines + 1] = {source = "Chakra", line = runeName}
			end
		end
		local mainEnv = build.calcsTab and build.calcsTab.mainEnv
		if mainEnv and mainEnv.itemWarnings and type(mainEnv.itemWarnings.socketBoundTattooWarning) == "table" then
			for _, warnTxt in ipairs(mainEnv.itemWarnings.socketBoundTattooWarning) do
				lines[#lines + 1] = {source = "Runic Meridian Tattoo (1.0 Socket-Bound)", line = warnTxt}
			end
		end
		for _, line in ipairs(unparsedCustomMods) do
			lines[#lines + 1] = {source = "Custom modifiers", line = line}
		end
		return lines
	end

	local function calculatorStats(env, diagnose)
		local out = (env and env.player and env.player.output) or {}
		out.EnergyShieldProtectsMana = (env and env.modDB and type(env.modDB.Flag) == "function")
			and env.modDB:Flag(nil, "EnergyShieldProtectsMana")
			or false
		local manaCost = safeNum(out.ManaCost, 0)
		if manaCost > 0 then
			local pool = safeNum(out.ManaUnreserved, 0) + (out.EnergyShieldProtectsMana and safeNum(out.EnergyShield, 0) or 0)
			if pool < manaCost then
				out.ManaCostWarning = true
			end
		end
		return extractStatsTable(out, nil, env, diagnose)
	end

	local function evalCalculatorBuildStats(diagnose)
		checkParentAlive()
		local build = ctx.build
		return calculatorStats(build.calcsTab.calcs.buildOutput(build, "CALCULATOR"), diagnose)
	end

	local function computeWeaponSwapInfo(curStats, diagnose)
		local curBuild = ctx.build
		local activeItemSet = curBuild and curBuild.itemsTab and curBuild.itemsTab.activeItemSet
		if not activeItemSet or not curStats or not curStats.CalculatedWeaponSet then
			return nil
		end
		local hasSet2Item = false
		for _, slotKey in ipairs({ "Weapon 1 Swap", "Weapon 2 Swap" }) do
			local sl = curBuild.itemsTab.slots[slotKey]
			if sl and (sl.selItemId or 0) ~= 0 then
				hasSet2Item = true
				break
			end
		end
		local hasSet3Item = false
		for _, slotKey in ipairs({ "Weapon 1 Set 3", "Weapon 2 Set 3" }) do
			local sl = curBuild.itemsTab.slots[slotKey]
			if sl and (sl.selItemId or 0) ~= 0 then
				hasSet3Item = true
				break
			end
		end
		local hasSwapItem = hasSet2Item or hasSet3Item
		local ws1Used, ws2Used, ws3Used = 0, 0, 0
		if curBuild.spec and curBuild.spec.CountAllocNodes then
			local okCnt, _, _, _, _, c1, c2, c3 = pcall(function() return curBuild.spec:CountAllocNodes() end)
			if okCnt then
				ws1Used = tonumber(c1) or 0
				ws2Used = tonumber(c2) or 0
				ws3Used = tonumber(c3) or 0
			end
		end
		local ws2Pop, ws2Tree = computeWeaponSet2Flags(curBuild)
		local wsCount = ctx.getWeaponSetCount(curBuild)
		if wsCount < 3 and not (hasSwapItem or ws2Pop or ws1Used > 0 or ws2Used > 0 or ws3Used > 0) then
			return nil
		end
		local activeWs = curStats.CalculatedWeaponSet
		local origWeaponSet = ctx.getActiveWeaponSet(curBuild)
		local altBySet = {}
		local alternateSets = {}
		local unavailableSets = {}
		for candSet = 1, wsCount do
			if candSet ~= activeWs then
				local okSwap, candStats = pcall(function()
					ctx.setActiveWeaponSet(curBuild, candSet)
					if curBuild.itemsTab.BuildModList then
						curBuild.itemsTab:BuildModList()
					end
					return evalCalculatorBuildStats(diagnose)
				end)
				if diagnose and (not okSwap or not candStats or candStats.CalculatedWeaponSet ~= candSet) then
					unavailableSets[#unavailableSets + 1] = candSet
				elseif okSwap and type(candStats) == "table" then
					altBySet[candSet] = candStats
					if candStats.CalculatedWeaponSet ~= activeWs then
						alternateSets[#alternateSets + 1] = {
							set = candSet,
							stats = candStats,
						}
					end
				end
			end
		end
		ctx.setActiveWeaponSet(curBuild, origWeaponSet)
		if curBuild.itemsTab.BuildModList then
			pcall(function() curBuild.itemsTab:BuildModList() end)
		end
		local targetAltSet = activeWs == 1 and 2 or 1
		if activeWs == 1 and wsCount >= 3 and not hasSet2Item and ws2Used == 0 and (hasSet3Item or ws3Used > 0) then
			targetAltSet = 3
		end
		local primaryAltStats = altBySet[targetAltSet]
		if primaryAltStats == nil and #alternateSets > 0 then
			targetAltSet = alternateSets[1].set
			primaryAltStats = alternateSets[1].stats
		end
		if type(primaryAltStats) == "table" then
			return {
				hasWeaponSwap = true,
				activeSet = activeWs,
				alternateSet = targetAltSet,
				weaponSetCount = wsCount,
				weaponSet1Passives = ws1Used,
				weaponSet2Passives = ws2Used,
				weaponSet3Passives = ws3Used,
				ws2Populated = ws2Pop,
				ws2TreeConfigured = ws2Tree,
				alternateStats = primaryAltStats.CalculatedWeaponSet ~= activeWs and primaryAltStats or nil,
				alternateSets = alternateSets,
				unavailableSets = diagnose and unavailableSets or nil,
			}
		end
		if #unavailableSets > 0 then return {unavailableSets = unavailableSets} end
		return nil
	end

	methods.get_build_summary = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local statsOut = extractStatsTable(nil, params and params.fields, nil, params and params.diagnose)
		local output = ctx.build.calcsTab.mainEnv.player.output
		statsOut.MissingChaosResist = output.MissingChaosResist
		local actor = statsOut.EffectiveDPSSource == "minion" and output.Minion or output
		local hit = actor.MainHand or actor
		local highest = 0
		for _, kind in ipairs({ "Physical", "Fire", "Cold", "Lightning", "Chaos" }) do
			local average = hit[kind .. "HitAverage"]
			if average and average > highest then
				highest = average
				statsOut.MainHitDamageType = kind
			end
		end
		local out = {
			slot = slotName,
			rev = entry.rev,
			patchOverlay = (ctx.getEffectivePatchOverlay and ctx.getEffectivePatchOverlay(ctx.build)) or "off",
			character = extractCharacterInfo(),
			stats = statsOut,
			skills = ctx.extractSkillsInfo(),
			tree = extractTreeInfo(),
			items = extractItemsInfo(params and params.includeItemRaw == true, params and params.diagnose),
			config = extractConfigInfo(),
		}
		if params and params.includeLockedNodes then
			local locked = {}
			for id, node in pairs(ctx.build.spec.nodes) do
				if ctx.lockedReason(ctx.build.spec, node) then locked[#locked + 1] = id end
			end
			out.tree.lockedNodeIds = locked
		end
		if params and params.diagnose then
			out.unparsedModifiers = unparsedBuildModifiers(out.config.unparsedCustomMods)
		end
		if params and params.includeWeaponSwap == true then
			out.weaponSwap = computeWeaponSwapInfo(statsOut, params.diagnose)
		end
		return out
	end

	methods.map_bosses = function()
		local bosses = {}
		for _, area in pairs(data.worldAreas) do
			if area.isMap and area.bossVarieties then
				for _, name in ipairs(area.bossVarieties) do
					bosses[name] = bosses[name] or {}
					table.insert(bosses[name], area.baseName)
				end
			end
		end
		return bosses
	end

	methods.map_monster = function(params)
		ctx.ensureSlot(params.slot, false)
		local env = ctx.build.calcsTab.mainEnv
		local level = env.enemyLevel
		-- PoB stores attack AverageHit per hand. Do not combine distinct dual-wield hits.
		local output = env.player.output
		local main = output.MainHand and output.MainHand.AverageHit
		local off = output.OffHand and output.OffHand.AverageHit
		local average = output.AverageHit
		if main and not off then
			average = main
		elseif off and not main then
			average = off
		end
		local hits = {}
		for _, kind in ipairs({ "Physical", "Fire", "Cold", "Lightning", "Chaos" }) do
			hits[kind:lower()] = env.configPlaceholder["enemy"..kind.."Damage"]
		end
		return {
			level = level,
			life = data.monsterLifeTable[level],
			mapLifeMultiplier = data.mapLevelLifeMult[level],
			averageHit = average,
			hits = hits,
		}
	end

	methods.list_classes = function()
		local tree = ctx.build.spec.tree
		local out = {}
		for cid, c in pairs(tree.classes or {}) do
			if type(cid) == "number" and type(c) == "table" and c.name then
				local ascs = {}
				for aid, a in ipairs(c.classes or {}) do
					ascs[#ascs + 1] = {
						id = aid,
						name = a.name,
						internalId = a.internalId or dkjson.null,
					}
				end
				out[#out + 1] = {
					classId = cid,
					name = c.name,
					ascendancies = ascs,
				}
			end
		end
		table.sort(out, function(a, b) return a.classId < b.classId end)
		return { classes = out }
	end

	methods.set_character = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		ctx.pushUndoSnapshot(entry)
		ctx.applyCharacterOptions(params)
		ctx.finalizeSlotMutation(entry)
		return {
			slot = slotName,
			rev = entry.rev,
			character = extractCharacterInfo(),
			stats = extractStatsTable(),
		}
	end

	methods.set_config = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		ctx.pushUndoSnapshot(entry)
		local questChanges = {}
		if params and type(params.values) == "table" then
			for k, v in pairs(params.values) do
				if isQuestVar(k) then questChanges[k] = v end
				if k == "customMods" then
					local txt = (v == dkjson.null) and "" or tostring(v)
					ctx.setActiveCustomModsText(txt)
				elseif v == dkjson.null then
					build.configTab.input[k] = nil
				else
					build.configTab.input[k] = v
				end
			end
		end
		if params and type(params.resetKeys) == "table" then
			for _, k in ipairs(params.resetKeys) do
				if isQuestVar(k) then questChanges[k] = false end
				build.configTab.input[k] = nil
			end
		end
		if params and params.customMods ~= nil then
			local txt = (params.customMods == dkjson.null) and "" or tostring(params.customMods)
			ctx.setActiveCustomModsText(txt)
		end
		applyQuestInputs(questChanges)
		build.configTab:BuildModList()
		ctx.finalizeSlotMutation(entry)
		return {
			ok = true,
			slot = slotName,
			rev = entry.rev,
			config = extractConfigInfo(),
			stats = extractStatsTable(),
		}
	end

	local function captureDewaterState(build)
		local origInput = copyTable(build.configTab.input)
		local origPlaceholder = copyTable(build.configTab.placeholder)
		local activeConfigSet = build.configTab.configSets and build.configTab.configSets[build.configTab.activeConfigSetId]
		local origCustomModsList = (activeConfigSet and activeConfigSet.customModsList)
			and copyTable(activeConfigSet.customModsList)
			or nil
		local origSlotActive = {}
		for sName, sCtrl in pairs(build.itemsTab.slots or {}) do
			origSlotActive[sName] = sCtrl.active
		end
		local function resetTables()
			local curBuild = ctx.build
			wipeTable(curBuild.configTab.input)
			for k, v in pairs(origInput) do curBuild.configTab.input[k] = v end
			wipeTable(curBuild.configTab.placeholder)
			for k, v in pairs(origPlaceholder) do curBuild.configTab.placeholder[k] = v end
			local curSet = curBuild.configTab.configSets and curBuild.configTab.configSets[curBuild.configTab.activeConfigSetId]
			if curSet then
				curSet.customModsList = origCustomModsList
					and copyTable(origCustomModsList)
					or { { title = "Default", enabled = true, text = "" } }
			end
			for sName, wasActive in pairs(origSlotActive) do
				if curBuild.itemsTab.slots[sName] then
					curBuild.itemsTab.slots[sName].active = wasActive
				end
			end
		end
		local function restore(fullRefresh)
			resetTables()
			ctx.build.configTab:BuildModList()
			if fullRefresh then
				ctx.refreshBuild()
			end
		end
		return {
			origInput = origInput,
			resetTables = resetTables,
			restore = restore,
		}
	end

	local function collectDewaterActions(build, origInput, rawStats, keepSet, enforcePinnacle)
		local actions = {}

		local curBoss = origInput.enemyIsBoss
		if enforcePinnacle and not keepSet["enemyIsBoss"] and curBoss ~= "Pinnacle" and curBoss ~= "Uber" then
			actions[#actions + 1] = {
				id = "config:enemyIsBoss",
				category = "boss_preset",
				key = "enemyIsBoss",
				label = "Enemy Boss Preset -> Pinnacle Boss",
				originalValue = curBoss or "None",
				sustainableValue = "Pinnacle",
				apply = function()
					ctx.build.configTab.input.enemyIsBoss = "Pinnacle"
				end,
			}
		end

		local curResPen = tonumber(origInput.resistancePenalty)
		if (build.characterLevel or 1) >= 65 and not keepSet["resistancePenalty"] and curResPen ~= nil and curResPen > -60 then
			actions[#actions + 1] = {
				id = "config:resistancePenalty",
				category = "resistance_penalty",
				key = "resistancePenalty",
				label = "Endgame Resistance Penalty (-60%)",
				originalValue = curResPen,
				sustainableValue = -60,
				apply = function()
					ctx.build.configTab.input.resistancePenalty = -60
				end,
			}
		end

		local customTxt = ctx.getActiveCustomModsText()
		if customTxt ~= "" and not keepSet["customMods"] then
			actions[#actions + 1] = {
				id = "config:customMods",
				category = "custom_mods",
				key = "customMods",
				label = "Custom Modifiers (" .. customTxt:gsub("\n", "; ") .. ")",
				originalValue = customTxt,
				sustainableValue = "",
				apply = function()
					ctx.setActiveCustomModsText("")
				end,
			}
		end

		-- Detect Reverie-style constant non-unique Life Flask items before evaluating flask/config culprits
		local hasConstantNonUniqueLifeFlaskMod = false
		local hasNonUniqueLifeFlaskEquipped = false
		local hasActiveConstantFlask = false
		local activeSetForFlask = ctx.getActiveWeaponSet(build)
		for _, slotCtrl in ipairs((build.itemsTab and build.itemsTab.orderedSlots) or {}) do
			local sName = tostring(slotCtrl.slotName or "")
			local inactiveWep = ctx.isInactiveWeaponSlot(sName, activeSetForFlask)
			if not inactiveWep and (slotCtrl.selItemId or 0) ~= 0 then
				local it = build.itemsTab.items[slotCtrl.selItemId]
				if it then
					local rawLow = tostring(it.raw or ""):lower()
					local nameLow = tostring(it.title or it.name or ""):lower()
					if rawLow:find("non-unique life flasks apply their effects constantly", 1, true)
						or (tostring(it.rarity or ""):upper() == "UNIQUE" and nameLow:find("reverie", 1, true) and rawLow:find("life flask", 1, true)) then
						hasConstantNonUniqueLifeFlaskMod = true
					end
					if sName:find("^Flask") ~= nil then
						local isNonUniqueLife = tostring(it.rarity or ""):upper() ~= "UNIQUE"
							and ((it.base and it.base.subType == "Life") or tostring(it.baseName or it.name or ""):lower():find("life flask", 1, true) ~= nil)
						if isNonUniqueLife then
							hasNonUniqueLifeFlaskEquipped = true
						end
						if slotCtrl.active and rawLow:find("applies its effect constantly", 1, true) ~= nil then
							hasActiveConstantFlask = true
						end
					end
				end
			end
		end
		local hasReverieConstantLifeFlask = hasConstantNonUniqueLifeFlaskMod and hasNonUniqueLifeFlaskEquipped
		if hasReverieConstantLifeFlask then
			hasActiveConstantFlask = true
		end

		for k, v in pairs(origInput) do
			local skipConstantFlaskCond = (k == "conditionUsingFlask") and hasActiveConstantFlask
			if k ~= "customMods" and not keepSet[k] and not skipConstantFlaskCond and isSuspectConfigEntry(k, v, rawStats) then
				local meta = ctx.configMetaByVar[k]
				actions[#actions + 1] = {
					id = "config:" .. tostring(k),
					category = ENEMY_FAVORABLE_OVERRIDE_VARS[k] and "enemy_override" or ((meta and meta.section) or "config"),
					key = tostring(k),
					label = (meta and meta.label) or tostring(k),
					originalValue = v,
					sustainableValue = dkjson.null,
					apply = function()
						ctx.build.configTab.input[k] = nil
					end,
				}
			end
		end

		if not keepSet["flasks"] or not keepSet["charms"] then
			for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
				local sName = slotCtrl.slotName
				if slotCtrl.active and (slotCtrl.selItemId or 0) ~= 0 and not keepSet[sName] then
					local isFlask = sName:find("^Flask") ~= nil
					local isCharm = sName:find("^Charm") ~= nil
					if (isFlask and not keepSet["flasks"]) or (isCharm and not keepSet["charms"]) then
						local it = build.itemsTab.items[slotCtrl.selItemId]
						local rawIt = tostring((it and it.raw) or ""):lower()
						local isConstantSelfFlask = isFlask and rawIt:find("applies its effect constantly", 1, true) ~= nil
						local isNonUniqueLifeFlask = isFlask and it ~= nil
							and tostring(it.rarity or ""):upper() ~= "UNIQUE"
							and ((it.base and it.base.subType == "Life") or tostring(it.baseName or it.name or ""):lower():find("life flask", 1, true) ~= nil)
						local isConstantFlask = isConstantSelfFlask or (hasConstantNonUniqueLifeFlaskMod and isNonUniqueLifeFlask)
						if not isConstantFlask then
							actions[#actions + 1] = {
								id = "slot:" .. sName,
								category = isFlask and "flask" or "charm",
								key = sName,
								label = sName .. ": " .. tostring((it and it.name) or "Active"),
								originalValue = true,
								sustainableValue = false,
								apply = function()
									ctx.build.itemsTab.slots[sName].active = false
								end,
							}
						end
					end
				end
			end
		end

		return actions, hasReverieConstantLifeFlask
	end

	local function withDewateredBuild(opts, fn)
		local build = ctx.build
		local keepSet = {}
		for _, k in ipairs((opts and opts.keep) or {}) do
			keepSet[tostring(k)] = true
		end
		local enforcePinnacle = (opts == nil or opts.pinnacleBoss ~= false)
		local state = captureDewaterState(build)
		local rawStats = extractStatsTable()
		local ok, res = pcall(function()
			local actions = collectDewaterActions(build, state.origInput, rawStats, keepSet, enforcePinnacle)
			for _, act in ipairs(actions) do
				act.apply()
			end
			ctx.build.configTab:BuildModList()
			return fn()
		end)
		state.restore(false)
		if not ok then
			error(res, 0)
		end
		return res
	end

	methods.audit_build = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local slotEntry = ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local applyDewater = (params and params.apply) == true

		local keepSet = {}
		for _, k in ipairs((params and params.keep) or {}) do
			keepSet[tostring(k)] = true
		end
		local enforcePinnacle = (params == nil or params.pinnacleBoss ~= false)
		local origPacked = applyDewater and ctx.packXml(ctx.saveEngineToXML()) or nil

		local dewaterState = captureDewaterState(build)
		local origInput = dewaterState.origInput
		local resetStateTablesOnly = dewaterState.resetTables
		local restoreOriginalState = dewaterState.restore

		local rawStats = extractStatsTable()
		local configInfo = extractConfigInfo()
		local unparsed = unparsedBuildModifiers(configInfo.unparsedCustomMods)
		local rawEffDps = rawStats.EffectiveDPS
		local rawEhp = rawStats.TotalEHP

		local auditOk, auditResult = pcall(function()
			local actions, hasReverieConstantLifeFlask = collectDewaterActions(
				build, origInput, rawStats, keepSet, enforcePinnacle
			)

			-- buildOutput constructs a second environment for Full DPS. Config and
			-- flask toggles cannot add a skill group to an empty Full DPS selection.
			local hasFullDps = false
			for _, group in ipairs(build.skillsTab.socketGroupList) do
				if group.includeInFullDPS then hasFullDps = true; break end
			end
			local function dewaterStats()
				local calcs = build.calcsTab.calcs
				local env
				if hasFullDps then
					env = calcs.buildOutput(build, "CALCULATOR")
				else
					env = calcs.initEnv(build, "CALCULATOR")
					calcs.perform(env)
				end
				return calculatorStats(env), env
			end

			local culprits = {}
			local sustainableStats, sustainableEnv
			for _, act in ipairs(actions) do
				checkParentAlive()
				resetStateTablesOnly()
				act.apply()
				ctx.build.configTab:BuildModList()
				local stepStats, stepEnv = dewaterStats()
				if #actions == 1 then
					sustainableStats, sustainableEnv = stepStats, stepEnv
				end
				local stepDps = stepStats.EffectiveDPS
				local stepEhp = stepStats.TotalEHP
				local dpsDropPct = rawEffDps > 0 and ((rawEffDps - stepDps) / rawEffDps * 100.0) or 0.0
				local dpsInflationPct = stepDps > 0 and ((rawEffDps - stepDps) / stepDps * 100.0) or (rawEffDps > 0 and 100.0 or 0.0)
				local ehpDropPct = rawEhp > 0 and ((rawEhp - stepEhp) / rawEhp * 100.0) or 0.0
				local ehpInflationPct = stepEhp > 0 and ((rawEhp - stepEhp) / stepEhp * 100.0) or (rawEhp > 0 and 100.0 or 0.0)

				culprits[#culprits + 1] = {
					id = act.id,
					category = act.category,
					key = act.key,
					label = act.label,
					originalValue = act.originalValue,
					sustainableValue = act.sustainableValue,
					dpsWithout = stepDps,
					ehpWithout = stepEhp,
					dpsDropPct = dpsDropPct,
					dpsInflationPct = dpsInflationPct,
					ehpDropPct = ehpDropPct,
					ehpInflationPct = ehpInflationPct,
				}
			end

			table.sort(culprits, function(a, b)
				local ma = math.max(math.abs(a.dpsInflationPct), math.abs(a.ehpInflationPct))
				local mb = math.max(math.abs(b.dpsInflationPct), math.abs(b.ehpInflationPct))
				if ma == mb then return a.id < b.id end
				return ma > mb
			end)

			-- Apply ALL dewatering actions together for true sustainable Pinnacle Boss stats
			checkParentAlive()
			resetStateTablesOnly()
			for _, act in ipairs(actions) do
				act.apply()
			end
			ctx.build.configTab:BuildModList()
			if applyDewater then
				ctx.refreshBuild()
				sustainableStats = extractStatsTable()
				sustainableEnv = nil
			elseif not sustainableStats then
				sustainableStats, sustainableEnv = dewaterStats()
			end

			-- Evaluate alternate Weapon Set (Weapon Swap safety check) when swap weapons or passives exist
			local curBuild = ctx.build
			local weaponSwap = computeWeaponSwapInfo(sustainableStats)

			local comboDiagnostics = {
				verglasActive = false,
				maxIceCrystalLife = 0,
				iceCrystalSkill = dkjson.null,
				verglasExtraColdPct = 0,
				mirrorOfRefractionActive = false,
				higherDpsGroups = {},
			}
			local groups = curBuild.skillsTab.socketGroupList
			local origMainSG = curBuild.mainSocketGroup
			local input = curBuild.calcsTab.input
			local origCalcsSG = input.skill_number
			local mainGroup = groups[origMainSG]
			pcall(function()
				if mainGroup and mainGroup.gemList then
					for _, g in ipairs(mainGroup.gemList) do
						if g.enabled and (g.skillId == "SupportVerglasPlayer" or g.nameSpec == "Verglas") then
							comboDiagnostics.verglasActive = true
						end
					end
				end
				for gIdx, sg in ipairs(groups) do
					if sg.enabled and sg.gemList and #sg.gemList > 0 then
						local hasMirror, hasIceCrystal, activeGem = false, false, nil
						for _, g in ipairs(sg.gemList) do
							if g.enabled then
								if g.skillId == "MirrorOfRefractionPlayer" or g.nameSpec == "Mirror of Refraction" then
									hasMirror = true
								end
								local sk = g.skillId and data.skills and data.skills[g.skillId]
								if sk and not sk.support then
									if not activeGem and not (sk.skillTypes and (sk.skillTypes[SkillType.Meta] or sk.skillTypes[SkillType.SummonTotem])) then
										activeGem = { gem = g, skill = sk }
									end
									if sk.skillTypes and sk.skillTypes[SkillType.IceCrystal] then
										hasIceCrystal = true
									end
								end
							end
						end
						if hasMirror then
							comboDiagnostics.mirrorOfRefractionActive = true
						end
						local isNonDamageBuff = activeGem and activeGem.skill.skillTypes and (
							activeGem.skill.skillTypes[SkillType.Aura]
							or activeGem.skill.skillTypes[SkillType.Herald]
							or activeGem.skill.skillTypes[SkillType.Buff]
							or activeGem.skill.skillTypes[SkillType.Hex]
							or activeGem.skill.skillTypes[SkillType.Mark]
							or activeGem.skill.skillTypes[SkillType.Warcry]
						)
						local isDefaultAttack = (sg.source == "Default Attack" or sg.source == "Thorns")
						if gIdx ~= origMainSG and not isDefaultAttack and (hasIceCrystal or (activeGem and not isNonDamageBuff)) then
							curBuild.mainSocketGroup = gIdx
							input.skill_number = gIdx
							local gStats = evalCalculatorBuildStats()
							local icl = safeNum(gStats.IceCrystalLife, 0)
							if icl > comboDiagnostics.maxIceCrystalLife then
								comboDiagnostics.maxIceCrystalLife = icl
								comboDiagnostics.iceCrystalSkill = tostring(gStats.CalculatedSkillName or (activeGem and activeGem.gem.nameSpec) or "Frost Wall")
							end
							local gDps = safeNum(gStats.EffectiveDPS, 0)
							local baseSustDps = safeNum(sustainableStats.EffectiveDPS, 0)
							if gDps >= 20000 and gDps > math.max(baseSustDps * 2.5, baseSustDps + 25000) then
								comboDiagnostics.higherDpsGroups[#comboDiagnostics.higherDpsGroups + 1] = {
									groupIndex = gIdx,
									skillName = tostring(gStats.CalculatedSkillName or (activeGem and activeGem.gem.nameSpec) or ("Group #" .. tostring(gIdx))),
									sustainableDps = gDps,
								}
							end
						end
					end
				end
				if comboDiagnostics.verglasActive and comboDiagnostics.maxIceCrystalLife > 0 then
					comboDiagnostics.verglasExtraColdPct = math.floor(comboDiagnostics.maxIceCrystalLife / 2000)
				end
				table.sort(comboDiagnostics.higherDpsGroups, function(a, b)
					return a.sustainableDps > b.sustainableDps
				end)
			end)

			curBuild.mainSocketGroup = origMainSG
			input.skill_number = origCalcsSG

			local partGem, originalStatSet
			local activeSkillTelemetry = nil
			local buffProvenance = {}
			pcall(function()
				local env = sustainableEnv or curBuild.calcsTab.calcs.buildOutput(curBuild, "CALCULATOR")
				local out = env and env.player and env.player.output or {}
				local ms = env and env.player and env.player.mainSkill or nil
				local ge = ms and ms.activeEffect and ms.activeEffect.grantedEffect or nil
				local parts = {}
				if ge and type(ge.statSets) == "table" and #ge.statSets >= 1 and mainGroup then
					-- CALCULATOR selects a stat set on the source gem. The group's
					-- active skill index selects a different granted effect entirely.
					partGem = ms.activeEffect.srcInstance
					originalStatSet = partGem.statSet
					partGem.statSet = copyTable(originalStatSet or {}, false)
					for pIdx, sSet in ipairs(ge.statSets) do
						partGem.statSet[ge.id] = pIdx
						local pEnv = curBuild.calcsTab.calcs.buildOutput(curBuild, "CALCULATOR")
						local pOut = pEnv and pEnv.player and pEnv.player.output or {}
						parts[#parts + 1] = {
							partIndex = pIdx,
							label = tostring(sSet.label or ge.name or ("Part " .. tostring(pIdx))),
							combinedDps = safeNum(pOut.CombinedDPS, safeNum(pOut.TotalDPS, 0)),
							averageDamage = safeNum(pOut.AverageDamage, 0),
							speed = safeNum(pOut.Speed, 0),
							hitChance = safeNum(pOut.HitChance, 100),
						}
					end
				end
				local trigBy = ms and ms.triggeredBy and ms.triggeredBy.grantedEffect and ms.triggeredBy.grantedEffect.name or dkjson.null
				activeSkillTelemetry = {
					skillName = tostring((ge and ge.name) or sustainableStats.CalculatedSkillName or ""),
					totemLimit = math.floor(safeNum(out.ActiveTotemLimit, 0)),
					triggeredBy = trigBy,
					triggerRateCap = safeNum(out.TriggerRateCap, 0),
					skillTriggerRate = safeNum(out.SkillTriggerRate, 0),
					parts = parts,
				}

				local function addProv(bucket, label)
					buffProvenance[bucket] = buffProvenance[bucket] or {}
					for _, ex in ipairs(buffProvenance[bucket]) do
						if ex == label then return end
					end
					table.insert(buffProvenance[bucket], label)
				end
				if env and env.modDB then
					for _, m in ipairs(env.modDB.mods["Condition:CanGainRage"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:CanGainRage"))
					end
					for _, m in ipairs(env.modDB.mods["RageRegen"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:RageRegen"))
					end
					for _, m in ipairs(env.modDB.mods["RageOnHit"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:RageOnHit"))
					end
					for _, m in ipairs(env.modDB.mods["MinimumRage"] or {}) do
						addProv("Rage", tostring(m.source or "ModDB:MinimumRage"))
					end
					for _, m in ipairs(env.modDB.mods["PowerChargeOnCrit"] or {}) do
						addProv("PowerCharges", tostring(m.source or "ModDB:PowerChargeOnCrit"))
					end
				end
				for gIdx, sg in ipairs(groups) do
					if sg.enabled ~= false and sg.gemList then
						local sSlot = tostring(sg.slot or "")
						local setLbl = "Both"
						if build.skillsTab and type(build.skillsTab.GetSocketGroupWeaponSetLabel) == "function" then
							local okLbl, lbl = pcall(build.skillsTab.GetSocketGroupWeaponSetLabel, build.skillsTab, sg)
							if okLbl and type(lbl) == "string" and lbl ~= "" then
								setLbl = lbl
							end
						elseif sSlot == "Weapon 1 Set 3" or sSlot == "Weapon 2 Set 3" or (sg.set1 == false and sg.set2 == false and sg.set3 == true) then
							setLbl = "Set 3"
						elseif sSlot == "Weapon 1 Swap" or sSlot == "Weapon 2 Swap" or (sg.set1 == false and sg.set2 ~= false) then
							setLbl = "Set 2"
						elseif sSlot == "Weapon 1" or sSlot == "Weapon 2" or (sg.set2 == false and sg.set1 ~= false) then
							setLbl = "Set 1"
						end
						for _, g in ipairs(sg.gemList) do
							if g.enabled ~= false and g.nameSpec then
								local nm = tostring(g.nameSpec)
								local tag = nm .. " (Group #" .. tostring(gIdx) .. ", " .. setLbl .. ")"
								if nm == "Malice" or nm == "Eye of Winter" or nm == "Effigy of Cruelty" then
									addProv("CriticalWeakness", tag)
								elseif nm == "Combat Frenzy" or nm == "Sniper's Mark" then
									addProv("FrenzyCharges", tag)
								elseif nm == "Profane Ritual" or nm == "Lingering Illusion" then
									addProv("PowerCharges", tag)
								elseif nm:find("^Font of Rage") or nm:find("^Rage") or nm == "Eternal Rage" or nm == "Berserk" then
									addProv("Rage", tag)
								elseif nm == "Frost Bomb" or nm == "Conductivity" or nm == "Hypothermia" or nm == "Flammability" then
									addProv("Exposure", tag)
								end
							end
						end
					end
				end
			end)

			if partGem then
				partGem.statSet = originalStatSet
			end

			local hasHeadhunter = false
			pcall(function()
				local beltSlot = curBuild.itemsTab and curBuild.itemsTab.slots and curBuild.itemsTab.slots["Belt"]
				local beltItem = beltSlot and (beltSlot.selItemId or 0) ~= 0 and curBuild.itemsTab.items[beltSlot.selItemId]
				if beltItem and tostring(beltItem.title or beltItem.name or ""):lower():find("headhunter", 1, true) then
					hasHeadhunter = true
				end
			end)

			return {
				sustainableStats = sustainableStats,
				boss = curBuild.configTab.input.enemyIsBoss or "None",
				weaponSwap = weaponSwap,
				comboDiagnostics = comboDiagnostics,
				activeSkillTelemetry = activeSkillTelemetry,
				buffProvenance = buffProvenance,
				hasHeadhunter = hasHeadhunter,
				hasReverieConstantLifeFlask = hasReverieConstantLifeFlask,
				culprits = culprits,
				checkedLevers = #actions,
			}
		end)

		if not auditOk then
			restoreOriginalState(false)
			collectgarbage("collect")
			error("audit_build failed: " .. tostring(auditResult), 0)
		end

		local restoredVerified = true
		if applyDewater then
			if origPacked then
				table.insert(slotEntry.undoStack, origPacked)
				if #slotEntry.undoStack > ctx.MAX_HISTORY then
					table.remove(slotEntry.undoStack, 1)
				end
				slotEntry.redoStack = {}
			end
			slotEntry.rev = (slotEntry.rev or 1) + 1
			ctx.setSlotXml(slotEntry, ctx.saveEngineToXML())
		else
			restoreOriginalState(false)
			local restoredStats = extractStatsTable()
			restoredVerified = (math.abs(restoredStats.EffectiveDPS - rawStats.EffectiveDPS) < 1e-3)
				and (math.abs(restoredStats.TotalEHP - rawStats.TotalEHP) < 1e-3)
		end
		collectgarbage("collect")

		local sustDps = auditResult.sustainableStats.EffectiveDPS
		local sustEhp = auditResult.sustainableStats.TotalEHP
		local totalDpsInflationPct = sustDps > 0 and ((rawEffDps - sustDps) / sustDps * 100.0) or 0.0
		local totalEhpInflationPct = sustEhp > 0 and ((rawEhp - sustEhp) / sustEhp * 100.0) or 0.0

		local unselectedQuestRewards = configInfo.unselectedQuestRewards

		return {
			slot = slotName,
			applied = applyDewater,
			patchOverlay = (ctx.getEffectivePatchOverlay and ctx.getEffectivePatchOverlay(ctx.build)) or "off",
			character = extractCharacterInfo(),
			skills = ctx.extractSkillsInfo(),
			tree = extractTreeInfo(),
			items = extractItemsInfo(true),
			config = configInfo,
			unselectedQuestRewards = unselectedQuestRewards,
			rawStats = rawStats,
			configuredBoss = origInput.enemyIsBoss or "None",
			auditedBoss = auditResult.boss,
			sustainableStats = auditResult.sustainableStats,
			weaponSwap = auditResult.weaponSwap,
			comboDiagnostics = auditResult.comboDiagnostics,
			activeSkillTelemetry = auditResult.activeSkillTelemetry,
			buffProvenance = auditResult.buffProvenance,
			hasHeadhunter = auditResult.hasHeadhunter,
			hasReverieConstantLifeFlask = auditResult.hasReverieConstantLifeFlask,
			totalDpsInflationPct = totalDpsInflationPct,
			totalEhpInflationPct = totalEhpInflationPct,
			checkedLevers = auditResult.checkedLevers,
			unparsedModifiers = unparsed,
			culprits = auditResult.culprits,
			restoredVerified = restoredVerified,
		}
	end

	ctx.CORE_STAT_KEYS = CORE_STAT_KEYS
	ctx.extractStatsTable = extractStatsTable
	ctx.extractCharacterInfo = extractCharacterInfo
	ctx.extractTreeInfo = extractTreeInfo
	ctx.extractItemsInfo = extractItemsInfo
	ctx.extractQuestRewardsInfo = extractQuestRewardsInfo
	ctx.extractConfigInfo = extractConfigInfo
	ctx.unparsedBuildModifiers = unparsedBuildModifiers
	ctx.evalCalculatorBuildStats = evalCalculatorBuildStats
	ctx.withDewateredBuild = withDewateredBuild
end
