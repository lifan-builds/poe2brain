# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""d2core.com (暗黑核) PoE2 planner importer and zero-engine guide notes reader.

One validated `d2core.com/poe2/planner?bd=<id>` URL maps to at most one public plan
query (plus one comment page for notes). Game data resolves through bundled SQLite.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from html import unescape
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from xml.sax.saxutils import escape as xml_escape

import httpx

from poe2brain.http import Poe2HttpClient
from poe2brain.i18n.modifiers import contains_cjk
from poe2brain.knowledge.db import GamedataDB
from poe2brain.pob.guide_importers import (
    _MOD_RANGE_RE,
    _load_augment_lookup,
    _load_base_item_lookup,
    _load_gem_id_lookup,
    _load_mod_tier_lookup,
    _load_unique_lookup,
    _render_maxroll_mod_lines,
    _resolve_maxroll_gem_id,
)
from poe2brain.pob.guide_xml import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideItemSpec,
    GuideSkillGroup,
    _format_pob2_item_text,
    _norm_key,
    encode_pob2_xml_to_code,
    synthesize_pob2_xml,
)
from poe2brain.pob.slots import INVENTORY_SLOTS
from poe2brain.pob.tree_urls import GuideImportError, GuideImportResult

_LOG = logging.getLogger(__name__)

D2CORE_TCB_ENV = "diablocore-4gkv4qjs9c6a0b40"
D2CORE_API_URL = f"https://tcb-api.tencentcloudapi.com/web?env={D2CORE_TCB_ENV}"
D2CORE_ORIGIN = "https://www.d2core.com"
D2CORE_APP_SIGN = "diablocore"
APP_ACCESS_KEY_ENV = "POE2BRAIN_D2CORE_APP_ACCESS_KEY"
APP_ACCESS_KEY_ID_ENV = "POE2BRAIN_D2CORE_APP_ACCESS_KEY_ID"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_HTML_CHARS = 512 * 1024
MAX_MARKDOWN_CHARS = 256 * 1024
MAX_NEST_DEPTH = 8
MAX_LINK_DEPTH = 4
MAX_COMMENT_CHARS = 4000
MAX_NOTES_XML_CHARS = 8192
_HOSTS = frozenset({"d2core.com", "www.d2core.com"})
_BUILD_ID_RE = re.compile(r"[A-Za-z0-9]{2,16}")
_SIGN_RE = re.compile(r"(sign=)[A-Za-z0-9._-]+")
_KEY_SUFFIX_RE = re.compile(r"_\d{1,3}$")
_ATTRIBUTE_KEYS = ("str", "dex", "int")
_CORRUPTED_FLAG = 1
_MOD_PREFIXES = {"crafted": "{crafted}", "fractured": "{fractured}", "desecrated": "{desecrated}"}


@dataclass(frozen=True, slots=True)
class D2coreRef:
    build_id: str
    variant: int | None = None

    @property
    def url(self) -> str:
        suffix = f"&var={self.variant}" if self.variant else ""
        return f"{D2CORE_ORIGIN}/poe2/planner?bd={self.build_id}{suffix}"


_STRING_TERMINATED_ESC = frozenset("]P_^X")


def strip_terminal_controls(text: str) -> str:
    """Drop ANSI CSI/OSC/DCS sequences and C0/C1 controls except newline and tab.

    One forward pass; an unterminated string sequence (e.g. OSC 52) drops the remainder.
    """
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        code = ord(ch)
        if ch in "\n\t" or (32 <= code < 127) or code > 159:
            out.append(ch)
            i += 1
            continue
        if code == 0x1B and i + 1 < n:
            intro = text[i + 1]
            i += 2
            if intro == "[":
                code = 0x9B
            elif intro in _STRING_TERMINATED_ESC:
                code = 0x9D
            else:
                continue
        else:
            i += 1
        if code == 0x9B:
            while i < n and 0x20 <= ord(text[i]) <= 0x3F:
                i += 1
            i += 1 if i < n and 0x40 <= ord(text[i]) <= 0x7E else 0
        elif code in (0x90, 0x98, 0x9D, 0x9E, 0x9F):
            while i < n and text[i] not in "\x07\x9c" and not text.startswith("\x1b\\", i):
                i += 1
            i += 2 if text.startswith("\x1b\\", i) else 1
    return "".join(out)


def _clean_strings(value: Any) -> Any:
    if isinstance(value, str):
        return strip_terminal_controls(value)
    if isinstance(value, list):
        return [_clean_strings(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean_strings(v) for k, v in value.items()}
    return value


def _reject(url: str, reason: str, message: str, hint: str = "") -> GuideImportError:
    return GuideImportError(message, site="d2core", url=url, reason=reason, hint=hint)


def is_d2core_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "").lower() in _HOSTS


