-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Build summary and audit metadata, and item rebuilds on mode changes.

return function(ctx, core, items)
	local methods = ctx.methods
	local appendUnique = core.appendUnique
	local itemHasRune = items.itemHasRune

	-- Collect active quality-clamped items & 1.0 import resilience metadata for get_build_summary / audit_build.
	local function collectOverlay10Report(build)
		local meta = build and build.savers and build.savers.Poe2Brain
		local unmodeled = {}
		for _, value in ipairs(meta and meta.unmodeled10Elements or {}) do
			unmodeled[#unmodeled + 1] = value
		end
		local renamed = meta and meta.renamedGems10 or {}
		local clamped = {}
		local itemsTab = build and build.itemsTab
		if itemsTab and type(itemsTab.orderedSlots) == "table" then
			for _, slot in ipairs(itemsTab.orderedSlots) do
				if slot and (slot.selItemId or 0) ~= 0 then
					local item = itemsTab.items and itemsTab.items[slot.selItemId]
					if item then
						if type(item._p10QualityClamped) == "table" then
							clamped[#clamped + 1] = {
								slot = slot.slotName,
								name = item.name or item.baseName or "",
								originalQuality = item._p10QualityClamped.original,
								clampedQuality = item._p10QualityClamped.clamped,
							}
						end
						if type(item._p10ProxyBaseFrom) == "string" and item._p10ProxyBaseFrom ~= "" then
							appendUnique(unmodeled, "unknown_base:" .. item._p10ProxyBaseFrom .. " -> proxy:" .. tostring(item.baseName or ""))
						end
					end
				end
			end
		end
		return unmodeled, renamed, clamped
	end

	-- Intercept methods.get_build_summary and methods.audit_build when stats.lua registers them later,
	-- without modifying stats.lua.
	do
		local existingMt = getmetatable(methods) or {}
		local prevNewIndex = existingMt.__newindex
		existingMt.__newindex = function(tbl, key, val)
			if (key == "get_build_summary" or key == "audit_build") and type(val) == "function" then
				local wrapped = function(params)
					local out = val(params)
					if type(out) == "table" and ctx.build then
						local unmodeled, renamed, clamped = collectOverlay10Report(ctx.build)
						out.hasNative10Data = core.hasNative10Data == true
						out.unmodeled10Elements = unmodeled
						out.renamedGems10 = renamed
						out.qualityClampedItems = clamped
					end
					return out
				end
				rawset(tbl, key, wrapped)
				return
			end
			if type(prevNewIndex) == "function" then
				prevNewIndex(tbl, key, val)
			else
				rawset(tbl, key, val)
			end
		end
		setmetatable(methods, existingMt)
	end

	-- Rebuild items whose parsed state depends on 1.0 overlay (quality > 50, reworked uniques,
	-- Targes, Rune of Liberation, Melancholy Jewels).
	local function rebuildOverlayAffectedItems(build)
		if not build or not build.itemsTab or type(build.itemsTab.items) ~= "table" then
			return
		end
		for _, item in pairs(build.itemsTab.items) do
			if type(item) == "table" and item.base then
				local isTarge = item.base.tags and item.base.tags.str_dex_shield == true
				local isTimeLostJewel = item.type == "Jewel" and type(item.raw) == "string" and item.raw:lower():find("upgrades radius to very large", 1, true) ~= nil
				local isUnique = item.rarity == "UNIQUE" or item.rarity == "RELIC"
				local isHighQuality = (item._p10BaseQuality ~= nil and item._p10BaseQuality > 50)
					or (item.quality ~= nil and item.quality > 50)
					or item._p10QualityClamped ~= nil
				local hasLibRune = item._p10HasRuneOfLiberation == true
					or itemHasRune(item, "Rune of Liberation")
					or itemHasRune(item, "Rune of Acrobatics")
				if isTarge or isTimeLostJewel or isUnique or isHighQuality or hasLibRune then
					if isTimeLostJewel and item.ParseRaw and item.raw then
						pcall(item.ParseRaw, item, item.raw)
					elseif item.BuildModList then
						pcall(item.BuildModList, item)
					end
				end
			end
		end
	end

	return rebuildOverlayAffectedItems
end
