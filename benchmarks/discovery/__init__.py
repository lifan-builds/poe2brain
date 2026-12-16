# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Spoiler-free blind rediscovery benchmark for the poe2brain discovery engine.

Layout:
- `schemas/`: JSON schemas for snapshots, sealed ground truth, hypotheses, MIG edges, cases and
  epoch overrides.
- `sealed/`: case specs and historical-epoch overrides. GT-side only; never mounted by engines.
- `snapshot_builder.py`: materializes fixtures + sealed ground truth from read-only SQLite.
- `evaluator/`: hash-sealed scoring, MIG critical-edge recall and the zero-hardcoding audit.
- `runners.py`: baseline (current sleeper scanner) and oracle hypothesis runs.
"""
