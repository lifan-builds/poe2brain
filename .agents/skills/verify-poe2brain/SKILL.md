---
name: verify-poe2brain
description: "End-to-end verification for poe2brain (CLI readiness, doctor diagnostics, stdio MCP server handshake, and offline quality gates). Use whenever proving behavior changes in poe2brain."
disable-model-invocation: true
triggers: [user]
---

# Verify poe2brain

Keep verification strictly isolated and out-of-game: never mutate the user's real cache, PoE2 loot filter folder, or AI client configs, and never read `POESESSID`.

## Launch

Isolate `HOME` and `POE2BRAIN_CACHE_DIR` in a temporary scratch directory and disable background update checks:

```bash
export P2B_EVIDENCE="${TMPDIR:-/tmp}/verify-p2b-evidence-$(date +%s)"
export P2B_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/verify-p2b-scratch.XXXXXX")"
mkdir -p "$P2B_EVIDENCE" "$P2B_SCRATCH/home" "$P2B_SCRATCH/cache"
export POE2BRAIN_NO_UPDATE_CHECK=1
export POE2BRAIN_NO_AUTO_UPDATE=1
```

Use `uv run poe2` for CLI checks and `uv run poe2brain-mcp` for the stdio MCP server (from the `poe2brain/` repo root).

## Doctor

```bash
env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 version --json > "$P2B_EVIDENCE/version.json"

env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 doctor --json > "$P2B_EVIDENCE/doctor.json"
```

Verify exit code `0`, valid JSON, `gamedata_db_ready == true`, and matching `version` + `GPL-3.0-only` attribution in `version.json`. Under a fresh scratch `POE2BRAIN_CACHE_DIR`, `pob2_runtime_ready` is expected to be `false` (`issues[0].code == "pob2_missing"`) because the headless PoB2 runtime is intentionally absent from the empty temp cache.

## Drive

- **Version & offline CLI probe:** Run `uv run poe2 --version` and an isolated `uv run poe2 wiki search "spirit" --json` to confirm bundled SQLite FTS queries work offline with zero cache mutation outside `$P2B_SCRATCH`.
- **Stdio MCP handshake:** Pipe JSON-RPC `initialize` + `notifications/initialized` + `tools/list` into `uv run poe2brain-mcp` under the isolated env and verify all 61 MCP tools register with `serverInfo.name == "poe2brain"` and zero stdout noise.
- **Test, lint & legal gates:** `uv run ruff check .`, `uv run python scripts/check_legal.py`, and `uv run pytest -q -k 'not test_live_'`.

See [features/README.md](features/README.md) for per-feature user POV flows.

## Evidence

Store outputs in `$P2B_EVIDENCE/`:
- `version.json`, `doctor.json` (isolated CLI & runtime diagnostics)
- `wiki-search.json` (offline bundled gamedata probe)
- `mcp-tools.jsonl` (proving `initialize` + `tools/list` over stdio)

## Cleanup

```bash
rm -rf "$P2B_SCRATCH"
ls -la "$P2B_EVIDENCE"
```

Confirm `$P2B_EVIDENCE` survives teardown and zero stray temp cache remains.
