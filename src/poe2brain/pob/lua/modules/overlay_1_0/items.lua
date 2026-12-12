-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Item parsing, unique overrides, quality and socket effects.

return function(ctx, catalog, core)
	local common = ctx.common
	local data = ctx.data
	local RENAMED_BASES_1_0_TO_0_5 = catalog.RENAMED_BASES_1_0_TO_0_5
	local RENAMED_RUNES_1_0_TO_0_5 = catalog.RENAMED_RUNES_1_0_TO_0_5
	local normKey = core.normKey
	local recordPendingUnmodeled = core.recordPendingUnmodeled
	local hasNative10Data = core.hasNative10Data
	local isPatch10OverlayActive = core.isPatch10OverlayActive
	local resolveProxyBase10 = core.resolveProxyBase10
	local upstreamHandlesArcaneArcheryWand = core.upstreamHandlesArcaneArcheryWand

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

	return {
		itemHasRune = itemHasRune,
		scaleModByFactor10 = scaleModByFactor10,
	}
end
