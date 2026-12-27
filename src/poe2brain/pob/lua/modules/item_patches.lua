-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/item_patches.lua
-- PoB2 class patches (Item:ParseRaw rune/skill cleanup,
-- Item:BuildModList zero-Spirit item-granted skill hook), Chakra rune normalization,
-- build import/export (XML, share codes, GGG .build / character JSON), and equip/unequip.

return function(ctx)
	local common = ctx.common
	local data = ctx.data
	local dkjson = ctx.dkjson
	local methods = ctx.methods

	-- Headless planner files may list a future charm before the belt or
	-- weapon set granting its slot. Preserve the item but never apply its buff.
	function common.classes.ItemsTab:ReconcileCharmSlots(limit)
		self.activeItemSet.charmLimit = limit
		local changed = false
		for i = limit + 1, 6 do
			local slot = self.slots["Charm " .. i]
			if slot and slot.active then
				slot.active = false
				self.activeItemSet[slot.slotName].active = false
				slot.controls.activate.state = false
				changed = true
			end
		end
		return changed
	end

	-- Some character exporters count granted skill gems alongside socketed augments.
	-- One unknown rune makes PoB infer rune effects from the already-scaled item text.
	do
		local parseRaw = common.classes.Item.ParseRaw
		function common.classes.Item:ParseRaw(raw, rarity, highQuality, ...)
			local skillCount = 0
			local hasUnknownAugment = false
			raw = raw:gsub("\n[ \t]*Rune:[ \t]*([^\r\n]+)", function(value)
				local name = value:match("^(.-)%s*$")
				if name ~= "None" and not data.itemMods.Runes[name] then
					if data.gemForBaseName[name:lower()] then
						skillCount = skillCount + 1
						return ""
					end
					hasUnknownAugment = true
				end
			end)
			if skillCount > 0 then
				raw = raw:gsub("\n[ \t]*Sockets:[ \t]*([SJ \t]+)", function(sockets)
					local kept = {}
					for socket in sockets:gmatch("[SJ]") do
						if socket == "S" and skillCount > 0 then
							skillCount = skillCount - 1
						else
							kept[#kept + 1] = socket
						end
					end
					return #kept > 0 and "\nSockets: " .. table.concat(kept, " ") or ""
				end)
			end
			parseRaw(self, raw, rarity, highQuality, ...)
			if hasUnknownAugment then
				-- PoB and the game serialize rune lines with their socket effect already applied.
				for _, line in ipairs(self.runeModLines) do
					line.socketedRuneEffectAlreadyApplied = true
				end
				self:BuildModList()
			end
		end
	end

	-- Item-granted non-fromItem persistent skills (e.g. Sands of Silk Blink, Coming Calamity Heralds,
	-- Cospri's Will Withering Presence, Lament/Portent/Absent Amulets) carry zero base Spirit reservation
	-- in PoE2 while still honoring linked support ExtraSpirit modifiers.
	do
		local buildModList = common.classes.Item.BuildModList
		function common.classes.Item:BuildModList(...)
			buildModList(self, ...)
			for _, granted in ipairs(self.grantedSkills or {}) do
				if granted.noReservation == nil and granted.skillId then
					local ge = data.skills[granted.skillId]
					if ge and not ge.fromItem then
						granted.noReservation = true
					end
				end
			end
		end
	end

	-- Self-retiring PassiveSpecClass:CountAllocNodes fix:
	-- Upstream PoB2 counts allocMode 1|2|3 outside the ClassStart/AscendClassStart/isFreeAllocate
	-- and non-ascendancy guard, inflating Weapon Set budgets on Master at Arms free Weapon Mastery
	-- nodes and distorting net passive totals. Retires automatically once upstream fixes CountAllocNodes.
	do
		local specCls = common and common.classes and common.classes.PassiveSpec
		if specCls and type(specCls.CountAllocNodes) == "function" then
			local probe = {
				allocNodes = {
					[1] = { type = "Notable", isFreeAllocate = true, allocMode = 1 },
					[2] = { type = "Notable", ascendancyName = "Master at Arms", allocMode = 2 },
					[3] = { type = "ClassStart", allocMode = 3 },
				},
				tree = {},
			}
			local okProbe, _, _, _, _, pWs1, pWs2, pWs3 = pcall(specCls.CountAllocNodes, probe)
			if okProbe and ((tonumber(pWs1) or 0) > 0 or (tonumber(pWs2) or 0) > 0 or (tonumber(pWs3) or 0) > 0) then
				function specCls:CountAllocNodes()
					local used, ascUsed, secondaryAscUsed, sockets = 0, 0, 0, 0
					local weaponSet1Used, weaponSet2Used, weaponSet3Used = 0, 0, 0
					local secMap = self.tree and self.tree.secondaryAscendNameMap
					for _, node in pairs(self.allocNodes or {}) do
						if node.type ~= "ClassStart" and node.type ~= "AscendClassStart" and not node.isFreeAllocate then
							if node.ascendancyName then
								if not node.isMultipleChoiceOption then
									if secMap and secMap[node.ascendancyName] then
										secondaryAscUsed = secondaryAscUsed + 1
									else
										ascUsed = ascUsed + 1
									end
								end
							else
								used = used + 1
								if node.allocMode == 1 then
									weaponSet1Used = weaponSet1Used + 1
								elseif node.allocMode == 2 then
									weaponSet2Used = weaponSet2Used + 1
								elseif node.allocMode == 3 then
									weaponSet3Used = weaponSet3Used + 1
								end
							end
							if node.type == "Socket" then
								sockets = sockets + 1
							end
						end
					end
					return used, ascUsed, secondaryAscUsed, sockets, weaponSet1Used, weaponSet2Used, weaponSet3Used
				end
			end
		end
	end

	-- Some character exporters retain the rune item IDs but omit the Chakra coordinates.
	-- Recover native RuneSlots when every legal placement gives the same modifiers; otherwise
	-- preserve the character import and surface the unplaced Chakra runes for confirmation.
	local function restoreChakraRunes(itemSet, items, runeItems, itemsTab)
		local runes, occupied = {}, {}
		for index = #itemSet, 1, -1 do
			local node = itemSet[index]
			local attr = node.attrib
			if node.elem == "Slot" and attr.name == "Chakra" and attr.itemId ~= "0" then
				local item = items[attr.itemId]
				local runeName
				if item and item[1] then
					for line in item[1]:gmatch("[^\r\n]+") do
						local name = line:match("^%s*(.-)%s*$")
						if data.itemMods.Runes[name] then runeName = name break end
					end
				end
				table.insert(runes, 1, runeName or ("Chakra item #" .. tostring(attr.itemId)))
				if item then runeItems[item] = true end
				table.remove(itemSet, index)
			elseif node.elem == "RuneSlot" and itemsTab.runeSlots[attr.slotName] then
				occupied[attr.slotName] = (attr.runeName or "None") ~= "None"
			end
		end
		if #runes == 0 then return false, nil end

		for _, name in ipairs(runes) do
			if not data.itemMods.Runes[name] then
				return true, runes
			end
			if ((ctx.useSocketBoundTattoos10 and ctx.useSocketBoundTattoos10())
				or (ctx.isPatch10OverlayActive and ctx.isPatch10OverlayActive(ctx.build)))
				and ctx.is10SocketBoundRune and ctx.is10SocketBoundRune(name) then
				return true, runes
			end
		end

		local assignment, effects = {}, {}
		local solution, signature, ambiguous = nil, nil, false
		local function place(index)
			if ambiguous then return end
			if index > #runes then
				local sorted = { unpack(effects) }
				table.sort(sorted)
				local key = table.concat(sorted, "\n")
				if signature and signature ~= key then
					ambiguous = true
					return
				end
				if not solution then solution, signature = { unpack(assignment) }, key end
				return
			end
			local triedGroup = {}
			for _, slotName in ipairs(itemsTab.runeSlotOrder) do
				local slotGroup = slotName:gsub(" #%d+$", "")
				if not occupied[slotName] and not triedGroup[slotGroup] then
					for _, rune in ipairs(itemsTab.runeSlots[slotName].list) do
						if rune.name == runes[index] then
							triedGroup[slotGroup] = true
							assignment[index], effects[index] = slotName, rune.name .. ":" .. rune.slot
							occupied[slotName] = true
							place(index + 1)
							occupied[slotName] = nil
							if ambiguous then return end
						end
					end
				end
			end
		end
		place(1)
		if ambiguous or not solution then
			return true, runes
		end
		for index, name in ipairs(runes) do
			table.insert(itemSet, { elem = "RuneSlot", attrib = { slotName = solution[index], runeName = name } })
		end
		return true, nil
	end

	local function normalizeCharacterRunes(document)
		local changed = false
		local unplaced = {}
		for _, section in ipairs(document[1]) do
			if section.elem == "Items" then
				local items, runeItems = {}, {}
				for _, node in ipairs(section) do
					if node.elem == "Item" then items[node.attrib.id] = node end
				end
				for _, node in ipairs(section) do
					if node.elem == "ItemSet" then
						local didChange, skipped = restoreChakraRunes(node, items, runeItems, ctx.build.itemsTab)
						if didChange then changed = true end
						if skipped then
							for _, r in ipairs(skipped) do unplaced[#unplaced + 1] = r end
						end
					end
				end
				for index = #section, 1, -1 do
					if runeItems[section[index]] then table.remove(section, index) end
				end
			end
		end
		return changed, (#unplaced > 0 and unplaced or nil)
	end

	local function parsePlannerEquipment(doc)
		local build = ctx.build
		local slotMap = {}
		for slotName, mapping in pairs(build.data.buildFileInventorySlotMap) do
			local key = mapping.id .. ":" .. (mapping.slot_x or 0) .. ":" .. (mapping.slot_y or 0)
			slotMap[key] = slotName
		end
		local gear, occupied, unresolved = {}, {}, {}
		for _, field in ipairs({ "inventory_slots", "items" }) do
			local hints = doc[field] or {}
			if type(hints) ~= "table" or (#hints == 0 and next(hints)) then
				error("Expected an array of equipment slots in .build field " .. field, 0)
			end
			for index, hint in ipairs(hints) do
				local id = hint.inventory_id or (field .. "[" .. index .. "]")
				local key = id .. ":" .. (hint.slot_x or 0) .. ":" .. (hint.slot_y or 0)
				local slotName = slotMap[key]
				local text = ctx.reconstructItemRawFromBuildNote(hint.additional_text)
				local item = text and new("Item"):Item(text)
				if not (slotName and build.itemsTab.slots[slotName] and item and item.base) or occupied[slotName] then
					table.insert(unresolved, id)
				else
					occupied[slotName] = true
					table.insert(gear, { slot = slotName, item = item, note = hint.additional_text })
				end
			end
		end
		return gear, unresolved
	end

	-- PoB2 #2833 moved some effects (e.g. Path Seeker) to allocatable children.
	-- An old effect ID is valid only on a choice linked to its saved parent.
	function ctx.choiceFromOverride(parent, effectId, allocated)
		local selected
		for _, option in ipairs(parent.linked) do
			if option.isMultipleChoiceOption then
				if option.id == effectId then
					selected = option
				elseif allocated[option.id] then
					error("Conflicting choices for " .. parent.dn, 0)
				end
			end
		end
		if not selected then
			error("Invalid choice " .. tostring(effectId) .. " for " .. parent.dn, 0)
		end
		return selected
	end

	local function loadPlannerBuild(doc, params, slotName, gear)
		ctx.resetEngineToNewBuild(doc.name or slotName)
		local build = ctx.build

		if params.className then
			ctx.applyCharacterOptions({ className = params.className })
		end
		if doc.ascendancy and doc.ascendancy ~= "" then
			pcall(ctx.applyCharacterOptions, { ascendancy = doc.ascendancy })
		end
		if params.level then
			ctx.applyCharacterOptions({ level = params.level, name = doc.name })
		elseif doc.name and doc.name ~= "" then
			build.buildName = tostring(doc.name)
		end

		local importedPassives = 0
		if type(doc.passives) == "table" then
			local stringMap = ctx.buildStringIdMap(build.spec)
			local docVariantByKey = {}
			local rawOverrides = doc.variant_overrides or doc.variantOverrides
			if type(rawOverrides) == "table" then
				if #rawOverrides > 0 then
					for _, ov in ipairs(rawOverrides) do
						if type(ov) == "table" then
							local k = ov.nodeId or ov.node_id or ov.id
							local e = tonumber(ov.effectId or ov.effect_id or ov.variant_effect_id or ov.effect)
							if k ~= nil and e then
								docVariantByKey[k] = e
								docVariantByKey[tostring(k)] = e
								docVariantByKey[tostring(k):lower()] = e
							end
						end
					end
				else
					for k, v in pairs(rawOverrides) do
						local e = tonumber(v)
						if e then
							docVariantByKey[k] = e
							docVariantByKey[tostring(k)] = e
							docVariantByKey[tostring(k):lower()] = e
						end
					end
				end
			end
			local choices = {}
			for _, p in ipairs(doc.passives) do
				local sid = type(p) == "string" and p or (type(p) == "table" and (p.id or p.node_id or p.nodeId))
				local wset = type(p) == "table" and tonumber(p.weapon_set) or nil
				local variantEffectId = type(p) == "table" and tonumber(
					p.variant_effect_id or p.effect_id or p.effectId or p.variantEffectId or p.effect
				) or nil
				local nodeId = nil
				if sid ~= nil then
					nodeId = stringMap[sid] or stringMap[tostring(sid):lower()]
					if not nodeId then
						local numId = tonumber(sid)
						if numId and build.spec.nodes[numId] then
							nodeId = numId
						end
					end
				end
				if nodeId and build.spec.nodes[nodeId] then
					local node = build.spec.nodes[nodeId]
					if variantEffectId == nil then
						variantEffectId = docVariantByKey[nodeId]
							or docVariantByKey[tostring(nodeId)]
							or (sid and (docVariantByKey[sid] or docVariantByKey[tostring(sid):lower()]))
					end
					if node.isOnlyWeaponSet and not (wset and wset >= 1 and wset <= 3) then
						error("Passive " .. nodeId .. " requires a weapon set", 0)
					end
					if node.isMultipleChoice and variantEffectId then
						choices[node] = variantEffectId
					elseif node.isMultipleChoiceVariant and type(build.spec.SwitchVariantNode) == "function" then
						local effId = variantEffectId or (node.options and node.options[1] and node.options[1].effectId)
						if effId then
							build.spec:SwitchVariantNode(nodeId, effId)
							node = build.spec.nodes[nodeId]
						end
					end
					node.alloc = true
					if wset and wset > 0 then
						node.allocMode = wset
					end
					build.spec.allocNodes[nodeId] = node
					importedPassives = importedPassives + 1
				end
			end
			for parent, effectId in pairs(choices) do
				local option = ctx.choiceFromOverride(parent, effectId, build.spec.allocNodes)
				option.alloc = true
				build.spec.allocNodes[option.id] = option
			end
			build.spec:BuildAllDependsAndPaths()
		end

		local importedSkills = 0
		local unresolvedSkills = {}
		if type(doc.skills) == "table" then
			-- Use the active skill set's own list and PoB's gem defaults (notably
			-- enableGlobal1). SaveDB and the planner exporter read that same list.
			local tab = build.skillsTab
			wipeTable(tab.socketGroupList)
			local function plannerGem(gem, text, support)
				local level, quality = ctx.parseAdditionalTextLevelQuality(text, support)
				return { elem = "Gem", attrib = {
					nameSpec = gem.name, gemId = gem.gameId, variantId = gem.variantId,
					level = tostring(level), quality = tostring(quality),
				} }
			end
			for _, sk in ipairs(doc.skills) do
				local activeId = type(sk) == "table" and (sk.id or sk.skill) or nil
				local active = activeId and ctx.findGemDataByIdentifier(activeId)
				if active then
					local skillAttrib = {
						label = active.name,
						enabled = "true",
						includeInFullDPS = tostring(importedSkills == 0),
					}
					if type(ctx.parseAdditionalTextWeaponSets) == "function" then
						local s1, s2, s3 = ctx.parseAdditionalTextWeaponSets(
							sk.additional_text, sk.weapon_set
						)
						if s1 ~= nil or s2 ~= nil or s3 ~= nil then
							skillAttrib.set1 = tostring(s1 == true)
							skillAttrib.set2 = tostring(s2 == true)
							if s3 ~= nil then
								skillAttrib.set3 = tostring(s3 == true)
							end
						end
					end
					local group = {
						elem = "Skill", attrib = skillAttrib,
						plannerGem(active, sk.additional_text, false),
					}
					for _, sup in ipairs(sk.support_skills or sk.supports or {}) do
						local supId = type(sup) == "string" and sup or (type(sup) == "table" and (sup.id or sup.skill))
						local support = supId and ctx.findGemDataByIdentifier(supId, true)
						if support then
							local text = type(sup) == "table" and sup.additional_text or nil
							group[#group + 1] = plannerGem(support, text, true)
						elseif supId and tostring(supId) ~= "" then
							unresolvedSkills[#unresolvedSkills + 1] = tostring(supId)
						end
					end
					tab:LoadSkill(group, tab.activeSkillSetId)
					importedSkills = importedSkills + 1
				elseif activeId and tostring(activeId) ~= "" then
					unresolvedSkills[#unresolvedSkills + 1] = tostring(activeId)
				end
			end
			if #build.skillsTab.socketGroupList > 0 then
				build.mainSocketGroup = 1
			end
		end

		for _, entry in ipairs(gear) do
			build.itemsTab.activeItemSet[entry.slot].note = entry.note
			build.itemsTab:AddItem(entry.item, true)
			build.itemsTab.slots[entry.slot]:SetSelItemId(entry.item.id)
		end
		ctx.refreshBuild()
		ctx.bindImportedGrantedSkills()
		build = ctx.build
		for _, entry in ipairs(gear) do
			local tab = build.itemsTab
			if tab.slots[entry.slot].selItemId ~= entry.item.id or not tab:IsItemValidForSlot(entry.item, entry.slot) then
				error("Planner item '" .. entry.item.name .. "' cannot be equipped in " .. entry.slot, 0)
			end
		end
		return importedPassives, importedSkills, unresolvedSkills
	end

	-- ConfigTab rejects valueless inputs before we can report the unknown key.
	-- Keep the name with an empty value only for unsupported flask options.
	local function preserveUnknownFlaskInputs(section)
		local changed = false
		for _, child in ipairs(section) do
			if child.elem == "Config" or child.elem == "ConfigSet" then
				changed = preserveUnknownFlaskInputs(child) or changed
			elseif child.elem == "Input" then
				local a = child.attrib
				if a.name and a.name:lower():find("flask", 1, true) and not ctx.configMetaByVar[a.name]
					and not (a.boolean or a.number or a.string) then
					a.string = ""
					changed = true
				end
			end
		end
		return changed
	end

	methods.load_build_xml = function(params)
		if not params or type(params.xml) ~= "string" or params.xml == "" then
			error("params.xml (non-empty XML string) is required", 0)
		end
		local document, err = common.xml.ParseXML(params.xml)
		if err then
			error("Invalid PoB2 XML: " .. err, 0)
		end
		if not document[1] or document[1].elem ~= "PathOfBuilding2" then
			error("Expected a Path of Exile 2 build with a <PathOfBuilding2> root element.", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local xml = params.xml
		local didNormalize, unplacedChakra = normalizeCharacterRunes(document)
		if preserveUnknownFlaskInputs(document[1]) or didNormalize then
			xml = assert(common.xml.ComposeXML(document[1]))
		end
		return ctx.replaceSlotBuild(slotName, function()
			ctx.loadEngineFromXML(xml, params.name or slotName)
			if unplacedChakra then
				ctx.setPoe2BrainMeta({ unplacedChakraRunes = unplacedChakra })
			end
			if params.skillGroup then
				ctx.selectImportedSkillGroup(params.skillGroup)
			elseif not (ctx.build.savers.Poe2Brain and ctx.build.savers.Poe2Brain.confirmed) then
				ctx.resolveImportedSkillGroup(params.damageSkills)
			end
		end, "Could not load PoB2 build", params.syncTag)
	end

	methods.export_build_xml = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local xml = ctx.build:SaveDB("xml-export")
		return { slot = slotName, xml = xml, xmlBytes = #xml }
	end

	methods.load_build_code = function(params)
		if not params or type(params.code) ~= "string" or params.code == "" then
			error("params.code (PoB2 share code) is required", 0)
		end
		local cleaned = params.code:gsub("%s+", "")
		if cleaned:match("^https?://") then
			error("params.code looks like a URL; fetch the raw share code first and pass the base64url string", 0)
		end
		local stdB64 = ctx.padBase64(cleaned:gsub("%-", "+"):gsub("_", "/"))
		local compressed = ctx.base64.decode(stdB64)
		if not compressed or #compressed == 0 then
			error("Failed to base64-decode PoB2 share code", 0)
		end
		local xmlText, infErr = ctx.realInflate(compressed)
		if not xmlText then
			error("Failed to inflate PoB2 share code into valid XML: " .. tostring(infErr), 0)
		end
		return methods.load_build_xml({
			slot = params.slot,
			xml = xmlText,
			name = params.name,
			skillGroup = params.skillGroup,
			damageSkills = params.damageSkills,
		})
	end

	methods.export_build_code = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local xmlText = ctx.build:SaveDB("code")
		local compressed = ctx.realDeflate(xmlText, false)
		local code = ctx.base64.encode(compressed):gsub("%+", "-"):gsub("/", "_")
		return {
			slot = slotName,
			code = code,
			codeLength = #code,
			xmlBytes = #xmlText,
		}
	end

	local function isDefaultWeaponAttackId(gameId)
		return type(gameId) == "string" and gameId:lower():find("skillgemplayerdefault", 1, true) ~= nil
	end

	local function resolveActiveGemForExport(group)
		if not group or group.enabled == false or not group.gemList or #group.gemList == 0 then
			return nil, nil, 0
		end
		local activeIdx = tonumber(group.mainActiveSkill) or 1
		local activeGem = nil
		if group.displaySkillList then
			local activeSkill = group.displaySkillList[activeIdx]
			activeGem = activeSkill and activeSkill.activeEffect and activeSkill.activeEffect.srcInstance
		else
			local candidates = {}
			for _, gemInstance in ipairs(group.gemList) do
				if gemInstance.enabled ~= false and (gemInstance.gemData or gemInstance.grantedEffect) then
					local geList = (gemInstance.gemData and gemInstance.gemData.grantedEffectList)
						or { gemInstance.grantedEffect }
					for idx, ge in ipairs(geList) do
						if ge and not ge.support and not ge.hideFromSideBar
							and (not ge.hasGlobalEffect or gemInstance["enableGlobal" .. idx]) then
							candidates[#candidates + 1] = gemInstance
						end
					end
				end
			end
			activeGem = candidates[activeIdx]
		end
		if not activeGem then
			return nil, nil, 0
		end
		local activeId = activeGem.gemData and activeGem.gemData.gameId or nil
		if not activeId then
			return activeGem, nil, 0
		end
		local supportCount = 0
		for _, gem in ipairs(group.gemList) do
			if gem ~= activeGem and gem.enabled ~= false
				and gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support
				and gem.gemData.gameId then
				supportCount = supportCount + 1
			end
		end
		return activeGem, activeId, supportCount
	end

	local function computeSkillSlotBudget(spec, itemsTab, itemSet)
		local baseBudget = 9
		local passiveBonus = 0
		local itemBonus = 0
		local hasAugmentedFlesh = false

		if spec and spec.allocNodes then
			for _, node in pairs(spec.allocNodes) do
				if type(node) == "table" then
					local matchedStat = false
					for _, line in ipairs(node.sd or node.stats or {}) do
						local n = type(line) == "string" and line:match("[Gg]rants%s+(%d+)%s+additional%s+[Ss]kill%s+[Ss]lots?")
						if n then
							passiveBonus = passiveBonus + (tonumber(n) or 0)
							matchedStat = true
						end
					end
					local nm = tostring(node.dn or node.name or "")
					if nm:lower() == "augmented flesh" then
						hasAugmentedFlesh = true
					elseif nm:lower() == "integrated efficiency" and not matchedStat then
						-- Gemling Legionnaire Integrated Efficiency allowance (+3 skill slots).
						passiveBonus = passiveBonus + 3
					end
				end
			end
		end

		if itemsTab and itemSet then
			for slotName, slotEntry in pairs(itemSet) do
				if type(slotName) == "string" and type(slotEntry) == "table"
					and slotEntry.selItemId and slotEntry.selItemId ~= 0 then
					local item = itemsTab.items and itemsTab.items[slotEntry.selItemId]
					if type(item) == "table" then
						local matchedItemSlotBonus = false
						local function scanLines(modLines)
							for _, ml in ipairs(modLines or {}) do
								local line = type(ml) == "table" and ml.line or ml
								if type(line) == "string" then
									local n = line:match("[Gg]rants%s+(%d+)%s+additional%s+[Ss]kill%s+[Ss]lots?")
									if n then
										itemBonus = itemBonus + (tonumber(n) or 0)
										matchedItemSlotBonus = true
									elseif not hasAugmentedFlesh and line:lower():find("allocates augmented flesh", 1, true) then
										itemBonus = itemBonus + 2
										hasAugmentedFlesh = true
									end
								end
							end
						end
						scanLines(item.implicitModLines)
						scanLines(item.explicitModLines)
						scanLines(item.enchantModLines)
						scanLines(item.runeModLines)
						if not matchedItemSlotBonus and type(item.raw) == "string" then
							for line in item.raw:gmatch("[^\r\n]+") do
								local n = line:match("[Gg]rants%s+(%d+)%s+additional%s+[Ss]kill%s+[Ss]lots?")
								if n then
									itemBonus = itemBonus + (tonumber(n) or 0)
									matchedItemSlotBonus = true
								elseif not hasAugmentedFlesh and line:lower():find("allocates augmented flesh", 1, true) then
									itemBonus = itemBonus + 2
									hasAugmentedFlesh = true
								end
							end
						end
						if not matchedItemSlotBonus and tostring(item.baseName or ""):lower() == "unset ring" then
							itemBonus = itemBonus + 1
						end
					end
				end
			end
		end

		return baseBudget + passiveBonus + itemBonus, {
			base = baseBudget,
			ascendancyPassives = passiveBonus,
			equippedItems = itemBonus,
		}
	end

	local function buildUsesDualOrTripleWeaponSets(spec, itemSet, exportedGroups)
		local hasDual = false
		local hasSet3 = false
		for _, meta in ipairs(exportedGroups) do
			local grp = meta.group
			local s1 = grp.set1 ~= false
			local s2 = grp.set2 ~= false
			local s3 = grp.set3 ~= false
			if not s1 or not s2 then
				hasDual = true
			end
			if grp.set3 == true and (not s1 or not s2) then
				hasSet3 = true
			end
		end
		if itemSet then
			if tonumber(itemSet.weaponSet) == 3 then
				hasDual = true
				hasSet3 = true
			end
			for _, ws2Slot in ipairs({ "Weapon 1 Set 2", "Weapon 2 Set 2", "Weapon 1 Swap", "Weapon 2 Swap" }) do
				local sl = itemSet[ws2Slot]
				if type(sl) == "table" and sl.selItemId and sl.selItemId ~= 0 then
					hasDual = true
				end
			end
			for _, ws3Slot in ipairs({ "Weapon 1 Set 3", "Weapon 2 Set 3" }) do
				local sl = itemSet[ws3Slot]
				if type(sl) == "table" and sl.selItemId and sl.selItemId ~= 0 then
					hasDual = true
					hasSet3 = true
				end
			end
		end
		if spec and spec.allocNodes then
			for _, node in pairs(spec.allocNodes) do
				local mode = type(node) == "table" and node.allocMode or 0
				if mode == 1 or mode == 2 then
					hasDual = true
				elseif mode == 3 then
					hasDual = true
					hasSet3 = true
				end
			end
		end
		return hasDual, hasSet3
	end

	local function stripWeaponSetAnnotation(text)
		if type(text) ~= "string" or text == "" then
			return ""
		end
		local trimmed = text:match("^%s*(.-)%s*$")
		local low = trimmed:lower()
		-- Standalone weapon-set annotation (e.g., stale author note "Weapon Set I" or "Both")
		if low == "both" or low:match("^weapon%s+sets?%s+[123i/%s,&]+$") then
			return ""
		end
		-- Trailing `| Weapon Set ...` or `| Both` annotation
		local prefix, tail = trimmed:match("^(.-)%s*|%s*([^|]+)%s*$")
		if prefix and tail then
			local tailLow = tail:lower():match("^%s*(.-)%s*$")
			if tailLow == "both" or tailLow:match("^weapon%s+sets?%s+[123i/%s,&]+$") then
				return prefix:match("^%s*(.-)%s*$")
			end
		end
		return trimmed
	end

	local function formatWeaponSetLabel(group, hasDualWeaponSets, hasSet3)
		local s1 = group.set1 ~= false
		local s2 = group.set2 ~= false
		local s3 = hasSet3 and (group.set3 ~= false) or false
		if hasSet3 then
			if s1 and not s2 and not s3 then return "Weapon Set I" end
			if not s1 and s2 and not s3 then return "Weapon Set II" end
			if not s1 and not s2 and s3 then return "Weapon Set III" end
			if s1 and s2 and not s3 then return "Weapon Set I / II" end
			if s1 and not s2 and s3 then return "Weapon Set I / III" end
			if not s1 and s2 and s3 then return "Weapon Set II / III" end
			if s1 and s2 and s3 then return "Both" end
			return nil
		end
		if s1 and not s2 then
			return "Weapon Set I"
		elseif not s1 and s2 then
			return "Weapon Set II"
		elseif s1 and s2 and hasDualWeaponSets then
			return "Both"
		end
		return nil
	end

	methods.export_ggg_build = function(params)
		local slotName = ctx.normalizeSlotName(params, "slot")
		ctx.ensureSlot(slotName, false)
		local build = ctx.build
		local BuildExportPoE2 = ctx.BuildExportPoE2
		local metadata = {
			name = (params and params.name) or build.buildName or "Unnamed Build",
			author = (params and params.author) or "poe2brain",
			description = (params and params.description) or "",
			useGeneratedItemText = (params == nil or params.useGeneratedItemText ~= false),
		}
		local selection = {
			specIndex = build.treeTab.activeSpec,
			skillSetId = build.skillsTab.activeSkillSetId,
			itemSetId = build.itemsTab.activeItemSetId,
		}
		local spec, skillSet, itemSet = BuildExportPoE2.ResolveSelection(build, selection)
		spec = spec or build.spec
		-- Guard against upstream BuildExportPoE2.lua:155 `gem.gemData?.grantedEffect.support`
		-- nil-deref when a legacy/unresolved gem has gem.gemData == nil.
		local savedGemLists = {}
		local origGroups = skillSet and skillSet.socketGroupList
		local strippedDefaults = {}
		local exportedGroupMeta = {}
		if origGroups then
			for gIdx, grp in ipairs(origGroups) do
				if grp.gemList then
					savedGemLists[gIdx] = grp.gemList
					local filtered = {}
					for _, g in ipairs(grp.gemList) do
						if g.gemData and g.gemData.grantedEffect then
							filtered[#filtered + 1] = g
						end
					end
					grp.gemList = filtered
				end
			end
			-- The planner format has no main-group field. Its first skill is the
			-- primary on import, so export in that order without changing the slot.
			local main = build.mainSocketGroup
			local mainGroup = (main and origGroups[main]) or nil
			local ordered = {}
			if mainGroup and main > 1 then
				ordered[1] = mainGroup
				for i, grp in ipairs(origGroups) do
					if i ~= main then
						ordered[#ordered + 1] = grp
					end
				end
			else
				for i, grp in ipairs(origGroups) do
					ordered[i] = grp
				end
			end

			local groupInfos = {}
			local hasNonDefaultSkill = false
			for i, grp in ipairs(ordered) do
				local actGem, actId, supCount = resolveActiveGemForExport(grp)
				local isDef = isDefaultWeaponAttackId(actId)
				groupInfos[i] = {
					group = grp,
					activeGem = actGem,
					activeId = actId,
					supportCount = supCount,
					isDefault = isDef,
				}
				if actId and not isDef then
					hasNonDefaultSkill = true
				end
			end

			local keptGroups = {}
			local seenDefaultIds = {}
			for _, info in ipairs(groupInfos) do
				local grp = info.group
				local actGem = info.activeGem
				local hasNote = actGem and type(actGem.note) == "string" and actGem.note ~= ""
				local isRedundantDefault = info.activeId ~= nil
					and info.isDefault
					and info.supportCount == 0
					and grp ~= mainGroup
					and grp.includeInFullDPS ~= true
					and not hasNote
					and (hasNonDefaultSkill or seenDefaultIds[info.activeId])
				if isRedundantDefault then
					strippedDefaults[#strippedDefaults + 1] = info.activeId
				else
					if info.activeId and info.isDefault then
						seenDefaultIds[info.activeId] = true
					end
					keptGroups[#keptGroups + 1] = grp
					if info.activeId then
						exportedGroupMeta[#exportedGroupMeta + 1] = info
					end
				end
			end
			skillSet.socketGroupList = keptGroups
		end

		local okExp, tbl = pcall(BuildExportPoE2.BuildTable, build, metadata, selection)
		if skillSet and origGroups then
			skillSet.socketGroupList = origGroups
			for gIdx, origList in pairs(savedGemLists) do
				origGroups[gIdx].gemList = origList
			end
		end
		if not okExp then
			error("BuildExportPoE2 threw error: " .. tostring(tbl), 0)
		end

		-- Preserve ALL VariantOverride entries (<Overrides><VariantOverride nodeId="..." effectId="..."/>).
		local variants = {}
		local variantCount = 0
		if spec then
			for nodeId, override in pairs(spec.hashOverrides or {}) do
				if type(override) == "table" and override.variantEffectId then
					local node = (spec.nodes and spec.nodes[nodeId])
						or (spec.tree and spec.tree.nodes and spec.tree.nodes[nodeId])
					local sid = (node and node.stringId) or override.stringId
					if sid and sid ~= "" then
						variants[sid] = tonumber(override.variantEffectId)
					end
				end
			end
			for nodeId, node in pairs(spec.allocNodes or {}) do
				if type(node) == "table" and node.variantEffectId and node.stringId and variants[node.stringId] == nil then
					variants[node.stringId] = tonumber(node.variantEffectId)
				end
			end
		end
		for _, passive in ipairs(tbl.passives or {}) do
			if type(passive) == "table" and variants[passive.id] ~= nil then
				passive.variant_effect_id = variants[passive.id]
				variantCount = variantCount + 1
			end
		end

		-- Annotate Weapon Set I / II / Both labels on exported skill additional_text
		-- when dual/multi weapon sets are used, preserving Level/Quality round-trip.
		local hasDualWeaponSets, hasSet3 = buildUsesDualOrTripleWeaponSets(spec, itemSet, exportedGroupMeta)
		local socketedSkillsUsed = 0
		for i, skillEntry in ipairs(tbl.skills or {}) do
			local meta = exportedGroupMeta[i]
			if meta and meta.group then
				local grp = meta.group
				if (not grp.source or grp.source == "") and not meta.isDefault then
					socketedSkillsUsed = socketedSkillsUsed + 1
				end
				local wsLabel = formatWeaponSetLabel(grp, hasDualWeaponSets, hasSet3)
				if wsLabel then
					local curText = type(skillEntry.additional_text) == "string" and skillEntry.additional_text or ""
					local baseText = stripWeaponSetAnnotation(curText)
					if baseText ~= "" then
						skillEntry.additional_text = baseText .. " | " .. wsLabel
					else
						skillEntry.additional_text = wsLabel
					end
				end
			end
		end

		local skillSlotBudget, budgetBreakdown = computeSkillSlotBudget(spec, build.itemsTab, itemSet)
		local skillSlotOverflow = math.max(0, socketedSkillsUsed - skillSlotBudget)
		local warnings = {}
		if skillSlotOverflow > 0 then
			warnings[#warnings + 1] = string.format(
				"Skill-gem slot overflow: exported %d socketed skills exceeds available skill-gem slot budget of %d (+%d over cap). Prune %d socketed skill(s) or equip an Unset Ring.",
				socketedSkillsUsed,
				skillSlotBudget,
				skillSlotOverflow,
				skillSlotOverflow
			)
		end

		local jsonStr, exportErr = dkjson.encode(tbl, { indent = true })
		if not jsonStr then
			error("BuildExportPoE2 failed: " .. tostring(exportErr), 0)
		end
		return {
			slot = slotName,
			json = jsonStr,
			build = tbl,
			warnings = warnings,
			diagnostics = {
				skillSlotsUsed = socketedSkillsUsed,
				skillSlotBudget = skillSlotBudget,
				skillSlotOverflow = skillSlotOverflow,
				totalExportedSkills = #(tbl.skills or {}),
				strippedDefaultWeaponAttacks = strippedDefaults,
				budgetBreakdown = budgetBreakdown,
				variantOverridesExported = variantCount,
			},
		}
	end

	methods.load_ggg_build = function(params)
		if not params or (not params.json and not params.build) then
			error("params.json (GGG .build JSON string) or params.build (object) is required", 0)
		end
		local doc = params.build
		if type(doc) ~= "table" then
			local decoded, _, decErr = dkjson.decode(tostring(params.json))
			if not decoded or type(decoded) ~= "table" then
				error("Invalid GGG .build JSON: " .. tostring(decErr or "expected JSON object"), 0)
			end
			doc = decoded
		end

		local gear, unresolved = parsePlannerEquipment(doc)
		local slotName = ctx.normalizeSlotName(params, "slot")
		local importedPassives, importedSkills, unresolvedSkills
		local result = ctx.replaceSlotBuild(slotName, function()
			importedPassives, importedSkills, unresolvedSkills = loadPlannerBuild(doc, params, slotName, gear)
			local metaUpdate = {}
			if #unresolved > 0 then
				metaUpdate.unresolvedEquipment = unresolved
			end
			if unresolvedSkills and #unresolvedSkills > 0 then
				metaUpdate.unresolvedSkills = unresolvedSkills
			end
			if next(metaUpdate) ~= nil then
				ctx.setPoe2BrainMeta(metaUpdate)
			end
			if params.skillGroup then ctx.selectImportedSkillGroup(params.skillGroup) end
		end, "Could not load planner build")
		result.importedPassives = importedPassives
		result.importedSkills = importedSkills
		result.importedItems = #gear
		result.unresolvedEquipment = unresolved
		if unresolvedSkills and #unresolvedSkills > 0 then
			result.unresolvedSkills = unresolvedSkills
		end
		return result
	end

	methods.import_ggg_character_json = function(params)
		if type(params) ~= "table" or type(params.characterJson) ~= "string" or params.characterJson == "" then
			error("params.characterJson is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local decoded, _, decErr = dkjson.decode(params.characterJson)
		if type(decoded) ~= "table" then
			error("Invalid GGG character JSON: " .. tostring(decErr or "decode failed"), 0)
		end
		local charData = type(decoded.character) == "table" and decoded.character or decoded
		if type(charData.class) ~= "string" or type(charData.level) ~= "number" then
			error("GGG character JSON is missing its class or level", 0)
		end
		-- GGG omits empty character sections; the native importer iterates those tables.
		charData.jewels = charData.jewels or {}
		charData.equipment = charData.equipment or {}
		charData.skills = charData.skills or {}
		charData.league = charData.league or ""
		charData.passives = charData.passives or { hashes = {}, specialisations = {}, skill_overrides = {}, jewel_data = {} }
		charData.passives.quest_stats = charData.passives.quest_stats or {}
		-- PoB's ImportItem consumes the deprecated numeric frame, including for socketed jewels.
		local frameTypes = { Normal = 0, Magic = 1, Rare = 2, Unique = 3, Relic = 9 }
		local function setItemFrames(items)
			for _, item in ipairs(items) do
				item.frameType = item.frameType or frameTypes[item.frameTypeId] or frameTypes[item.rarity]
				if item.socketedItems then setItemFrames(item.socketedItems) end
			end
		end
		setItemFrames(charData.equipment)
		setItemFrames(charData.jewels)
		local result = ctx.replaceSlotBuild(slotName, function()
			ctx.resetEngineToNewBuild(params.name or charData.name or slotName)
			ctx.build.importTab:ImportPassiveTreeAndJewels(charData)
			-- The API can include both passive hashes and aggregate legacy stats.
			ctx.applyQuestInputs(params.questInputs or {}, true)
			ctx.setPoe2BrainMeta({ preserveQuestRewards = true })
			ctx.build.calcsTab:BuildOutput()
			ctx.build.importTab:ImportItemsAndSkills(charData)
			ctx.refreshBuild()
		end, "Could not import GGG character")
		return result.stats
	end

	-- PoB matches a granted group by source, slot and skill. A new item id
	-- changes only the source when replacing like for like. Reuse the group
	-- before recalculation so its linked supports, settings and position survive.
	function ctx.equipWithGrants(ctrl, item)
		local previous = ctx.build.itemsTab.items[ctrl.selItemId]
		if previous and #item.grantedSkills > 0 then
			for _, group in ipairs(ctx.build.skillsTab.socketGroupList) do
				if group.slot == ctrl.slotName and group.source == previous.modSource then
					for _, grant in ipairs(item.grantedSkills) do
						if group.gemList[1].skillId == grant.skillId then
							group.source, group.sourceItem = grant.source, item
							break
						end
					end
				end
			end
		end
		ctrl:SetSelItemId(item.id)
	end

	methods.equip_item = function(params)
		if not params or type(params.itemText) ~= "string" or params.itemText == "" then
			error("params.itemText is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, true)
		local build = ctx.build
		if ctx.isPatch10OverlayActive and ctx.isPatch10OverlayActive(build) and ctx.ensureOverlayCharmSlots then
			ctx.ensureOverlayCharmSlots(build.itemsTab)
		end
		local item = new("Item"):Item(params.itemText)
		if not item or not item.base then
			error("Unrecognized PoE2 item base or malformed item text", 0)
		end
		local targetSlot = ctx.resolveCompatibleSlot(item, params.targetSlot)
		if build.itemsTab.slots[targetSlot].nodeId and not build.itemsTab:IsItemValidForSlot(item, targetSlot) then
			error("Item '" .. item.baseName .. "' does not fit passive socket '" .. targetSlot .. "'", 0)
		end
		ctx.pushUndoSnapshot(entry)
		local mainSkill = ctx.captureMainSkill()
		build.itemsTab:AddItem(item, true)
		local slots = params.replaceShared and ctx.sharedWeaponSlots(targetSlot) or { targetSlot }
		for _, slot in ipairs(slots) do
			ctx.equipWithGrants(build.itemsTab.slots[slot], item)
		end
		if params.active ~= nil then
			build.itemsTab.slots[targetSlot].active = (params.active == true)
		end
		ctx.refreshBuild()
		local skillReport = ctx.restoreMainSkill(mainSkill)
		ctx.finalizeSlotMutation(entry)
		return {
			grantedSkill = skillReport.grantedSkill or dkjson.null,
			mainSkillLost = skillReport.mainSkillLost or dkjson.null,
			ok = true,
			slot = slotName,
			rev = entry.rev,
			equippedSlot = targetSlot,
			itemId = item.id,
			itemName = item.name,
			baseName = item.baseName,
			rarity = item.rarity,
			stats = ctx.extractStatsTable(),
		}
	end

	methods.unequip_item = function(params)
		if not params or not params.targetSlot then
			error("params.targetSlot is required", 0)
		end
		local slotName = ctx.normalizeSlotName(params, "slot")
		local entry = ctx.ensureSlot(slotName, false)
		local ctrl = ctx.build.itemsTab.slots[params.targetSlot]
		if not ctrl then
			error("Unknown equipment slot '" .. tostring(params.targetSlot) .. "'", 0)
		end
		ctx.pushUndoSnapshot(entry)
		local mainSkill = ctx.captureMainSkill()
		ctrl:SetSelItemId(0)
		ctx.refreshBuild()
		local skillReport = ctx.restoreMainSkill(mainSkill)
		ctx.finalizeSlotMutation(entry)
		return {
			mainSkillLost = skillReport.mainSkillLost or dkjson.null,
			ok = true,
			slot = slotName,
			rev = entry.rev,
			unequippedSlot = params.targetSlot,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.restoreChakraRunes = restoreChakraRunes
	ctx.normalizeCharacterRunes = normalizeCharacterRunes
	ctx.parsePlannerEquipment = parsePlannerEquipment
	ctx.loadPlannerBuild = loadPlannerBuild
end
