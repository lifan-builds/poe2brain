-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Gem aliases, passive specs, XML and GGG character and build files.

return function(ctx, core)
	local common = ctx.common
	local methods = ctx.methods
	local normKey = core.normKey
	local appendUnique = core.appendUnique
	local recordPendingUnmodeled = core.recordPendingUnmodeled
	local recordPendingRenamedGem = core.recordPendingRenamedGem
	local isPatch10OverlayActive = core.isPatch10OverlayActive
	local resolveRenamedGem10 = core.resolveRenamedGem10
	local resolveClass10Fallback = core.resolveClass10Fallback
	local findTreeClassIdByName = core.findTreeClassIdByName
	local hasItemBaseName = core.hasItemBaseName
	local resolveProxyBase10 = core.resolveProxyBase10

	-- The GGG build importer and exporter share this map. Flasks occupy positions 0 and 1.
	local function registerCharmExports()
		for n = 4, 6 do
			ctx.data.buildFileInventorySlotMap["Charm " .. n] = { id = "Flask1", slot_x = n + 1 }
		end
	end

	-- 1. Renamed gem alias bridge across ctx.findGemDataByIdentifier, SkillsTab:FindSkillGem, SkillsTab:LoadSkill.
	do
		local origFindGem = ctx.findGemDataByIdentifier
		if not core.hasNative10Data and type(origFindGem) == "function" then
			ctx.findGemDataByIdentifier = function(ident, isSupportHint)
				local found = origFindGem(ident)
				if found then
					return found
				end
				if isPatch10OverlayActive(ctx.build) and type(ident) == "string" then
					local mapped = resolveRenamedGem10(ident, isSupportHint == true)
					if mapped then
						local mappedGem = origFindGem(mapped)
						if mappedGem then
							recordPendingRenamedGem(ident, mappedGem.name or mapped)
							return mappedGem
						end
					end
				end
				return nil
			end
		end

		local skillsTabCls = common.classes.SkillsTab
		if type(skillsTabCls) == "table" then
			local origFindSkillGem = skillsTabCls.FindSkillGem
			if not core.hasNative10Data and type(origFindSkillGem) == "function" then
				function skillsTabCls:FindSkillGem(nameSpec)
					local err, found = origFindSkillGem(self, nameSpec)
					if found then
						return err, found
					end
					if isPatch10OverlayActive(self.build) and type(nameSpec) == "string" then
						local mapped = resolveRenamedGem10(nameSpec, true)
						if mapped then
							local err2, found2 = origFindSkillGem(self, mapped)
							if found2 then
								recordPendingRenamedGem(nameSpec, found2.name or mapped)
								return err2, found2
							end
						end
					end
					return err, found
				end
			end

			local origLoadSkill = skillsTabCls.LoadSkill
			if type(origLoadSkill) == "function" then
				function skillsTabCls:LoadSkill(node, skillSetId)
					-- XML may omit quality. CalcTools expects a number even at 0%.
					for _, child in ipairs(node) do
						if child.elem == "Gem" then
							child.attrib.quality = child.attrib.quality or "0"
						end
					end
					local overlayOn = isPatch10OverlayActive(self.build)
					if overlayOn and type(node) == "table" and node.elem == "Skill" then
						local sawActive = false
						for idx, child in ipairs(node) do
							if type(child) == "table" and type(child.attrib) == "table" then
								local rawSpec = tostring(child.attrib.nameSpec or "")
								local rawGemId = tostring(child.attrib.gemId or "")
								local isSupportHint = sawActive or idx > 1
									or rawGemId:lower():find("support", 1, true) ~= nil
									or rawSpec:lower():match("%s+support$") ~= nil
								local hasKnownGameId = rawGemId ~= "" and self.build and self.build.data
									and self.build.data.gemsByGameId and self.build.data.gemsByGameId[rawGemId] ~= nil
								local mapped = resolveRenamedGem10(rawSpec, isSupportHint)
								if mapped and not hasKnownGameId then
									child.attrib.nameSpec = mapped
									if rawGemId ~= "" then
										child.attrib.gemId = nil
									end
									if child.attrib.skillId and self.build and self.build.data and self.build.data.skills
										and not self.build.data.skills[child.attrib.skillId] then
										child.attrib.skillId = nil
									end
									recordPendingRenamedGem(rawSpec, mapped)
								elseif rawGemId ~= "" and not hasKnownGameId then
									-- Clear unrecognized 1.0 gameId so PoB2 resolves by nameSpec cleanly instead of ignoring it
									child.attrib.gemId = nil
								end
								if not isSupportHint and rawSpec ~= "" then
									sawActive = true
								end
							end
						end
					end
					return origLoadSkill(self, node, skillSetId)
				end
			end
		end
	end

	-- 2. PassiveSpec & TreeTab resilience (guard unknown classId/ascendClassId, unknown treeVersion >= 1_0, unknown 1.0 passive node IDs).
	do
		local specCls = common.classes.PassiveSpec
		if type(specCls) == "table" then
			local origSelectClass = specCls.SelectClass
			if type(origSelectClass) == "function" then
				function specCls:SelectClass(classId)
					if self.tree and self.tree.classes and not self.tree.classes[classId] then
						local fallbackId = findTreeClassIdByName(self.tree, "Mercenary")
						recordPendingUnmodeled("unknown_class_id:" .. tostring(classId) .. " -> fallback_id:" .. tostring(fallbackId))
						classId = fallbackId
					end
					return origSelectClass(self, classId)
				end
			end

			local origSpecLoad = specCls.Load
			if type(origSpecLoad) == "function" then
				function specCls:Load(xml, dbFileName)
					if type(xml) == "table" and type(xml.attrib) == "table" and self.tree then
						-- Sanitize unknown classId / classInternalId / ascendClassId / ascendancyInternalId
						local rawClassId = tonumber(xml.attrib.classId)
						local rawInternalClass = tonumber(xml.attrib.classInternalId)
						local resolvedClassId = nil
						if rawInternalClass and self.tree.classIntegerIdMap and self.tree.classIntegerIdMap[rawInternalClass] ~= nil then
							resolvedClassId = self.tree.classIntegerIdMap[rawInternalClass]
						elseif rawClassId and self.tree.classes and self.tree.classes[rawClassId] then
							resolvedClassId = rawClassId
						elseif rawClassId and legacyClassIdMap and legacyClassIdMap[self.treeVersion] and legacyClassIdMap[self.treeVersion][rawClassId] then
							resolvedClassId = legacyClassIdMap[self.treeVersion][rawClassId]
						end
						if xml.attrib.nodes and resolvedClassId == nil then
							local fallbackId = findTreeClassIdByName(self.tree, "Mercenary")
							recordPendingUnmodeled("unknown_class_id:" .. tostring(xml.attrib.classInternalId or xml.attrib.classId or "nil") .. " -> fallback:Mercenary")
							xml.attrib.classId = tostring(fallbackId)
							xml.attrib.classInternalId = nil
							xml.attrib.ascendClassId = "0"
							xml.attrib.ascendancyInternalId = nil
							resolvedClassId = fallbackId
						end

						if resolvedClassId ~= nil and self.tree.classes and self.tree.classes[resolvedClassId] then
							local ascInternal = xml.attrib.ascendancyInternalId
							if ascInternal and ascInternal ~= "" and not (self.tree.internalAscendNameMap and self.tree.internalAscendNameMap[ascInternal]) then
								recordPendingUnmodeled("ascendancy:" .. tostring(ascInternal) .. " -> unmodeled in 0.5.5")
								xml.attrib.ascendancyInternalId = nil
								xml.attrib.ascendClassId = "0"
							end
							local rawAscId = tonumber(xml.attrib.ascendClassId)
							if rawAscId and rawAscId > 0 then
								local clsEntry = self.tree.classes[resolvedClassId]
								if not (clsEntry and clsEntry.classes and clsEntry.classes[rawAscId]) then
									recordPendingUnmodeled("unknown_ascend_id:" .. tostring(rawAscId) .. " -> 0")
									xml.attrib.ascendClassId = "0"
								end
							end
						end

						local allocated = {}
						-- Filter unknown 1.0 passive node IDs cleanly and record count
						if type(xml.attrib.nodes) == "string" and xml.attrib.nodes ~= "" and type(self.tree.nodes) == "table" then
							local kept = {}
							local dropped = 0
							for nidStr in xml.attrib.nodes:gmatch("%d+") do
								local nid = tonumber(nidStr)
								if nid and self.tree.nodes[nid] then
									allocated[nid] = true
									kept[#kept + 1] = nidStr
								else
									dropped = dropped + 1
								end
							end
							if dropped > 0 then
								xml.attrib.nodes = table.concat(kept, ",")
								recordPendingUnmodeled("unknown_passive_nodes:" .. tostring(dropped))
							end
						end

						-- Filter unknown 1.0 jewel socket nodeIds & WeaponSet nodeIds & AttributeOverride nodeIds
						if type(self.tree.nodes) == "table" then
							local droppedSockets = 0
							for _, child in ipairs(xml) do
								if type(child) == "table" then
									if child.elem == "Sockets" then
										for i = #child, 1, -1 do
											local sock = child[i]
											if type(sock) == "table" and sock.elem == "Socket" and sock.attrib and sock.attrib.nodeId then
												local snid = tonumber(sock.attrib.nodeId)
												if not (snid and self.tree.nodes[snid]) then
													table.remove(child, i)
													droppedSockets = droppedSockets + 1
												end
											end
										end
									elseif child.elem and child.elem:match("^WeaponSet") and child.attrib and type(child.attrib.nodes) == "string" then
										local wsKept = {}
										for nidStr in child.attrib.nodes:gmatch("%d+") do
											local nid = tonumber(nidStr)
											if nid and self.tree.nodes[nid] then
												wsKept[#wsKept + 1] = nidStr
											end
										end
										child.attrib.nodes = table.concat(wsKept, ",")
									elseif child.elem == "Overrides" then
										for i = #child, 1, -1 do
											local ov = child[i]
											if ov.elem == "VariantOverride" then
												local id = tonumber(ov.attrib.nodeId)
												local parent = self.nodes[id]
												if allocated[id] and parent and parent.isMultipleChoice then
													local option = ctx.choiceFromOverride(parent, tonumber(ov.attrib.effectId), allocated)
													if not allocated[option.id] then
														xml.attrib.nodes = xml.attrib.nodes .. "," .. option.id
														allocated[option.id] = true
													end
													table.remove(child, i)
												end
											elseif ov.elem == "AttributeOverride" and ov.attrib then
												for _, attrKey in ipairs({ "strNodes", "dexNodes", "intNodes" }) do
													if type(ov.attrib[attrKey]) == "string" then
														local aKept = {}
														for nidStr in ov.attrib[attrKey]:gmatch("%d+") do
															local nid = tonumber(nidStr)
															if nid and self.tree.nodes[nid] then
																aKept[#aKept + 1] = nidStr
															end
														end
														ov.attrib[attrKey] = table.concat(aKept, ",")
													end
												end
											end
										end
									end
								end
							end
							if droppedSockets > 0 then
								recordPendingUnmodeled("unknown_jewel_sockets:" .. tostring(droppedSockets))
							end
						end
					end
					return origSpecLoad(self, xml, dbFileName)
				end
			end
		end

		local treeTabCls = common.classes.TreeTab
		if type(treeTabCls) == "table" then
			local origTreeLoad = treeTabCls.Load
			if type(origTreeLoad) == "function" then
				function treeTabCls:Load(xml, dbFileName)
					if type(xml) == "table" then
						for _, node in pairs(xml) do
							if type(node) == "table" and node.elem == "Spec" and type(node.attrib) == "table" then
								local tv = node.attrib.treeVersion
								if tv and not (treeVersions and treeVersions[tv]) then
									recordPendingUnmodeled("tree_version:" .. tostring(tv) .. " -> " .. tostring(latestTreeVersion or "0_5"))
									node.attrib.treeVersion = latestTreeVersion or defaultTreeVersion
								end
							end
						end
					end
					return origTreeLoad(self, xml, dbFileName)
				end
			end
		end
	end

	-- 3. ImportTab resilience for GGG character JSON (guard ImportItem against unknown 1.0 items & handle renamed gems).
	do
		local importTabCls = common.classes.ImportTab
		if type(importTabCls) == "table" then
			local origImportItem = importTabCls.ImportItem
			if type(origImportItem) == "function" then
				function importTabCls:ImportItem(itemData, slotName)
					if type(itemData) ~= "table" then
						return
					end
					local origTypeLine = itemData.typeLine
					local origBaseType = itemData.baseType
					if isPatch10OverlayActive(self.build) and itemData.inventoryId ~= "Chakra" then
						local lookupBase = tostring(itemData.typeLine or itemData.baseType or ""):gsub("^Synthesised ", "")
						if lookupBase ~= "" and self.build and self.build.data
							and not hasItemBaseName(self.build.data, lookupBase) then
							local proxyBase, isExactRename = resolveProxyBase10(itemData.baseType, lookupBase)
							if proxyBase then
								itemData.typeLine = proxyBase
								if not isExactRename then
									recordPendingUnmodeled("unknown_base:" .. lookupBase .. " -> proxy:" .. proxyBase)
								end
							end
						end
					end
					local hasDescriptor = (type(origTypeLine) == "string" and origTypeLine ~= "")
						or (type(origBaseType) == "string" and origBaseType ~= "")
					local ok, err = pcall(origImportItem, self, itemData, slotName)
					itemData.typeLine = origTypeLine
					itemData.baseType = origBaseType
					if not ok then
						if hasDescriptor then
							recordPendingUnmodeled("unimported_item:" .. tostring(itemData.name or origTypeLine or origBaseType or slotName or "unknown") .. " (" .. tostring(err) .. ")")
						else
							error(err, 0)
						end
					end
				end
			end

			local origImportSkills = importTabCls.ImportItemsAndSkills
			if type(origImportSkills) == "function" then
				function importTabCls:ImportItemsAndSkills(charData)
					if type(charData) == "table" then
						local overlayOn = isPatch10OverlayActive(self.build)
						local function sanitizeGemNode(gemObj, isSupport)
							if type(gemObj) ~= "table" then return end
							-- Upstream ImportTab.lua:1224 iterates pairs(skillData.properties) without nil guard
							if type(gemObj.properties) ~= "table" then
								gemObj.properties = {}
							end
							if overlayOn then
								for _, key in ipairs({ "baseType", "typeLine", "name" }) do
									local val = gemObj[key]
									if type(val) == "string" and val ~= "" then
										local mapped = resolveRenamedGem10(val, isSupport)
										if mapped then
											gemObj[key] = mapped
											recordPendingRenamedGem(val, mapped)
										end
									end
								end
							end
						end
						for _, sk in ipairs(charData.skills or {}) do
							if type(sk) == "table" then
								sanitizeGemNode(sk, false)
								if type(sk.socketedItems) ~= "table" then
									sk.socketedItems = {}
								end
								for _, sup in ipairs(sk.socketedItems) do
									sanitizeGemNode(sup, true)
								end
							end
						end
						for _, eq in ipairs(charData.equipment or {}) do
							if type(eq) == "table" and type(eq.socketedItems) == "table" then
								for idx, sock in ipairs(eq.socketedItems) do
									sanitizeGemNode(sock, idx > 1 or sock.support == true)
								end
							end
						end
					end
					local result = origImportSkills(self, charData)
					-- The native importer reports skipped gems in a dialog. Preserve
					-- its per-gem lines before headless cleanup dismisses the dialog.
					local notice = ctx.mainObj.popups[1]
					if notice and notice.title == "Unrecognised Gems" then
						for i = 2, #notice.controls do
							recordPendingUnmodeled("unknown_gem:" .. notice.controls[i].label)
						end
						ctx.mainObj:ClosePopup()
					end
					return result
				end
			end
		end
	end

	-- PassiveSpec validates connectivity before ItemsTab applies its slots. Bind jewels
	-- to this spec first so an alternate class start can sustain the whole allocation.
	local function bindTreeJewels(root, spec)
		local items, sockets
		for _, section in ipairs(root) do
			if section.elem == "Items" then items = section end
		end
		if not items then return false end
		local selected, bindings = nil, {}
		local function collect(slot)
			if slot.elem ~= "Slot" then return end
			local id = (slot.attrib.name or ""):match("^Jewel (%d+)$")
			if id then bindings[id] = slot.attrib.itemId end
		end
		for _, entry in ipairs(items) do
			collect(entry)
			if entry.elem == "ItemSet" and (not selected or entry.attrib.id == items.attrib.activeItemSet) then
				selected = entry
			end
		end
		for _, slot in ipairs(selected or {}) do collect(slot) end
		for _, entry in ipairs(spec) do
			if entry.elem == "Sockets" then
				sockets = entry
				for _, socket in ipairs(entry) do
					if socket.elem == "Socket" then
						-- A spec can explicitly clear a slot with itemId="0".
						bindings[socket.attrib.nodeId] = nil
					end
				end
			end
		end
		local changed = false
		for id, itemId in pairs(bindings) do
			if tonumber(itemId) and tonumber(itemId) > 0 then
				if not sockets then
					sockets = { elem = "Sockets", attrib = {} }
					table.insert(spec, sockets)
				end
				table.insert(sockets, { elem = "Socket", attrib = { nodeId = id, itemId = itemId } })
				changed = true
			end
		end
		return changed
	end

	-- 4. Wrap methods.load_build_xml, methods.import_ggg_character_json, and methods.load_ggg_build
	--    for Duelist/Shadow class fallback, unknown passive node counting, and Poe2Brain meta persistence.
	local function flushPendingImportMeta(pending, slotName)
		if type(pending) ~= "table" or not ctx.build or not ctx.setPoe2BrainMeta then
			return
		end
		local cur = (ctx.build.savers and ctx.build.savers.Poe2Brain) or {}
		local unmodeled = {}
		for _, v in ipairs(cur.unmodeled10Elements or {}) do
			appendUnique(unmodeled, v)
		end
		for _, v in ipairs(pending.unmodeled or {}) do
			appendUnique(unmodeled, v)
		end
		local renamed = {}
		for _, v in ipairs(cur.renamedGems10 or {}) do
			appendUnique(renamed, v)
		end
		for _, v in ipairs(pending.renamedGems or {}) do
			appendUnique(renamed, v)
		end
		if #unmodeled > 0 or #renamed > 0 then
			ctx.setPoe2BrainMeta({
				unmodeled10Elements = (#unmodeled > 0) and unmodeled or nil,
				renamedGems10 = (#renamed > 0) and renamed or nil,
			})
			local targetSlot = slotName or ctx.activeSlot
			if targetSlot and ctx.slots and ctx.slots[targetSlot] and ctx.setSlotXml and ctx.saveEngineToXML then
				ctx.setSlotXml(ctx.slots[targetSlot], ctx.saveEngineToXML(), ctx.slots[targetSlot].syncTag)
			end
		end
	end

	do
		local origLoadBuildXml = methods.load_build_xml
		if type(origLoadBuildXml) == "function" then
			methods.load_build_xml = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" and type(params.xml) == "string" and params.xml ~= "" then
					local doc = common.xml.ParseXML(params.xml)
					if type(doc) == "table" and doc[1] and doc[1].elem == "PathOfBuilding2" then
						local function lookupAscInTree(t, name)
							if not (t and type(t.ascendNameMap) == "table" and type(name) == "string" and name ~= "") then
								return nil
							end
							local stripped = name:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(stripped)
							if want == "" or want == "none" then
								return nil
							end
							if t.ascendNameMap[name] then
								return t.ascendNameMap[name]
							end
							if t.ascendNameMap[stripped] then
								return t.ascendNameMap[stripped]
							end
							for k, v in pairs(t.ascendNameMap) do
								if normKey(k) == want then
									return v
								end
							end
							return nil
						end

						local function lookupClassInTree(t, name)
							if not (t and type(t.classNameMap) == "table" and type(name) == "string" and name ~= "") then
								return nil
							end
							if t.classNameMap[name] ~= nil then
								return t.classNameMap[name], name
							end
							local want = normKey(name)
							for k, cid in pairs(t.classNameMap) do
								if normKey(k) == want then
									return cid, k
								end
							end
							return nil, nil
						end

						-- The Build header describes only the active spec, including its tree version.
						local activeSpec, specElement
						for _, sec in ipairs(doc[1]) do
							if type(sec) == "table" and sec.elem == "Tree" then
								local wanted = tonumber(sec.attrib.activeSpec) or 1
								local index = 0
								for _, sp in ipairs(sec) do
									if type(sp) == "table" and sp.elem == "Spec" then
										index = index + 1
										if index == wanted then
											activeSpec, specElement = sp.attrib, sp
											break
										end
									end
								end
								break
							end
						end
						local tv = activeSpec and activeSpec.treeVersion
						local effectiveTreeVersion = tv and treeVersions[tv] and tv or latestTreeVersion
						local isTargetTree10 = type(effectiveTreeVersion) == "string"
							and (tonumber(effectiveTreeVersion:match("^(%d+)_")) or 0) >= 1
							and treeVersions and treeVersions[effectiveTreeVersion] ~= nil
						local targetTreeVersion = isTargetTree10 and effectiveTreeVersion or nil

						local modified = isTargetTree10 and specElement and bindTreeJewels(doc[1], specElement)
						local fallbackClass = nil
						local targetTree = (effectiveTreeVersion and ctx.mainObj and ctx.mainObj.LoadTree and ctx.mainObj:LoadTree(effectiveTreeVersion))
							or (ctx.build and ctx.build.latestTree)

						if targetTreeVersion and targetTree then
							local resolvedClassId, resolvedAscId, resolvedClassName, resolvedAscName
							for _, sec in ipairs(doc[1]) do
								if type(sec) == "table" and sec.elem == "Build" and type(sec.attrib) == "table" then
									local rawClass = sec.attrib.className
									local rawAsc = sec.attrib.ascendClassName
									local ascEntry = lookupAscInTree(targetTree, rawAsc)
									local cid, cname = lookupClassInTree(targetTree, rawClass)
									if ascEntry then
										resolvedClassId = ascEntry.classId
										resolvedAscId = ascEntry.ascendClassId
										resolvedClassName = ascEntry.class and ascEntry.class.name or cname
										resolvedAscName = ascEntry.ascendClass and ascEntry.ascendClass.name or rawAsc
										if resolvedClassName and sec.attrib.className ~= resolvedClassName then
											sec.attrib.className = resolvedClassName
											modified = true
										end
										if resolvedAscName and sec.attrib.ascendClassName ~= resolvedAscName then
											sec.attrib.ascendClassName = resolvedAscName
											modified = true
										end
									elseif cid ~= nil then
										resolvedClassId = cid
										resolvedClassName = cname
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											resolvedAscId = 0
											sec.attrib.ascendClassName = "None"
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unknown in " .. targetTreeVersion)
											modified = true
										end
									elseif rawClass and rawClass ~= "" then
										fallbackClass = "Mercenary"
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass) .. " -> fallback:Mercenary")
										sec.attrib.className = "Mercenary"
										sec.attrib.ascendClassName = "None"
										modified = true
									end
								end
							end
							if activeSpec and resolvedClassId ~= nil and not fallbackClass then
								local curCid = tonumber(activeSpec.classId)
								if curCid ~= resolvedClassId then
									activeSpec.classId = tostring(resolvedClassId)
									activeSpec.classInternalId = nil
									modified = true
								end
								if resolvedAscId ~= nil then
									if tonumber(activeSpec.ascendClassId) ~= resolvedAscId then
										activeSpec.ascendClassId = tostring(resolvedAscId)
										modified = true
									end
									if activeSpec.ascendancyInternalId and activeSpec.ascendancyInternalId ~= "" then
										local expectedInternal = targetTree.classes
											and targetTree.classes[resolvedClassId]
											and targetTree.classes[resolvedClassId].classes
											and targetTree.classes[resolvedClassId].classes[resolvedAscId]
											and targetTree.classes[resolvedClassId].classes[resolvedAscId].internalId
										if activeSpec.ascendancyInternalId ~= expectedInternal then
											activeSpec.ascendancyInternalId = nil
											modified = true
										end
									end
								end
							end
						else
							local tree = targetTree
							for _, sec in ipairs(doc[1]) do
								if type(sec) == "table" and sec.elem == "Build" and type(sec.attrib) == "table" then
									local rawClass = sec.attrib.className
									local rawAsc = sec.attrib.ascendClassName
									local fb = resolveClass10Fallback(rawAsc) or resolveClass10Fallback(rawClass)
									if fb then
										fallbackClass = fb.fallbackClass
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass or fb.canonicalClass) .. " -> fallback:" .. fb.fallbackClass)
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unmodeled in 0.5.5")
										end
										sec.attrib.className = fb.fallbackClass
										sec.attrib.ascendClassName = "None"
										modified = true
									elseif rawClass and rawClass ~= "" and tree and tree.classNameMap and tree.classNameMap[rawClass] == nil then
										fallbackClass = "Mercenary"
										appendUnique(pending.unmodeled, "class:" .. tostring(rawClass) .. " -> fallback:Mercenary")
										if rawAsc and rawAsc ~= "" and normKey(rawAsc) ~= "none" then
											appendUnique(pending.unmodeled, "ascendancy:" .. tostring(rawAsc) .. " -> unmodeled in 0.5.5")
										end
										sec.attrib.className = "Mercenary"
										sec.attrib.ascendClassName = "None"
										modified = true
									end
								end
							end
						end
						if fallbackClass and activeSpec then
							local fbClassId = findTreeClassIdByName(targetTree, fallbackClass)
							if fbClassId ~= nil then
								activeSpec.classId = tostring(fbClassId)
							end
							activeSpec.classInternalId = nil
							activeSpec.ascendClassId = "0"
							activeSpec.ascendancyInternalId = nil
							modified = true
						end
						if modified then
							local newXml = common.xml.ComposeXML(doc[1])
							if newXml then
								effectiveParams = copyTable(params, false)
								effectiveParams.xml = newXml
							end
						end
					end
				end

				local ok, res = pcall(origLoadBuildXml, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				-- A name-only gem may have just bound to an item or passive grant.
				-- Check the resolved groups, including inactive skill sets.
				for _, skillSet in pairs(ctx.build.skillsTab.skillSets) do
					for _, group in ipairs(skillSet.socketGroupList) do
						for _, gem in ipairs(group.gemList) do
							if not gem.gemData and not gem.grantedEffect and gem.nameSpec and gem.nameSpec ~= "" then
								appendUnique(pending.unmodeled, "unknown_gem:" .. gem.nameSpec)
							end
						end
					end
				end
				flushPendingImportMeta(pending, params and params.slot)
				if #pending.unmodeled > 0 then
					res.unmodeled10Elements = pending.unmodeled
				end
				if #pending.renamedGems > 0 then
					res.renamedGems10 = pending.renamedGems
				end
				return res
			end
		end

		local origImportGgg = methods.import_ggg_character_json
		if type(origImportGgg) == "function" then
			methods.import_ggg_character_json = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" and type(params.characterJson) == "string" and params.characterJson ~= "" then
					local decoded = ctx.dkjson.decode(params.characterJson)
					if type(decoded) == "table" then
						local charData = type(decoded.character) == "table" and decoded.character or decoded
						local tree = ctx.build and ctx.build.latestTree
						local modified = false
						if type(charData.class) == "string" then
							local rawClass = charData.class
							local strippedClass = rawClass:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(strippedClass)
							local nativeMatch = nil
							if tree and want ~= "" and want ~= "none" then
								if tree.classNameMap and tree.classNameMap[rawClass] ~= nil then
									nativeMatch = rawClass
								elseif tree.ascendNameMap and tree.ascendNameMap[rawClass] ~= nil then
									nativeMatch = rawClass
								elseif tree.ascendNameMap and tree.ascendNameMap[strippedClass] ~= nil then
									nativeMatch = strippedClass
								elseif tree.classNameMap and tree.classNameMap[strippedClass] ~= nil then
									nativeMatch = strippedClass
								else
									for k in pairs(tree.ascendNameMap or {}) do
										if normKey(k) == want then
											nativeMatch = k
											break
										end
									end
									if not nativeMatch then
										for k in pairs(tree.classNameMap or {}) do
											if normKey(k) == want then
												nativeMatch = k
												break
											end
										end
									end
								end
							end
							if nativeMatch then
								if nativeMatch ~= rawClass then
									charData.class = nativeMatch
									modified = true
								end
							else
								local fb = resolveClass10Fallback(rawClass)
								if fb then
									appendUnique(pending.unmodeled, "class:" .. rawClass .. " -> fallback:" .. fb.fallbackClass)
									if fb.canonicalAsc then
										appendUnique(pending.unmodeled, "ascendancy:" .. rawClass .. " -> unmodeled in 0.5.5")
									end
									charData.class = fb.fallbackClass
									modified = true
								else
									appendUnique(pending.unmodeled, "class:" .. rawClass .. " -> fallback:Mercenary")
									charData.class = "Mercenary"
									modified = true
								end
							end
						end
						-- Filter unknown 1.0 passive hashes & specialisations cleanly
						if type(charData.passives) == "table" and tree and type(tree.nodes) == "table" then
							local dropped = 0
							if type(charData.passives.hashes) == "table" then
								local kept = {}
								for _, nid in ipairs(charData.passives.hashes) do
									if tree.nodes[tonumber(nid)] then
										kept[#kept + 1] = nid
									else
										dropped = dropped + 1
									end
								end
								if dropped > 0 then
									charData.passives.hashes = kept
									modified = true
								end
							end
							if type(charData.passives.specialisations) == "table" then
								for setName, list in pairs(charData.passives.specialisations) do
									if type(list) == "table" then
										local kept = {}
										for _, nid in ipairs(list) do
											if tree.nodes[tonumber(nid)] then
												kept[#kept + 1] = nid
											else
												dropped = dropped + 1
											end
										end
										charData.passives.specialisations[setName] = kept
									end
								end
							end
							if dropped > 0 then
								appendUnique(pending.unmodeled, "unknown_passive_nodes:" .. tostring(dropped))
								modified = true
							end
						end
						if modified then
							effectiveParams = copyTable(params, false)
							effectiveParams.characterJson = ctx.dkjson.encode(decoded)
						end
					end
				end

				local ok, res = pcall(origImportGgg, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				flushPendingImportMeta(pending, params and params.slot)
				if type(res) == "table" then
					if #pending.unmodeled > 0 then
						res.unmodeled10Elements = pending.unmodeled
					end
					if #pending.renamedGems > 0 then
						res.renamedGems10 = pending.renamedGems
					end
				end
				return res
			end
		end

		local origLoadGggBuild = methods.load_ggg_build
		if type(origLoadGggBuild) == "function" then
			methods.load_ggg_build = function(params)
				local pending = { unmodeled = {}, renamedGems = {} }
				local prevPending = ctx._p10PendingImport
				ctx._p10PendingImport = pending

				local effectiveParams = params
				if type(params) == "table" then
					local doc = params.build
					if type(doc) ~= "table" and type(params.json) == "string" then
						doc = ctx.dkjson.decode(params.json)
					end
					if type(doc) == "table" then
						local clonedDoc = copyTable(doc)
						local clonedParams = copyTable(params, true)
						local modified = false
						local tree = ctx.build and ctx.build.latestTree
						local function resolveNativeAscOrClass(rawName)
							if not (tree and type(rawName) == "string" and rawName ~= "") then
								return nil, nil
							end
							local stripped = rawName:gsub("^[Tt][Hh][Ee]%s+", "")
							local want = normKey(stripped)
							if want == "" or want == "none" then
								return nil, nil
							end
							for k, v in pairs(tree.ascendNameMap or {}) do
								if normKey(k) == want then
									return (v.class and v.class.name) or nil, (v.ascendClass and v.ascendClass.name) or k
								end
							end
							for k in pairs(tree.classNameMap or {}) do
								if normKey(k) == want then
									return k, nil
								end
							end
							return nil, nil
						end
						local nativeCls, nativeAsc = resolveNativeAscOrClass(clonedDoc.ascendancy)
						if not nativeCls then
							nativeCls, nativeAsc = resolveNativeAscOrClass(clonedParams.className)
						end
						if nativeCls then
							if nativeAsc and clonedDoc.ascendancy ~= nativeAsc then
								clonedDoc.ascendancy = nativeAsc
								modified = true
							end
							if clonedParams.className and clonedParams.className ~= nativeCls then
								clonedParams.className = nativeCls
								modified = true
							end
						else
							local fb = resolveClass10Fallback(clonedDoc.ascendancy) or resolveClass10Fallback(clonedParams.className)
							if fb then
								if clonedDoc.ascendancy and clonedDoc.ascendancy ~= "" then
									appendUnique(pending.unmodeled, "ascendancy:" .. tostring(clonedDoc.ascendancy) .. " -> unmodeled in 0.5.5")
									clonedDoc.ascendancy = ""
								end
								appendUnique(pending.unmodeled, "class:" .. tostring(clonedParams.className or fb.canonicalClass) .. " -> fallback:" .. fb.fallbackClass)
								clonedParams.className = fb.fallbackClass
								modified = true
							end
						end
						if modified then
							clonedParams.build = clonedDoc
							clonedParams.json = nil
							effectiveParams = clonedParams
						end
					end
				end

				local ok, res = pcall(origLoadGggBuild, effectiveParams)
				ctx._p10PendingImport = prevPending
				if not ok then
					error(res, 0)
				end
				flushPendingImportMeta(pending, params and params.slot)
				if type(res) == "table" then
					if #pending.unmodeled > 0 then
						res.unmodeled10Elements = pending.unmodeled
					end
					if #pending.renamedGems > 0 then
						res.renamedGems10 = pending.renamedGems
					end
				end
				return res
			end
		end
	end

	return registerCharmExports
end
