# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import atexit
import functools
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from poe2brain import ATTRIBUTION, LICENSE_SPDX, LICENSE_SUMMARY, __version__
from poe2brain._subprocess import windows_no_window_kwargs
from poe2brain.config import (
    BUNDLED_DATA_DIR,
    CN_IMPORT_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    REPO_ROOT,
    REPO_URL,
    GameRealm,
    RealmUnavailableError,
    get_cache_dir,
    get_game_realm,
    get_gamedata_db_path,
    get_preferred_language,
    require_international,
)
from poe2brain.mcp.stdio import main as main
from poe2brain.mcp.stdio import resolve_profile
from poe2brain.models.common import EngineStatus, Pob4AgentsStatus, coerce_str_list
from poe2brain.models.common import parse_unified_budget as parse_unified_budget

if TYPE_CHECKING:
    from mcp.server.fastmcp.tools import Tool

    from poe2brain.filters import FilterGenerator, NeverSinkAdapter
    from poe2brain.knowledge import KnowledgeService, MetaService
    from poe2brain.knowledge.zh_aliases import BuildLanguage
    from poe2brain.ninja import NinjaBuildsService
    from poe2brain.trade import ArbitrageScanner, EconomyService, Trade2Client

_MCP_SERVERS: dict[str, Any] = {}


@functools.cache
def full_registry() -> list[Callable[..., Any]]:
    from poe2brain.mcp.catalog import TOOL_MODULES, handler

    return [handler(name) for name in TOOL_MODULES]


def _compact_mcp_tool_schema(node: Any) -> Any:
    """Strip schema boilerplate and defaults shared in the server instructions."""
    if isinstance(node, dict):
        branches = node.get("anyOf")
        if isinstance(branches, list) and {"type": "null"} in branches:
            choices = [b for b in branches if b != {"type": "null"}]
            if len(choices) == 1 and isinstance(choices[0], dict):
                siblings = {
                    k: v
                    for k, v in node.items()
                    if k != "anyOf" and not (k == "default" and v is None)
                }
                return _compact_mcp_tool_schema({**choices[0], **siblings})
            node = {**node, "anyOf": choices}
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "title":
                continue
            if k == "default" and (v is None or v is False or v in (DEFAULT_LEAGUE, "main")):
                continue
            if k == "items" and v == {}:
                continue
            if k == "additionalProperties" and v is True:
                continue
            out[k] = _compact_mcp_tool_schema(v)
        if set(out) == {"anyOf"} and all(
            set(branch) == {"type"} and isinstance(branch["type"], str)
            for branch in out["anyOf"]
        ):
            return {"type": [branch["type"] for branch in out["anyOf"]]}
        if set(out) == {"anyOf"} and out["anyOf"] == [
            {"type": "array", "items": {"type": "string"}},
            {"type": "string"},
        ]:
            return {"type": ["array", "string"], "items": {"type": "string"}}
        return out
    if isinstance(node, list):
        return [_compact_mcp_tool_schema(item) for item in node]
    return node


def _wrap_mcp_output_guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Honor optional POE2BRAIN_MCP_MAX_BYTES spill limit without altering tool signatures."""

    @functools.wraps(fn)
    def _guarded(*args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        raw_limit = os.environ.get("POE2BRAIN_MCP_MAX_BYTES", "").strip()
        if not raw_limit or not isinstance(result, (dict, list)):
            return result
        try:
            limit = int(raw_limit)
        except ValueError:
            return result
        if limit <= 0:
            return result
        from poe2brain.output_guard import guard_mcp_payload

        return guard_mcp_payload(result, limit)

    return _guarded


def _wrap_mcp_wire(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Emit compact single-line JSON on the MCP wire."""
    guarded = _wrap_mcp_output_guard(fn)

    @functools.wraps(fn)
    def _wire(*args: Any, **kwargs: Any) -> Any:
        result = guarded(*args, **kwargs)
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        return result

    return _wire


