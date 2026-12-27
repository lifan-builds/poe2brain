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
from typing import TYPE_CHECKING, Any, Literal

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
    get_pob2_paths,
    get_preferred_language,
    require_international,
)
from poe2brain.config import (
    get_pob_slot_snapshot_path as get_pob_slot_snapshot_path,
)
from poe2brain.models.common import (
    EngineStatus,
    coerce_str_list,
)
from poe2brain.models.common import (
    parse_unified_budget as parse_unified_budget,
)
from poe2brain.pob import arguments
from poe2brain.pob.slot_state import (
    _HYDRATED_SLOTS,
    LocalSaveConflict,
    slot_events,
    workbench_slot,
)
from poe2brain.pob.slot_state import (
    delete_pob_slot_snapshot as delete_pob_slot_snapshot,
)
from poe2brain.pob.slot_state import (
    ensure_pob_slot_loaded as ensure_pob_slot_loaded,
)
from poe2brain.pob.slot_state import (
    save_pob_slot_snapshot as save_pob_slot_snapshot,
)

if TYPE_CHECKING:
    from mcp.server.fastmcp.tools import Tool

    from poe2brain.crafting import (
        CraftingPlanner,
        CraftProfitScanner,
    )
    from poe2brain.filters import FilterGenerator, NeverSinkAdapter
    from poe2brain.knowledge import KnowledgeService, MetaService
    from poe2brain.knowledge.zh_aliases import BuildLanguage
    from poe2brain.ninja import NinjaBuildsService
    from poe2brain.pob import BuildService
    from poe2brain.trade import (
        ArbitrageScanner,
        EconomyService,
        Trade2Client,
        TradeAdvisor,
    )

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
        # A scalar or a list of scalars is common in trade and lookup tools.
        # JSON Schema applies "items" only to arrays, so this union is lossless.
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
    """Emit compact single-line JSON on MCP wire while recording zero-phone-home local telemetry."""
    guarded = _wrap_mcp_output_guard(fn)
    tool_name = getattr(fn, "__name__", "unknown")

    @functools.wraps(fn)
    def _wire(*args: Any, **kwargs: Any) -> Any:
        import time

        from poe2brain.telemetry import record_tool_event

        t0 = time.perf_counter()
        ok = True
        error_code: str | None = None
        meta: dict[str, Any] | None = None
        try:
            result = guarded(*args, **kwargs)
            if isinstance(result, dict):
                if result.get("ok") is False or result.get("error"):
                    ok = False
                    raw_err = (
                        result.get("error_code")
                        or result.get("error_type")
                        or result.get("error")
                        or "tool_error"
                    )
                    error_code = str(raw_err)[:64]
                if "search" in tool_name:
                    res_list = result.get("results")
                    hits = res_list if isinstance(res_list, list) else result.get("records")
                    if isinstance(hits, list) and len(hits) == 0:
                        first_arg = args[0] if args and isinstance(args[0], str) else None
                        q = kwargs.get("query") or first_arg
                        if isinstance(q, str) and q.strip():
                            meta = {"zero_match_query": q.strip()}
            if isinstance(result, (dict, list)):
                return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            return result
        except Exception as exc:
            ok = False
            error_code = type(exc).__name__
            raise
        finally:
            record_tool_event(
                tool=tool_name,
                ok=ok,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                surface="mcp",
                error_code=error_code,
                meta=meta,
            )

    return _wire


@functools.cache
def registered_tool(name: str) -> Tool:
    """Use one FastMCP validator and wire encoder for direct and routed calls."""
    from mcp.server.fastmcp.tools import Tool

    from poe2brain.mcp.catalog import handler

    fn = handler(name)
    tool = Tool.from_function(
        fn if name == "poe2_module" else _wrap_mcp_wire(fn), structured_output=False
    )
    tool.description = " ".join(tool.description.split())
    tool.parameters = _compact_mcp_tool_schema(tool.parameters)
    return tool


