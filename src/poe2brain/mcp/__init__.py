# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from poe2brain.mcp.stdio import main

__all__ = ["get_mcp_server", "main"]


def __getattr__(name: str) -> object:
    if name == "_MCP_TOOL_REGISTRY":
        from poe2brain.mcp.common import full_registry

        return full_registry()
    if name in {"mcp", "get_mcp_server"}:
        from poe2brain.mcp.common import get_mcp_server

        return get_mcp_server() if name == "mcp" else get_mcp_server
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