@functools.cache
def registered_tool(name: str) -> Tool:
    """Build a compact FastMCP tool definition for one of the 15 companion tools."""
    from mcp.server.fastmcp.tools import Tool

    from poe2brain.mcp.catalog import handler

    fn = handler(name)
    tool = Tool.from_function(_wrap_mcp_wire(fn), structured_output=False)
    tool.description = " ".join(tool.description.split())
    tool.parameters = _compact_mcp_tool_schema(tool.parameters)
    return tool


def get_mcp_server(profile: str | None = None) -> Any:
    """Lazily import FastMCP and register the 15 companion tools and prompts."""
    from poe2brain.mcp.catalog import TOOL_MODULES
    from poe2brain.mcp.prompts import register_prompts
    from poe2brain.setup.mcp_clients import SUPPORTED_MCP_PROFILES

    prof = resolve_profile(profile, SUPPORTED_MCP_PROFILES)
    if prof in _MCP_SERVERS:
        return _MCP_SERVERS[prof]
    from mcp.server.fastmcp import FastMCP

    names = list(TOOL_MODULES)
    server = FastMCP(
        "poe2brain",
        tools=[registered_tool(name) for name in names],
        instructions=(
            f"{ATTRIBUTION}. License: {LICENSE_SUMMARY}. "
            "poe2brain is the 15-tool companion MCP pack paired with Path-of-Agents/pob4agents "
            "for build-aware PoE2 loot filters, poe.ninja meta and builds, live market economy, "
            "live-priced upgrade DPS/EHP-per-Divine & craft EV rankings, arbitrage, "
            "farming strategies, synced PoE2 gamedata/knowledge, and mechanic combo discovery. "
            "For headless PoB2 Lua simulation and DPS/EHP calculation, use "
            "Path-of-Agents/pob4agents (`pob2`). "
            "Use poe2_* tools as the ground-truth PoE2 data source — never answer mechanics, "
            "gems, or prices from memory. "
            f"League defaults to {DEFAULT_LEAGUE} and boolean flags default to false. "
            "For Chinese replies use `names_zh` and verify game terms via "
            "poe2_search_knowledge (`metadata.locales`). "
            "For ru, ko and ja use `names_i18n` for entity names. Prose stays English."
        ),
        website_url=REPO_URL,
    )
    server._mcp_server.version = __version__
    register_prompts(server, prof)
    _MCP_SERVERS[prof] = server
    return server


def __getattr__(name: str) -> Any:
    if name == "_MCP_TOOL_REGISTRY":
        return full_registry()
    if name == "mcp":
        return get_mcp_server()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_KNOWLEDGE_SVC: KnowledgeService | None = None
_META_SVC: MetaService | None = None
_ECONOMY_SVC: EconomyService | None = None
_TRADE2_CLIENT: Trade2Client | None = None
_ARBITRAGE_SCANNER: ArbitrageScanner | None = None
_NINJA_SVC: NinjaBuildsService | None = None
_FILTER_GEN: FilterGenerator | None = None
_NEVERSINK_ADAPTER: NeverSinkAdapter | None = None


def get_knowledge_service() -> KnowledgeService:
    global _KNOWLEDGE_SVC
    db_path = get_gamedata_db_path()
    if _KNOWLEDGE_SVC is None or _KNOWLEDGE_SVC.db.db_path != db_path:
        from poe2brain.knowledge.service import KnowledgeService

        _KNOWLEDGE_SVC = KnowledgeService(db=db_path)
    return _KNOWLEDGE_SVC


def _shared_economy_service() -> EconomyService:
    global _ECONOMY_SVC
    if _ECONOMY_SVC is None:
        from poe2brain.trade.economy import EconomyService

        _ECONOMY_SVC = EconomyService()
    return _ECONOMY_SVC


def get_economy_service() -> EconomyService:
    require_international("Live economy")
    return _shared_economy_service()


