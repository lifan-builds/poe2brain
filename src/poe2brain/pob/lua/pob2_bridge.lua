-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- pob2_bridge.lua
-- Persistent headless PathOfBuilding-PoE2 JSON-RPC 2.0 bridge bootstrap & module orchestrator.

local stdout = io.stdout
local stderr = io.stderr

local function logStderr(...)
	local n = select("#", ...)
	local parts = {}
	for i = 1, n do
		parts[i] = tostring((select(i, ...)))
	end
	stderr:write(table.concat(parts, "\t"), "\n")
	stderr:flush()
end

-- Reserve stdout strictly for newline-delimited JSON-RPC frames.
_G.print = logStderr

-- Tune LuaJIT GC aggressively BEFORE loading PoB2 TreeData / ModCache so dead startup
-- parse tables are collected incrementally instead of inflating the OS heap watermark.
collectgarbage("setpause", 110)
collectgarbage("setstepmul", 300)

local ffi = require("ffi")

if ffi.os == "Windows" then
	ffi.cdef[[
int _chdir(const char *path);
char *_getcwd(char *buffer, int maxlen);
void *OpenProcess(uint32_t dwDesiredAccess, int bInheritHandle, uint32_t dwProcessId);
uint32_t WaitForSingleObject(void *hHandle, uint32_t dwMilliseconds);
int CloseHandle(void *hObject);
]]
else
	ffi.cdef[[
int chdir(const char *path);
char *getcwd(char *buf, size_t size);
int getppid(void);

struct pob2_pollfd {
	int   fd;
	short events;
	short revents;
};
int poll(struct pob2_pollfd *fds, unsigned int nfds, int timeout);
long read(int fd, void *buf, size_t count);
]]
end

ffi.cdef[[
typedef struct pob2_z_stream_s {
	const uint8_t *next_in;
	unsigned int   avail_in;
	unsigned long  total_in;
	uint8_t       *next_out;
	unsigned int   avail_out;
	unsigned long  total_out;
	const char    *msg;
	void          *state;
	void          *zalloc;
	void          *zfree;
	void          *opaque;
	int            data_type;
	unsigned long  adler;
	unsigned long  reserved;
} pob2_z_stream;

int deflateInit2_(pob2_z_stream *strm, int level, int method, int windowBits, int memLevel, int strategy, const char *version, int stream_size);
int deflate(pob2_z_stream *strm, int flush);
int deflateEnd(pob2_z_stream *strm);
int inflateInit2_(pob2_z_stream *strm, int windowBits, const char *version, int stream_size);
int inflate(pob2_z_stream *strm, int flush);
int inflateEnd(pob2_z_stream *strm);
const char *zlibVersion(void);
]]

-- Resolve absolute directory containing pob2_bridge.lua BEFORE changing CWD into POB2_SRC_DIR,
-- normalizing Windows and POSIX path separators so module loading works identically everywhere.
local function getCurrentDir()
	local buf = ffi.new("char[4096]")
	local res = (ffi.os == "Windows") and ffi.C._getcwd(buf, 4096) or ffi.C.getcwd(buf, 4096)
	if res ~= nil then
		return (ffi.string(res):gsub("\\", "/"))
	end
	return "."
end

local function resolveBridgeDir()
	local src = debug.getinfo(1, "S").source or ""
	if src:sub(1, 1) == "@" then
		src = src:sub(2)
	end
	src = src:gsub("\\", "/")
	local dir = src:match("^(.*)/[^/]+$")
	if dir == nil then
		dir = getCurrentDir()
	elseif dir == "" then
		dir = "/"
	elseif dir:match("^%a:$") then
		dir = dir .. "/"
	else
		local isAbs = (dir:sub(1, 1) == "/") or (dir:match("^%a:/") ~= nil)
		if not isAbs then
			local cwd = getCurrentDir():gsub("/+$", "")
			dir = cwd .. "/" .. dir:gsub("^%./", "")
		end
	end
	if #dir > 1 and not dir:match("^%a:/$") then
		dir = dir:gsub("/+$", "")
	end
	return dir
end

local bridgeDir = resolveBridgeDir()
local bridgeDirSep = (bridgeDir:sub(-1) == "/") and "" or "/"

