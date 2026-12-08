# Lint, Legal/SPDX & Offline Test Gates

## Sub-features
- Ruff lint across `src/` and `tests/`
- GPL-3.0-only SPDX header, legal files, and `pyproject.toml` / `server.json` version alignment check
- Full offline pytest suite (including AST invariants, Windows no-window guard, and PoB2 integration tests)

## How to get to it (user POV)
Maintainers and CI run the deterministic offline gates before merging or tagging a release.

## Driving it with CLI
```bash
uv run ruff check .
uv run python scripts/check_legal.py
uv run pytest -q -k 'not test_live_'
```
Verify: All three commands exit `0`.

## Gotchas
- `scripts/check_legal.py` scans tracked files under `src/` (`git ls-files src/`), so stage new Python modules under `src/poe2brain/` before running it to verify their SPDX + `ATTRIBUTION.md` headers.
- Every `subprocess.run` / `subprocess.Popen` call in `src/poe2brain/` must pass `**windows_no_window_kwargs(...)` (never `DETACHED_PROCESS`), enforced by `tests/test_windows_no_window.py`.