def parse_d2core_planner_url(url: str, variant: int | None = None) -> D2coreRef:
    """Validate a single `d2core.com/poe2/planner?bd=<id>[&var=N]` URL (1-based `var`)."""
    raw = url.strip()
    parsed = urlparse(raw)
    hint = "Expected https://www.d2core.com/poe2/planner?bd=<id>[&var=N]."
    if (
        parsed.scheme not in {"http", "https"}
        or (parsed.hostname or "").lower() not in _HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
    ):
        raise _reject(raw, "unsupported_url", f"Not a d2core.com planner URL: {raw!r}", hint)
    path = parsed.path.rstrip("/")
    if path != "/poe2/planner":
        game = path.strip("/").split("/", 1)[0] or "(none)"
        reason = "cross_game" if path.endswith("/planner") else "unsupported_url"
        message = f"d2core.com path {path or '/'} is not a PoE2 planner ({game})."
        raise _reject(raw, reason, message, hint)
    query = parse_qs(parsed.query, keep_blank_values=True)
    bd = query.get("bd") or []
    if len(bd) != 1 or not _BUILD_ID_RE.fullmatch(bd[0]):
        message = "d2core planner URL needs one alphanumeric bd=<id>."
        raise _reject(raw, "invalid_build_id", message, hint)
    raw_var = query.get("var") or []
    if variant is None and raw_var:
        if len(raw_var) != 1 or not raw_var[0].isdigit():
            raise _reject(raw, "invalid_variant", "d2core var must be a positive integer.", hint)
        variant = int(raw_var[0])
    if variant is not None and not 1 <= variant <= 64:
        raise _reject(raw, "invalid_variant", f"d2core variant {variant} is out of range.", hint)
    return D2coreRef(bd[0], variant)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _app_source_header(now_ms: int | None = None) -> str | None:
    """Optional CloudBase `X-TCB-App-Source` HS256 signature from an env-provided key."""
    key = os.environ.get(APP_ACCESS_KEY_ENV, "").strip()
    if not key:
        return None
    raw_id = os.environ.get(APP_ACCESS_KEY_ID_ENV, "1").strip() or "1"
    key_id: int | str = int(raw_id) if raw_id.isdigit() else raw_id
    ts = int(time.time() * 1000) if now_ms is None else now_ms
    compact = {"separators": (",", ":"), "ensure_ascii": False}
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, **compact).encode())
    payload = _b64url(
        json.dumps(
            {"data": {}, "timestamp": ts, "appAccessKeyId": key_id, "appSign": D2CORE_APP_SIGN},
            **compact,
        ).encode()
    )
    signing_input = f"{header}.{payload}"
    sig = _b64url(hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest())
    return (
        f"timestamp={ts};appAccessKeyId={key_id};appSign={D2CORE_APP_SIGN};"
        f"sign={signing_input}.{sig}"
    )


def redact_secrets(text: str) -> str:
    """Strip the configured access key and any CloudBase signature from text."""
    out = _SIGN_RE.sub(r"\1[redacted]", text)
    key = os.environ.get(APP_ACCESS_KEY_ENV, "").strip()
    return out.replace(key, "[redacted]") if key else out


def _call_function(
    name: str, params: Mapping[str, Any], *, http_client: Poe2HttpClient, url: str
) -> Any:
    """Invoke one public d2core CloudBase function with redirect and size guardrails."""
    body = {
        "action": "functions.invokeFunction",
        "dataVersion": "2020-01-10",
        "env": D2CORE_TCB_ENV,
        "function_name": name,
        "request_data": json.dumps(params, ensure_ascii=False, separators=(",", ":")),
    }
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": D2CORE_ORIGIN,
        "Referer": f"{D2CORE_ORIGIN}/",
    }
    app_source = _app_source_header()
    if app_source:
        headers["X-TCB-App-Source"] = app_source
    _LOG.debug("d2core %s (%s auth)", name, "signed" if app_source else "origin")
    buf = bytearray()
    try:
        with http_client.sync_client.stream(
            "POST", D2CORE_API_URL, json=body, headers=headers, follow_redirects=False
        ) as resp:
            if resp.is_redirect or resp.status_code != 200:
                raise _reject(url, "http_error", f"d2core API returned HTTP {resp.status_code}.")
            declared = resp.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise _reject(url, "payload_too_large", "d2core response exceeds the size cap.")
            for chunk in resp.iter_bytes():
                buf += chunk
                if len(buf) > MAX_RESPONSE_BYTES:
                    raise _reject(url, "payload_too_large", "d2core response exceeds the size cap.")
    except httpx.HTTPError as exc:
        raise _reject(
            url, "network_error", f"Network error calling d2core ({type(exc).__name__})."
        ) from None
    try:
        envelope = json.loads(bytes(buf))
    except ValueError:
        raise _reject(url, "invalid_json", "Malformed d2core response (not JSON).") from None
    if isinstance(envelope, Mapping) and envelope.get("code"):
        code = str(envelope.get("code"))
        message = redact_secrets(str(envelope.get("message") or ""))[:300]
        hint = (
            f"Set {APP_ACCESS_KEY_ENV} to a CloudBase app access key." if "APP_SIGN" in code else ""
        )
        raise _reject(url, "api_error", f"d2core API error {code}: {message}", hint)
    try:
        result = json.loads(envelope["data"]["response_data"])
    except (ValueError, KeyError, TypeError) as exc:
        message = f"Malformed d2core response ({type(exc).__name__})."
        raise _reject(url, "invalid_json", message) from None
    if isinstance(result, Mapping) and (result.get("errMsg") or result.get("errmsg")):
        msg = redact_secrets(str(result.get("errMsg") or result.get("errmsg")))[:300]
        raise _reject(url, "api_error", f"d2core rejected the request: {msg}")
    return result


def fetch_d2core_plan(ref: D2coreRef, *, http_client: Poe2HttpClient) -> dict[str, Any]:
    result = _call_function(
        "function-planner-queryplandetail",
        {"bd": ref.build_id, "enableVariant": True},
        http_client=http_client,
        url=ref.url,
    )
    plan = result.get("data") if isinstance(result, Mapping) else None
    if not isinstance(plan, Mapping) or not plan.get("_id") or plan.get("deleted"):
        raise _reject(ref.url, "not_found", f"d2core build {ref.build_id!r} was not found.")
    if str(plan.get("game") or "poe2") != "poe2":
        raise _reject(ref.url, "cross_game", f"d2core build {ref.build_id!r} is not a PoE2 plan.")
    return dict(plan)