local checkParentAlive
if ffi.os == "Windows" then
	local parentHandle = nil
	local envPpid = tonumber(os.getenv("POE2BRAIN_PARENT_PID") or "")
	if envPpid and envPpid > 0 then
		local okK, k32 = pcall(ffi.load, "kernel32")
		if okK and k32 then
			local h = k32.OpenProcess(0x00100000, 0, envPpid) -- SYNCHRONIZE
			if h ~= nil then
				parentHandle = { k32 = k32, handle = h }
			end
		end
	end
	checkParentAlive = function()
		if parentHandle ~= nil then
			-- WAIT_TIMEOUT = 0x00000102; any other return means parent exited
			if parentHandle.k32.WaitForSingleObject(parentHandle.handle, 0) ~= 0x00000102 then
				os.exit(0)
			end
		end
	end
else
	local INITIAL_PPID = ffi.C.getppid()
	checkParentAlive = function()
		local curPpid = ffi.C.getppid()
		if curPpid ~= INITIAL_PPID or (INITIAL_PPID > 1 and curPpid <= 1) then
			os.exit(0)
		end
	end
end

local pobSrcDir = os.getenv("POB2_SRC_DIR") or (arg and arg[1])
if pobSrcDir and pobSrcDir ~= "" then
	local rc = (ffi.os == "Windows") and ffi.C._chdir(pobSrcDir) or ffi.C.chdir(pobSrcDir)
	if rc ~= 0 then
		stderr:write("[pob2_bridge] Failed to chdir to POB2_SRC_DIR: " .. tostring(pobSrcDir) .. "\n")
		os.exit(1)
	end
end

package.path = "../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

if type(_G.utf8) ~= "table" then
	local okU, utf8Mod = pcall(require, "lua-utf8")
	if not okU then
		okU, utf8Mod = pcall(require, "utf8")
	end
	if okU and type(utf8Mod) == "table" then
		_G.utf8 = utf8Mod
	else
		stderr:write("[pob2_bridge] Missing lua-utf8 C module in LUA_CPATH\n")
		os.exit(1)
	end
end

local dkjson = require("dkjson")

local ctx = {
	stdout = stdout,
	stderr = stderr,
	ffi = ffi,
	dkjson = dkjson,
	logStderr = logStderr,
	checkParentAlive = checkParentAlive,
	bridgeDir = bridgeDir,
	methods = {},
	MAX_HISTORY = 5,
	slots = {},
	activeSlot = "main",
	shouldExit = false,
}

local function loadBridgeModule(name)
	local path = bridgeDir .. bridgeDirSep .. "modules/" .. name .. ".lua"
	assert(loadfile(path))()(ctx)
end

-- Load zlib/deflate/inflate + core utilities before booting PoB2 headless.
loadBridgeModule("helpers")

-- Self-retiring TreeData/1_0 virtual overlay:
-- If upstream PathOfBuilding-PoE2 already ships native TreeData/1_0/tree.lua, yield 100% with zero hooks.
-- Otherwise serve bundled GGG 1.0.0 tree_1_0.lua.gz lazily on demand when a 1_0 build loads.
do
	local origIoOpen = io.open
	local nativeHandle = origIoOpen("TreeData/1_0/tree.lua", "r")
	if nativeHandle then
		nativeHandle:close()
		ctx.hasNativeTree10 = true
		ctx.tree10OverlayActive = false
	else
		ctx.hasNativeTree10 = false
		local overlayGzPath = os.getenv("POE2BRAIN_TREE_1_0_LUA_GZ")
		local gzProbe = overlayGzPath and overlayGzPath ~= "" and origIoOpen(overlayGzPath, "rb") or nil
		if gzProbe then
			gzProbe:close()
			ctx.tree10OverlayActive = true
			local cachedTree10Lua = nil
			io.open = function(path, mode)
				if path == "TreeData/1_0/tree.lua" and (mode == nil or mode == "r" or mode == "rb") then
					if not cachedTree10Lua then
						local f = origIoOpen(overlayGzPath, "rb")
						if not f then
							return nil, "Failed to open bundled tree_1_0.lua.gz"
						end
						local rawGz = f:read("*a")
						f:close()
						cachedTree10Lua = ctx.realInflate(rawGz)
					end
					local consumed = false
					return {
						read = function()
							if consumed then
								return nil
							end
							consumed = true
							return cachedTree10Lua
						end,
						close = function() return true end,
					}
				end
				return origIoOpen(path, mode)
			end
		else
			ctx.tree10OverlayActive = false
		end
	end
