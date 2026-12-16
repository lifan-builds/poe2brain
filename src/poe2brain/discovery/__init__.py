# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Independent hidden-mechanism & bug-class discovery engine (Phase 2).

Layer 1 (`mig`) normalizes a spoiler-free game-rules snapshot into a typed Mechanic Interaction
Graph using only generic parsers. Every extractor keys on eids and text templates, never on
entity names (enforced by `benchmarks/discovery/evaluator/zero_hardcoding_audit.py`).
"""