def fetch_d2core_comments(ref: D2coreRef, *, http_client: Poe2HttpClient) -> dict[str, Any]:
    """Fetch the first comment page, pinned and hottest first."""
    result = _call_function(
        "function-comment-querycomment",
        {
            "topic_id": ref.build_id,
            "topic_type": "build",
            "pageIndex": 1,
            "orderBy": ["top", "desc", "commentHotScore", "desc", "_createTime", "desc"],
        },
        http_client=http_client,
        url=ref.url,
    )
    return dict(result) if isinstance(result, Mapping) else {}


@dataclass(slots=True)
class _Lookups:
    unique_zh_to_en: dict[str, str] = field(default_factory=dict)
    uniques_by_base: dict[str, list[str]] = field(default_factory=dict)
    passive_by_string_id: dict[str, str] = field(default_factory=dict)


@lru_cache(maxsize=1)
def _load_lookups() -> _Lookups:
    out = _Lookups()
    try:
        with GamedataDB() as db:
            for row in db.query_all(
                "SELECT en_name, zh_name FROM entity_names WHERE category = 'unique'"
            ):
                out.unique_zh_to_en.setdefault(str(row["zh_name"]), str(row["en_name"]))
            for row in db.query_all("SELECT name, base_type FROM uniques WHERE is_live_poe2 = 1"):
                names = out.uniques_by_base.setdefault(str(row["base_type"]).lower(), [])
                if row["name"] not in names:
                    names.append(str(row["name"]))
            for row in db.query_all("SELECT string_id, name FROM passive_nodes"):
                if row["string_id"] and row["name"]:
                    out.passive_by_string_id[str(row["string_id"]).lower()] = str(row["name"])
    except (OSError, ValueError, sqlite3.Error):
        return out
    return out


def _as_mapping(raw: Any) -> Mapping[str, Any]:
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, Mapping) else {}


