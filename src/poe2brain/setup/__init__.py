# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-JSON MCP setup, skill installer, and environment doctor."""

from __future__ import annotations

from poe2brain.setup.doctor import run_doctor
from poe2brain.setup.mcp_clients import (
    CORE_MCP_TOOL_NAMES,
    SUPPORTED_MCP_CLIENTS,
    SUPPORTED_MCP_PROFILES,
    build_mcp_server_entry,
    detect_installed_clients,
    resolve_uv_executable,
    setup_mcp_clients,
)

__all__ = [
    "CORE_MCP_TOOL_NAMES",
    "SUPPORTED_MCP_CLIENTS",
    "SUPPORTED_MCP_PROFILES",
    "build_mcp_server_entry",
    "detect_installed_clients",
    "resolve_uv_executable",
    "run_doctor",
    "setup_mcp_clients",
]
