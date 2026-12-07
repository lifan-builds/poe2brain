#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Build the optional native Rust crafting solver accelerator (`poe2_craft_core`).
# Pass `--wasm` to also compile the browser `wasm32-unknown-unknown` binary.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CRATE_DIR="${REPO_ROOT}/rust/poe2_craft_core"

BUILD_WASM=0
for arg in "$@"; do
  case "${arg}" in
    --wasm) BUILD_WASM=1 ;;
    *)
      echo "usage: $0 [--wasm]" >&2
      exit 2
      ;;
  esac
done

export PATH="${HOME}/.cargo/bin:${PATH}"

if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo not found on PATH; install Rust (https://rustup.rs) or use the pure-Python fallback." >&2
  exit 1
fi

echo "[build_craft_core] Building release cdylib in ${CRATE_DIR}..."
cargo build --manifest-path "${CRATE_DIR}/Cargo.toml" --release

if [ "${BUILD_WASM}" -eq 1 ]; then
  echo "[build_craft_core] Building wasm32-unknown-unknown (--profile wasm)..."
  cargo build --manifest-path "${CRATE_DIR}/Cargo.toml" --target wasm32-unknown-unknown --profile wasm
fi

if [ -x "${REPO_ROOT}/.venv/bin/python" ]; then
  "${REPO_ROOT}/.venv/bin/python" -c \
    "from poe2brain.crafting._linalg import has_native_craft_core; assert has_native_craft_core(); print('[build_craft_core] Verified native poe2_craft_core loaded in .venv')"
fi