def _int(raw: Any, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _replay_history(history: Sequence[Any]) -> dict[int, list[int]]:
    """Replay d2core passive history into main-tree (0) and weapon-set (1-3) allocations."""
    sets: dict[int, dict[int, None]] = {0: {}, 1: {}, 2: {}, 3: {}}

    def remove(nid: int) -> None:
        for nodes in sets.values():
            nodes.pop(nid, None)

    def visit(entry: Any, target: int) -> None:
        if isinstance(entry, bool):
            return
        if isinstance(entry, int):
            if entry > 0:
                remove(entry)
                sets[target][entry] = None
            return
        if not isinstance(entry, Mapping):
            return
        ws = entry.get("set")
        here = ws if ws in (1, 2, 3) else target
        for child in entry.get("add") or ():
            visit(child, here)
        for child in entry.get("remove") or ():
            nid = child.get("id") if isinstance(child, Mapping) else child
            if isinstance(nid, int) and not isinstance(nid, bool):
                remove(nid)
        if "id" in entry:
            visit(entry.get("id"), here)

    for entry in history:
        visit(entry, 0)
    return {ws: list(nodes) for ws, nodes in sets.items()}


def _resolve_unique_name(name: str, base_name: str, lookups: _Lookups) -> str:
    if name and name.lower() in _load_unique_lookup():
        return name
    if name and contains_cjk(name) and name in lookups.unique_zh_to_en:
        return lookups.unique_zh_to_en[name]
    candidates = lookups.uniques_by_base.get(base_name.lower(), [])
    return candidates[0] if len(candidates) == 1 else name


def _item_spec(
    item: Mapping[str, Any], slot: str, lookups: _Lookups, gaps: list[str]
) -> GuideItemSpec | None:
    """Map one d2core gear/jewel entry onto `GuideItemSpec` via bundled SQLite gamedata."""
    raw_base = str(item.get("base") or "").strip()
    base_hit = _load_base_item_lookup().get(raw_base.lower())
    base_name, base_implicits = base_hit if base_hit else ("", [])
    if raw_base and not base_hit:
        gaps.append(f"base:{raw_base}")
    rarity = str(item.get("rarity") or "rare").strip().upper()
    name = strip_terminal_controls(str(item.get("name") or "")).strip()
    if rarity == "UNIQUE":
        name = _resolve_unique_name(name, base_name, lookups)
    if not base_name and not name:
        return None

    mod_lookup = _load_mod_tier_lookup()
    implicits: list[str] = []
    explicits: list[str] = []
    enchants: list[str] = []
    implicit_total = unique_total = unique_rendered = 0
    unique_lines: list[str] = []
    for mod in item.get("mods") or ():
        if not isinstance(mod, Mapping):
            continue
        group = str(mod.get("group") or "explicit").lower()
        if mod.get("importedDesecrated") is True and group == "explicit":
            group = "desecrated"
        mod_id = str(mod.get("id") or "")
        values = mod.get("values") if isinstance(mod.get("values"), Mapping) else {}
        lines = _render_maxroll_mod_lines(mod_id, values, mod_lookup)
        if group == "implicit":
            implicit_total += 1
            implicits.extend(lines)
        elif group == "unique":
            unique_total += 1
            unique_rendered += bool(lines)
            unique_lines.extend(lines)
        elif group == "enchant":
            enchants.extend(lines)
        else:
            prefix = _MOD_PREFIXES.get(group, "")
            explicits.extend(prefix + line for line in lines)
        if not lines and group not in {"implicit", "unique"}:
            gaps.append(f"mod:{mod_id}")

    if implicit_total and len(implicits) < implicit_total and base_implicits:
        implicits = [_MOD_RANGE_RE.sub(lambda m: m.group(2), imp) for imp in base_implicits]
    unique_hit = _load_unique_lookup().get(name.lower()) if rarity == "UNIQUE" else None
    if unique_hit is not None:
        u_base, u_imps, u_exps = unique_hit
        base_name = base_name or u_base
        implicits = implicits or list(u_imps)
        rendered_all = unique_total and unique_rendered == unique_total
        unique_lines = unique_lines if rendered_all else list(u_exps)
    elif unique_total and unique_rendered < unique_total:
        gaps.append(f"unique:{name or raw_base}")
    explicits = unique_lines + explicits

    runes: list[str] = []
    for sock in item.get("sockets") or ():
        if isinstance(sock, str) and sock.strip():
            aug = _load_augment_lookup().get(sock.strip().lower())
            if aug:
                runes.append(aug)
            else:
                gaps.append(f"augment:{sock.strip()}")
    anoint = None
    for sid in item.get("instilled") or ():
        anoint = lookups.passive_by_string_id.get(str(sid).lower()) or anoint

    spec = GuideItemSpec(
        slot=slot,
        name=name,
        base_type=base_name,
        rarity=rarity,
        item_level=_int(item.get("ilvl"), 82) or 82,
        quality=_int(item.get("quality")),
        implicits=implicits,
        explicits=explicits,
        enchants=enchants,
        runes=runes,
        anoint=anoint,
    )
    if _int(item.get("flags")) & _CORRUPTED_FLAG:
        spec.raw_text = _format_pob2_item_text(spec) + "\nCorrupted"
    return spec


def _skill_groups(skill_map: Mapping[str, Any], order: Sequence[Any]) -> list[GuideSkillGroup]:
    groups: dict[int, dict[int, Mapping[str, Any]]] = {}
    for key, gem in skill_map.items():
        group, _, pos = str(key).partition("_")
        if group.isdigit() and pos.isdigit() and isinstance(gem, Mapping):
            groups.setdefault(int(group), {})[int(pos)] = gem
    ordered = [g for g in dict.fromkeys(_int(o, -1) for o in order) if g in groups]
    ordered += sorted(g for g in groups if g not in ordered)
    id_lookup = _load_gem_id_lookup()
    out: list[GuideSkillGroup] = []
    for g in ordered:
        gems: list[GuideGemSpec] = []
        for _, gem in sorted(groups[g].items()):
            key = str(gem.get("key") or "").strip()
            label = str(gem.get("name") or "").strip()
            if key:
                if key.lower() not in id_lookup:
                    key = _KEY_SUFFIX_RE.sub("", key)
                name, is_support = _resolve_maxroll_gem_id(key)
                if key.lower() not in id_lookup and label.isascii() and label:
                    name = label
            else:
                name, is_support = label, False
            if name:
                gems.append(
                    GuideGemSpec(
                        name=name,
                        is_support=is_support,
                        level=_int(gem.get("level"), 20) or 20,
                        quality=_int(gem.get("quality")),
                        enabled=gem.get("enabled") is not False,
                    )
                )
        if gems:
            # Planner weaponSet: 1-3 pins the group to that set; 0 or absent means all sets.
            ws = next((e["weaponSet"] for e in groups[g].values() if "weaponSet" in e), None)
            out.append(GuideSkillGroup(gems=gems, weapon_set=ws if ws in (1, 2, 3) else None))
    return out


def _select_variant(plan: Mapping[str, Any], variant: int | None, url: str) -> tuple[int, Mapping]:
    variants = [v for v in plan.get("variants") or () if isinstance(v, Mapping)]
    if not variants:
        raise _reject(url, "no_build_data", "d2core plan has no variants.")
    if variant is None:
        return 1, variants[0]
    if not 1 <= variant <= len(variants):
        message = f"d2core plan has {len(variants)} variant(s); got var={variant}."
        raise _reject(url, "invalid_variant", message)
    return variant, variants[variant - 1]


def _variant_name(var: Mapping[str, Any], index: int) -> str:
    return str(var.get("name") or var.get("title") or "").strip() or f"Variant {index}"


@dataclass(slots=True)
class D2coreBuild:
    spec: GuideBuildSpec
    jewels: list[tuple[int, GuideItemSpec]]
    attributes: tuple[list[str], list[str], list[str]]
    variant_index: int
    variant_count: int
    gaps: list[str]


def d2core_plan_to_spec(
    plan: Mapping[str, Any], *, variant: int | None = None, url: str = D2CORE_ORIGIN
) -> D2coreBuild:
    """Normalize one d2core PoE2 plan variant into a `GuideBuildSpec` plus tree extras."""
    index, var = _select_variant(plan, variant, url)
    lookups = _load_lookups()
    gaps: list[str] = []

    tree = _as_mapping(_as_mapping(var.get("passives")).get("passive_tree"))
    tree_vars = [v for v in tree.get("variants") or () if isinstance(v, Mapping)]
    active = _int(tree.get("active"))
    tree_var = tree_vars[active] if 0 <= active < len(tree_vars) else (tree_vars or [{}])[0]
    allocated = _replay_history(tree_var.get("history") or ())
    attributes: tuple[list[str], list[str], list[str]] = ([], [], [])
    for nid, choice in (tree_var.get("attributes") or {}).items():
        if str(nid).isdigit() and _int(choice, -1) in (0, 1, 2):
            attributes[_int(choice)].append(str(nid))
    masteries = {
        _int(k): _int(v)
        for k, v in (tree_var.get("masteries") or {}).items()
        if _int(k) > 0 and _int(v) > 0
    }

    gear = _as_mapping(var.get("gear"))
    catalog = gear.get("items") if isinstance(gear.get("items"), Mapping) else {}
    gear_sets = [s for s in gear.get("sets") or () if isinstance(s, Mapping)]
    active_set = _int(gear.get("active"))
    slots: Mapping[str, Any] = {}
    if gear_sets:
        chosen = gear_sets[active_set] if 0 <= active_set < len(gear_sets) else gear_sets[0]
        slots = chosen.get("slots") if isinstance(chosen.get("slots"), Mapping) else {}
    items: list[GuideItemSpec] = []
    for raw_slot, ref in slots.items():
        entry = catalog.get(str(ref))
        if not isinstance(entry, Mapping):
            continue
        slot = INVENTORY_SLOTS.get(_norm_key(str(raw_slot)), str(raw_slot))
        spec_item = _item_spec(entry, slot, lookups, gaps)
        if spec_item is not None:
            items.append(spec_item)
    jewels: list[tuple[int, GuideItemSpec]] = []
    for nid, entry in (tree_var.get("jewels") or {}).items():
        if str(nid).isdigit() and isinstance(entry, Mapping):
            jewel = _item_spec(entry, "Jewel", lookups, gaps)
            if jewel is not None:
                jewels.append((int(nid), jewel))

    skill_map = var.get("skill") if isinstance(var.get("skill"), Mapping) else {}
    title = strip_terminal_controls(str(plan.get("title") or "")).strip()
    title = title or f"d2core {plan.get('_id')}"
    variants = [v for v in plan.get("variants") or () if isinstance(v, Mapping)]
    if len(variants) > 1:
        title = f"{title} ({_variant_name(var, index)})"
    ascendancy = str(plan.get("ascendancy") or tree.get("ascendancy") or "").replace("_", " ")
    spec = GuideBuildSpec(
        title=title,
        class_name=str(plan.get("char") or tree.get("charClass") or ""),
        ascendancy_name=ascendancy.strip() or None,
        level=_int(var.get("level"), 90) or 90,
        skill_groups=_skill_groups(skill_map, var.get("skillGroupOrder") or ()),
        items=items,
        passive_node_ids=allocated[0],
        weapon_set1_node_ids=allocated[1],
        weapon_set2_node_ids=allocated[2],
        weapon_set3_node_ids=allocated[3],
        mastery_effects=masteries,
    )
    return D2coreBuild(spec, jewels, attributes, index, len(variants), list(dict.fromkeys(gaps)))


def _inject_tree_extras(
    xml: str,
    jewels: Sequence[tuple[int, GuideItemSpec]],
    attributes: tuple[list[str], list[str], list[str]],
    notes_text: str,
) -> str:
    """Add socketed jewels, attribute choices and guide notes to synthesized PoB2 XML."""
    if jewels:
        next_id = xml.count("<Item id=") + 1
        item_rows: list[str] = []
        socket_rows = ["      <Sockets>"]
        for offset, (nid, jewel) in enumerate(jewels):
            iid = next_id + offset
            text = xml_escape(_format_pob2_item_text(jewel))
            item_rows.append(f'    <Item id="{iid}">\n{text}\n    </Item>\n')
            socket_rows.append(f'        <Socket nodeId="{nid}" itemId="{iid}"/>')
        socket_rows.append("      </Sockets>\n")
        xml = xml.replace('    <ItemSet id="1"', "".join(item_rows) + '    <ItemSet id="1"', 1)
        xml = xml.replace("    </Spec>", "\n".join(socket_rows) + "    </Spec>", 1)
    if any(attributes):
        strength, dexterity, intelligence = (",".join(a) for a in attributes)
        override = (
            f'        <AttributeOverride strNodes="{strength}" dexNodes="{dexterity}" '
            f'intNodes="{intelligence}"/>\n'
        )
        if "      <Overrides>\n" in xml:
            xml = xml.replace("      <Overrides>\n", "      <Overrides>\n" + override, 1)
        else:
            block = f"      <Overrides>\n{override}      </Overrides>\n"
            xml = xml.replace("    </Spec>", block + "    </Spec>", 1)
    if notes_text:
        clipped = (
            notes_text
            if len(notes_text) <= MAX_NOTES_XML_CHARS
            else (notes_text[: MAX_NOTES_XML_CHARS - 1] + "…")
        )
        xml = xml.replace(
            "</PathOfBuilding2>", f"  <Notes>{xml_escape(clipped)}</Notes>\n</PathOfBuilding2>", 1
        )
    return xml


def d2core_plan_to_pob2_xml(
    plan: Mapping[str, Any], *, variant: int | None = None, url: str = D2CORE_ORIGIN
) -> tuple[str, str, list[str]]:
    """Return `(pob2_xml, build_name, notes)` for one d2core plan variant."""
    build = d2core_plan_to_spec(plan, variant=variant, url=url)
    spec = build.spec
    if not (spec.skill_groups or spec.items or spec.passive_node_ids):
        raise _reject(url, "no_build_data", "d2core plan lacks skills, gear and passives.")
    guide = build_d2core_notes(plan, variant=build.variant_index, url=url)
    xml = synthesize_pob2_xml(spec)
    xml = _inject_tree_extras(xml, build.jewels, build.attributes, guide["markdown"])
    ws_counts = "/".join(
        str(len(ids))
        for ids in (spec.weapon_set1_node_ids, spec.weapon_set2_node_ids, spec.weapon_set3_node_ids)
    )
    notes = [
        f"Synthesized PoB2 XML from d2core plan {plan.get('_id')!r} variant "
        f"{build.variant_index}/{build.variant_count} ({len(spec.skill_groups)} skill group(s), "
        f"{len(spec.items)} item(s), {len(build.jewels)} jewel(s), "
        f"{len(spec.passive_node_ids)} passive node(s), weapon-set nodes {ws_counts})."
    ]
    if build.gaps:
        notes.append("Unresolved in bundled gamedata: " + ", ".join(build.gaps[:20]))
    return xml, spec.title, notes


def import_d2core_planner(
    url: str, *, http_client: Poe2HttpClient, variant: int | None = None
) -> GuideImportResult:
    ref = parse_d2core_planner_url(url, variant)
    plan = fetch_d2core_plan(ref, http_client=http_client)
    xml, name, notes = d2core_plan_to_pob2_xml(plan, variant=ref.variant, url=ref.url)
    return GuideImportResult(
        source_kind="d2core_planner",
        resolved_url=ref.url,
        pob_xml=xml,
        pob_code=encode_pob2_xml_to_code(xml),
        build_name=name,
        notes=notes,
    )


_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "iframe",
        "svg",
        "template",
        "head",
        "object",
        "textarea",
        "title",
        "xmp",
    }
)
_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "header", "footer", "figure", "figcaption", "dl", "dt", "dd"}
)
_HEADINGS = {f"h{i}": i for i in range(1, 7)}
_INLINE_MARKS = {"strong": "**", "b": "**", "em": "*", "i": "*", "del": "~~", "s": "~~"}


