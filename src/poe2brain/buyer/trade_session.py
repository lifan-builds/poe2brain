# SPDX-License-Identifier: GPL-3.0-only
"""Search / fetch / travel against the official PoE2 trade site.

- Every request goes through poe2brain's `GGGRateLimiter`, which reads the
  `X-Rate-Limit-*` / `Retry-After` headers the site sends and waits instead of
  hammering. On a 429 we stop and surface the wait time, never retry in a loop.
- POESESSID (optional) is sent only as a cookie to www.pathofexile.com. Without it,
  search works but listings carry no `hideout_token`, so travel falls back to
  opening the official trade page.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.buyer.keystats import listing_keystats
from poe2brain.http import GGGRateLimiter, compute_rate_limit_delay
from poe2brain.trade.servers import TRADE_SERVERS
from poe2brain.trade.zh_tw import localize_search_body

# Trade sites by server, shared with the CLI/MCP (poe2brain.trade.servers).
# Taiwan (台服) has its own site, accounts and POESESSID.
SITES = TRADE_SERVERS
SITE = SITES["intl"]


def localize_query_names(query: dict[str, Any]) -> dict[str, Any]:
    """The Taiwan trade site only knows item names in Chinese ("Unknown item name"
    otherwise). A unique is found by its name alone: the base names differ between
    data sources and a wrong one returns nothing."""
    import copy

    from poe2brain.buyer.zh_stats import is_cjk, item_name_to_chinese

    inner = query.get("query") or {}
    name, typ = inner.get("name"), inner.get("type")
    if not (isinstance(name, str) and name and not is_cjk(name)) and not (
        isinstance(typ, str) and typ and not is_cjk(typ)
    ):
        return query
    q = copy.deepcopy(query)
    inner = q["query"]
    if isinstance(name, str) and name:
        zh = item_name_to_chinese(name) if not is_cjk(name) else name
        if zh and is_cjk(zh):
            inner["name"] = zh
            inner.pop("type", None)
            return q
    if isinstance(typ, str) and typ and not is_cjk(typ):
        zh = item_name_to_chinese(typ)
        if zh and is_cjk(zh):
            inner["type"] = zh
    return q


def site_for(settings: Any) -> str:
    return SITES.get(getattr(settings, "server", "intl"), SITE)


BUCKET_SEARCH = "trade-search-request-limit"
BUCKET_FETCH = "trade-fetch-request-limit"
BUCKET_WHISPER = "trade-whisper-request-limit"

# Floor spacing per bucket before the site has told us its real limits.
_MIN_SPACING = {BUCKET_SEARCH: 2.0, BUCKET_FETCH: 1.0, BUCKET_WHISPER: 2.0}


class TradeError(RuntimeError):
    def __init__(
        self, message: str, *, status: int | None = None, retry_after: float | None = None
    ):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def trade_page_url(league: str, query_id: str, realm: str = "poe2", site: str = SITE) -> str:
    return f"{site}/trade2/search/{realm}/{quote(league, safe='')}/{query_id}"


class TradeSession:
    def __init__(
        self,
        *,
        get_settings: Callable[[], Any],
        get_poesessid: Callable[[], str | None],
        rate_limiter: GGGRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._get_settings = get_settings
        self._get_poesessid = get_poesessid
        self.rate_limiter = rate_limiter or GGGRateLimiter()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._last: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._data_cache: dict[tuple[str, str], tuple[float, Any]] = {}

    # --- plumbing -----------------------------------------------------------

    def headers(self, *, referer: str | None = None, xhr: bool = False) -> dict[str, str]:
        s = self._get_settings()
        h = {
            "User-Agent": s.user_agent,
            "Accept": "application/json",
            "Origin": site_for(s),
            "Referer": referer
            or f"{site_for(s)}/trade2/search/{s.realm}/{quote(s.league, safe='')}",
        }
        if xhr:
            h["X-Requested-With"] = "XMLHttpRequest"
        sid = self._get_poesessid()
        if sid:
            h["Cookie"] = f"POESESSID={sid}"
        return h

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=20.0, transport=self._transport, follow_redirects=False
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _pace(self, bucket: str) -> None:
        async with self._lock:
            gap = _MIN_SPACING.get(bucket, 1.0) - (time.monotonic() - self._last.get(bucket, 0.0))
            if gap > 0:
                await asyncio.sleep(gap)
            await self.rate_limiter.acquire_async(bucket)
            self._last[bucket] = time.monotonic()

    async def _request(
        self,
        method: str,
        url: str,
        bucket: str,
        *,
        json_body: Any = None,
        params: Mapping[str, str] | None = None,
        referer: str | None = None,
        xhr: bool = False,
    ) -> tuple[int, Any]:
        await self._pace(bucket)
        resp = await self.client.request(
            method,
            url,
            json=json_body,
            params=params,
            headers=self.headers(referer=referer, xhr=xhr),
        )
        self.rate_limiter.update_from_headers(resp.headers, url=url, bucket=bucket)
        try:
            data = resp.json()
        except ValueError:
            data = {"raw": resp.text[:300]}
        if resp.status_code == 429:
            wait = compute_rate_limit_delay(resp.headers, safety_buffer=1.0)
            raise TradeError(
                f"交易站要求暫停（rate limit），約 {wait:.0f} 秒後再試",
                status=429,
                retry_after=wait,
            )
        return resp.status_code, data

    async def check_login(self) -> bool | None:
        """True = POESESSID is a live login, False = expired/guest, None = can't tell.

        The character-window API answers 200 [] for guest sessions too, so look at the
        account page instead: logged in it shows the profile link, otherwise the site
        sends you to /login.
        """
        if not self._get_poesessid():
            return False
        s = self._get_settings()
        h = self.headers(referer=f"{site_for(s)}/")
        h["Accept"] = "text/html"
        try:
            resp = await self.client.get(
                f"{site_for(s)}/my-account", headers=h, follow_redirects=True
            )
        except httpx.HTTPError:
            return None
        if "/login" in str(resp.url) or resp.status_code in (401, 403):
            return False
        if resp.status_code == 200:
            return "view-profile/" in resp.text
        return None

    def rate_status(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        now = time.monotonic()
        for b in (BUCKET_SEARCH, BUCKET_FETCH, BUCKET_WHISPER):
            out[b] = {
                "wait_s": round(self.rate_limiter.pending_delay(b), 1),
                "windows": [
                    {"max": w.max_hits, "period": w.window_seconds, "hits": w.current_hits}
                    for w in self.rate_limiter.snapshot(b)
                ],
            }
        out["_ts"] = now
        return out

    # --- API ----------------------------------------------------------------

    async def search(self, query: dict[str, Any]) -> dict[str, Any]:
        s = self._get_settings()
        if getattr(s, "server", "intl") == "tw":
            query = localize_query_names(query)
        url = f"{site_for(s)}/api/trade2/search/{s.realm}/{quote(s.league, safe='')}"
        # Taiwan site only knows Chinese base/unique names.
        query = localize_search_body(query, getattr(s, "server", "intl"))
        status, data = await self._request("POST", url, BUCKET_SEARCH, json_body=query)
        if status >= 400:
            msg = _site_error(data, status)
            if status == 400 and await self._league_gone(s.league):
                msg = f"聯盟「{s.league}」已經不在交易站的清單裡（可能已結束），請到設定換聯盟"
            raise TradeError(msg, status=status)
        qid = str(data.get("id") or "")
        return {
            "id": qid,
            "total": int(data.get("total") or 0),
            "result": [str(x) for x in data.get("result") or []],
            "url": trade_page_url(s.league, qid, s.realm, site_for(s)),
        }

    async def fetch(self, ids: list[str], query_id: str | None) -> list[dict[str, Any]]:
        s = self._get_settings()
        out: list[dict[str, Any]] = []
        for i in range(0, len(ids), 10):
            batch = ids[i : i + 10]
            url = f"{site_for(s)}/api/trade2/fetch/{','.join(batch)}"
            params = {"realm": s.realm}
            if query_id:
                params["query"] = query_id
            status, data = await self._request("GET", url, BUCKET_FETCH, params=params)
            if status >= 400:
                raise TradeError(_site_error(data, status), status=status)
            _dump_debug("last_fetch.json", data)
            for row in data.get("result") or []:
                if isinstance(row, Mapping):
                    out.append(
                        simplify_listing(
                            row, query_id=query_id, league=s.league, realm=s.realm, site=site_for(s)
                        )
                    )
        return out

    async def _data(self, kind: str, ttl: float = 4 * 3600) -> Any:
        s = self._get_settings()
        key = (site_for(s), kind)
        hit = self._data_cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        status, data = await self._request(
            "GET", f"{site_for(s)}/api/trade2/data/{kind}", "trade-data"
        )
        if status >= 400:
            raise TradeError(_site_error(data, status), status=status)
        self._data_cache[key] = (time.time(), data)
        return data

    async def currencies(self) -> dict[str, dict[str, str]]:
        """Currency id -> {text, image} for price icons (localized per server)."""
        s = self._get_settings()
        data = await self._data("static")
        out: dict[str, dict[str, str]] = {}
        for grp in data.get("result") or []:
            for e in grp.get("entries") or [] if isinstance(grp, Mapping) else []:
                if isinstance(e, Mapping) and e.get("id"):
                    img = str(e.get("image") or "")
                    if img.startswith("/"):
                        img = site_for(s) + img
                    out[str(e["id"])] = {"text": str(e.get("text") or e["id"]), "image": img}
        return out

    async def stats(self) -> list[dict[str, Any]]:
        """Flat list of searchable stats (text is localized: Chinese on the TW site)."""
        data = await self._data("stats")
        out: list[dict[str, Any]] = []
        for grp in data.get("result") or []:
            if not isinstance(grp, Mapping):
                continue
            label = str(grp.get("label") or grp.get("id") or "")
            for e in grp.get("entries") or []:
                if isinstance(e, Mapping) and e.get("id"):
                    row = {"id": e["id"], "text": e.get("text") or e["id"], "group": label}
                    opts = (e.get("option") or {}).get("options") if e.get("option") else None
                    if opts:
                        row["options"] = [
                            {"id": o.get("id"), "text": o.get("text")}
                            for o in opts
                            if isinstance(o, Mapping)
                        ]
                    out.append(row)
        return out

    async def _league_gone(self, league: str) -> bool:
        try:
            return league not in {x["id"] for x in await self.leagues()}
        except Exception:  # noqa: BLE001 - can't tell; keep the site's own error
            return False

    async def leagues(self) -> list[dict[str, Any]]:
        s = self._get_settings()
        url = f"{site_for(s)}/api/trade2/data/leagues"
        status, data = await self._request("GET", url, "trade-data")
        if status >= 400:
            raise TradeError(_site_error(data, status), status=status)
        rows = data.get("result") or []
        return [
            {"id": r.get("id"), "text": r.get("text") or r.get("id")}
            for r in rows
            if isinstance(r, Mapping) and r.get("realm", s.realm) == s.realm
        ]

    async def search_and_fetch(self, query: dict[str, Any], limit: int = 20) -> dict[str, Any]:
        res = await self.search(query)
        listings = await self.fetch(res["result"][:limit], res["id"]) if res["result"] else []
        return {**res, "listings": listings, "logged_in": bool(self._get_poesessid())}

    async def travel(
        self, token: str, *, cont: bool = False, referer: str | None = None
    ) -> dict[str, Any]:
        """Same request the trade site's own "Travel to Hideout" button sends."""
        if not self._get_poesessid():
            raise TradeError("需要先在設定填入 POESESSID 才能直接傳送", status=401)
        s = self._get_settings()
        body: dict[str, Any] = {"token": token}
        if cont:
            body["continue"] = True
        status, data = await self._request(
            "POST",
            f"{site_for(s)}/api/trade2/whisper",
            BUCKET_WHISPER,
            json_body=body,
            referer=referer,
            xhr=True,
        )
        if status in (401, 403):
            raise TradeError("POESESSID 已失效或未登入，請重新取得", status=status)
        if status >= 400:
            raise TradeError(_site_error(data, status), status=status)
        if isinstance(data, Mapping) and data.get("success"):
            return {"ok": True}
        # The site answers "in demand" style prompts asking to confirm again.
        return {"ok": False, "needs_continue": True, "message": _site_error(data, status)}


