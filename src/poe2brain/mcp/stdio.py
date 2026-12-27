# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Serve static discovery from the generated catalog, then transfer stdio to FastMCP."""

from __future__ import annotations

import json
import os
import sys


def resolve_profile(profile: str | None, choices: tuple[str, ...]) -> str:
    name = (profile or os.getenv("POE2BRAIN_MCP_PROFILE", "")).strip().lower() or "core"
    if name not in choices:
        raise ValueError(f"Unsupported MCP profile {name!r}; expected one of {choices}")
    return name


def _client_info(info: dict) -> bool:
    for key in ("name", "version", "title", "websiteUrl"):
        if not isinstance(info.get(key, ""), str):
            return False
    icons = info.get("icons", [])
    if not isinstance(icons, list):
        return False
    for icon in icons:
        if not isinstance(icon, dict) or not isinstance(icon.get("src"), str):
            return False
        sizes = icon.get("sizes", [])
        if not isinstance(icon.get("mimeType", ""), str) or not isinstance(sizes, list):
            return False
        if not all(isinstance(size, str) for size in sizes):
            return False
    return True


def _capabilities(caps: dict) -> bool:
    # FastMCP validates these nested objects before accepting initialize.
    roots = caps.get("roots", {})
    if not isinstance(roots, dict) or not isinstance(roots.get("listChanged", False), bool):
        return False
    for key in ("sampling", "elicitation", "experimental", "tasks"):
        value = caps.get(key, {})
        if not isinstance(value, dict) or not all(isinstance(v, dict) for v in value.values()):
            return False
    requests = caps.get("tasks", {}).get("requests", {})
    return all(
        isinstance(item, dict) and all(isinstance(v, dict) for v in item.values())
        for item in requests.values()
    )


def _discovery_request(line: str, initialized: bool) -> dict | None:
    """Leave unknown messages, invalid parameters and out-of-order requests to the SDK."""
    try:
        request = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return None
    method = request.get("method")
    params = request.get("params")
    if not isinstance(method, str) or (params is not None and not isinstance(params, dict)):
        return None
    if method == "notifications/initialized":
        return request if initialized and "id" not in request else None
    if type(request.get("id")) not in (str, int):
        return None
    params = params or {}
    meta = params.get("_meta", {})
    if not isinstance(meta, dict) or "task" in params:
        return None
    if not isinstance(meta.get("progressToken", ""), (str, int)):
        return None
    if method == "initialize":
        if initialized:
            return None
        match params:
            case {
                "protocolVersion": str() | int(),
                "clientInfo": {"name": str(), "version": str()} as info,
                "capabilities": dict() as capabilities,
            }:
                if _client_info(info) and _capabilities(capabilities):
                    return request
        return None
    if method == "ping" or (initialized and isinstance(params.get("cursor", ""), str)):
        return request
    return None


async def _serve_session(
    profile: str, handshake: list[str], first: str, protocol_version: str | None = None
) -> None:
    import anyio
    from mcp.server.stdio import stdio_server
    from mcp.types import JSONRPCError, JSONRPCResponse

    from poe2brain.mcp.common import get_mcp_server

    async def lines():
        # Keep the very same text buffer: it may already contain pipelined requests.
        for line in handshake:
            yield line
        yield first
        async for line in anyio.wrap_file(sys.stdin):
            yield line

    server = get_mcp_server(profile)._mcp_server
    options = server.create_initialization_options()
    async with stdio_server(stdin=lines(), stdout=anyio.wrap_file(sys.stdout)) as (reader, writer):
        if not handshake:
            await server.run(reader, writer, options)
            return

        # Replay the client's original capabilities. Consume only the already-sent
        # initialize response, before forwarding any other SDK messages.
        send, replies = anyio.create_memory_object_stream()
        async with anyio.create_task_group() as group, replies, writer:
            group.start_soon(server.run, reader, send, options)
            replay = await replies.receive()
            if isinstance(replay.message.root, JSONRPCError):
                raise RuntimeError(f"FastMCP rejected initialization: {replay.message.root.error}")
            if protocol_version is not None:
                negotiated = (
                    replay.message.root.result.get("protocolVersion")
                    if isinstance(replay.message.root, JSONRPCResponse)
                    else None
                )
                if negotiated != protocol_version:
                    raise RuntimeError(
                        f"FastMCP negotiated protocolVersion {negotiated!r}, "
                        f"expected {protocol_version!r}"
                    )
            async for reply in replies:
                await writer.send(reply)


def _handoff(
    profile: str, handshake: list[str], first: str, protocol_version: str | None = None
) -> None:
    import anyio

    from poe2brain.mcp.common import _start_mcp_background_updater, run_with_service_cleanup

    _start_mcp_background_updater()
    run_with_service_cleanup(
        lambda: anyio.run(_serve_session, profile, handshake, first, protocol_version)
    )


def _parse_profile(argv: list[str], profiles: dict) -> str | None:
    if not argv:
        return None
    import argparse

    full_count = len(profiles["full"]["tools/list"]["tools"])
    core_count = len(profiles["core"]["tools/list"]["tools"])
    parser = argparse.ArgumentParser(prog="poe2brain-mcp")
    parser.add_argument(
        "--profile",
        choices=profiles,
        help=(
            f"MCP tool profile: 'full' (all {full_count} tools) or 'core' "
            f"({core_count} core tools, default). Overrides POE2BRAIN_MCP_PROFILE."
        ),
    )
    return parser.parse_args(argv).profile


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    with open(os.path.join(os.path.dirname(__file__), "discovery.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    profiles = manifest["profiles"]
    flag = _parse_profile(sys.argv[1:] if argv is None else argv, profiles)
    profile = resolve_profile(flag, tuple(profiles))
    results = profiles[profile]
    hello = results["initialize"]
    league = manifest["league"]
    hello["instructions"] = hello["instructions"].replace(
        league, os.getenv("POE2BRAIN_LEAGUE", league)
    )

    handshake: list[str] = []
    negotiated_protocol: str | None = None
    for line in sys.stdin:
        request = _discovery_request(line, bool(handshake))
        if request is not None and request["method"] == "notifications/initialized":
            if len(handshake) == 1:
                handshake.append(line)
            continue
        if request is None or request["method"] not in results:
            _handoff(profile, handshake, line, negotiated_protocol)
            return
        method = request["method"]
        if method == "initialize":
            handshake.append(line)
            version = request["params"]["protocolVersion"]
            if version in manifest["protocols"]:
                hello["protocolVersion"] = version
            negotiated_protocol = hello["protocolVersion"]
        response = {"jsonrpc": "2.0", "id": request["id"], "result": results[method]}
        print(json.dumps(response, ensure_ascii=False, separators=(",", ":")), flush=True)
