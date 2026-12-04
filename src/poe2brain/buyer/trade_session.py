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
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.http import GGGRateLimiter, compute_rate_limit_delay

SITE = "https://www.pathofexile.com"
# Trade sites by server. Taiwan (台服) has its own site, accounts and POESESSID.
SITES = {"intl": "https://www.pathofexile.com", "tw": "https://pathofexile.tw"}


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
        url = f"{site_for(s)}/api/trade2/search/{s.realm}/{quote(s.league, safe='')}"
        status, data = await self._request("POST", url, BUCKET_SEARCH, json_body=query)
        if status >= 400:
            raise TradeError(_site_error(data, status), status=status)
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
            for row in data.get("result") or []:
                if isinstance(row, Mapping):
                    out.append(
                        simplify_listing(
                            row, query_id=query_id, league=s.league, realm=s.realm, site=site_for(s)
                        )
                    )
        return out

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


def _site_error(data: Any, status: int) -> str:
    if isinstance(data, Mapping):
        err = data.get("error")
        if isinstance(err, Mapping) and err.get("message"):
            return f"交易站回應 {status}：{err['message']}"
        if data.get("message"):
            return f"交易站回應 {status}：{data['message']}"
    return f"交易站回應 {status}"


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
    mods: list[dict[str, str]] = []
    for key, label in (
        ("enchantMods", "附魔"),
        ("runeMods", "符文"),
        ("implicitMods", "固定"),
        ("fracturedMods", "破裂"),
        ("explicitMods", "詞綴"),
        ("desecratedMods", "褻瀆"),
        ("craftedMods", "工藝"),
    ):
        for line in item.get(key) or []:
            mods.append({"kind": label, "text": _strip_markup(_mod_text(line))})
    return {
        "id": str(row.get("id") or ""),
        "name": item.get("name") or "",
        "type": item.get("typeLine") or item.get("baseType") or "",
        "ilvl": item.get("ilvl"),
        "icon": item.get("icon"),
        "corrupted": bool(item.get("corrupted")),
        "mods": mods,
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
    }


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
    import re

    return re.sub(r"\[([^\]|]+)\|([^\]]+)\]", r"\2", text).replace("[", "").replace("]", "")