def get_trade2_client() -> Trade2Client:
    global _TRADE2_CLIENT
    if _TRADE2_CLIENT is None:
        from poe2brain.trade.trade2_client import Trade2Client

        _TRADE2_CLIENT = Trade2Client(economy=_shared_economy_service())
    return _TRADE2_CLIENT


def get_meta_service() -> MetaService:
    global _META_SVC
    if _META_SVC is None:
        from poe2brain.knowledge.meta import MetaService

        _META_SVC = MetaService(economy_service=_shared_economy_service())
    return _META_SVC


def get_ninja_service() -> NinjaBuildsService:
    require_international(
        "poe.ninja ladder",
        "如需查看国际服天梯，可临时设置环境变量 POE2_REALM=international。"
        f"如需导入国服角色，请{CN_IMPORT_HELP}",
    )
    global _NINJA_SVC
    m_svc = get_meta_service()
    if _NINJA_SVC is None:
        from poe2brain.ninja.service import NinjaBuildsService

        _NINJA_SVC = NinjaBuildsService(meta_service=m_svc)
    return _NINJA_SVC


def get_filter_generator() -> FilterGenerator:
    global _FILTER_GEN
    econ = _shared_economy_service()
    if _FILTER_GEN is None or _FILTER_GEN.economy_service is not econ:
        from poe2brain.filters.generator import FilterGenerator

        _FILTER_GEN = FilterGenerator(economy_service=econ)
    return _FILTER_GEN


def get_neversink_adapter() -> NeverSinkAdapter:
    global _NEVERSINK_ADAPTER
    gen = get_filter_generator()
    if _NEVERSINK_ADAPTER is None or _NEVERSINK_ADAPTER.generator is not gen:
        from poe2brain.filters.neversink import NeverSinkAdapter

        _NEVERSINK_ADAPTER = NeverSinkAdapter(generator=gen)
    return _NEVERSINK_ADAPTER


def get_arbitrage_scanner() -> ArbitrageScanner:
    require_international("Exchange arbitrage")
    global _ARBITRAGE_SCANNER
    k_db = get_knowledge_service().db
    if _ARBITRAGE_SCANNER is None or _ARBITRAGE_SCANNER.db.db_path != k_db.db_path:
        from poe2brain.trade.arbitrage import ArbitrageScanner

        _ARBITRAGE_SCANNER = ArbitrageScanner(
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
            db=k_db,
        )
    return _ARBITRAGE_SCANNER


def _coerce_csv_or_list(val: Sequence[str] | str | None) -> list[str]:
    return coerce_str_list(val, split_delimiters=True, dedupe=True)


def _parse_callouts_arg(
    callouts: Mapping[str, str] | Sequence[str] | str | None,
) -> dict[str, str]:
    if callouts is None:
        return {}
    if isinstance(callouts, Mapping):
        return {
            str(k).strip(): str(v).strip()
            for k, v in callouts.items()
            if str(k).strip() and str(v).strip()
        }
    raw_entries = [callouts] if isinstance(callouts, str) else [str(x) for x in callouts]
    parsed: dict[str, str] = {}
    for entry in raw_entries:
        s = entry.strip()
        if not s:
            continue
        if "=" not in s:
            raise ValueError(
                f"Expected tier=text for custom callout (e.g. 's_plus=Divine drop!'), got {entry!r}"
            )
        tier_k, phrase = s.split("=", 1)
        if not tier_k.strip() or not phrase.strip():
            raise ValueError(f"Expected non-empty tier=text for custom callout, got {entry!r}")
        parsed[tier_k.strip()] = phrase.strip()
    return parsed


