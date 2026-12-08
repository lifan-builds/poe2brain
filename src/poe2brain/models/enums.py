# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Stdlib-only game enums shared by Pydantic models and zero-import CLI fast paths."""

from __future__ import annotations

from enum import StrEnum


class AffixSide(StrEnum):
    PREFIX = "prefix"
    SUFFIX = "suffix"
    IMPLICIT = "implicit"
    ENCHANT = "enchant"
    SOCKETABLE = "socketable"
    CORRUPTED = "corrupted"
    SKILL = "skill"
    NONE = "none"


class ItemRarity(StrEnum):
    NORMAL = "normal"
    MAGIC = "magic"
    RARE = "rare"
    UNIQUE = "unique"
    GEM = "gem"
    CURRENCY = "currency"
    QUEST = "quest"
