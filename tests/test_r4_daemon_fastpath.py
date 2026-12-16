# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Round 4 Track 1 (`r4-daemon-rpc-fastpath`) tests:
1. Track 2 (`_fast_trade`) and Track 3 (`_fast_craft`) pre-Typer coordination hooks.
2. S10 fast invalid `--equip-slot` reject (~22ms, zero heavy imports, `POE2_INVALID_EQUIP_SLOT`).
3. In-daemon `cli_pob_exec` RPC, `_DaemonBridgeProxy` (`isinstance(..., Pob2Bridge)`),
   `SlotSummaryCache` preservation on read-only ops & invalidation on mutations.
4. Live warm-daemon zero-heavy-import CLI dispatch, exact JSON schema parity with Typer,
   `verify --fail-on-mismatch` (`rc=1`), `--apply` + `undo`/`redo`, and 0.000000% CoW drift.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from poe2brain.cli import (
    _fast_is_valid_equip_slot,
    _fast_is_valid_rune_equip_slot,
    _try_stdlib_fast_path,
)
from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.daemon import (
    _READ_ONLY_RPC_METHODS,
    Pob2SocketDaemon,
    _DaemonBridgeProxy,
)

AMAZON_FIXTURE = REPO_ROOT / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"
FORBIDDEN_HEAVY_MODULES = [
    "typer",
    "click",
    "rich",
    "pydantic",
    "httpx",
    "poe2brain.mcp",
]


def test_track2_and_track3_coordination_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """`cli/__init__.py` cleanly delegates `trade parse` and `craft` hooks & falls through."""
    seen_trade: list[list[str]] = []
    seen_craft: list[list[str]] = []

    fake_trade = types.ModuleType("poe2brain.cli._fast_trade")

    def _try_trade(argv: list[str]) -> int | None:
        seen_trade.append(list(argv))
        return 0 if "--fast-hit" in argv else None

    fake_trade.try_fast_trade = _try_trade  # type: ignore[attr-defined]

    fake_craft = types.ModuleType("poe2brain.cli._fast_craft")

    def _try_craft(argv: list[str]) -> int | None:
        seen_craft.append(list(argv))
        return 1 if "--fast-err" in argv else None

    fake_craft.try_fast_craft = _try_craft  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "poe2brain.cli._fast_trade", fake_trade)
    monkeypatch.setitem(sys.modules, "poe2brain.cli._fast_craft", fake_craft)

    assert _try_stdlib_fast_path(["trade", "parse", "--fast-hit", "--json"]) == 0
    assert seen_trade[-1] == ["trade", "parse", "--fast-hit", "--json"]

    # Returning None falls through cleanly to Typer
    assert _try_stdlib_fast_path(["trade", "parse", "--fallthrough", "--json"]) is None
    # Non-parse trade subcommands must not invoke try_fast_trade
    before_count = len(seen_trade)
    assert _try_stdlib_fast_path(["trade", "check", "--json"]) is None
    assert len(seen_trade) == before_count

    assert _try_stdlib_fast_path(["craft", "odds", "--fast-err", "--json"]) == 1
    assert seen_craft[-1] == ["craft", "odds", "--fast-err", "--json"]
    assert _try_stdlib_fast_path(["craft", "odds", "--fallthrough", "--json"]) is None

    # Missing module (`ImportError`) falls through cleanly
    monkeypatch.setitem(sys.modules, "poe2brain.cli._fast_craft", None)  # type: ignore[arg-type]
    assert _try_stdlib_fast_path(["craft", "odds", "--json"]) is None


