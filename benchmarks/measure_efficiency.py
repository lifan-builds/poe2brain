# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline CLI and MCP benchmark. Run at the repository root after bootstrapping PoB2."""

import asyncio
import json
import os
import shlex
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from poe2brain.config import get_pob2_paths

BUILD = "tests/fixtures/iceshot_code.txt"
CORPUS = "tests/fixtures/sample_builds.json.gz"
LEAGUE = "Forbidden Rites"
TRADE = "--preset ms_boots --stat life:65 --offline"
CLI = [
    "--help",
    "version",
    "status",
    "wiki search Poison",
    f"pob load {BUILD}",
    "pob audit",
    "pob supports",
    "pob tree",
    f"trade search {TRADE}",
    f"trade link {TRADE}",
    'craft odds --base "Gold Ring" --target life --offline-prices',
    "perf",
    f'ninja search --league "{LEAGUE}"',
]
MCP = {
    "status": {},
    "search_knowledge": {"query": "Poison"},
    "pob_load": {"source": BUILD},
    "pob_audit": {},
    "pob_supports": {},
    "pob_tree": {},
    "trade_link": {"preset": "ms_boots", "stats": ["life:65"], "live": False},
    "craft_odds": {"base": "Gold Ring", "target": ["life"], "offline_prices": True},
    "ninja_search": {"league": LEAGUE},
}


def report(label, times, data):
    size = len(data) if isinstance(data, bytes) else "-"
    print(f"{label}\t{times[0]:.3f}\t{statistics.median(times[1:]):.3f}\t{size}", flush=True)


def measure(label, func, repeats=5):
    times = []
    for _ in range(repeats + 1):
        start = time.perf_counter()
        data = func()
        times.append((time.perf_counter() - start) * 1000)
    report(label, times, data)


def cli():
    for command in CLI:
        argv = ["poe2"]
        if command.startswith("ninja"):
            # Use the same checked-in corpus for CLI and MCP.
            code = (
                "from pathlib import Path; from poe2brain.mcp import common; "
                f"common.get_ninja_service().corpus_path=Path({CORPUS!r}); "
                "from poe2brain.cli import main; main()"
            )
            argv = [sys.executable, "-c", code]
        argv.extend(shlex.split(command))
        if command != "--help":
            argv.append("--json")
        measure(command, lambda args=argv: subprocess.check_output(args, timeout=120))


def services():
    from poe2brain.knowledge.regex.catalog import get_mod_catalog
    from poe2brain.knowledge.service import KnowledgeService
    from poe2brain.trade.ee2_bundle import get_default_bundle

    service = KnowledgeService()
    measure("knowledge", lambda: service.search("Poison"), 20)
    db = service.db.connection
    statements = []
    db.set_trace_callback(statements.append)
    try:
        service.search("Poison")
    finally:
        db.set_trace_callback(None)
    for sql in statements:
        if not sql.startswith("--"):
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql)]
            print(" ".join(sql.split()), plan, file=sys.stderr)
    measure("bundle", get_default_bundle)
    measure("catalog", get_mod_catalog)


async def mcp():
    from poe2brain.mcp import common

    common.get_ninja_service().corpus_path = Path(CORPUS)
    for profile in ("core", "full"):
        server = common.get_mcp_server(profile)
        tools = [t.model_dump(by_alias=True, exclude_none=True) for t in await server.list_tools()]
        wire = json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode()
        print(profile, "json.dumps", len(json.dumps(tools)), "compact", len(wire))
    for name, args in MCP.items():
        times = []
        for _ in range(4):
            start = time.perf_counter()
            response = await server.call_tool("poe2_" + name, args)
            times.append((time.perf_counter() - start) * 1000)
        data = response[0].text.encode()
        if "error" in json.loads(data):
            raise ValueError(data)
        report("poe2_" + name, times, data)


if __name__ == "__main__":
    # Only the bootstrapped runtime is shared. Keep slots, logs and sockets temporary.
    runtime = get_pob2_paths().root_dir
    with tempfile.TemporaryDirectory() as scratch:
        os.environ.update(
            HOME=scratch,
            POE2BRAIN_CACHE_DIR=scratch,
            POE2BRAIN_POB2_DIR=str(runtime),
            POE2BRAIN_LOG="0",
            POE2BRAIN_NO_UPDATE_CHECK="1",
            POE2BRAIN_NO_AUTO_UPDATE="1",
        )
        os.environ.pop("POE2BRAIN_POB_SOCKET", None)
        print("workload\tfirst_ms\tmedian_ms\tbytes")
        try:
            cli()
            services()
            asyncio.run(mcp())
        finally:
            subprocess.run(["poe2", "pob", "daemon", "stop", "--json"], stdout=subprocess.DEVNULL)