def _dump_debug(name: str, data: Any) -> None:
    """Keep the last raw response next to where the dashboard runs (for format checks)."""
    try:
        from pathlib import Path

        d = Path.cwd() / ".buyer-debug"
        d.mkdir(exist_ok=True)
        (d / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


def _site_error(data: Any, status: int) -> str:
    if isinstance(data, Mapping):
        err = data.get("error")
        if isinstance(err, Mapping) and err.get("message"):
            return f"交易站回應 {status}：{err['message']}"
        if data.get("message"):
            return f"交易站回應 {status}：{data['message']}"
    return f"交易站回應 {status}"


MOD_SECTIONS = (
    ("enchantMods", "enchant", "附魔"),
    ("runeMods", "rune", "符文"),
    ("implicitMods", "implicit", "固定"),
    ("fracturedMods", "fractured", "破裂"),
    ("explicitMods", "explicit", "詞綴"),
    ("desecratedMods", "desecrated", "褻瀆"),
    ("craftedMods", "crafted", "工藝"),
)
FRAME_RARITY = {0: "normal", 1: "magic", 2: "rare", 3: "unique", 4: "gem", 5: "currency"}


def _fmt_num(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def _ranges_text(mags: list[Mapping[str, Any]], stat_hash: str | None) -> str:
    use = [m for m in mags if not stat_hash or m.get("hash") == stat_hash] or mags
    parts = []
    for m in use:
        lo, hi = m.get("min"), m.get("max")
        if lo is None or hi is None:
            continue
        lo, hi = sorted((float(lo), float(hi)))
        parts.append(_fmt_num(lo) if lo == hi else f"{_fmt_num(lo)}–{_fmt_num(hi)}")
    return ", ".join(parts)


def _mod_lines(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Mod lines with P/S tier and roll range, from either fetch shape:
    - object form: {"description", "hash", "mods": [{"name", "tier", "magnitudes"}]}
    - string form + item.extended.mods / item.extended.hashes (as on the trade site).
    """
    ext = item.get("extended") if isinstance(item.get("extended"), Mapping) else {}
    ext_mods = ext.get("mods") if isinstance(ext.get("mods"), Mapping) else {}
    ext_hashes = ext.get("hashes") if isinstance(ext.get("hashes"), Mapping) else {}
    out: list[dict[str, Any]] = []
    for key, domain, label in MOD_SECTIONS:
        lines = item.get(key) or []
        if not isinstance(lines, list):
            continue
        sec_mods = ext_mods.get(domain) or []
        sec_hashes = ext_hashes.get(domain) or []
        for i, line in enumerate(lines):
            tier = name = None
            ranges = ""
            if isinstance(line, Mapping):
                text = _mod_text(line)
                stat_hash = line.get("hash")
                subs = line.get("mods") if isinstance(line.get("mods"), list) else []
                if subs and isinstance(subs[0], Mapping):
                    tier = subs[0].get("tier")
                    name = subs[0].get("name")
                    ranges = _ranges_text(list(subs[0].get("magnitudes") or []), stat_hash)
            else:
                text = str(line)
                stat_hash = None
                idxs: list[int] = []
                if i < len(sec_hashes) and isinstance(sec_hashes[i], list) and sec_hashes[i]:
                    stat_hash = sec_hashes[i][0]
                    if len(sec_hashes[i]) > 1 and isinstance(sec_hashes[i][1], list):
                        idxs = [x for x in sec_hashes[i][1] if isinstance(x, int)]
                tiers = []
                mags: list[Mapping[str, Any]] = []
                for j in idxs:
                    if 0 <= j < len(sec_mods) and isinstance(sec_mods[j], Mapping):
                        m = sec_mods[j]
                        if m.get("tier"):
                            tiers.append(str(m["tier"]))
                        name = name or m.get("name")
                        mags.extend(x for x in m.get("magnitudes") or [] if isinstance(x, Mapping))
                tier = "+".join(tiers) or None
                ranges = _ranges_text(mags, stat_hash) if mags else ""
            out.append(
                {
                    "kind": label,
                    "domain": domain,
                    "text": _strip_markup(text),
                    "tier": tier,
                    "affix": _strip_markup(str(name)) if name else None,
                    "range": ranges or None,
                    "stat": stat_hash,
                }
            )
    return out


def _props(raw: Any) -> list[dict[str, Any]]:
    out = []
    for p in raw or []:
        if not isinstance(p, Mapping):
            continue
        name = _strip_markup(str(p.get("name") or ""))
        vals = [str(v[0]) for v in p.get("values") or [] if isinstance(v, list) and v]
        if "{0}" in name:
            for k, v in enumerate(vals):
                name = name.replace("{" + str(k) + "}", v)
            vals = []
        out.append({"name": name, "values": vals, "type": p.get("type")})
    return out


def _dps(props: list[dict[str, Any]]) -> dict[str, float] | None:
    # Property type ids as used by the trade site: 9 phys, 10 ele, 11 chaos, 13 APS.
    def avg(vals: list[str]) -> float:
        total = 0.0
        for v in vals:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v)]
            if len(nums) >= 2:
                total += (nums[0] + nums[1]) / 2
        return total

    by = {p.get("type"): p for p in props}
    aps_p = by.get(13)
    if not aps_p or not aps_p["values"]:
        return None
    try:
        aps = float(re.findall(r"\d+(?:\.\d+)?", aps_p["values"][0])[0])
    except (IndexError, ValueError):
        return None
    phys = avg(by[9]["values"]) * aps if 9 in by else 0.0
    ele = avg(by[10]["values"]) * aps if 10 in by else 0.0
    chaos = avg(by[11]["values"]) * aps if 11 in by else 0.0
    if not (phys or ele or chaos):
        return None
    return {
        "total": round(phys + ele + chaos, 1),
        "phys": round(phys, 1),
        "ele": round(ele, 1),
        "chaos": round(chaos, 1),
    }


def simplify_listing(
    row: Mapping[str, Any],
    *,
    query_id: str | None,
    league: str,
    realm: str,
    site: str = SITE,
) -> dict[str, Any]:
    listing = row.get("listing") or {}
    item = row.get("item") or {}
    price = listing.get("price") or {}
    acct = listing.get("account") or {}
    props = _props(item.get("properties"))
    reqs = _props(item.get("requirements"))
    sockets = item.get("sockets") if isinstance(item.get("sockets"), list) else []
    out = {
        "id": str(row.get("id") or ""),
        "name": _strip_markup(str(item.get("name") or "")),
        "type": _strip_markup(str(item.get("typeLine") or item.get("baseType") or "")),
        "rarity": FRAME_RARITY.get(item.get("frameType"), str(item.get("rarity") or "").lower()),
        "ilvl": item.get("ilvl"),
        "icon": item.get("icon"),
        "w": item.get("w"),
        "h": item.get("h"),
        "corrupted": bool(item.get("corrupted")),
        "identified": item.get("identified", True),
        "props": props,
        "reqs": reqs,
        "sockets": len(sockets),
        "dps": _dps(props),
        "mods": _mod_lines(item),
        "price": {
            "amount": price.get("amount"),
            "currency": price.get("currency"),
            "type": price.get("type"),
        },
        "fee": listing.get("fee"),
        "instant": listing.get("fee") is not None or bool(listing.get("hideout_token")),
        "hideout_token": listing.get("hideout_token"),
        "whisper": listing.get("whisper"),
        "seller": acct.get("name"),
        "character": acct.get("lastCharacterName"),
        "online": acct.get("online") is not None and acct.get("online") is not False,
        "indexed": listing.get("indexed"),
        "page_url": trade_page_url(league, query_id, realm, site) if query_id else None,
        "query_id": query_id,
    }
    out["keystats"] = listing_keystats(out)
    return out


def _mod_text(line: Any) -> str:
    # PoE2 fetch sometimes returns mods as objects, e.g. {"description": "...", ...}.
    if isinstance(line, Mapping):
        for key in ("description", "text", "name"):
            if line.get(key):
                return str(line[key])
        return ""
    return str(line)


def _strip_markup(text: str) -> str:
    # "[Spell|Spell] damage" -> "Spell damage"
    return re.sub(r"\[([^\]|]+)\|([^\]]+)\]", r"\2", text).replace("[", "").replace("]", "")