def safe_markdown_url(raw: str | None) -> str | None:
    """Return an http(s) URL safe for Markdown link targets, or None."""
    if not raw:
        return None
    url = raw.strip()
    if len(url) > 2048 or any(ord(ch) < 32 or ch in "<>\"'`\\" for ch in url):
        return None
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    return quote(url, safe=":/?#[]@!$&*+,;=%~-._").replace("(", "%28").replace(")", "%29")


class _MarkdownRenderer:
    """Single-pass, regex-free HTML -> Markdown writer.

    Indentation and quote prefixes stop growing at `MAX_NEST_DEPTH`, link nesting stops at
    `MAX_LINK_DEPTH`, and rendered text stops at `MAX_MARKDOWN_CHARS`.
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.truncated = False
        self._size = 0
        self._pending = 0
        self._row_pending = 0
        self._link_overflow = 0
        self._buf: list[str] = []
        self._skip = 0
        self._lists: list[list[int]] = []
        self._item_marker: str | None = None
        self._quote = 0
        self._links: list[tuple[str | None, int]] = []
        self._pre = 0
        self._table = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._rows_in_table = 0

    def _emit(self, *lines: str) -> None:
        for line in lines:
            if self._size + len(line) >= MAX_MARKDOWN_CHARS:
                self.truncated = True
                return
            self._size += len(line) + 1
            self.lines.append(line)

    def _release_row(self) -> None:
        """Stop counting the current row's cell text as pending once it is emitted or dropped."""
        self._pending -= self._row_pending
        self._row_pending = 0
        self._row = self._cell = None

    def _emit_blank(self) -> None:
        if self.lines and self.lines[-1] != "":
            self._emit("")

    def _flush(self) -> None:
        text = "".join(self._buf)
        self._buf = []
        self._pending = self._row_pending
        text = text if self._pre else " ".join(text.split())
        if not text.strip():
            return
        nest = min(len(self._lists), MAX_NEST_DEPTH)
        if self._item_marker is not None:
            prefix = "  " * max(nest - 1, 0) + self._item_marker
            self._item_marker = None
        else:
            prefix = "  " * nest
        quote_prefix = "> " * min(self._quote, MAX_NEST_DEPTH)
        for line in text.split("\n") if self._pre else (text,):
            self._emit(f"{quote_prefix}{prefix}{line}".rstrip())

    def _write(self, text: str) -> None:
        if self._size + self._pending + len(text) >= MAX_MARKDOWN_CHARS:
            self.truncated = True
            return
        self._pending += len(text)
        if self._cell is not None:
            self._row_pending += len(text)
            self._cell.append(text)
        else:
            self._buf.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        attr = dict(attrs)
        if tag in _HEADINGS:
            self._flush()
            self._emit_blank()
            self._buf.append("#" * _HEADINGS[tag] + " ")
        elif tag in _BLOCK_TAGS:
            self._flush()
        elif tag == "br":
            if self._cell is not None:
                self._cell.append(" ")
            else:
                self._flush()
        elif tag == "hr":
            self._flush()
            self._emit_blank()
            self._emit("---", "")
        elif tag in {"ul", "ol"}:
            self._flush()
            if not self._lists:
                self._emit_blank()
            self._lists.append([1 if tag == "ol" else 0])
        elif tag == "li":
            self._flush()
            if self._lists:
                counter = self._lists[-1]
                self._item_marker = f"{counter[0]}. " if counter[0] else "- "
                if counter[0]:
                    counter[0] += 1
            else:
                self._item_marker = "- "
        elif tag == "blockquote":
            self._flush()
            self._quote += 1
        elif tag == "pre":
            self._flush()
            self._emit("```")
            self._pre += 1
        elif tag == "code" and not self._pre:
            self._write("`")
        elif tag in _INLINE_MARKS:
            self._write(_INLINE_MARKS[tag])
        elif tag == "a":
            if len(self._links) >= MAX_LINK_DEPTH:
                self._link_overflow += 1
            else:
                target = self._cell if self._cell is not None else self._buf
                self._links.append((safe_markdown_url(attr.get("href")), len(target)))
        elif tag == "img":
            src = safe_markdown_url(attr.get("src"))
            if src:
                alt = " ".join((attr.get("alt") or "image").split())
                self._write(f"![{alt.replace(']', '')}]({src})")
        elif tag == "table":
            self._flush()
            self._table += 1
            if self._table == 1:
                self._emit_blank()
                self._rows_in_table = 0
        elif tag == "tr" and self._table == 1:
            self._release_row()
            self._row = []
        elif tag in {"td", "th"} and self._table == 1 and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(self._skip - 1, 0)
            return
        if self._skip:
            return
        if tag in _HEADINGS:
            self._flush()
            self._emit_blank()
        elif tag in _BLOCK_TAGS:
            self._flush()
            if tag == "p" and not self._lists and self._table == 0:
                self._emit_blank()
        elif tag in {"ul", "ol"} and self._lists:
            self._flush()
            self._lists.pop()
            if not self._lists:
                self._emit_blank()
        elif tag == "li":
            self._flush()
        elif tag == "blockquote" and self._quote:
            self._flush()
            self._quote -= 1
            self._emit_blank()
        elif tag == "pre" and self._pre:
            self._flush()
            self._pre -= 1
            self._emit("```", "")
        elif tag == "code" and not self._pre:
            self._write("`")
        elif tag in _INLINE_MARKS:
            self._write(_INLINE_MARKS[tag])
        elif tag == "a" and self._link_overflow:
            self._link_overflow -= 1
        elif tag == "a" and self._links:
            href, start = self._links.pop()
            target = self._cell if self._cell is not None else self._buf
            if href and start <= len(target):
                text = " ".join("".join(target[start:]).split())
                del target[start:]
                target.append(f"[{text.replace(']', '')}]({href})" if text else f"<{href}>")
        elif tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()).replace("|", "\\|"))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._cell is not None:
                self._row.append(" ".join("".join(self._cell).split()).replace("|", "\\|"))
                self._cell = None
            if self._row:
                self._emit("| " + " | ".join(self._row) + " |")
                if self._rows_in_table == 0:
                    self._emit("|" + " --- |" * len(self._row))
                self._rows_in_table += 1
            self._release_row()
        elif tag == "table" and self._table:
            self._table -= 1
            if self._table == 0:
                self._release_row()
                self._emit_blank()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._write(data)

    def finish(self) -> str:
        if self._row:
            self._emit("| " + " | ".join(self._row) + " |")
            self._release_row()
        self._flush()
        while self.lines and self.lines[-1] == "":
            self.lines.pop()
        if self.truncated:
            self.lines.append("… (truncated)")
        return "\n".join(self.lines)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_RAW_TEXT_TAGS = frozenset({"script", "style", "textarea", "title", "xmp"})
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-:")
_ATTR_STOP = frozenset(" \t\n\r\f/=")


