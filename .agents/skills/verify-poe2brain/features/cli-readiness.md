# Version, Doctor & Offline Gamedata Probe

## Sub-features
- Version, Section 7 attribution, and license output (`poe2 --version`, `poe2 version --json`)
- Offline path, `uv`, gamedata DB, and client diagnostics (`poe2 doctor --json`)
- Bundled SQLite FTS knowledge lookup (`poe2 wiki search ... --json`)

## How to get to it (user POV)
A user or CI runner checks installation health and queries bundled PoE2 gamedata without touching live APIs or mutating user caches.

## Driving it with CLI
```bash
env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 --version

env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 version --json > "$P2B_EVIDENCE/version.json"

env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 doctor --json > "$P2B_EVIDENCE/doctor.json"

env HOME="$P2B_SCRATCH/home" POE2BRAIN_CACHE_DIR="$P2B_SCRATCH/cache" \
  POE2BRAIN_NO_UPDATE_CHECK=1 POE2BRAIN_NO_AUTO_UPDATE=1 \
  uv run poe2 wiki search "spirit" --json > "$P2B_EVIDENCE/wiki-search.json"
```
Verify: All commands exit `0`, every `.json` file parses cleanly, `version.json` has `gamedata_db_ready == true`, and `wiki-search.json` returns non-empty bundled gamedata hits.

## Gotchas
- `poe2 doctor --json` is offline by default (do not pass `--offline`; use `--network` only when explicitly probing GitHub/CN mirrors).
- Under an isolated `POE2BRAIN_CACHE_DIR`, `doctor.json` reports `pob2_runtime_ready == false` (`pob2_missing`) unless PoB2 has been bootstrapped into that temp directory.
- Always set `POE2BRAIN_NO_UPDATE_CHECK=1` and `POE2BRAIN_NO_AUTO_UPDATE=1` so verification never spawns background update checks.