def test_equip_slot_validators_and_s10_fast_reject(tmp_path: Path) -> None:
    """Canonical PoE2 slots pass; invalid `--equip-slot Wings` rejects in stdlib with 0 leaks."""
    for valid_slot in (
        "Weapon 1",
        "Weapon 2",
        "Weapon 1 Swap",
        "Weapon 2 Swap",
        "Helmet",
        "Body Armour",
        "Gloves",
        "Boots",
        "Amulet",
        "Ring 1",
        "Ring 2",
        "Ring 3",
        "Belt",
        "Charm 1",
        "Charm 3",
        "Flask 1",
        "Flask 2",
        "Jewel 1",
        "Jewel 55190",
        "Weapon 1 Jewel Socket 1",
        "Body Armour Jewel Socket 2",
    ):
        assert _fast_is_valid_equip_slot(valid_slot), valid_slot

    for bad_slot in ("Wings", "Back", "Cape", "Jewel abc", "Weapon 3", "Ring 9", ""):
        assert not _fast_is_valid_equip_slot(bad_slot), bad_slot

    for valid_rune in ("Weapon 1", "weapon1", "Body Armour", "body armor", "chest", "helm"):
        assert _fast_is_valid_rune_equip_slot(valid_rune), valid_rune
    assert not _fast_is_valid_rune_equip_slot("Wings")
    assert not _fast_is_valid_rune_equip_slot("Ring 1")

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")
    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }

    bad_invocations = [
        ["pob", "eval-item", "--equip-slot", "Wings", "--json"],
        ["pob", "runes", "--equip-slot", "Wings", "--json"],
        ["pob", "verify", "--expect", "up", "--equip-slot", "Wings", "--json"],
        ["pob", "what-if", "--equip-slot", "Wings", "--json"],
        ["pob", "what-if", "--equip", "Wings=Rarity: Rare", "--json"],
        ["pob", "ablate", "--kind", "affix", "--equip-slot", "Wings", "--json"],
        ["pob", "equip", "--equip-slot", "Wings", "--json"],
        ["pob", "weights", "--equip-slot", "Wings", "--json"],
    ]
    for argv in bad_invocations:
        probe = (
            "import json, sys\n"
            f"sys.argv = ['poe2', *{argv!r}]\n"
            "from poe2brain.cli import main\n"
            "rc = 0\n"
            "try:\n"
            "    main()\n"
            "except SystemExit as e:\n"
            "    rc = int(e.code or 0)\n"
            f"leaked = [m for m in {FORBIDDEN_HEAVY_MODULES!r} if m in sys.modules]\n"
            "sys.stderr.write('META::' + json.dumps({'rc': rc, 'leaked': leaked}) + '\\n')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        meta = json.loads(
            next(ln for ln in proc.stderr.splitlines() if ln.startswith("META::")).split("::", 1)[1]
        )
        assert meta["rc"] == 1, f"Expected rc=1 on {argv}: {proc.stdout}"
        assert meta["leaked"] == [], f"Heavy modules leaked on {argv}: {meta['leaked']}"
        err = json.loads(proc.stdout)
        assert err["ok"] is False
        assert err["error_code"] == "POE2_INVALID_EQUIP_SLOT"
        assert err["error_type"] == "ValueError"

    # Human mode (non-JSON) also rejects fast without heavy imports
    human_proc = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "pob", "eval-item", "--equip-slot", "Wings"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert human_proc.returncode == 1
    assert "Wings" in human_proc.stderr


