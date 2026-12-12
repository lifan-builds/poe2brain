-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- Path of Exile 2 1.0.0 ("Conquerors of Wraeclast") calculation overlay and import hooks.
-- Official reference: https://pathofexile2.com/community/post/683

return function(ctx)
	local methods = ctx.methods
	-- The bridge resolves its directory before switching to the upstream PoB2 source tree.
	local sep = ctx.bridgeDir:sub(-1) == "/" and "" or "/"
	local dir = ctx.bridgeDir .. sep .. "modules/overlay_1_0/"
	local function loadOverlayModule(name, ...)
		return assert(loadfile(dir .. name .. ".lua"))()(ctx, ...)
	end

	-- Capture the baseline and detect native data before installing any formula hooks.
	local catalog = loadOverlayModule("catalog")
	local core = loadOverlayModule("core", catalog)
	local syncAllLoadedTrees10 = loadOverlayModule("mod_parser", core)
	local items = loadOverlayModule("items", catalog, core)
	local getOverlayNodesInRadius = loadOverlayModule("calcs", catalog, core, items)
	local registerCharmExports = loadOverlayModule("imports", core)
	local rebuildOverlayAffectedItems = loadOverlayModule("report", core, items)

	if core.useSixCharmSlots() then
		registerCharmExports()
	end

	local function applyPatchOverlayMode(newMode, opts)
		local requested = core.parseOverlayMode(newMode)
		local prevRequested = ctx.patchOverlayRequested
		local hadSixCharmSlots = core.useSixCharmSlots()
		ctx.patchOverlayRequested = requested
		local build = ctx.build
		local effective = core.getEffectivePatchOverlay()
		local changed = (prevRequested ~= requested)
		if core.useSixCharmSlots() and not hadSixCharmSlots then
			registerCharmExports()
		end
		if core.useSixCharmSlots() and build and build.itemsTab then
			core.ensureOverlayCharmSlots(build.itemsTab)
		end
		if changed or (opts and opts.forceRefresh) then
			if GlobalCache and GlobalCache.cachedData then
				wipeGlobalCache()
			end
			syncAllLoadedTrees10(build)
			if build and build.configTab and type(build.configTab.BuildModList) == "function" then
				pcall(build.configTab.BuildModList, build.configTab)
			end
			rebuildOverlayAffectedItems(build)
			if not (opts and opts.skipRefresh) and build then
				ctx.refreshBuild()
			end
		end
		return {
			requested = requested,
			effective = effective,
			changed = changed,
			treeVersion = core.getTreeVersion(build),
			hasNative10Data = core.hasNative10Data,
			autoDisabledByNativeData = core.hasNative10Data and requested == "1.0",
		}
	end

	methods.set_patch_overlay = function(params)
		params = params or {}
		local slotName = ctx.normalizeSlotName(params, "slot")
		if ctx.slots[slotName] then
			ctx.ensureSlot(slotName, false)
		end
		local rawMode = params.mode
		if rawMode == nil then rawMode = params.patchOverlay end
		if rawMode == nil then rawMode = params.overlay end
		if rawMode == nil and params.enabled ~= nil then rawMode = params.enabled end
		local info = applyPatchOverlayMode(rawMode, { forceRefresh = params.forceRefresh == true })
		return {
			ok = true,
			slot = slotName,
			requested = info.requested,
			patchOverlay = info.effective,
			changed = info.changed,
			treeVersion = info.treeVersion,
			hasNative10Data = info.hasNative10Data,
			autoDisabledByNativeData = info.autoDisabledByNativeData,
			stats = ctx.extractStatsTable(),
		}
	end

	ctx.REMOVED_SUPPORTS_1_0 = catalog.REMOVED_SUPPORTS_1_0
	ctx.parseOverlayMode = core.parseOverlayMode
	ctx.getEffectivePatchOverlay = core.getEffectivePatchOverlay
	ctx.isPatch10OverlayActive = core.isPatch10OverlayActive
	ctx.is10SocketBoundRune = core.is10SocketBoundRune
	ctx.useSixCharmSlots = core.useSixCharmSlots
	ctx.ensureOverlayCharmSlots = core.ensureOverlayCharmSlots
	ctx.getOverlayNodesInRadius = getOverlayNodesInRadius
	ctx.applyPatchOverlayMode = applyPatchOverlayMode
end
