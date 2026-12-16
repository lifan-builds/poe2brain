-- SPDX-License-Identifier: GPL-3.0-only
-- Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
-- parse_coverage.lua <in.txt> <out.tsv>
-- Runs PoB2's own modLib.parseMod over every input line and writes "<status>\t<line>" rows
-- (ok | partial | nil | error). Run with the PoB2 `src/` directory as the working directory.

-- HeadlessWrapper clears the global `arg`, so capture the script arguments first. The LuaJIT
-- CLI sets both `arg` and `...`; the Windows lua51.dll host (poe2brain.pob.win_luajit) sets `arg`.
local ARGS = arg and { arg[1], arg[2] } or { ... }
local inPath, outPath = ARGS[1], ARGS[2]
dofile("HeadlessWrapper.lua")
local out = assert(io.open(outPath, "w"))
for line in io.lines(inPath) do
	local ok, modList, extra = pcall(modLib.parseMod, line)
	local status
	if not ok then
		status = "error"
	elseif not modList then
		status = "nil"
	elseif extra and tostring(extra):match("%S") then
		status = "partial"
	else
		status = "ok"
	end
	out:write(status, "\t", line, "\n")
end
out:close()