end

-- PoB2 #2619: the cache already combines all affixes per socket. The first-pass
-- loop must visit each matching socket once instead of breaking after the first.
-- Only preload the affected CalcSetup version, leaving the checkout untouched.
do
	local path = "Modules/CalcSetup.lua"
	local file = assert(io.open(path, "r"))
	local source = file:read("*a")
	file:close()
	local patched, count = source:gsub(
		"(%-%- Run first pass radius jewels.-)"
			.. "(local cache = ([^\r\n]+)%s+if not cache or .-refreshJewelStatCache%(env%))"
			.. "(%s+end.-modList:CopyList%(cache%.notableModList%)%s+end)%s+break",
		"local appliedSockets\n%1if not appliedSockets or not appliedSockets[rad.nodeId] then\n"
			.. "appliedSockets = appliedSockets or {}\n"
			.. "appliedSockets[rad.nodeId] = true\n%2\ncache = %3%4\nend"
	)
	-- PoB2 #2761 now supplies wildcard attacks. When both an equipment
	-- default and a separate active group have supports, keep both links.
	local attacks
	patched, attacks = patched:gsub("if group and legacyGroup then", [[
		if group and legacyGroup and group.source == "Default Attack" and not legacyGroup.source
			and #group.gemList > 1 and #legacyGroup.gemList > 1 then
			legacyGroup = nil
		end
		if group and legacyGroup then]])
	if count == 1 or attacks == 1 then
		package.preload["Modules.CalcSetup"] = assert(loadstring(patched, "@" .. path))
	end
end

