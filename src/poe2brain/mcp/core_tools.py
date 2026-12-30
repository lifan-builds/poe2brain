# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Core companion status tool."""

from __future__ import annotations

from typing import Any

from poe2brain.mcp import common


def poe2_status(rate_limits: bool = False) -> dict[str, Any]:
    """Combined stack readiness (`poe2brain` + local `pob4agents`), gamedata DB, and GGG limits."""

    def _run() -> dict[str, Any]:
        status = common.collect_engine_status()
        result = status.model_dump(mode="json")
        if rate_limits:
            from poe2brain.http import execute_rate_limits

            result.update(execute_rate_limits())
        return result

    return common._safe_tool_call(_run, include_runtime_notices=False)
