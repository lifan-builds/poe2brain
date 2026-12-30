# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import os
import re
import tempfile
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from poe2brain.config import GameRealm
from poe2brain.models.enums import AffixSide as AffixSide

_DELIMITER_SPLIT_RE = re.compile(r"[,;\n]+")
_BUDGET_AMOUNT_RE = re.compile(
    r"^\s*([+-]?[0-9]+(?:\.[0-9]+)?)\s*(d|div|divine|divines|ex|exalt|exalted|exalteds)?\s*$",
    re.IGNORECASE,
)


def coerce_str_list(
    val: Sequence[str] | str | None,
    *,
    split_delimiters: bool = False,
    dedupe: bool = False,
) -> list[str]:
    """Coerce an optional string or sequence into stripped non-empty strings."""
    if val is None:
        return []
    raw_items = [val] if isinstance(val, str) else [str(x) for x in val]
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        parts = _DELIMITER_SPLIT_RE.split(item) if split_delimiters else [item]
        for part in parts:
            cleaned = part.strip()
            if not cleaned:
                continue
            if dedupe:
                if cleaned in seen:
                    continue
                seen.add(cleaned)
            out.append(cleaned)
    return out


def parse_unified_budget(
    raw: str | float | int | None,
    *,
    default_unit: Literal["ex", "div"] = "ex",
) -> tuple[float, Literal["ex", "div"]] | None:
    """Parse a currency budget (`'500'`, `'500ex'`, `'5d'`, `'5div'`) into `(amount, unit)`."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("Budget must be a finite positive number, not a boolean.")
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Budget must be a finite positive number, got {raw!r}.")
        return val, default_unit
    if not isinstance(raw, str):
        raise ValueError(f"Unsupported budget value {raw!r}.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    m = _BUDGET_AMOUNT_RE.match(cleaned)
    if not m:
        raise ValueError(
            f"Unsupported budget format {raw!r} (expected e.g. '500', '500ex', '5d', or '5div')."
        )
    val = float(m.group(1))
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"Budget must be positive, got {raw!r}.")
    unit_raw = m.group(2)
    if not unit_raw:
        return val, default_unit
    unit: Literal["ex", "div"] = "div" if unit_raw.lower().startswith("d") else "ex"
    return val, unit


class Poe2Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class PricedReport(Poe2Model):
    """Where crafting prices came from and how old the market sample is."""

    price_source: str = "unpriced"
    prices_as_of: str | None = None
    price_age_hours: float | None = None
    price_region: str | None = None


class SaleType(StrEnum):
    SECURABLE = "securable"
    WHISPER = "whisper"
    UNKNOWN = "unknown"


class StatRollRange(Poe2Model):
    min: float
    max: float


def parse_version_tuple(raw: str | None) -> tuple[int, ...]:
    """Parse dotted numeric version strings (e.g. '1.0.1' -> (1, 0, 1))."""
    if not raw:
        return ()
    parts = [int(p) for p in re.findall(r"\d+", str(raw))]
    return tuple(parts)


def write_atomic(path: Path, text: str, *, overwrite: bool = True) -> None:
    """Atomically write UTF-8 text to disk using a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp_poe2brain_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if overwrite:
            os.replace(tmp_name, path)
        else:
            os.link(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


class Pob4AgentsStatus(Poe2Model):
    repo: str = "Path-of-Agents/pob4agents"
    detected: bool = False
    binary_path: str | None = None
    version: str | None = None
    min_recommended_version: str = "0.3.0"
    version_ok: bool | None = None
    runtime_dir: str | None = None
    engine_dir: str | None = None
    engine_ready: bool = False
    tree_1_0_ready: bool = False
    daemon_running: bool = False
    capabilities: list[str] = Field(default_factory=list)
    compatibility_warnings: list[str] = Field(default_factory=list)
    install_hint: str | None = None


class EngineStatus(Poe2Model):
    version: str
    attribution: str = (
        "Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)"
    )
    license: str = "GPL-3.0-only"
    patch: str
    default_league: str | None
    game_realm: GameRealm | None = None
    cache_dir: str
    bundled_data_dir: str
    gamedata_db_ready: bool
    companion_of: str = "Path-of-Agents/pob4agents"
    tool_count: int = 15
    browser_impersonation: bool = False
    pob4agents: Pob4AgentsStatus = Field(default_factory=Pob4AgentsStatus)
    dual_stack_ready: bool = False
