# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exercise discovery and the transition to FastMCP over real newline-delimited stdio."""

import asyncio
import json
import os
import subprocess
import sys

import pytest
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS
from mcp.types import LATEST_PROTOCOL_VERSION

from poe2brain.config import REPO_ROOT


def _request(method, ident=None, **params):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if ident is not None:
        message["id"] = ident
    return (json.dumps(message) + "\n").encode()


def _initialize(version, **capabilities):
    return _request(
        "initialize",
        0,
        protocolVersion=version,
        clientInfo={"name": "test", "version": "1", "icons": [{"src": "https://example.org/i"}]},
        capabilities={"roots": {"listChanged": True}, **capabilities},
    )


INITIALIZED = _request("notifications/initialized")
LIST = _request("tools/list", "目录", cursor="first", _meta={"progressToken": 0})
DISCOVERY = (
    _request("ping", "pre-init")
    + _initialize("2024-11-05")
    + INITIALIZED
    + LIST
    + _request("prompts/list", 2)
    + _request("resources/list", 3)
    + _request("resources/templates/list", 4)
    + _request("ping", 5)
)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setenv("POE2BRAIN_LEAGUE", "测试 league")


def test_manifest_matches_fastmcp():
    subprocess.run(
        [sys.executable, "scripts/generate_mcp_manifest.py", "--check"],
        cwd=REPO_ROOT,
        check=True,
    )


@pytest.mark.parametrize("profile,args", [("core", []), ("full", ["mcp"])])
def test_idle_stdio_stays_stdlib(isolated, profile, args):
    probe = """
import os, sys
if sys.argv[1] == "mcp":
    from poe2brain.cli import main
else:
    from poe2brain.mcp import main
daemon = os.getenv("POE2BRAIN_POB_AUTO_DAEMON")
main()
assert os.getenv("POE2BRAIN_POB_AUTO_DAEMON") == daemon
for module in ('mcp', 'pydantic', 'httpx', 'sqlite3', 'poe2brain.pob', 'poe2brain.mcp.common'):
    assert module not in sys.modules, module
"""
    raw = subprocess.check_output(
        [sys.executable, "-c", probe, *args, "--profile", profile], input=DISCOVERY, timeout=20
    )
    results = [json.loads(line) for line in raw.splitlines()]
    assert [r["id"] for r in results] == ["pre-init", 0, "目录", 2, 3, 4, 5]
    assert results[1]["result"]["protocolVersion"] == "2024-11-05"
    assert "测试 league" in results[1]["result"]["instructions"]
    assert results[3]["result"]["prompts"]
    assert results[4]["result"] == {"resources": []}
    assert results[5]["result"] == {"resourceTemplates": []}


@pytest.mark.parametrize("version", [*SUPPORTED_PROTOCOL_VERSIONS, "future"])
def test_protocol_negotiation(isolated, version):
    raw = subprocess.check_output(["poe2", "mcp"], input=_initialize(version), timeout=20)
    expected = LATEST_PROTOCOL_VERSION if version == "future" else version
    assert json.loads(raw)["result"]["protocolVersion"] == expected


async def _exchange(command, profile, payload, count):
    proc = await asyncio.create_subprocess_exec(
        *command,
        env={**os.environ, "POE2BRAIN_MCP_PROFILE": profile},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=1024 * 1024,
    )
    try:
        async with asyncio.timeout(30):
            # One write, including the requests immediately following the first tool call.
            proc.stdin.write(payload)
            await proc.stdin.drain()
            responses = [await proc.stdout.readline() for _ in range(count)]
            proc.stdin.close()
            assert not await proc.stdout.read()
            assert await proc.wait() == 0
            return {json.loads(line)["id"]: line for line in responses}
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


EAGER = [
    sys.executable,
    "-c",
    "from poe2brain.mcp import get_mcp_server; get_mcp_server().run()",
]


@pytest.mark.parametrize(
    "profile,command", [("core", ["poe2brain-mcp"]), ("full", ["poe2", "mcp"])]
)
async def test_pipeline_matches_live_fastmcp(isolated, profile, command):
    tool = {"name": "poe2_regex", "arguments": {"preset": "t15_safe_xp"}}
    if profile == "core":
        tool = {"name": "poe2_module", "arguments": {"action": "list"}}
    payload = (
        DISCOVERY
        + _request("tools/call", 6, **tool)
        + _request("tools/call", 7, **tool)
        + _request("ping", 8)
        + _request("tools/list", 9)
        + _request("prompts/get", 10, name="build_review", arguments={"pob_or_url": "test"})
        + _request("tools/call", 11, name="unknown")
    )
    responses = await _exchange(command, profile, payload, 13)
    assert responses == await _exchange(EAGER, profile, payload, 13)
    assert len(responses) == 13
    assert not json.loads(responses[6])["result"]["isError"]
    assert json.loads(responses[6])["result"] == json.loads(responses[7])["result"]
    assert json.loads(responses["目录"])["result"] == json.loads(responses[9])["result"]
    assert json.loads(responses[11])["result"]["isError"]


@pytest.mark.parametrize(
    "payload,count",
    [
        (_request("initialize", 0, protocolVersion="future"), 1),
        (_initialize("future", sampling={"tools": False}), 1),
        (_initialize("future", experimental={"foo": True}), 1),
        (_initialize("future", tasks={"requests": {"sampling": 4}}), 1),
        (_request("tools/list", 1), 1),
        (_initialize("future") + INITIALIZED + _request("tools/list", 2, cursor=1), 2),
        (_initialize("future") + INITIALIZED + _request("unknown", 3), 2),
    ],
)
async def test_sdk_errors_survive_handoff(isolated, payload, count):
    actual = await _exchange(["poe2brain-mcp"], "core", payload, count)
    assert actual == await _exchange(EAGER, "core", payload, count)
    assert any("error" in json.loads(line) for line in actual.values())
