---
name: verify-poe2brain
description: Isolated E2E verification for poe2brain (CLI, doctor, stdio MCP, offline gates).
disable-model-invocation: true
triggers: [user]
---

# Verify poe2brain

Never mutate real user caches, filter folders, or AI client configs; never read `POESESSID`.

```bash
export P2B_EVIDENCE="${TMPDIR:-/tmp}/verify-p2b-$(date +%s)"
export P2B_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/verify-p2b.XXXXXX")"
mkdir -p "$P2B_EVIDENCE" "$P2B_SCRATCH/home" "$P2B_SCRATCH/cache"
export P2B_ENV="HOME=$P2B_SCRATCH/home POE2BRAIN_CACHE_DIR=$P2B_SCRATCH/cache POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1"

env $P2B_ENV uv run poe2 --version
env $P2B_ENV uv run poe2 version --json > "$P2B_EVIDENCE/version.json"
env $P2B_ENV uv run poe2 doctor --json > "$P2B_EVIDENCE/doctor.json"
env $P2B_ENV uv run poe2 wiki search "spirit" --json > "$P2B_EVIDENCE/wiki-search.json"
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | env $P2B_ENV uv run poe2brain-mcp > "$P2B_EVIDENCE/mcp-tools.jsonl"
uv run ruff check . && uv run python scripts/check_legal.py && uv run pytest -q -k 'not test_live_'
rm -rf "$P2B_SCRATCH"
```

Verify exit `0`: `version.json` (`gamedata_db_ready == true`, `GPL-3.0-only`), non-empty `wiki-search.json`, offline `doctor.json` (`pob2_missing` expected in scratch cache), pure JSON-RPC `mcp-tools.jsonl` (`serverInfo.name == "poe2brain"`, registered tool catalog). Stage new `src/` files before `check_legal.py`.