def _parse_tag(inner: str) -> tuple[str, list[tuple[str, str | None]]]:
    """Split `name attr=value ...` in one forward pass; each character is visited once."""
    n = len(inner)
    i = 0
    while i < n and inner[i] in _NAME_CHARS:
        i += 1
    name = inner[:i].lower()
    attrs: list[tuple[str, str | None]] = []
    while i < n:
        while i < n and inner[i] in " \t\n\r\f/":
            i += 1
        start = i
        while i < n and inner[i] not in _ATTR_STOP:
            i += 1
        key = inner[start:i].lower()
        while i < n and inner[i] in " \t\n\r\f":
            i += 1
        value: str | None = None
        if i < n and inner[i] == "=":
            i += 1
            while i < n and inner[i] in " \t\n\r\f":
                i += 1
            if i < n and inner[i] in "\"'":
                end = inner.find(inner[i], i + 1)
                end = n if end < 0 else end
                value, i = inner[i + 1 : end], end + 1
            else:
                start = i
                while i < n and inner[i] not in " \t\n\r\f":
                    i += 1
                value = inner[start:i]
            value = unescape(value)
        if key:
            attrs.append((key, value))
        elif i == start:
            i += 1
    return name, attrs


def _tokenize(html: str, sink: _MarkdownRenderer) -> None:
    """Linear HTML tokenizer: every `find` resumes past the previous match or ends the scan.

    The stdlib `html.parser` rescans unterminated start tags and degrades quadratically on
    inputs such as `"<a " * 60_000`; this scanner never revisits consumed characters.
    """
    n = len(html)
    lowered = html.translate(_ASCII_LOWER)
    i = 0
    while i < n:
        lt = html.find("<", i)
        if lt < 0:
            sink.handle_data(unescape(html[i:]))
            return
        if lt > i:
            sink.handle_data(unescape(html[i:lt]))
        nxt = html[lt + 1 : lt + 2]
        if html.startswith("<!--", lt):
            end = html.find("-->", lt + 4)
            if end < 0:
                return
            i = end + 3
            continue
        if not (nxt.isascii() and (nxt.isalpha() or nxt in "/!?")):
            sink.handle_data("<")
            i = lt + 1
            continue
        gt = html.find(">", lt + 1)
        if gt < 0:
            return
        inner = html[lt + 1 : gt]
        i = gt + 1
        if nxt in "!?":
            continue
        if nxt == "/":
            name, _ = _parse_tag(inner[1:])
            if name:
                sink.handle_endtag(name)
            continue
        name, attrs = _parse_tag(inner)
        sink.handle_starttag(name, attrs)
        if name in _RAW_TEXT_TAGS:
            close = lowered.find("</" + name, i)
            if close < 0:
                return
            gt = html.find(">", close)
            i = n if gt < 0 else gt + 1
            sink.handle_endtag(name)