def format_domain_error(
    exc: Exception, *, lang: BuildLanguage | None = None, open_browser: bool | None = None
) -> dict[str, Any]:
    import httpx

    from poe2brain.http import (
        BrowserVerificationRequired,
        TradeRateLimited,
        open_browser_handoff,
        should_auto_open_browser,
    )
    from poe2brain.i18n.resolver import is_zh_language
    from poe2brain.knowledge.zh_aliases import SocketedItemTextRequired
    from poe2brain.output_guard import classify_error_code

    eff_lang = lang if lang is not None else get_preferred_language()
    payload: dict[str, Any]
    if isinstance(exc, BrowserVerificationRequired):
        payload = {
            "ok": False,
            "error_type": "BrowserVerificationRequired",
            "error": str(exc),
            "browser_url": exc.browser_url,
            "hint": exc.hint_zh if is_zh_language(eff_lang) else exc.hint,
        }
        if should_auto_open_browser(open_browser):
            payload["browser_opened"] = open_browser_handoff(exc.browser_url)
    elif isinstance(exc, RealmUnavailableError):
        payload = {
            "ok": False,
            "game_realm": "cn",
            "error_type": "RealmUnavailableError",
            "error": str(exc),
            "hint": exc.hint,
        }
        if exc.trade_url:
            payload.update(
                league=exc.league,
                browser_url=exc.trade_url,
                trade_url=exc.trade_url,
                prefilled_url=exc.trade_url,
                verified=False,
            )
    elif isinstance(exc, SocketedItemTextRequired):
        payload = {
            "ok": False,
            "error_type": "SocketedItemTextRequired",
            "error": str(exc),
            "item_name": exc.item_name,
            "socket_count": exc.socket_count,
        }
    elif isinstance(exc, FileNotFoundError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": "FileNotFoundError",
            "hint": "Verify the file path exists and is readable.",
        }
    elif isinstance(exc, LookupError) and not isinstance(exc, KeyError):
        msg_low = str(exc).lower()
        if "poe.ninja" in msg_low or "overview" in msg_low:
            hint = (
                "Use 'poe2 ninja search' / poe2_ninja_search() or "
                "'poe2 ninja snapshots' / poe2_ninja_snapshots() to verify account tag "
                "(Account-1234), character name, and overview snapshot."
            )
        elif "ascendancy" in msg_low or "class" in msg_low:
            hint = (
                "Run 'poe2 wiki ascendancy' with no arguments to list PoE2 classes "
                "and Ascendancies."
            )
        elif "boss" in msg_low:
            hint = "Run 'poe2 wiki boss' with no arguments to list all PoE2 pinnacle bosses."
        elif "anoint" in msg_low or "notable" in msg_low:
            hint = (
                "Use poe2_search_knowledge / 'poe2 wiki search <query>' to find the exact Notable "
                "name, or pass 3 Liquid Emotions via --emotions 'E1,E2,E3'."
            )
        else:
            hint = (
                "Run poe2_search_knowledge / 'poe2 wiki search <query>' to locate matching "
                "PoE2 entities."
            )
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": hint,
        }
    elif isinstance(exc, KeyError):
        clean_msg = (
            exc.args[0]
            if len(exc.args) == 1 and isinstance(exc.args[0], str)
            else str(exc)
        )
        payload = {
            "ok": False,
            "error": clean_msg,
            "error_type": "KeyError",
            "hint": "Verify input parameters against poe2_search_knowledge or SKILL.md.",
        }
    elif isinstance(exc, TradeRateLimited):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "retry_after_seconds": exc.retry_after,
        }
    elif isinstance(exc, httpx.HTTPError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": "Upstream PoE2 trade/economy HTTP call failed or timed out; retry shortly.",
        }
    else:
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "hint": "Verify input parameters against poe2_search_knowledge or SKILL.md.",
        }
    payload.setdefault(
        "error_code",
        classify_error_code(
            exc,
            error_type=str(payload.get("error_type") or ""),
            message=str(payload.get("error") or ""),
        ),
    )
    return payload


def collect_runtime_notices() -> list[dict[str, Any]]:
    """Return compact actionable runtime notices."""
    notices: list[dict[str, Any]] = []
    if get_game_realm() is None:
        notices.append(
            {
                "code": "game_realm_unset",
                "message": (
                    "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                    "国际服 (international), then run `poe2 init <cn|international>` "
                    "or set `POE2_REALM`."
                ),
                "action": "poe2 init",
            }
        )
    return notices


