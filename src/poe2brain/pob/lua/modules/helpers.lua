-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- modules/helpers.lua
-- Numeric, string, XML, slot, base64, zlib deflate/inflate, and build lifecycle helpers.

return function(ctx)
	local ffi = ctx.ffi
	local dkjson = ctx.dkjson
	local stdout = ctx.stdout

	local function jsonObj(tbl)
		tbl = tbl or {}
		if next(tbl) == nil then
			return setmetatable(tbl, { __jsontype = "object" })
		end
		return tbl
	end

	local function writeFrame(payload)
		local encoded, err = dkjson.encode(payload)
		if not encoded then
			encoded = dkjson.encode({
				jsonrpc = "2.0",
				id = payload and payload.id or dkjson.null,
				error = { code = -32603, message = "JSON encode error: " .. tostring(err) },
			})
		end
		stdout:write(encoded, "\n")
		stdout:flush()
	end

	local function loadZlib()
		local candidates = {}
		local explicit = os.getenv("POB2_ZLIB_PATH")
		if explicit and explicit ~= "" then
			candidates[#candidates + 1] = explicit
		end
		if ffi.os == "Windows" then
			candidates[#candidates + 1] = "../runtime/zlib1.dll"
			candidates[#candidates + 1] = "zlib1"
			candidates[#candidates + 1] = "../runtime/z.dll"
		end
		candidates[#candidates + 1] = "z"
		candidates[#candidates + 1] = "libz.dylib"
		candidates[#candidates + 1] = "libz.so.1"
		candidates[#candidates + 1] = "../runtime/zlib1.dll"
		candidates[#candidates + 1] = "zlib1"
		for _, name in ipairs(candidates) do
			local ok, lib = pcall(ffi.load, name)
			if ok and lib then
				return lib
			end
		end
		return nil
	end

	local zlib = loadZlib()
	local zlibVer = zlib and ffi.string(zlib.zlibVersion()) or "1.2.11"

	local function realDeflate(dataStr, isGzip)
		if not zlib then
			error("zlib FFI unavailable", 0)
		end
		local n = #dataStr
		local strm = ffi.new("pob2_z_stream")
		-- _SimpleGraphic.def.lua contract: ZLib header (wbits=15) by default, Gzip (wbits=31) when isGzip=true.
		local wbits = isGzip and (15 + 16) or 15
		local ret = zlib.deflateInit2_(strm, 9, 8, wbits, 8, 0, zlibVer, ffi.sizeof(strm))
		if ret ~= 0 then
			error("deflateInit2_ failed with code " .. tostring(ret), 0)
		end
		local inBuf = ffi.new("uint8_t[?]", n + 1)
		if n > 0 then
			ffi.copy(inBuf, dataStr, n)
		end
		strm.next_in = inBuf
		strm.avail_in = n
		local bufSize = 65536
		local outBuf = ffi.new("uint8_t[?]", bufSize)
		local chunks = {}
		repeat
			strm.next_out = outBuf
			strm.avail_out = bufSize
			ret = zlib.deflate(strm, 4) -- Z_FINISH = 4
			if ret < 0 then
				zlib.deflateEnd(strm)
				error("deflate failed with code " .. tostring(ret), 0)
			end
			local have = bufSize - strm.avail_out
			if have > 0 then
				chunks[#chunks + 1] = ffi.string(outBuf, have)
			end
		until ret == 1 -- Z_STREAM_END = 1
		zlib.deflateEnd(strm)
		-- Pin FFI buffers across the entire zlib C stream lifecycle so LuaJIT GC cannot collect them early!
		if inBuf == nil or outBuf == nil then error("unreachable") end
		return table.concat(chunks)
	end

	local function realInflate(dataStr)
		if not zlib then
			error("zlib FFI unavailable", 0)
		end
		local n = #dataStr
		local strm = ffi.new("pob2_z_stream")
		-- windowBits = 15 + 32 (47) auto-detects ZLib (0x78..) and Gzip (0x1f 0x8b) headers.
		local ret = zlib.inflateInit2_(strm, 15 + 32, zlibVer, ffi.sizeof(strm))
		if ret ~= 0 then
			ret = zlib.inflateInit2_(strm, -15, zlibVer, ffi.sizeof(strm))
			if ret ~= 0 then
				error("inflateInit2_ failed with code " .. tostring(ret), 0)
			end
		end
		local inBuf = ffi.new("uint8_t[?]", n + 1)
		if n > 0 then
			ffi.copy(inBuf, dataStr, n)
		end
		strm.next_in = inBuf
		strm.avail_in = n
		local bufSize = 65536
		local outBuf = ffi.new("uint8_t[?]", bufSize)
		local chunks = {}
		local iterations = 0
		repeat
			strm.next_out = outBuf
			strm.avail_out = bufSize
			ret = zlib.inflate(strm, 0) -- Z_NO_FLUSH = 0
			if ret ~= 0 and ret ~= 1 then
				zlib.inflateEnd(strm)
				error("inflate failed with code " .. tostring(ret), 0)
			end
			local have = bufSize - strm.avail_out
			if have > 0 then
				chunks[#chunks + 1] = ffi.string(outBuf, have)
			end
			iterations = iterations + 1
			if iterations > 100000 then
				zlib.inflateEnd(strm)
				error("inflate exceeded iteration safety cap", 0)
			end
		until ret == 1 or (strm.avail_in == 0 and (bufSize - strm.avail_out) == 0)
		zlib.inflateEnd(strm)
		-- Pin FFI buffers across the entire zlib C stream lifecycle so LuaJIT GC cannot collect them early!
		if inBuf == nil or outBuf == nil then error("unreachable") end
		return table.concat(chunks)
	end

	local function safeNum(v, default)
		if type(v) ~= "number" then
			return default or 0
		end
		if v ~= v or v == math.huge or v == -math.huge then
			return default or 0
		end
		return v
	end

	local function minElementalMaxHit(out)
		local f = safeNum(out.FireMaximumHitTaken, 0)
		local c = safeNum(out.ColdMaximumHitTaken, 0)
		local l = safeNum(out.LightningMaximumHitTaken, 0)
		return math.min(f, c, l)
	end

	local function actorDpsStat(out)
		-- CalcOffence emits LifeLeechGainPerHit only in showAverage mode, including zero.
		-- In that mode CombinedDPS is based on damage per hit; TotalDPS carries the hit rate.
		return out.LifeLeechGainPerHit == nil and safeNum(out.CombinedDPS, 0) > 0
			and "CombinedDPS" or "TotalDPS"
	end

	local function stripPobColorCodes(val)
		if val == nil then return "" end
		local s = tostring(val)
		s = s:gsub("%^x%x%x%x%x%x%x", "")
		s = s:gsub("%^%d", "")
		return s
	end

	local function padBase64(b64)
		local rem = #b64 % 4
		if rem > 0 then
			b64 = b64 .. string.rep("=", 4 - rem)
		end
		return b64
	end

	local function splitPipeList(raw)
		if not raw or raw == "" then return nil end
		local out = {}
		for part in tostring(raw):gmatch("[^|]+") do
			out[#out + 1] = part
		end
		return #out > 0 and out or nil
	end

	local function joinPipeList(list)
		if type(list) ~= "table" or #list == 0 then return nil end
		return table.concat(list, "|")
	end

	-- Build lookup of TradeSiteStats id -> text for human-readable stat weight output.
	local tradeStatTextById
	local function getTradeStatTextMap()
		if tradeStatTextById then
			return tradeStatTextById
		end
		tradeStatTextById = {}
		local stats = ctx.tradeHelpers.getTradeStats() or {}
		for _, cat in ipairs(stats) do
			for _, entry in ipairs(cat.entries or {}) do
				if entry.id and entry.text then
					tradeStatTextById[entry.id] = entry.text
				end
			end
		end
		return tradeStatTextById
	end

	-- Default blank PoE2 base item per slot so empty slots still support TradeQueryGenerator.
	local DEFAULT_SLOT_BASES = {
		["Weapon 1"] = "Attuned Wand",
		["Weapon 2"] = "Hallowed Focus",
		["Weapon 1 Swap"] = "Attuned Wand",
		["Weapon 2 Swap"] = "Hallowed Focus",
		["Weapon 1 Set 3"] = "Attuned Wand",
		["Weapon 2 Set 3"] = "Hallowed Focus",
		["Helmet"] = "Twig Circlet",
		["Body Armour"] = "Hexer's Robe",
		["Gloves"] = "Torn Gloves",
		["Boots"] = "Straw Sandals",
		["Amulet"] = "Amber Amulet",
		["Ring 1"] = "Gold Ring",
		["Ring 2"] = "Gold Ring",
		["Ring 3"] = "Gold Ring",
		["Belt"] = "Rawhide Belt",
		["Flask 1"] = "Lesser Life Flask",
		["Flask 2"] = "Lesser Mana Flask",
		["Charm 1"] = "Thawing Charm",
		["Charm 2"] = "Staunching Charm",
		["Charm 3"] = "Grounding Charm",
		["Charm 4"] = "Ruby Charm",
		["Charm 5"] = "Sapphire Charm",
		["Charm 6"] = "Topaz Charm",
	}

	local function closeAllPopups()
		local mainObj = ctx.mainObj
		while mainObj.popups and mainObj.popups[1] do
			mainObj:ClosePopup()
		end
	end

	local function packXml(xmlText)
		local raw = tostring(xmlText or "")
		if zlib and #raw > 0 then
			local ok, compressed = pcall(realDeflate, raw, false)
			if ok and compressed then
				return { z = compressed, len = #raw }
			end
		end
		return { raw = raw, len = #raw }
	end

	local function unpackXml(packed)
		if type(packed) == "string" then
			return packed
		end
		if type(packed) ~= "table" then
			return ""
		end
		if packed.raw ~= nil then
			return packed.raw
		end
		if packed.z ~= nil then
			return realInflate(packed.z)
		end
		return ""
	end

	local function packedXmlBytes(packed)
		if type(packed) == "table" and type(packed.len) == "number" then
			return packed.len
		end
		if type(packed) == "string" then
			return #packed
		end
		return 0
	end

	local function teardownActiveBuild()
		local mainObj = ctx.mainObj
		closeAllPopups()
		if GlobalCache and GlobalCache.cachedData then
			wipeGlobalCache()
		end
		if mainObj.onFrameFuncs then
			wipeTable(mainObj.onFrameFuncs)
		end
		local b = mainObj.modes["BUILD"]
		if b then
			b.unsaved = false
			b.abortSave = true
			pcall(function()
				if b.Shutdown then b:Shutdown() end
			end)
			mainObj.mode = nil
			if b.controls then wipeTable(b.controls) end
			if b.xmlSectionList then wipeTable(b.xmlSectionList) end
			b.calcsTab = nil
			b.itemsTab = nil
			b.treeTab = nil
			b.skillsTab = nil
			b.configTab = nil
			b.importTab = nil
			b.partyTab = nil
			b.compareTab = nil
			b.notesTab = nil
			b.spec = nil
			b.savers = nil
			b.legacyLoaders = nil
			b.sidebarBreakdownData = nil
			b.breakdownInputs = nil
		end
		ctx.build = nil
		collectgarbage("collect")
	end

	local function refreshBuild()
		local mainObj = ctx.mainObj
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		-- Keep viewMode off "TREE" so OnFrame skips treeTab:Draw and Calcs:getMiscCalculator
		-- respects useFullDPS == false instead of forcing calcFullDPS on every node pass!
		build.viewMode = "NOTES"
		build.modFlag = true
		build.buildFlag = true
		runCallback("OnFrame")
		closeAllPopups()
	end

	local function resetEngineToNewBuild(buildName)
		local mainObj = ctx.mainObj
		teardownActiveBuild()
		mainObj:SetMode("BUILD", false, buildName or "Unnamed Build")
		runCallback("OnFrame")
		closeAllPopups()
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		build.viewMode = "NOTES"
		collectgarbage("collect")
	end

	local function setPoe2BrainMeta(fields)
		local build = ctx.build
		local cur = build.savers.Poe2Brain or {}
		for k, v in pairs(fields) do
			cur[k] = v
		end
		cur.Save = function(self, node)
			node.attrib = {
				sourceSocketGroup = self.sourceSocketGroup and tostring(self.sourceSocketGroup) or nil,
				confirmed = self.confirmed and "true" or nil,
				preserveQuestRewards = self.preserveQuestRewards and "true" or nil,
				unresolvedEquipment = joinPipeList(self.unresolvedEquipment),
				unresolvedSkills = joinPipeList(self.unresolvedSkills),
				unplacedChakraRunes = joinPipeList(self.unplacedChakraRunes),
				ambiguousGrantedSkills = joinPipeList(self.ambiguousGrantedSkills),
				unmodeled10Elements = joinPipeList(self.unmodeled10Elements),
				renamedGems10 = joinPipeList(self.renamedGems10),
			}
		end
		if cur.sourceSocketGroup or cur.confirmed or cur.preserveQuestRewards
			or cur.unresolvedEquipment or cur.unresolvedSkills or cur.unplacedChakraRunes or cur.ambiguousGrantedSkills
			or cur.unmodeled10Elements or cur.renamedGems10 then
			build.savers.Poe2Brain = cur
		else
			build.savers.Poe2Brain = nil
		end
	end

	local function rememberSourceSkillGroup(index, confirmed)
		setPoe2BrainMeta({ sourceSocketGroup = index, confirmed = confirmed })
	end

	local function loadEngineFromXML(xmlText, buildName)
		local mainObj = ctx.mainObj
		teardownActiveBuild()
		if __mainObject__ then __mainObject__.promptMsg = nil end
		mainObj:SetMode("BUILD", false, buildName or "Imported Build", xmlText)
		runCallback("OnFrame")
		if __mainObject__ and __mainObject__.promptMsg then
			local errMsg = tostring(__mainObject__.promptMsg)
			__mainObject__.promptMsg = nil
			error(errMsg, 0)
		end
		closeAllPopups()
		local build = mainObj.modes["BUILD"]
		ctx.build = build
		build.viewMode = "NOTES"
		if ctx.applyQuestInputs(build.configTab.input, true) then refreshBuild() end
		local remap = ctx.bindImportedGrantedSkills()
		local unmodeled, renamed
		local sourceGroup, confirmed, unresolvedEq, unresolvedSk, unplacedChakra, ambiguousGrants, preserveQuestRewards
		for _, node in ipairs(build.xmlSectionList) do
			if node.elem == "Poe2Brain" then
				sourceGroup = tonumber(node.attrib.sourceSocketGroup)
				confirmed = node.attrib.confirmed == "true"
				preserveQuestRewards = node.attrib.preserveQuestRewards == "true"
				unresolvedEq = splitPipeList(node.attrib.unresolvedEquipment)
				unresolvedSk = splitPipeList(node.attrib.unresolvedSkills)
				unplacedChakra = splitPipeList(node.attrib.unplacedChakraRunes)
				ambiguousGrants = splitPipeList(node.attrib.ambiguousGrantedSkills)
				unmodeled = splitPipeList(node.attrib.unmodeled10Elements)
				renamed = splitPipeList(node.attrib.renamedGems10)
			end
		end
		-- PoB has already remapped the saved index when it merged grant groups.
		if remap and sourceGroup then sourceGroup = remap[sourceGroup] end
		local keepSource = (sourceGroup and (confirmed or sourceGroup ~= build.mainSocketGroup)) and sourceGroup or nil
		if keepSource or unresolvedEq or unresolvedSk or unplacedChakra or ambiguousGrants or preserveQuestRewards or unmodeled or renamed then
			local cur = build.savers.Poe2Brain or {}
			ctx.setPoe2BrainMeta({
				sourceSocketGroup = keepSource,
				confirmed = confirmed or nil,
				preserveQuestRewards = preserveQuestRewards,
				unresolvedEquipment = unresolvedEq or cur.unresolvedEquipment,
				unresolvedSkills = unresolvedSk or cur.unresolvedSkills,
				unplacedChakraRunes = unplacedChakra or cur.unplacedChakraRunes,
				ambiguousGrantedSkills = ambiguousGrants or cur.ambiguousGrantedSkills,
				unmodeled10Elements = unmodeled or cur.unmodeled10Elements,
				renamedGems10 = renamed or cur.renamedGems10,
			})
		end
		collectgarbage("collect")
	end

	local function saveEngineToXML()
		local build = ctx.mainObj.modes["BUILD"]
		ctx.build = build
		return build:SaveDB("slot-snapshot")
	end

	local function setSlotXml(slotEntry, xmlText, syncTag)
		slotEntry.packed = packXml(xmlText)
		slotEntry.syncTag = syncTag
	end

	local function getSlotXml(slotEntry)
		return unpackXml(slotEntry.packed)
	end

	local function normalizeSlotName(params, key)
		local s = params and params[key or "slot"]
		if s == nil or s == "" then
			return ctx.activeSlot
		end
		s = tostring(s)
		if not s:match("^[%w_%-%.\128-\255]+$") then
			error("Invalid slot name '" .. s .. "' (use alphanumeric, _, -, .)", 0)
		end
		return s
	end

	local function ensureSlot(slotName, createIfMissing)
		local slots = ctx.slots
		if slotName == ctx.activeSlot and slots[slotName] then
			return slots[slotName]
		end
		-- Save outgoing active slot as compact compressed XML before tearing down active Build
		if ctx.activeSlot and slots[ctx.activeSlot] then
			setSlotXml(slots[ctx.activeSlot], saveEngineToXML(), slots[ctx.activeSlot].syncTag)
		end
		if not slots[slotName] then
			if createIfMissing == false then
				error("Unknown slot '" .. tostring(slotName) .. "'", 0)
			end
			resetEngineToNewBuild(slotName)
			slots[slotName] = {
				name = slotName,
				packed = packXml(saveEngineToXML()),
				rev = 1,
				undoStack = {},
				redoStack = {},
			}
			ctx.activeSlot = slotName
			return slots[slotName]
		end
		local targetXml = getSlotXml(slots[slotName])
		ctx.loadEngineFromXML(targetXml, slotName)
		targetXml = nil
		ctx.activeSlot = slotName
		return slots[slotName]
	end

	local function pushUndoSnapshot(slotEntry)
		local snap = packXml(saveEngineToXML())
		table.insert(slotEntry.undoStack, snap)
		if #slotEntry.undoStack > ctx.MAX_HISTORY then
			table.remove(slotEntry.undoStack, 1)
		end
		slotEntry.redoStack = {}
	end

	local function finalizeSlotMutation(slotEntry)
		refreshBuild()
		slotEntry.rev = (slotEntry.rev or 1) + 1
		setSlotXml(slotEntry, saveEngineToXML())
	end

	local function getActiveCustomModsText()
		local build = ctx.build
		local ct = build and build.configTab
		local activeSet = ct and ct.configSets and ct.configSets[ct.activeConfigSetId]
		local parts = {}
		if activeSet and type(activeSet.customModsList) == "table" then
			for _, block in ipairs(activeSet.customModsList) do
				if block.enabled ~= false and type(block.text) == "string" then
					local trimmed = block.text:match("^%s*(.-)%s*$")
					if trimmed ~= "" then
						parts[#parts + 1] = trimmed
					end
				end
			end
		end
		if #parts > 0 then
			return table.concat(parts, "\n")
		end
		local legacy = ct and ct.input and ct.input.customMods
		if type(legacy) == "string" then
			return legacy:match("^%s*(.-)%s*$")
		end
		return ""
	end

	local function setActiveCustomModsText(txt)
		local build = ctx.build
		local clean = tostring(txt or "")
		local ct = build and build.configTab
		if not ct then return end
		local activeSet = ct.configSets and ct.configSets[ct.activeConfigSetId]
		if activeSet then
			activeSet.customModsList = {
				{ title = "Default", enabled = true, text = clean },
			}
		end
		if ct.input then
			ct.input.customMods = nil
		end
	end

	local function buildStringIdMap(spec)
		local map = {}
		for nodeId, node in pairs(spec.nodes or {}) do
			if type(node) == "table" and node.stringId and type(nodeId) == "number" and nodeId < 65536 then
				map[node.stringId] = nodeId
				map[node.stringId:lower()] = nodeId
			end
		end
		return map
	end

	-- Build reverse map for GGG .build gem gameId/name -> gemData
	local gemLookupCache
	local function findGemDataByIdentifier(ident)
		if not ident or ident == "" then
			return nil
		end
		if not gemLookupCache then
			gemLookupCache = { byGameId = {}, byName = {}, byId = {} }
			for gemId, gemData in pairs(ctx.build.data.gems or {}) do
				gemLookupCache.byId[gemId] = gemData
				gemLookupCache.byId[gemId:lower()] = gemData
				if gemData.gameId then
					gemLookupCache.byGameId[gemData.gameId] = gemData
					gemLookupCache.byGameId[gemData.gameId:lower()] = gemData
				end
				if gemData.name then
					gemLookupCache.byName[gemData.name:lower()] = gemData
				end
			end
		end
		local low = tostring(ident):lower()
		return gemLookupCache.byGameId[ident]
			or gemLookupCache.byGameId[low]
			or gemLookupCache.byId[ident]
			or gemLookupCache.byId[low]
			or gemLookupCache.byName[low]
			or gemLookupCache.byName[low .. " iii"]
			or gemLookupCache.byName[low .. " ii"]
			or gemLookupCache.byName[low .. " i"]
	end

	local function parseAdditionalTextLevelQuality(text, isSupport)
		local lvl = isSupport and 1 or 20
		local qual = 0
		if type(text) == "string" and text ~= "" then
			local lMatch = text:match("[Ll]evel%s+(%d+)")
			if lMatch then lvl = tonumber(lMatch) or lvl end
			local qMatch = text:match("(%d+)%%%s+[Qq]uality")
			if qMatch then qual = tonumber(qMatch) or qual end
		end
		return lvl, qual
	end

	local function parseWeaponSetSegment(seg)
		local trimmed = type(seg) == "string" and seg:match("^%s*(.-)%s*$") or ""
		if trimmed == "" then
			return nil, nil, nil
		end
		if trimmed == "both" then
			return true, true, nil
		end
		local multi = trimmed:match("^weapon%s+sets?%s+([123i/%s,&]+)$")
		if multi then
			local s1, s2, s3 = false, false, false
			local tokens = multi:gsub("[/,&]+", " ")
			for tok in tokens:gmatch("%S+") do
				if tok == "iii" or tok == "3" then
					s3 = true
				elseif tok == "ii" or tok == "2" then
					s2 = true
				elseif tok == "i" or tok == "1" then
					s1 = true
				end
			end
			if s1 or s2 or s3 then
				return s1, s2, s3
			end
		end
		return nil, nil, nil
	end

	local function parseAdditionalTextWeaponSets(text, explicitWeaponSet)
		if explicitWeaponSet ~= nil then
			local wsNum = tonumber(explicitWeaponSet)
			if wsNum == 1 then
				return true, false, false
			elseif wsNum == 2 then
				return false, true, false
			elseif wsNum == 3 then
				return false, false, true
			end
		end
		if type(text) ~= "string" or text == "" then
			return nil, nil, nil
		end
		local low = text:lower()
		-- Prefer the trailing `| ...` metadata segment over earlier author-note prose.
		local tail = low:match("|%s*([^|]+)%s*$")
		if tail then
			local s1, s2, s3 = parseWeaponSetSegment(tail)
			if s1 ~= nil or s2 ~= nil or s3 ~= nil then
				return s1, s2, s3
			end
		end
		-- Next check if the entire string is a standalone weapon-set annotation.
		local s1, s2, s3 = parseWeaponSetSegment(low)
		if s1 ~= nil or s2 ~= nil or s3 ~= nil then
			return s1, s2, s3
		end
		return nil, nil, nil
	end

	local function reconstructItemRawFromBuildNote(noteText)
		if type(noteText) ~= "string" or noteText == "" then
			return nil
		end
		if noteText:match("^%s*Rarity:%s*%a+") or noteText:match("\nRarity:%s*%a+") then
			return noteText
		end
		-- Reconstruct from BuildExportPoE2.ItemAdditionalText PoE2 markup:
		-- e.g. "<rare>{<b>{Storm Spire\nAttuned Wand}}\n<crafted>{+80 to maximum Mana}..."
		local rarity = "RARE"
		local firstTag = noteText:match("^<([^>]+)>")
		if firstTag then
			local low = firstTag:lower():gsub("%s+", "")
			if low:find("unique") or low:find("af6025") or low:find("175,96,37") then
				rarity = "UNIQUE"
			elseif low:find("magic") or low:find("8888ff") or low:find("136,136,255") then
				rarity = "MAGIC"
			elseif low:find("normal") or low:find("c8c8c8") or low:find("200,200,200") then
				rarity = "NORMAL"
			end
		end
		local cleaned = noteText
		-- Repeatedly unwrap <tag>{inner} from innermost braces outward.
		local changed = true
		local guard = 0
		while changed and guard < 20 do
			local nextStr, count = cleaned:gsub("<[^>]+>{([^{}]*)}", "%1")
			changed = (count > 0)
			cleaned = nextStr
			guard = guard + 1
		end
		cleaned = cleaned:gsub("<[^>]+>", ""):gsub("[{}]", "")
		local lines = {}
		for line in cleaned:gmatch("[^\r\n]+") do
			local trimmed = line:match("^%s*(.-)%s*$")
			if trimmed ~= "" then
				lines[#lines + 1] = trimmed
			end
		end
		if #lines == 0 then
			return nil
		end
		-- Check whether line 1 or line 2 is a known PoE2 base item
		local baseTable = ctx.build.data.itemBasesByName or ctx.build.data.itemBases
		local baseIdx = nil
		for i = 1, math.min(3, #lines) do
			if (ctx.build.data.itemBasesByName and ctx.build.data.itemBasesByName[lines[i]])
				or (ctx.build.data.itemBases and ctx.build.data.itemBases[lines[i]]) then
				baseIdx = i
				break
			end
		end
		if not baseIdx and baseTable then
			-- Magic items (including Flasks and Charms) carry Prefix + BaseType + Suffix on line 1.
			local line1 = lines[1]
			local bestLen = 0
			for bName in pairs(baseTable) do
				if type(bName) == "string" and #bName > bestLen and #bName <= #line1 then
					local s, e = line1:find(bName, 1, true)
					if s then
						local leftOk = (s == 1) or line1:sub(s - 1, s - 1):match("%s")
						local rightOk = (e == #line1) or line1:sub(e + 1, e + 1):match("%s")
						if leftOk and rightOk then
							bestLen = #bName
						end
					end
				end
			end
			if bestLen > 0 then
				baseIdx = 1
			end
		end
		if not baseIdx then
			return nil
		end
		local outLines = { "Rarity: " .. rarity }
		if baseIdx == 1 then
			if rarity == "RARE" or rarity == "UNIQUE" then
				outLines[#outLines + 1] = "Imported Item"
			end
			outLines[#outLines + 1] = lines[1]
		else
			outLines[#outLines + 1] = lines[1]
			outLines[#outLines + 1] = lines[baseIdx]
		end
		outLines[#outLines + 1] = "Implicits: 0"
		for i = baseIdx + 1, #lines do
			outLines[#outLines + 1] = lines[i]
		end
		return table.concat(outLines, "\n")
	end

	local function applyCharacterOptions(params)
		if not params then return end
		local build = ctx.build
		local tree = build.spec and build.spec.tree
		if params.className and tree then
			local targetClass = tostring(params.className):lower()
			local matchedCid
			for cid, c in pairs(tree.classes or {}) do
				if type(c) == "table" and c.name and c.name:lower() == targetClass then
					matchedCid = cid
					break
				end
			end
			if not matchedCid then
				error("Unknown PoE2 class '" .. tostring(params.className) .. "'", 0)
			end
			build.spec:SelectClass(matchedCid)
		end
		if params.ascendancy and tree then
			local targetAsc = tostring(params.ascendancy):lower()
			if targetAsc == "none" or targetAsc == "" then
				build.spec:SelectAscendClass(0)
			else
				local c = tree.classes[build.spec.curClassId]
				local matchedAid
				for aid, a in ipairs((c and c.classes) or {}) do
					if (a.name and a.name:lower() == targetAsc) or (a.internalId and a.internalId:lower() == targetAsc) then
						matchedAid = aid
						break
					end
				end
				if not matchedAid then
					-- Also allow matching ascendancy directly without passing className first!
					for cid, cls in pairs(tree.classes or {}) do
						if type(cls) == "table" and cls.classes then
							for aid, a in ipairs(cls.classes) do
								if (a.name and a.name:lower() == targetAsc) or (a.internalId and a.internalId:lower() == targetAsc) then
									build.spec:SelectClass(cid)
									matchedAid = aid
									break
								end
							end
						end
						if matchedAid then break end
					end
				end
				if not matchedAid then
					error("Unknown PoE2 ascendancy '" .. tostring(params.ascendancy) .. "'", 0)
				end
				build.spec:SelectAscendClass(matchedAid)
			end
		end
		if params.level ~= nil then
			local lvl = tonumber(params.level)
			if not lvl or lvl < 1 or lvl > 100 then
				error("Invalid character level (must be 1..100)", 0)
			end
			build.characterLevel = math.floor(lvl)
			build.characterLevelAutoMode = false
		end
		if params.name and params.name ~= "" then
			build.buildName = tostring(params.name)
		end
	end

	local CAMPAIGN_DONE_LEVEL = 65
	local function claimFixedCampaignQuests(planning)
		local build = ctx.build
		if not planning and build.characterLevel < CAMPAIGN_DONE_LEVEL then return end

		-- A partial selection records player progress. Only repair fully unchecked exports.
		local quests = ctx.extractQuestRewardsInfo()
		local fixed = {}
		for _, q in ipairs(quests) do
			if q.kind == "fixed" and not q.key:lower():find("qimah", 1, true) then
				if q.selected then return end
				fixed[#fixed + 1] = q
			end
		end
		if #fixed == 0 then return end

		local config = build.configTab
		local rewards = {}
		for i, q in ipairs(fixed) do
			config.input[q.key] = true
			rewards[i] = q.reward
		end
		ctx.applyQuestInputs(config.input)
		config:BuildModList()
		if planning then return end
		refreshBuild()
		config.campaignRewardWarning = string.format(
			"Enabled %d fixed campaign quest rewards left unselected in the export "
			.. "(level >= %d implies a finished campaign): %s. Choice rewards were left unchanged.",
			#fixed, CAMPAIGN_DONE_LEVEL, table.concat(rewards, ", "))
	end

	local function replaceSlotBuild(slotName, loadBuild, errorPrefix, syncTag)
		local previousXml, previousName = saveEngineToXML(), ctx.build.buildName
		local previousWarning = ctx.build.configTab.campaignRewardWarning
		local ok, importedXml, character, stats = pcall(function()
			loadBuild()
			local meta = ctx.build.savers.Poe2Brain
			if not (meta and meta.preserveQuestRewards) then
				claimFixedCampaignQuests()
				-- Replays must preserve subsequent edits, including clearing every reward.
				ctx.setPoe2BrainMeta({ preserveQuestRewards = true })
			end
			return saveEngineToXML(), ctx.extractCharacterInfo(), ctx.extractStatsTable()
		end)
		if not ok then
			ctx.loadEngineFromXML(previousXml, previousName)
			-- The warning belongs to this import and is deliberately absent from exported XML.
			ctx.build.configTab.campaignRewardWarning = previousWarning
			error(errorPrefix .. ": " .. tostring(importedXml), 0)
		end
		local slots = ctx.slots
		if ctx.activeSlot ~= slotName then
			setSlotXml(slots[ctx.activeSlot], previousXml, slots[ctx.activeSlot] and slots[ctx.activeSlot].syncTag)
		end
		local entry = slots[slotName]
		if entry then
			local prevPacked = (ctx.activeSlot == slotName) and packXml(previousXml) or entry.packed
			if prevPacked then
				table.insert(entry.undoStack, prevPacked)
				if #entry.undoStack > ctx.MAX_HISTORY then
					table.remove(entry.undoStack, 1)
				end
			end
			entry.redoStack = {}
			entry.rev = (entry.rev or 1) + 1
		else
			entry = {
				name = slotName,
				packed = nil,
				rev = 1,
				undoStack = {},
				redoStack = {},
			}
			slots[slotName] = entry
		end
		ctx.activeSlot = slotName
		setSlotXml(entry, importedXml, syncTag)
		return {
			slot = slotName,
			rev = entry.rev,
			character = character,
			stats = stats,
		}
	end

	local function weaponSlotForSet(slot, number)
		local hand = slot:match("^Weapon [12]")
		if not hand then return slot end
		return hand .. (number == 2 and " Swap" or number == 3 and " Set 3" or "")
	end

	-- An item ID shared across sets represents one physical weapon, even when
	-- the selected skill uses a different set from the one shown in Items.
	function ctx.sharedWeaponSlots(slot)
		local slots = ctx.build.itemsTab.slots
		local result = { slot }
		local id = slots[slot].selItemId
		if id and id ~= 0 and slot:match("^Weapon [12]") then
			for set = 1, ctx.getWeaponSetCount(ctx.build) do
				local other = weaponSlotForSet(slot, set)
				if other ~= slot and slots[other] and slots[other].selItemId == id then
					result[#result + 1] = other
				end
			end
		end
		return result
	end

	function ctx.activeSharedWeaponSlot(slot)
		if not ctx.slotWeaponSetNumber(slot) or not ctx.build.itemsTab.slots[slot] then return slot end
		for _, other in ipairs(ctx.sharedWeaponSlots(slot)) do
			if ctx.slotWeaponSetNumber(other) == ctx.build.calcsTab.mainEnv.weaponSet then
				return other
			end
		end
		return slot
	end

	local function resolveCompatibleSlot(item, explicitSlot)
		local build = ctx.build
		if explicitSlot and explicitSlot ~= "" then
			if not build.itemsTab.slots[explicitSlot] then
				error("Unknown equipment slot '" .. tostring(explicitSlot) .. "'", 0)
			end
			return explicitSlot
		end
		local okP, primary = pcall(function() return item:GetPrimarySlot() end)
		if okP and primary and build.itemsTab.slots[primary] then
			return weaponSlotForSet(primary, build.calcsTab.mainEnv.weaponSet)
		end
		for _, slotCtrl in ipairs(build.itemsTab.orderedSlots or {}) do
			if build.itemsTab:IsItemValidForSlot(item, slotCtrl.slotName) then
				return slotCtrl.slotName
			end
		end
		error("Could not auto-detect compatible slot for item base '" .. tostring(item.baseName) .. "'", 0)
	end

	local function getWeaponSetCount(build)
		local itemsTab = build and build.itemsTab
		if itemsTab and type(itemsTab.GetWeaponSetCount) == "function" then
			local ok, cnt = pcall(itemsTab.GetWeaponSetCount, itemsTab)
			if ok and type(cnt) == "number" and cnt >= 2 then
				return cnt
			end
		end
		return 2
	end

	local function getActiveWeaponSet(build)
		local itemSet = build and build.itemsTab and build.itemsTab.activeItemSet
		if type(itemSet) ~= "table" then
			return 1
		end
		if type(itemSet.weaponSet) == "number" then
			return itemSet.weaponSet
		end
		return itemSet.useSecondWeaponSet and 2 or 1
	end

	local function setActiveWeaponSet(build, weaponSet)
		local itemSet = build and build.itemsTab and build.itemsTab.activeItemSet
		if type(itemSet) ~= "table" then
			return
		end
		local ws = tonumber(weaponSet) or 1
		if type(itemSet.weaponSet) == "number" or (build.itemsTab and type(build.itemsTab.GetWeaponSetCount) == "function") then
			itemSet.weaponSet = ws
		else
			itemSet.useSecondWeaponSet = (ws == 2)
		end
	end

	local function slotWeaponSetNumber(slotName)
		local s = tostring(slotName or "")
		if s:match("^Weapon [12] Set 3") then
			return 3
		end
		if s:match("^Weapon [12] Swap") then
			return 2
		end
		if s == "Weapon 1" or s == "Weapon 2" or s:match("^Weapon [12] ") then
			return 1
		end
		return nil
	end

	local function isInactiveWeaponSlot(slotName, activeSet)
		local ws = slotWeaponSetNumber(slotName)
		return ws ~= nil and ws ~= (tonumber(activeSet) or 1)
	end

	local function selectedGem(group)
		local skill = group.displaySkillList and group.displaySkillList[group.mainActiveSkill or 1]
		return skill and skill.activeEffect.srcInstance or group.gemList[1]
	end

	local function isSupport(gem)
		local effect = gem.gemData and gem.gemData.grantedEffect or gem.grantedEffect
		return effect and effect.support
	end

	local function gemName(gem)
		return gem.gemData and gem.gemData.name or gem.nameSpec or gem.skillId
	end

	-- PoB2 crashes when an enabled minion main skill is not usable in the calculated weapon set
	-- (granted by another set's weapon, or limited to that set). Returns the group to measure instead:
	-- that skill in this set, else the first usable group (false without one), and for another skill
	-- the names of the main and the measured skill. nil keeps the main skill.
	function ctx.minionGroupForWeaponSet(build, weaponSet)
		local groups, flag = build.skillsTab.socketGroupList, "set" .. weaponSet
		local main, skill = groups[build.mainSocketGroup], build.calcsTab.mainEnv.player.mainSkill
		if not (main and main.enabled and skill and skill.minion) or main[flag] ~= false then return nil end
		local mainGem = skill.activeEffect.srcInstance or main.gemList[1]
		local fallback, fallbackGem
		for i, group in ipairs(groups) do
			local gem = group.gemList[1] and selectedGem(group)
			if gem and gem.enabled and not isSupport(gem) and group.enabled and group[flag] ~= false then
				if gem.skillId == mainGem.skillId then return i end
				if not fallback then fallback, fallbackGem = i, gem end
			end
		end
		return fallback or false, gemName(mainGem), fallback and gemName(fallbackGem)
	end

	-- Whether PoB2 takes the off-hand item away when `item` goes into the main hand slot.
	local function displacesOffhand(tab, slotName, item, offhand, offhandSlot)
		local key = "poe2brainCandidate"
		tab.items[key] = item
		local set = setmetatable({ [slotName] = { selItemId = key } }, { __index = tab.activeItemSet })
		local ok, fits = pcall(tab.IsItemValidForSlot, tab, offhand, offhandSlot, set)
		tab.items[key] = nil
		return ok and not fits
	end

	-- Name of the group's skill if it goes away with the replaced item, and whether the character
	-- has no other source of it. A granted group does not survive without its grant.
	function ctx.skillLostWithItem(build, groupIndex, slotName, previous, item)
		local tab, groups = build.itemsTab, build.skillsTab.socketGroupList
		local group = groups[groupIndex]
		local offhandSlot = slotName:gsub("^Weapon 1", "Weapon 2")
		local offhand = offhandSlot ~= slotName and tab.items[tab.slots[offhandSlot].selItemId]
		if offhand and not displacesOffhand(tab, slotName, item, offhand, offhandSlot) then offhand = nil end
		-- An off-hand shared with another weapon set stays there.
		local function isGone(g)
			return previous and g.source == previous.modSource
				or offhand and g.source == offhand.modSource and g.slot == offhandSlot
		end
		if not (group and isGone(group) and (group.slot == slotName or group.slot == offhandSlot)) then return nil end
		for _, grant in ipairs(item.grantedSkills) do
			if grant.skillId == group.gemList[1].skillId then return nil end
		end
		local gem = selectedGem(group)
		local flag = "set" .. (ctx.slotWeaponSetNumber(slotName) or build.calcsTab.mainEnv.weaponSet)
		local last = true
		for _, other in ipairs(groups) do
			if not isGone(other) and other.enabled then
				for _, otherGem in ipairs(other.gemList) do
					if otherGem.skillId == gem.skillId and otherGem.enabled then
						if other[flag] ~= false then return nil end
						last = false
					end
				end
			end
		end
		return gemName(gem), last
	end

	ctx.jsonObj = jsonObj
	ctx.getWeaponSetCount = getWeaponSetCount
	ctx.getActiveWeaponSet = getActiveWeaponSet
	ctx.setActiveWeaponSet = setActiveWeaponSet
	ctx.slotWeaponSetNumber = slotWeaponSetNumber
	ctx.isInactiveWeaponSlot = isInactiveWeaponSlot
	ctx.writeFrame = writeFrame
	ctx.zlib = zlib
	ctx.zlibVer = zlibVer
	ctx.realDeflate = realDeflate
	ctx.realInflate = realInflate
	ctx.safeNum = safeNum
	ctx.minElementalMaxHit = minElementalMaxHit
	ctx.actorDpsStat = actorDpsStat
	ctx.stripPobColorCodes = stripPobColorCodes
	local function indexUniqueTemplates(uniquesTable)
		-- Index PoB's raw templates deterministically by canonical sorted (title, baseName)
		-- composite key so same-name uniques on different bases never overwrite each other
		-- in Lua hash order, while preserving a deterministic single-key title fallback.
		ctx.uniqueText = {}
		ctx.uniqueTextByComposite = {}
		if type(uniquesTable) ~= "table" then
			return
		end
		local collectedUniques = {}
		for _, group in pairs(uniquesTable) do
			if type(group) == "table" then
				for _, raw in pairs(group) do
					if type(raw) == "string" then
						local title, baseName = nil, nil
						for line in raw:gmatch("[^\r\n]+") do
							local trimmed = line:match("^%s*(.-)%s*$")
							if trimmed ~= "" then
								if not title then
									title = trimmed
								else
									baseName = trimmed
									break
								end
							end
						end
						if title then
							collectedUniques[#collectedUniques + 1] = {
								title = title,
								baseName = baseName or "",
								raw = raw,
							}
						end
					end
				end
			end
		end
		table.sort(collectedUniques, function(a, b)
			if a.title ~= b.title then return a.title < b.title end
			if a.baseName ~= b.baseName then return a.baseName < b.baseName end
			return a.raw < b.raw
		end)
		for _, entry in ipairs(collectedUniques) do
			local compKey = entry.title .. "|" .. entry.baseName
			if ctx.uniqueTextByComposite[compKey] == nil then
				ctx.uniqueTextByComposite[compKey] = entry.raw
			end
			if entry.baseName ~= "" and ctx.uniqueText[compKey] == nil then
				ctx.uniqueText[compKey] = entry.raw
			end
			if ctx.uniqueText[entry.title] == nil then
				ctx.uniqueText[entry.title] = entry.raw
			end
		end
	end

	ctx.indexUniqueTemplates = indexUniqueTemplates
	ctx.padBase64 = padBase64
	ctx.getTradeStatTextMap = getTradeStatTextMap
	ctx.DEFAULT_SLOT_BASES = DEFAULT_SLOT_BASES
	ctx.closeAllPopups = closeAllPopups
	ctx.packXml = packXml
	ctx.unpackXml = unpackXml
	ctx.packedXmlBytes = packedXmlBytes
	ctx.teardownActiveBuild = teardownActiveBuild
	ctx.refreshBuild = refreshBuild
	ctx.resetEngineToNewBuild = resetEngineToNewBuild
	ctx.setPoe2BrainMeta = setPoe2BrainMeta
	ctx.rememberSourceSkillGroup = rememberSourceSkillGroup
	ctx.loadEngineFromXML = loadEngineFromXML
	ctx.saveEngineToXML = saveEngineToXML
	ctx.setSlotXml = setSlotXml
	ctx.getSlotXml = getSlotXml
	ctx.normalizeSlotName = normalizeSlotName
	ctx.ensureSlot = ensureSlot
	ctx.pushUndoSnapshot = pushUndoSnapshot
	ctx.finalizeSlotMutation = finalizeSlotMutation
	ctx.getActiveCustomModsText = getActiveCustomModsText
	ctx.setActiveCustomModsText = setActiveCustomModsText
	ctx.buildStringIdMap = buildStringIdMap
	ctx.findGemDataByIdentifier = findGemDataByIdentifier
	ctx.parseAdditionalTextLevelQuality = parseAdditionalTextLevelQuality
	ctx.parseAdditionalTextWeaponSets = parseAdditionalTextWeaponSets
	ctx.reconstructItemRawFromBuildNote = reconstructItemRawFromBuildNote
	ctx.applyCharacterOptions = applyCharacterOptions
	ctx.claimFixedCampaignQuests = claimFixedCampaignQuests
	ctx.replaceSlotBuild = replaceSlotBuild
	ctx.resolveCompatibleSlot = resolveCompatibleSlot
end