-- Boot PathOfBuilding-PoE2 headless environment.
-- Note: HeadlessWrapper.lua executes _SimpleGraphic.def.lua, which defines no-op Deflate/Inflate,
-- so we pre-load _SimpleGraphic.def.lua, override Deflate/Inflate BEFORE Launch.lua runs OnInit,
-- and leave continuousIntegrationMode false so ModCache.lua loads normally!
local bootT0 = os.clock()
local bootOk, bootErr = pcall(function()
	dofile("_SimpleGraphic.def.lua")
	function ConPrintf(fmt, ...)
		-- #2778 logs once per skill per calculation, displacing real diagnostics.
		if fmt ~= "minionTypes: %d, undeadMinionTypes %d" then
			logStderr(string.format(fmt, ...))
		end
	end
	_G.Deflate = function(d, isGzip)
		local ok, res = pcall(ctx.realDeflate, d, isGzip)
		if ok then return res end
		logStderr("[pob2_bridge] Deflate error:", res)
		return nil, tostring(res)
	end
	_G.Inflate = function(d)
		local ok, res = pcall(ctx.realInflate, d)
		if ok then return res end
		logStderr("[pob2_bridge] Inflate error:", res)
		return nil, tostring(res)
	end

	__callbackTable__ = {}
	function runCallback(name, ...)
		if __callbackTable__[name] then
			return __callbackTable__[name](...)
		elseif __mainObject__ and __mainObject__[name] then
			return __mainObject__[name](__mainObject__, ...)
		end
	end

	local origRequire = require
	function require(name)
		if name == "lcurl.safe" then
			return nil
		end
		return origRequire(name)
	end

	checkParentAlive()
	dofile("Launch.lua")
	__mainObject__.continuousIntegrationMode = false
	runCallback("OnInit")
	if ctx.tree10OverlayActive and type(treeVersions) == "table" and not treeVersions["1_0"] then
		treeVersions["1_0"] = { display = "1_0", num = 1.0 }
		if type(treeVersionList) == "table" then
			treeVersionList[#treeVersionList + 1] = "1_0"
		end
	end
	runCallback("OnFrame")
	if ctx.tree10OverlayActive and type(data) == "table" and type(data.unarmedWeaponData) == "table" then
		local baseCrit = (data.characterConstants and data.characterConstants["unarmed_base_critical_strike_chance"] or 500) / 100
		if not data.unarmedWeaponData[3] then
			-- Duelist (Str/Dex hybrid, matches Mercenary unarmed baseline until upstream PoB2 ships 1.0 Data.lua)
			data.unarmedWeaponData[3] = { type = "None", AttackRate = 1.65, CritChance = baseCrit, PhysicalMin = 2, PhysicalMax = 6 }
		end
		if not data.unarmedWeaponData[4] then
			-- Shadow (Dex/Int hybrid, matches Monk unarmed baseline until upstream PoB2 ships 1.0 Data.lua)
			data.unarmedWeaponData[4] = { type = "None", AttackRate = 1.65, CritChance = baseCrit, PhysicalMin = 2, PhysicalMax = 5 }
		end
		if not data.unarmedWeaponData[5] then
			data.unarmedWeaponData[5] = { type = "None", AttackRate = 1.65, CritChance = baseCrit, PhysicalMin = 2, PhysicalMax = 6 }
		end
	end
	if __mainObject__.promptMsg then
		error("PoB2 startup promptMsg: " .. tostring(__mainObject__.promptMsg), 0)
	end
	checkParentAlive()
end)

if not bootOk then
	stderr:write("[pob2_bridge] Boot failed: " .. tostring(bootErr) .. "\n")
	os.exit(1)
end

ctx.bootSeconds = os.clock() - bootT0
local mainObj = __mainObject__.main
mainObj.disableDevAutoSave = true

-- Cancel PoB2's background GUI dropdown coroutine (`LoadItems`) and release unused
-- Unique/Rare GUI template catalogs so subsequent OnFrame calls never parse ~1,500
-- Item instances into memory.
if mainObj.onFrameFuncs then
	mainObj.onFrameFuncs["LoadItems"] = nil
	mainObj.onFrameFuncs["FirstFrame"] = nil
end
if mainObj.uniqueDB then
	if mainObj.uniqueDB.list then wipeTable(mainObj.uniqueDB.list) end
	mainObj.uniqueDB.loading = nil
end
if mainObj.rareDB then
	if mainObj.rareDB.list then wipeTable(mainObj.rareDB.list) end
	mainObj.rareDB.loading = nil
end
if data then
	-- Keep PoB's raw templates, including generated uniques, without building GUI items.
	-- Index deterministically by canonical sorted (title, baseName) composite key so
	-- same-name uniques on different bases (e.g. Grand Spectrum Ruby/Emerald/Sapphire)
	-- never overwrite each other in Lua hash order, while preserving single-key title fallback.
	ctx.uniqueText = {}
	ctx.uniqueTextByComposite = {}
	local collectedUniques = {}
	for _, group in pairs(data.uniques) do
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
	data.uniques = {}
	data.rares = {}
end
collectgarbage("collect")
collectgarbage("collect")

ctx.mainObj = mainObj
ctx.build = mainObj.modes["BUILD"]
ctx.data = data
ctx.common = common
-- Headless builds need tree calculations, never jewel radius textures on the first frame.
common.classes.PassiveTreeView.Draw = function() end
ctx.base64 = require("base64")
ctx.BuildExportPoE2 = require("Modules.BuildExportPoE2")
ctx.tradeHelpers = LoadModule("Classes/TradeHelpers")

local configOptionsList = LoadModule("Modules/ConfigOptions")
local configMetaByVar = {}
do
	local curSection = "General"
	for _, opt in ipairs(configOptionsList) do
		if opt.section then
			curSection = opt.section
		elseif opt.var then
			local cleanLabel = tostring(opt.label or opt.var):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", "")
			configMetaByVar[opt.var] = {
				var = opt.var,
				section = curSection,
				type = opt.type,
				label = cleanLabel,
				tooltip = type(opt.tooltip) == "string" and opt.tooltip or nil,
				defaultState = opt.defaultState,
				defaultIndex = opt.defaultIndex,
				defaultPlaceholderState = opt.defaultPlaceholderState,
				list = opt.list,
			}
		end
	end
end
configOptionsList = nil
ctx.configMetaByVar = configMetaByVar

-- Load feature modules in clean dependency order (zero global pollution).
loadBridgeModule("item_patches")
loadBridgeModule("patch_1_0_overlay")
loadBridgeModule("skills_grants")
loadBridgeModule("stats")
loadBridgeModule("calcs")
loadBridgeModule("optimizers")
loadBridgeModule("what_if")
loadBridgeModule("rpc")

-- Initialize default "main" build slot after engine patches are installed.
ctx.resetEngineToNewBuild("main")
ctx.slots["main"] = {
	name = "main",
	packed = ctx.packXml(ctx.saveEngineToXML()),
	rev = 1,
	undoStack = {},
	redoStack = {},
}

ctx.runRpcLoop()