def attach_runtime_notices(payload: dict[str, Any]) -> dict[str, Any]:
    """Attach `_runtime_notices` to a dict payload only when actionable notices exist."""
    notices = collect_runtime_notices()
    if not notices:
        return payload
    return {**payload, "_runtime_notices": notices}


def _safe_tool_call(
    fn: Callable[[], dict[str, Any]],
    *,
    lang: BuildLanguage | None = None,
    open_browser: bool | None = None,
    include_runtime_notices: bool = True,
) -> dict[str, Any]:
    from poe2brain.i18n.resolver import localize_report

    eff_lang: BuildLanguage = lang if lang is not None else get_preferred_language()
    try:
        result = fn()
        result = localize_report(result, eff_lang)
        if include_runtime_notices and isinstance(result, dict):
            result = attach_runtime_notices(result)
        return result
    except Exception as exc:
        return format_domain_error(exc, lang=eff_lang, open_browser=open_browser)


def collect_engine_status() -> EngineStatus:
    from poe2brain.impersonate import impersonation_enabled
    from poe2brain.mcp.catalog import TOOL_MODULES
    from poe2brain.setup.pob4agents import detect_pob4agents

    db_path = get_gamedata_db_path()
    db_ready = db_path.is_file()
    realm = get_game_realm()
    pob4agents_info = Pob4AgentsStatus.model_validate(detect_pob4agents())
    return EngineStatus(
        game_realm=realm,
        version=__version__,
        attribution=ATTRIBUTION,
        license=LICENSE_SPDX,
        patch=POE2_PATCH,
        default_league=None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        cache_dir=str(get_cache_dir()),
        bundled_data_dir=str(BUNDLED_DATA_DIR),
        gamedata_db_ready=db_ready,
        browser_impersonation=impersonation_enabled(),
        companion_of="Path-of-Agents/pob4agents",
        tool_count=len(TOOL_MODULES),
        pob4agents=pob4agents_info,
        dual_stack_ready=bool(db_ready and pob4agents_info.detected),
    )


def run_sync_gamedata(*, out_path: Path | None = None) -> dict[str, Any]:
    script = REPO_ROOT / "scripts" / "sync_gamedata.py"
    target = out_path or get_gamedata_db_path()
    cmd = [sys.executable, str(script), "--out", str(target)]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, check=True, **windows_no_window_kwargs()
    )
    return {
        "ok": True,
        "db_path": str(target),
        "size_bytes": target.stat().st_size if target.is_file() else 0,
        "output": proc.stdout.strip(),
    }


def close_services() -> None:
    """Close cached singleton services cleanly."""
    global _KNOWLEDGE_SVC, _META_SVC, _ECONOMY_SVC, _TRADE2_CLIENT
    global _ARBITRAGE_SCANNER, _NINJA_SVC, _FILTER_GEN, _NEVERSINK_ADAPTER

    for attr_name in (
        "_NINJA_SVC",
        "_ARBITRAGE_SCANNER",
        "_META_SVC",
        "_TRADE2_CLIENT",
        "_ECONOMY_SVC",
    ):
        obj = globals().get(attr_name)
        if obj is not None:
            try:
                obj.close()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                pass
            globals()[attr_name] = None

    if _KNOWLEDGE_SVC is not None:
        try:
            _KNOWLEDGE_SVC.db.close()
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            pass
        _KNOWLEDGE_SVC = None

    _FILTER_GEN = None
    _NEVERSINK_ADAPTER = None


atexit.register(close_services)


def run_with_service_cleanup(entry_fn: Callable[[], Any]) -> None:
    """Run an entrypoint with SIGTERM + finally cleanup of cached services."""
    is_main_thread = threading.current_thread() is threading.main_thread()
    prev_sigterm: Any = None
    if is_main_thread:

        def _handle_sigterm(signum: int, _frame: object) -> None:
            close_services()
            raise SystemExit(128 + signum)

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        entry_fn()
    finally:
        close_services()
        if is_main_thread and prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