def html_to_markdown(html: str | None) -> str:
    """Convert untrusted rich-text HTML into plain Markdown without scripts or styles."""
    if not html:
        return ""
    renderer = _MarkdownRenderer()
    _tokenize(html[:MAX_HTML_CHARS], renderer)
    return strip_terminal_controls(renderer.finish())


def _iso(ms: Any) -> str | None:
    value = _int(ms, 0)
    if value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat().replace("+00:00", "Z")


def _plain_comment(text: Any) -> str:
    clean = strip_terminal_controls(str(text or ""))
    lines = (" ".join(line.split()) for line in clean.splitlines())
    joined = "\n".join(line for line in lines if line)
    return joined if len(joined) <= MAX_COMMENT_CHARS else joined[: MAX_COMMENT_CHARS - 1] + "…"


def _comment_record(raw: Mapping[str, Any], owner: str) -> dict[str, Any]:
    return {
        "author": str(raw.get("from_nick") or "").strip() or None,
        "is_author": bool(owner) and raw.get("from_uid") == owner,
        "is_pinned": _int(raw.get("top")) > 0,
        "likes": _int(raw.get("likeCount")),
        "created_at": _iso(raw.get("_createTime")),
        "text": _plain_comment(raw.get("content")),
    }


def _guide_sections(plan: Mapping[str, Any], var: Mapping[str, Any]) -> list[dict[str, Any]]:
    variant_content = {
        str(s.get("id")): s.get("content")
        for s in var.get("guideSections") or ()
        if isinstance(s, Mapping)
    }
    sections: list[dict[str, Any]] = []
    guide = _as_mapping(plan.get("buildGuide"))
    for sec in guide.get("sections") or ():
        if not isinstance(sec, Mapping):
            continue
        sid = str(sec.get("id") or "")
        scope = str(sec.get("scope") or "build")
        html = variant_content.get(sid) if scope == "variant" else sec.get("content")
        markdown = html_to_markdown(html if isinstance(html, str) else "")
        if markdown:
            title = str(sec.get("title") or sid or "Section").strip()
            sections.append({"id": sid, "title": title, "scope": scope, "markdown": markdown})
    seen = {s["id"] for s in sections}
    for sid, html, title, scope in (
        ("description", plan.get("description") or plan.get("desc"), "Description", "build"),
        ("variantNotes", var.get("desc"), "Variant notes", "variant"),
    ):
        markdown = html_to_markdown(html) if isinstance(html, str) else ""
        if markdown and sid not in seen:
            sections.append({"id": sid, "title": title, "scope": scope, "markdown": markdown})
    return sections