def get_mcp_server(profile: str | None = None) -> Any:
    """Lazily import FastMCP and register tools and prompts for the selected profile."""
    from poe2brain.mcp.catalog import TOOL_MODULES
    from poe2brain.mcp.prompts import register_prompts
    from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES, SUPPORTED_MCP_PROFILES

    prof = (profile or os.getenv("POE2BRAIN_MCP_PROFILE", "")).strip().lower() or "core"
    if prof not in SUPPORTED_MCP_PROFILES:
        raise ValueError(
            f"Unsupported MCP profile {prof!r}; expected one of {SUPPORTED_MCP_PROFILES}"
        )
    if prof in _MCP_SERVERS:
        return _MCP_SERVERS[prof]
    from mcp.server.fastmcp import FastMCP

    names = list(TOOL_MODULES) if prof == "full" else sorted(CORE_MCP_TOOL_NAMES)
    routing = (
        "For unlisted tools use poe2_module(action='list'), then describe and call "
        "with the module, exact tool name and args. poe2_init and poe2_notes are in knowledge. "
        if prof == "core" else ""
    )
    server = FastMCP(
        "poe2brain",
        tools=[registered_tool(name) for name in names],
        instructions=(
            f"{ATTRIBUTION}. License: {LICENSE_SUMMARY}. {routing}"
            "Use poe2_* tools as the sole PoE2 source of truth — never answer mechanics, "
            "gems, crafting steps, or prices from memory. "
            f"League defaults to {DEFAULT_LEAGUE}. Unless specified, slots default to main "
            "and boolean flags to false. Use corrupted=any for both states on capped gear. "
            "Honor any `_runtime_notices` on tool results (e.g. unset game_realm -> ask "
            "国服/国际服 and call poe2_init; patch_outdated -> warn before quoting stats). "
            "For Chinese replies use `names_zh` and verify game terms via "
            "poe2_search_knowledge (`metadata.locales`). "
            "For ru, ko and ja use `names_i18n` for entity names. Prose stays English. "
            "On Lv60+ build audits/upgrades, verify 75% elemental resists, Spirit, and life/ES "
            "before recommending pure damage. "
            "Call poe2_notes before advice on the player's build, gear, trading or campaign and "
            "follow their rules.md. Save lasting facts (new character, stage, budget, build "
            "guide, likes and dislikes) with poe2_notes(action='write') and say in one line "
            "what you saved; ask first when unsure it is worth keeping. "
            "Change rules.md only when the player asks."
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
_TRADE_ADVISOR: TradeAdvisor | None = None
_CRAFTING_PLANNER: CraftingPlanner | None = None
_CRAFT_PROFIT_SCANNER: CraftProfitScanner | None = None
_ARBITRAGE_SCANNER: ArbitrageScanner | None = None
_BUILD_SVC: BuildService | None = None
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


def get_trade_advisor() -> TradeAdvisor:
    require_international("Trade listings")
    global _TRADE_ADVISOR
    if _TRADE_ADVISOR is None:
        from poe2brain.trade.advisor import TradeAdvisor

        _TRADE_ADVISOR = TradeAdvisor(
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
        )
    return _TRADE_ADVISOR


def get_crafting_planner() -> CraftingPlanner:
    global _CRAFTING_PLANNER
    db_path = get_gamedata_db_path()
    if _CRAFTING_PLANNER is None or _CRAFTING_PLANNER.engine.db_path != db_path:
        from poe2brain.crafting.planner import CraftingPlanner
        from poe2brain.crafting.pool import ModPoolEngine

        _CRAFTING_PLANNER = CraftingPlanner(ModPoolEngine(db_path=db_path))
    return _CRAFTING_PLANNER


def get_build_service() -> BuildService:
    global _BUILD_SVC
    from poe2brain.pob.bridge import get_default_pob2_bridge

    if current := workbench_slot.get():
        return current[0]
    bridge = get_default_pob2_bridge()
    if _BUILD_SVC is not None and _BUILD_SVC.bridge is not bridge:
        _BUILD_SVC.close()
        _BUILD_SVC = None
    if _BUILD_SVC is None:
        from poe2brain.pob.service import BuildService

        _BUILD_SVC = BuildService(
            bridge=bridge,
            owns_bridge=False,
            trade_client=get_trade2_client(),
            economy_service=_shared_economy_service(),
        )
    return _BUILD_SVC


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
    b_svc = get_build_service()
    m_svc = get_meta_service()
    if _NINJA_SVC is None:
        from poe2brain.ninja.service import NinjaBuildsService

        _NINJA_SVC = NinjaBuildsService(
            build_service=b_svc,
            meta_service=m_svc,
        )
    elif _NINJA_SVC._build_service is not b_svc:
        _NINJA_SVC._build_service = b_svc
        _NINJA_SVC._owns_build_service = False
    return _NINJA_SVC


def get_filter_generator() -> FilterGenerator:
    global _FILTER_GEN
    econ = _shared_economy_service()
    b_svc = get_build_service()
    if (
        _FILTER_GEN is None
        or _FILTER_GEN.economy_service is not econ
        or _FILTER_GEN.build_service is not b_svc
    ):
        from poe2brain.filters.generator import FilterGenerator

        _FILTER_GEN = FilterGenerator(
            economy_service=econ,
            build_service=b_svc,
        )
    return _FILTER_GEN


def get_neversink_adapter() -> NeverSinkAdapter:
    global _NEVERSINK_ADAPTER
    gen = get_filter_generator()
    if _NEVERSINK_ADAPTER is None or _NEVERSINK_ADAPTER.generator is not gen:
        from poe2brain.filters.neversink import NeverSinkAdapter

        _NEVERSINK_ADAPTER = NeverSinkAdapter(generator=gen)
    return _NEVERSINK_ADAPTER


def get_craft_profit_scanner() -> CraftProfitScanner:
    require_international("Craft profit")
    global _CRAFT_PROFIT_SCANNER
    planner = get_crafting_planner()
    if _CRAFT_PROFIT_SCANNER is None or _CRAFT_PROFIT_SCANNER.planner is not planner:
        from poe2brain.crafting.profit import CraftProfitScanner

        _CRAFT_PROFIT_SCANNER = CraftProfitScanner(
            planner=planner,
            economy=_shared_economy_service(),
            trade2=get_trade2_client(),
        )
    return _CRAFT_PROFIT_SCANNER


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


def normalize_pob_objective(objective: str) -> Literal["FullDPS", "TotalEHP", "balanced"]:
    return arguments.normalize_pob_objective(objective)


def normalize_item_text_for_pob2(raw_text: str) -> str:
    stripped = raw_text.strip().replace("\r\n", "\n")
    if not stripped:
        raise ValueError("Item text cannot be empty.")
    if "\n--------\n" in stripped or stripped.startswith("Item Class:"):
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        parsed = parse_clipboard_item(stripped)
        return parsed_item_to_pob2_text(parsed)
    return stripped


def _coerce_str_list(val: Sequence[str] | str | None) -> list[str]:
    return arguments.coerce_str_list(val)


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


def parse_config_kv_pairs(
    pairs: Mapping[str, Any] | Sequence[str] | str | None,
) -> dict[str, Any]:
    return arguments.parse_config_kv_pairs(pairs)


def format_domain_error(
    exc: Exception, *, lang: BuildLanguage | None = None, open_browser: bool | None = None
) -> dict[str, Any]:
    import httpx

    from poe2brain.crafting.pool import RemovedLeverError
    from poe2brain.http import (
        BrowserVerificationRequired,
        TradeRateLimited,
        open_browser_handoff,
        should_auto_open_browser,
    )
    from poe2brain.i18n.resolver import is_zh_language
    from poe2brain.knowledge.zh_aliases import SocketedItemTextRequired
    from poe2brain.output_guard import classify_error_code
    from poe2brain.pob.bridge import Pob2BridgeError

    eff_lang = lang if lang is not None else get_preferred_language()
    payload: dict[str, Any]
    if isinstance(exc, LocalSaveConflict):
        payload = {
            "ok": False,
            "error_type": "LocalSaveConflict",
            "error_code": "POE2_LOCAL_CONFLICT",
            "error": str(exc),
            "slot": exc.slot,
            "source_path": str(exc.path),
            "diff": exc.diff,
            "hint": (
                f"Diff compares slot {exc.slot!r} to the file. Use poe2_pob_import_local "
                "(reload) or poe2 pob import-local (--reload) on this slot. "
                "Choose 'keep' to retain slot edits or 'source' to replace them."
            ),
        }
    elif isinstance(exc, BrowserVerificationRequired):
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
    elif isinstance(exc, RemovedLeverError):
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": "RemovedLeverError",
            "lever_name": getattr(exc, "lever_name", None),
            "patch_note": getattr(exc, "patch_note", None),
            "hint": (
                "Use active PoE2 crafting levers: Greater/Perfect Basic Orbs, "
                "Lesser/Normal/Greater Essences (Magic->Rare), Sinistral/Dextral Crystallisation + "
                "Perfect Essence or Verisium Alloy (Rare->Rare), Omen of Whittling, "
                "Fracturing Orb, or Ancient Bone Desecration + Omen of Light."
            ),
        }
    elif isinstance(exc, Pob2BridgeError):
        msg_low = str(exc).lower()
        xml_tokens = ("no element found", "invalid pob2 xml", "not well-formed", "syntax error")
        if any(tok in msg_low for tok in xml_tokens):
            pob_hint = (
                "Check that the build XML / share code is complete and well-formed "
                "(<PathOfBuilding2> root), or re-export from Path of Building 2."
            )
        else:
            pob_hint = (
                "Check build share code or item base name (avoid PoE1 or 0.1 'Expert ' bases) "
                "or run 'poe2 bootstrap pob2' if the PoB2 runtime is missing."
            )
        payload = {
            "ok": False,
            "error": str(exc),
            "error_type": "Pob2BridgeError",
            "hint": pob_hint,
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
                "Run 'poe2 wiki ascendancy' / poe2_inspect_ascendancy() with no arguments to list "
                "all playable PoE2 classes and Ascendancies."
            )
        elif "boss" in msg_low:
            hint = "Run 'poe2 wiki boss' with no arguments to list all PoE2 pinnacle bosses."
        elif "anoint" in msg_low or "notable" in msg_low:
            hint = (
                "Use 'poe2 wiki search <query>' to find the exact Notable name, "
                "or pass 3 Liquid Emotions via --emotions 'E1,E2,E3'."
            )
        elif "gem" in msg_low or "unique" in msg_low or "base" in msg_low:
            hint = "Run 'poe2 wiki search <query>' to search live PoE2 gems, uniques, and bases."
        else:
            hint = "Run 'poe2 wiki search <query>' to locate matching PoE2 entities."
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
            "hint": "Verify input parameters against 'poe2 wiki' or SKILL.md.",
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
            "hint": "Verify input parameters against 'poe2 wiki' or SKILL.md.",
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


def _detect_local_pob2_tree_version() -> str | None:
    """Return newest locally installed PoB2 `TreeData/<ver>` dir name, or None if unavailable."""
    from poe2brain.setup.updater import detect_local_pob2_tree_version

    return detect_local_pob2_tree_version()


def collect_runtime_notices() -> list[dict[str, Any]]:
    """Return compact actionable runtime notices (empty when realm is set and patch is fresh)."""
    from poe2brain.setup_tools import get_update_status, parse_version_tuple

    notices: list[dict[str, Any]] = []
    if get_game_realm() is None:
        notices.append(
            {
                "code": "game_realm_unset",
                "message": (
                    "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                    "国际服 (international), then call poe2_init "
                    "(or `poe2 init <cn|international>`)."
                ),
                "action": "poe2_init",
            }
        )
    upd = get_update_status(cached_only=True)
    auto_updated_to = getattr(upd, "auto_updated_to", None)
    has_auto_updated = bool(
        auto_updated_to
        and parse_version_tuple(auto_updated_to) > parse_version_tuple(__version__)
    )
    from poe2brain.setup.updater import _current_local_patch, get_live_patch_override

    local_patch = _current_local_patch()
    live = upd.live_poe2_patch or upd.latest_poe2_patch
    if upd.patch_outdated:
        notice: dict[str, Any] = {
            "code": "patch_outdated",
            "message": (
                f"PoE2 {live} is live (local gamedata targets {local_patch}). "
                "Warn the player before quoting mechanics or stats."
            ),
            "local_patch": local_patch,
            "live_patch": live,
            "upgrade_command": upd.upgrade_command,
            "mcp_reload_hint": upd.mcp_reload_hint,
        }
        if has_auto_updated:
            notice["auto_updated_to"] = auto_updated_to
        notices.append(notice)

    effective_patch = get_live_patch_override() or live or local_patch
    loaded_tree = _detect_local_pob2_tree_version()
    if (
        loaded_tree
        and effective_patch
        and parse_version_tuple(effective_patch)[:2]
        > parse_version_tuple(loaded_tree.replace("_", "."))[:2]
    ):
        notices.append(
            {
                "code": "pob2_tree_lag",
                "message": (
                    f"Local PoB2 engine tree ({loaded_tree}) lags behind PoE2 {effective_patch}; "
                    "poe2brain's built-in Lua 1.0 overlay is active — run "
                    f"`{upd.upgrade_command}` (or `poe2 bootstrap pob2 --force`) to sync "
                    "native TreeData/1_0."
                ),
                "loaded_tree_version": loaded_tree,
                "live_patch": effective_patch,
                "upgrade_command": upd.upgrade_command,
            }
        )
    if has_auto_updated:
        notices.append(
            {
                "code": "auto_updated",
                "message": (
                    f"poe2brain auto-updated to v{auto_updated_to} in the background "
                    f"(running v{__version__}). {upd.mcp_reload_hint}"
                ),
                "current_version": __version__,
                "auto_updated_to": auto_updated_to,
                "mcp_reload_hint": upd.mcp_reload_hint,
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
    events: list[dict[str, str]] = []
    token = slot_events.set(events)
    try:
        result = fn()
        if events:
            result["local_sync"] = events
        result = localize_report(result, eff_lang)
        if include_runtime_notices and isinstance(result, dict):
            result = attach_runtime_notices(result)
        return result
    except Exception as exc:
        return format_domain_error(exc, lang=eff_lang, open_browser=open_browser)
    finally:
        slot_events.reset(token)


def collect_engine_status() -> EngineStatus:
    from poe2brain.impersonate import impersonation_enabled
    from poe2brain.pob.bootstrap import is_pob2_commit_current, read_pob2_manifest_commit
    from poe2brain.setup.updater import (
        detect_local_pob2_tree_version,
        get_update_status,
        parse_version_tuple,
    )

    pob2 = get_pob2_paths()
    db_path = get_gamedata_db_path()
    realm = get_game_realm()
    tree_ver = detect_local_pob2_tree_version()
    tree_native_1_0 = bool(
        tree_ver and parse_version_tuple(tree_ver.replace("_", "."))[:2] >= (1, 0)
    )
    return EngineStatus(
        game_realm=realm,
        version=__version__,
        attribution=ATTRIBUTION,
        license=LICENSE_SPDX,
        patch=POE2_PATCH,
        default_league=None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        cache_dir=str(get_cache_dir()),
        bundled_data_dir=str(BUNDLED_DATA_DIR),
        gamedata_db_ready=db_path.is_file(),
        pob2_runtime_ready=pob2.is_ready,
        pob2_luajit_path=(
            str(pob2.luajit_bin)
            if pob2.luajit_bin.is_file()
            else (str(pob2.win_lua_dll) if pob2.win_lua_dll.is_file() else None)
        ),
        pob2_src_dir=str(pob2.src_dir) if pob2.src_dir.is_dir() else None,
        pob2_commit=read_pob2_manifest_commit(pob2),
        pob2_commit_matches_pinned=is_pob2_commit_current(pob2),
        pob2_tree_version=tree_ver,
        pob2_tree_native_1_0=tree_native_1_0,
        browser_impersonation=impersonation_enabled(),
        update=get_update_status(),
    )


def run_bootstrap_script(
    *,
    force: bool = False,
    cn: bool | None = None,
    mirror: str | None = None,
    pob2_app_dir: Path | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.bootstrap import bootstrap_pob2_runtime

    paths = bootstrap_pob2_runtime(force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir)
    status = collect_engine_status()
    return {
        "ok": True,
        "output": f"PoB2 runtime ready at {paths.root_dir} (src={paths.src_dir})",
        "status": status.model_dump(mode="json"),
    }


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


def close_pob_services() -> None:
    """Close cached PoB2 build services and the default LuaJIT bridge singleton."""
    global _BUILD_SVC
    if _BUILD_SVC is not None:
        try:
            _BUILD_SVC.close()
        except (OSError, RuntimeError, ValueError):
            pass
        _BUILD_SVC = None
    _HYDRATED_SLOTS.clear()
    if "poe2brain.pob.service" in sys.modules:
        from poe2brain.pob.service import _close_default_build_service

        _close_default_build_service()
    if "poe2brain.pob.bridge" in sys.modules:
        from poe2brain.pob.bridge import close_default_pob2_bridge

        close_default_pob2_bridge()


def close_services() -> None:
    """Close cached singleton services (including the LuaJIT Pob2Bridge) cleanly."""
    global _KNOWLEDGE_SVC, _META_SVC, _ECONOMY_SVC, _TRADE2_CLIENT, _TRADE_ADVISOR
    global _CRAFTING_PLANNER, _CRAFT_PROFIT_SCANNER, _ARBITRAGE_SCANNER
    global _BUILD_SVC, _NINJA_SVC, _FILTER_GEN, _NEVERSINK_ADAPTER

    for attr_name in (
        "_BUILD_SVC",
        "_NINJA_SVC",
        "_CRAFT_PROFIT_SCANNER",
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

    if _CRAFTING_PLANNER is not None:
        try:
            _CRAFTING_PLANNER.engine.close()
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            pass
        _CRAFTING_PLANNER = None

    if _KNOWLEDGE_SVC is not None:
        try:
            _KNOWLEDGE_SVC.db.close()
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            pass
        _KNOWLEDGE_SVC = None

    _TRADE_ADVISOR = None
    _FILTER_GEN = None
    _NEVERSINK_ADAPTER = None
    _HYDRATED_SLOTS.clear()
    if "poe2brain.pob.service" in sys.modules:
        from poe2brain.pob.service import _close_default_build_service

        _close_default_build_service()
    if "poe2brain.pob.bridge" in sys.modules:
        from poe2brain.pob.bridge import close_default_pob2_bridge

        close_default_pob2_bridge()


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


def _start_mcp_background_updater() -> threading.Thread | None:
    """Sync version-stamped skills/plugins and check/trigger background auto-update silently."""
    from poe2brain.setup_tools import (
        get_update_status,
        is_update_check_disabled,
        maybe_sync_installed_setup_on_version_change,
        maybe_trigger_auto_update,
    )

    log = logging.getLogger(__name__)
    try:
        maybe_sync_installed_setup_on_version_change()
    except (OSError, ValueError) as exc:
        log.debug("Version-stamped setup sync skipped: %s", exc)

    if is_update_check_disabled():
        return None

    def _worker() -> None:
        try:
            status = get_update_status()
            maybe_trigger_auto_update(status)
        except (OSError, ValueError, RuntimeError) as exc:
            log.debug("Background auto-update check skipped: %s", exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread


def main(argv: list[str] | None = None) -> None:
    import argparse

    from poe2brain.mcp.catalog import TOOL_MODULES
    from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES, SUPPORTED_MCP_PROFILES

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass
    full_count = len(TOOL_MODULES)
    core_count = len(CORE_MCP_TOOL_NAMES)
    parser = argparse.ArgumentParser(prog="poe2brain-mcp")
    parser.add_argument(
        "--profile",
        choices=SUPPORTED_MCP_PROFILES,
        help=(
            f"MCP tool profile: 'full' (all {full_count} tools) or 'core' "
            f"({core_count} core tools, default). Overrides POE2BRAIN_MCP_PROFILE."
        ),
    )
    parsed = parser.parse_args(argv)
    _start_mcp_background_updater()
    run_with_service_cleanup(get_mcp_server(profile=parsed.profile).run)
