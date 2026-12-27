# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Check the built CLI and MCP launchers outside the checkout on Windows and POSIX."""

import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
            POE2BRAIN_POB2_DIR=str(Path(scratch) / "pob2"),
            POE2BRAIN_NO_UPDATE_CHECK="1",
            POE2BRAIN_NO_AUTO_UPDATE="1",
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
        assert Path(status["bundled_data_dir"]).name == "_data"
        doctor = run("poe2brain", "doctor")
        assert doctor["patch"] == status["patch"]
        assert [issue["code"] for issue in doctor["issues"]] == ["pob2_missing"], doctor
        assert run("poe2brain", "wiki", "search", "spirit")
        setup = run("poe2brain", "setup-mcp", "--client", "opencode", "--dry-run")
        entry = setup["entry"]
        assert "--directory" not in entry["args"]
        assert "poe2brain-mcp" in (entry["command"] + " ".join(entry["args"]))
        for args, profile, call_params, expected_key in (
            (
                ["poe2brain-mcp"],
                "core",
                {"name": "poe2_module", "arguments": {"action": "list"}},
                "modules",
            ),
            (
                ["poe2", "mcp"],
                "full",
                {"name": "poe2_regex", "arguments": {"preset": "t15_safe_xp"}},
                "regex",
            ),
        ):
            call_req = json.dumps(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": call_params},
                separators=(",", ":"),
            ).encode("utf-8")
            raw = subprocess.check_output(
                ["uvx", "--isolated", "--from", str(wheel), *args, "--profile", profile],
                input=(
                    b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
                    b'{"protocolVersion":"2025-06-18","capabilities":{},'
                    b'"clientInfo":{"name":"check","version":"1"}}}\n'
                    b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                    b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
                    + call_req
                    + b"\n"
                ),
                cwd=scratch,
                env=env,
                timeout=180,
            )
            hello, listing, called = map(json.loads, raw.splitlines())
            assert hello["result"]["serverInfo"]["version"] == version
            names = {tool["name"] for tool in listing["result"]["tools"]}
            assert "poe2_status" in names and ("poe2_module" in names) == (profile == "core")
            assert not called["result"].get("isError"), called
            payload = json.loads(called["result"]["content"][0]["text"])
            assert expected_key in payload, payload
        print(f"Isolated wheel {version} ready for patch {doctor['patch']}")


if __name__ == "__main__":
    main()