def _render_notes_markdown(notes: Mapping[str, Any]) -> str:
    variant = notes["variant"]
    head = [f"# {notes['title']}"]
    meta = [
        " / ".join(x for x in (notes.get("class_name"), notes.get("ascendancy")) if x),
        notes.get("season") or "",
        f"variant {variant['index']}/{variant['count']}: {variant['name']}",
    ]
    if notes.get("author"):
        meta.append(f"by {notes['author']}")
    head.append(" · ".join(m for m in meta if m))
    head.append(f"Source: {notes['url']}")
    if notes.get("video"):
        head.append(f"Video: {notes['video']}")
    parts = ["\n".join(head)]
    parts.extend(f"## {s['title']}\n\n{s['markdown']}" for s in notes["sections"])
    comments = notes.get("comments")
    if comments is not None:
        lines = [f"## Comments ({len(comments)}/{notes.get('comment_total') or len(comments)})"]
        for c in comments:
            tags = ("[pinned] " if c["is_pinned"] else "") + ("[author] " if c["is_author"] else "")
            text = c["text"].replace("\n", "\n  ")
            lines.append(f"- {tags}{c['author'] or 'anonymous'}: {text}")
            for r in c.get("replies") or ():
                tag = "[author] " if r["is_author"] else ""
                reply = r["text"].replace("\n", "\n    ")
                lines.append(f"  - {tag}{r['author'] or 'anonymous'}: {reply}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def build_d2core_notes(
    plan: Mapping[str, Any],
    comments: Mapping[str, Any] | None = None,
    *,
    variant: int | None = None,
    url: str = D2CORE_ORIGIN,
) -> dict[str, Any]:
    """Assemble guide prose, variant notes and (optionally) comments from d2core payloads."""
    index, var = _select_variant(plan, variant, url)
    variants = [v for v in plan.get("variants") or () if isinstance(v, Mapping)]
    owner = str(plan.get("owner") or "")
    ref_url = D2coreRef(str(plan.get("_id") or ""), index if len(variants) > 1 else None).url
    notes: dict[str, Any] = {
        "source": "d2core_planner",
        "url": ref_url,
        "build_id": plan.get("_id"),
        "title": str(plan.get("title") or "").strip() or f"d2core {plan.get('_id')}",
        "class_name": plan.get("char"),
        "ascendancy": str(plan.get("ascendancy") or "").replace("_", " ") or None,
        "season": plan.get("season"),
        "author": str(plan.get("owner_nick") or "").strip() or None,
        "updated_at": _iso(plan.get("_updateTime") or plan.get("_createTime")),
        "video": safe_markdown_url(var.get("video") or plan.get("video")),
        "variant": {"index": index, "count": len(variants), "name": _variant_name(var, index)},
        "sections": _guide_sections(plan, var),
    }
    if comments is not None:
        records = []
        for raw in comments.get("data") or ():
            if not isinstance(raw, Mapping) or raw.get("deleted"):
                continue
            rec = _comment_record(raw, owner)
            rec["replies"] = [
                _comment_record(r, owner)
                for r in raw.get("replyList") or ()
                if isinstance(r, Mapping) and not r.get("deleted")
            ]
            records.append(rec)
        records.sort(key=lambda c: (not c["is_pinned"], not c["is_author"]))
        notes["comments"] = records
        total = plan.get("comment_count")
        total = total if isinstance(total, int) else comments.get("total")
        notes["comment_total"] = total if isinstance(total, int) else None
        notes["comments_truncated"] = bool(comments.get("hasNextPage"))
    notes = _clean_strings(notes)
    notes["markdown"] = _render_notes_markdown(notes)
    return notes


def read_d2core_notes(
    url: str,
    *,
    variant: int | None = None,
    include_comments: bool = True,
    http_client: Poe2HttpClient | None = None,
) -> dict[str, Any]:
    """Read d2core guide notes and pinned/author comments without starting PoB2."""
    ref = parse_d2core_planner_url(url, variant)
    owns = http_client is None
    client = http_client or Poe2HttpClient()
    try:
        plan = fetch_d2core_plan(ref, http_client=client)
        comments = fetch_d2core_comments(ref, http_client=client) if include_comments else None
    finally:
        if owns:
            client.close()
    return build_d2core_notes(plan, comments, variant=ref.variant, url=ref.url)