def test_daemon_proxy_readonly_cache_and_unknown_command(tmp_path: Path) -> None:
    """`_DaemonBridgeProxy` subclasses `Pob2Bridge`, preserves cache on reads & rejects unknown."""

    class _FakeBridge:
        def __init__(self) -> None:
            self.state_epoch = 0
            self.request_timeout = 120.0
            self.calls: list[tuple[str, dict[str, Any]]] = []

        @property
        def is_running(self) -> bool:
            return True

        def close(self) -> None:
            return None

        def call(
            self,
            method: str,
            params: Mapping[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> Any:
            _ = timeout
            p = dict(params or {})
            self.calls.append((method, p))
            if method == "get_build_summary":
                return {
                    "slot": p.get("slot", "main"),
                    "rev": 1,
                    "stats": {"FullDPS": 100_000.0, "TotalEHP": 20_000.0},
                }
            return {"ok": True}

    daemon = Pob2SocketDaemon(socket_path=tmp_path / "r4_proxy.sock", lazy=True)
    fake = _FakeBridge()
    daemon._bridge = fake  # type: ignore[assignment]
    proxy = _DaemonBridgeProxy(daemon)
    assert isinstance(proxy, Pob2Bridge)
    assert proxy.request_timeout == 120.0
    assert "probe_spirit_impacts" in _READ_ONLY_RPC_METHODS
    assert "rank_anoint_candidates" in _READ_ONLY_RPC_METHODS

    def rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        return daemon._dispatch_line(raw)

    r1 = rpc("get_build_summary", {"slot": "slot_x", "includeItemRaw": False})
    assert "result" in r1
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 1

    # Read-only spirit & anoint RPCs must NOT evict SlotSummaryCache
    assert "result" in rpc("probe_spirit_impacts", {"slot": "slot_x"})
    assert "result" in rpc("rank_anoint_candidates", {"slot": "slot_x"})
    r2 = rpc("get_build_summary", {"slot": "slot_x", "includeItemRaw": False})
    assert r2["result"] == r1["result"]
    assert sum(1 for m, _ in fake.calls if m == "get_build_summary") == 1

    # Unknown cli_pob_exec command returns JSON-RPC -32601 so client falls back cleanly
    r_unk = rpc("cli_pob_exec", {"command": "nonexistent_cmd", "args": {}})
    assert "error" in r_unk
    assert r_unk["error"]["code"] == -32601
    daemon.close()


def test_live_daemon_fastpath_parity_zero_leaks_apply_undo_and_zero_drift(
    tmp_path: Path,
) -> None:
    """Live warm-daemon end-to-end verification on repository Amazon fixture:
    - Zero heavy imports in CLI client across all daemon-routed commands.
    - Exact JSON parity with Typer CliRunner.
    - `verify --fail-on-mismatch` returns rc=1 with JSON payload.
    - 0.000000% CoW drift (stats & XML byte-identical).
    - `--apply` + `undo` + `redo` properly invalidates `SlotSummaryCache` and restores XML/stats.
    """
    poe2_bin = Path(sys.executable).parent / "poe2"
    if not poe2_bin.is_file():
        pytest.skip("poe2 console script not present alongside sys.executable")

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "realm").write_text("international\n", encoding="utf-8")
    env = {
        **os.environ,
        "POE2BRAIN_CACHE_DIR": str(cache_dir),
        "POE2BRAIN_POB2_DIR": str(get_pob2_paths().root_dir),
        "POE2BRAIN_NO_UPDATE_CHECK": "1",
    }
    ring_file = tmp_path / "sample_ring.txt"
    ring_file.write_text(
        "Rarity: RARE\nTest Ring\nIron Ring\n--------\n+20 to maximum Life\n",
        encoding="utf-8",
    )

    def run_fast_probe(argv: list[str], *, expect_rc: int = 0) -> dict[str, Any]:
        probe = (
            "import json, sys\n"
            f"sys.argv = ['poe2', *{argv!r}]\n"
            "from poe2brain.cli import main\n"
            "rc = 0\n"
            "try:\n"
            "    main()\n"
            "except SystemExit as e:\n"
            "    rc = int(e.code or 0)\n"
            f"leaked = [m for m in {FORBIDDEN_HEAVY_MODULES!r} if m in sys.modules]\n"
            "sys.stderr.write('META::' + json.dumps({'rc': rc, 'leaked': leaked}) + '\\n')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        meta = json.loads(
            next(ln for ln in proc.stderr.splitlines() if ln.startswith("META::")).split("::", 1)[1]
        )
        assert meta["rc"] == expect_rc, f"rc={meta['rc']} != {expect_rc} on {argv}: {proc.stdout}"
        assert meta["leaked"] == [], f"Heavy modules leaked on {argv}: {meta['leaked']}"
        return dict(json.loads(proc.stdout))

    def run_typer_probe(
        argv: list[str], *, expect_rc: int = 0, sock_path: str | None = None
    ) -> dict[str, Any]:
        typer_env = dict(env)
        if sock_path:
            typer_env["POE2BRAIN_POB_SOCKET"] = sock_path
        typer_code = (
            "from typer.testing import CliRunner\n"
            "from poe2brain.cli import app\n"
            f"res = CliRunner().invoke(app, {argv!r})\n"
            f"assert res.exit_code == {expect_rc}, (res.exit_code, res.output)\n"
            "print(res.stdout, end='')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", typer_code],
            capture_output=True,
            text=True,
            env=typer_env,
            check=True,
        )
        return dict(json.loads(proc.stdout))

    try:
        # 1. Start daemon and load fixture via fast-path
        start_proc = subprocess.run(
            [str(poe2_bin), "pob", "daemon", "start", "--json"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        daemon_sock = str(json.loads(start_proc.stdout)["socket_path"])
        loaded = run_fast_probe(["pob", "load", str(AMAZON_FIXTURE), "--slot", "r4_t", "--json"])
        assert loaded["slot"] == "r4_t"
        assert loaded["effective_dps"] == pytest.approx(74_826.37, abs=0.05)

        pre_stats = run_fast_probe(["pob", "stats", "--slot", "r4_t", "--full", "--json"])
        pre_xml = (cache_dir / "pob_slots" / "r4_t.xml").read_text(encoding="utf-8")

        # 2. Exact JSON parity + zero-heavy-import verification across hot commands
        parity_cases: list[tuple[list[str], int]] = [
            (["pob", "audit", "--slot", "r4_t", "--json"], 0),
            (["pob", "audit", "--slot", "r4_t", "--json", "--full"], 0),
            (["pob", "supports", "--slot", "r4_t", "--json"], 0),
            (
                [
                    "pob",
                    "what-if",
                    "--slot",
                    "r4_t",
                    "--config",
                    "conditionEnemyShocked=true",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "what-if",
                    "--slot",
                    "r4_t",
                    "--config",
                    "enemyIsBoss=Pinnacle",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "verify",
                    "--slot",
                    "r4_t",
                    "--expect",
                    "up",
                    "--config",
                    "conditionEnemyShocked=true",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "verify",
                    "--slot",
                    "r4_t",
                    "--expect",
                    "down",
                    "--fail-on-mismatch",
                    "--config",
                    "enemyIsBoss=None",
                    "--json",
                ],
                1,
            ),
            (["pob", "spirit", "--slot", "r4_t", "--json"], 0),
            (["pob", "nodes", "--slot", "r4_t", "--mode", "anoint", "--top", "5", "--json"], 0),
            (
                [
                    "pob",
                    "runes",
                    "--slot",
                    "r4_t",
                    "--equip-slot",
                    "Weapon 1",
                    "--offline-prices",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "tree",
                    "--slot",
                    "r4_t",
                    "--mode",
                    "steiner",
                    "--targets",
                    "Falcon Dive,Stimulants",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "ablate",
                    "--slot",
                    "r4_t",
                    "--kind",
                    "item",
                    "--top",
                    "5",
                    "--pairs",
                    "3",
                    "--json",
                ],
                0,
            ),
            (
                [
                    "pob",
                    "eval-item",
                    "--slot",
                    "r4_t",
                    "--equip-slot",
                    "Ring 2",
                    "--file",
                    str(ring_file),
                    "--json",
                ],
                0,
            ),
            (["pob", "calc-breakdown", "FullDPS", "--slot", "r4_t", "--json"], 0),
        ]

        for argv, exp_rc in parity_cases:
            fast_out = run_fast_probe(argv, expect_rc=exp_rc)
            typer_out = run_typer_probe(argv, expect_rc=exp_rc, sock_path=daemon_sock)
            assert fast_out == typer_out, f"JSON parity mismatch on {argv}"

        # 3. Universal output controls (--compact + --fields) work on daemon fast-path
        slim_ver = run_fast_probe(
            [
                "pob",
                "verify",
                "--slot",
                "r4_t",
                "--expect",
                "up",
                "--config",
                "conditionEnemyShocked=true",
                "--compact",
                "--fields",
                "passed,actual_direction,rolled_back",
                "--json",
            ]
        )
        assert slim_ver == {"passed": True, "actual_direction": "up", "rolled_back": True}

        # 4. 0.000000% CoW drift across stats & exported XML
        post_stats = run_fast_probe(["pob", "stats", "--slot", "r4_t", "--full", "--json"])
        post_xml = (cache_dir / "pob_slots" / "r4_t.xml").read_text(encoding="utf-8")
        assert post_stats == pre_stats
        assert post_xml == pre_xml

        # 5. Mutating `--apply` + `undo` + `redo` properly invalidates SlotSummaryCache
        audit_args = ["pob", "audit", "--slot", "r4_t", "--json"]
        before = run_fast_probe(audit_args)
        assert run_fast_probe(audit_args) == before
        applied = run_fast_probe(
            [
                "pob",
                "what-if",
                "--slot",
                "r4_t",
                "--config",
                "conditionEnemyShocked=true",
                "--apply",
                "--json",
            ]
        )
        assert applied["applied"] is True
        after_apply_stats = run_fast_probe(["pob", "stats", "--slot", "r4_t", "--full", "--json"])
        assert after_apply_stats["effective_dps"] > pre_stats["effective_dps"] * 1.15

        assert run_fast_probe(audit_args)["raw_stats"]["effective_dps"] == pytest.approx(
            after_apply_stats["effective_dps"]
        )

        undone = run_fast_probe(["pob", "undo", "--slot", "r4_t", "--json"])
        assert undone["action"] == "undo"
        after_undo_stats = run_fast_probe(["pob", "stats", "--slot", "r4_t", "--full", "--json"])
        assert after_undo_stats["effective_dps"] == pytest.approx(
            pre_stats["effective_dps"], rel=1e-9
        )

        assert run_fast_probe(audit_args)["raw_stats"] == before["raw_stats"]

        redone = run_fast_probe(["pob", "redo", "--slot", "r4_t", "--json"])
        assert redone["action"] == "redo"
        after_redo_stats = run_fast_probe(["pob", "stats", "--slot", "r4_t", "--full", "--json"])
        assert after_redo_stats["effective_dps"] == pytest.approx(
            after_apply_stats["effective_dps"], rel=1e-9
        )
    finally:
        subprocess.run(
            [str(poe2_bin), "pob", "daemon", "stop", "--json"],
            env=env,
            capture_output=True,
            text=True,
        )


def test_lua_calculation_reuse_is_scoped_to_parameters_and_build() -> None:
    """Count actual dispatches without a flaky timing assertion or a PoB engine boot."""
    from poe2brain.pob.bridge import BRIDGE_LUA_PATH

    paths = get_pob2_paths()
    if not paths.luajit_bin.exists():
        pytest.skip("requires bootstrapped LuaJIT")
    script = """
    local json = require("dkjson")
    local calls = 0
    local function calc(params)
        calls = calls + 1
        return { count = calls, restoredVerified = not params.apply }
    end
    local ctx = {
        ffi = { os = "Windows" }, dkjson = json, stdout = io.stdout, stderr = io.stderr,
        checkParentAlive = function() end,
        writeFrame = function(frame) print(json.encode(frame)) end,
        activeSlot = "main", slots = {main = {rev = 1}},
        methods = {
            audit_build = calc, list_valid_supports = calc, rank_passive_notables = calc,
            set_patch_overlay = function(params) return {changed = params.changed} end,
            edit = function() error("aborted") end,
        }
    }
    dofile(os.getenv("RPC_MODULE"))(ctx)
    ctx.runRpcLoop()
    """
    calls = [
        ("audit_build", {}),
        ("list_valid_supports", {}),
        ("rank_passive_notables", {}),
        ("set_patch_overlay", {"changed": False}),
        ("audit_build", {}),
        ("list_valid_supports", {}),
        ("rank_passive_notables", {}),
        ("list_valid_supports", {"groupIndex": 2}),
        ("audit_build", {"apply": True}),
        ("audit_build", {}),
        ("set_patch_overlay", {"changed": True}),
        ("audit_build", {}),
        ("edit", {}),
        ("audit_build", {}),
        ("call_batch", {"calls": []}),
        ("audit_build", {}),
    ]
    frames = [
        json.dumps({"id": i, "method": method, "params": {"slot": "main", **params}})
        for i, (method, params) in enumerate(calls)
    ]
    result = subprocess.run(
        [str(paths.luajit_bin), "-e", script],
        input="\n".join(frames) + "\n",
        env={
            **os.environ,
            "LUA_PATH": str(paths.runtime_lua_dir / "?.lua"),
            "RPC_MODULE": str(BRIDGE_LUA_PATH.parent / "modules" / "rpc.lua"),
            "POB2_READY_BANNER": "0",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    assert "aborted" in replies[12]["error"]["message"]
    counts = [r["result"]["count"] for r in replies if "count" in r.get("result", {})]
    assert counts == [1, 2, 3, 1, 2, 3, 4, 5, 6, 7, 8, 9]
