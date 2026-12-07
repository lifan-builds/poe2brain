# Stdio MCP Server Handshake & Tool Catalog

## Sub-features
- JSON-lines stdio `initialize` handshake & `serverInfo` version/URL check
- `tools/list` returning the full 61-tool poe2brain MCP catalog
- Pure JSON-RPC stdout (FastMCP info logs confined to stderr)

## How to get to it (user POV)
An MCP host (Antigravity, Cursor, Claude, Codex, Windsurf) launches `poe2brain-mcp` over stdio and discovers all tools without stdout corruption or Windows CMD popups.

## Driving it with stdio JSON-RPC
```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
      POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
      uv run poe2brain-mcp \
  > "$P2B_EVIDENCE/mcp-tools.jsonl"
```
Verify: Every line in `mcp-tools.jsonl` parses as valid JSON-RPC, line 1 reports `result.serverInfo.name == "poe2brain"` with the expected version, and line 2 returns 61 tools in `result.tools`.

## Gotchas
- Include `{"jsonrpc":"2.0","method":"notifications/initialized"}` between `initialize` and `tools/list` per the MCP lifecycle spec.
- Never let print statements or logging leak onto stdout in `poe2brain-mcp`; FastMCP logs belong strictly on stderr.
