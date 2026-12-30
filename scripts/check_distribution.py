# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Check the built CLI and MCP launchers outside the checkout on Windows and POSIX."""

import asyncio
import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_MCP_TOOLS = {
    "poe2_filter_presets",
    "poe2_filter_generate",
    "poe2_filter_restyle",
    "poe2_filter_validate",
    "poe2_ninja_snapshots",
    "poe2_ninja_search",
    "poe2_ninja_character",
    "poe2_market_economy",
    "poe2_scan_arbitrage",
    "poe2_farming_strategy",
    "poe2_search_knowledge",
    "poe2_meta_ladder",
    "poe2_discover_combos",
    "poe2_status",
}


async def _mcp_exchange(
    cmd: list[str],
    payload: bytes,
    count: int,
    *,
    cwd: str,
    env: dict[str, str],
    timeout: float = 180.0,
) -> list[dict]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=2 * 1024 * 1024,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        async with asyncio.timeout(timeout):
            proc.stdin.write(payload)
            await proc.stdin.drain()
            lines = []
            for _ in range(count):
                line = await proc.stdout.readline()
                if not line:
                    raise RuntimeError(f"MCP process exited before sending {count} replies")
                lines.append(json.loads(line))
            proc.stdin.close()
            if hasattr(proc.stdin, "wait_closed"):
                await proc.stdin.wait_closed()
            trailing = await proc.stdout.read()
            assert not trailing, trailing
            rc = await proc.wait()
            assert rc == 0, f"MCP process exited with {rc}"
            return lines
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    wheel = ROOT / "dist" / f"poe2brain-{version}-py3-none-any.whl"
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(
            os.environ,
            HOME=scratch,
            USERPROFILE=scratch,
            APPDATA=scratch,
            POE2BRAIN_CACHE_DIR=scratch,
        )
        env.pop("PYTHONPATH", None)

        def run(*args: str) -> dict:
            raw = subprocess.check_output(
                ["uvx", "--isolated", "--from", str(wheel), *args, "--json"],
                cwd=scratch,
                env=env,
                timeout=180,
            )
            return json.loads(raw)

        status = run("poe2", "version")
        assert status["version"] == version and status["gamedata_db_ready"]
        assert status["license"] == "GPL-3.0-only" and status["patch"] != "unknown"
        assert status["tool_count"] == 14
        assert Path(status["bundled_data_dir"]).name == "_data"
        doctor = run("poe2brain", "doctor")
        assert doctor["patch"] == status["patch"]
        assert doctor["ok"], doctor
        assert run("poe2brain", "wiki", "search", "spirit")
        setup = run("poe2brain", "setup-mcp", "--client", "opencode", "--dry-run")
        entry = setup["entry"]
        assert "--directory" not in entry["args"]
        assert "poe2brain-mcp" in (entry["command"] + " ".join(entry["args"]))
        for args, profile, call_params, expected_key in (
            (
                ["poe2brain-mcp"],
                "core",
                {"name": "poe2_status", "arguments": {}},
                "gamedata_db_ready",
            ),
            (
                ["poe2", "mcp"],
                "full",
                {"name": "poe2_filter_presets", "arguments": {}},
                "visual_themes",
            ),
        ):
            call_req = json.dumps(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": call_params},
                separators=(",", ":"),
            ).encode("utf-8")
            payload_bytes = (
                b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
                b'{"protocolVersion":"2025-06-18","capabilities":{},'
                b'"clientInfo":{"name":"check","version":"1"}}}\n'
                b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
                + call_req
                + b"\n"
            )
            hello, listing, called = asyncio.run(
                _mcp_exchange(
                    ["uvx", "--isolated", "--from", str(wheel), *args, "--profile", profile],
                    payload_bytes,
                    3,
                    cwd=scratch,
                    env=env,
                    timeout=180.0,
                )
            )
            assert hello["result"]["serverInfo"]["version"] == version
            names = {tool["name"] for tool in listing["result"]["tools"]}
            assert names == EXPECTED_MCP_TOOLS, names
            assert not called["result"].get("isError"), called
            payload = json.loads(called["result"]["content"][0]["text"])
            assert expected_key in payload, payload
        print(f"Isolated wheel {version} ready for patch {doctor['patch']} (14 companion tools)")


if __name__ == "__main__":
    main()
