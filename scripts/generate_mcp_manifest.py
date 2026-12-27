# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regenerate the stdio discovery responses from real in-memory FastMCP sessions."""

import argparse
import json
import os
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

OUTPUT = Path(__file__).resolve().parents[1] / "src/poe2brain/mcp/discovery.json"


async def discover(profile: str) -> dict:
    from poe2brain.mcp import get_mcp_server

    server = get_mcp_server(profile)._mcp_server
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        async with anyio.create_task_group() as group:
            group.start_soon(server.run, *server_streams, server.create_initialization_options())
            async with ClientSession(*client_streams) as client:
                results = {
                    "initialize": await client.initialize(),
                    "ping": await client.send_ping(),
                    "tools/list": await client.list_tools(),
                    "prompts/list": await client.list_prompts(),
                    "resources/list": await client.list_resources(),
                    "resources/templates/list": await client.list_resource_templates(),
                }
            group.cancel_scope.cancel()
    return {
        method: result.model_dump(mode="json", by_alias=True, exclude_none=True)
        for method, result in results.items()
    }


async def generate() -> str:
    from poe2brain.config import DEFAULT_LEAGUE
    from poe2brain.setup.mcp_clients import SUPPORTED_MCP_PROFILES

    manifest = {
        "protocols": SUPPORTED_PROTOCOL_VERSIONS,
        "league": DEFAULT_LEAGUE,
        "profiles": {name: await discover(name) for name in SUPPORTED_MCP_PROFILES},
    }
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    os.environ.pop("POE2BRAIN_LEAGUE", None)
    content = anyio.run(generate)
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != content:
            raise SystemExit("Run uv run python scripts/generate_mcp_manifest.py")
    else:
        OUTPUT.write_text(content, encoding="utf-8", newline="\n")
