# SPDX-License-Identifier: GPL-3.0-only
"""Want-list watchers: notify when a new listing matches a saved search.

Two modes per want-list entry:
- "live": the trade site's own live-search websocket
  (wss://www.pathofexile.com/api/trade2/live/<realm>/<league>/<query id>). Needs POESESSID.
  The PoE2 message shape isn't publicly documented, so we accept both forms seen in
  community code: {"new": [ids...]} and {"result": "<jwt>"} / {"result": [...]}.
  Verify on 1.0 launch day with one entry before relying on it.
- "poll": re-run the saved search every N seconds through the same rate limiter and
  report ids we haven't seen. Works without POESESSID; slower but predictable.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from poe2brain.buyer.settings import _Store, app_dir
from poe2brain.buyer.trade_session import TradeError, TradeSession, site_for

_LOG = logging.getLogger(__name__)

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


class Wishlist:
    def __init__(self) -> None:
        self._store = _Store(app_dir() / "wishlist.json")
        self.entries: list[dict[str, Any]] = self._store.read([]) or []

    def save(self) -> None:
        self._store.write(self.entries)

    def add(
        self,
        *,
        name: str,
        query: dict[str, Any],
        mode: str = "poll",
        poll_seconds: int = 120,
        max_price: float | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "name": name or "未命名",
            "query": query,
            "mode": mode if mode in ("live", "poll") else "poll",
            "poll_seconds": max(60, int(poll_seconds)),
            "enabled": True,
            "query_id": None,
            "created": time.time(),
        }
        self.entries.append(entry)
        self.save()
        return entry

    def get(self, entry_id: str) -> dict[str, Any] | None:
        return next((e for e in self.entries if e["id"] == entry_id), None)

    def update(self, entry_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        e = self.get(entry_id)
        if e is None:
            return None
        for k in ("name", "mode", "poll_seconds", "enabled", "query"):
            if k in patch:
                e[k] = patch[k]
        e["poll_seconds"] = max(60, int(e.get("poll_seconds") or 120))
        self.save()
        return e

    def remove(self, entry_id: str) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e["id"] != entry_id]
        self.save()
        return len(self.entries) != before


class WatchManager:
    def __init__(
        self,
        session: TradeSession,
        wishlist: Wishlist,
        emit: Emit,
        get_settings: Callable[[], Any],
        get_poesessid: Callable[[], str | None],
    ) -> None:
        self.session = session
        self.wishlist = wishlist
        self.emit = emit
        self._get_settings = get_settings
        self._get_poesessid = get_poesessid
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.status: dict[str, dict[str, Any]] = {}

    def sync(self) -> None:
        """Start/stop tasks so they match enabled entries (capped by live_max_concurrent)."""
        want = [e for e in self.wishlist.entries if e.get("enabled")]
        cap = int(self._get_settings().live_max_concurrent)
        live_count = 0
        keep: set[str] = set()
        for e in want:
            if e["mode"] == "live":
                if live_count >= cap:
                    self.status[e["id"]] = {"state": "skipped", "detail": f"超過同時 {cap} 條上限"}
                    continue
                live_count += 1
            keep.add(e["id"])
            if e["id"] not in self.tasks or self.tasks[e["id"]].done():
                self.tasks[e["id"]] = asyncio.create_task(self._run(e["id"]))
        for eid in list(self.tasks):
            if eid not in keep:
                self.tasks.pop(eid).cancel()
                self.status[eid] = {"state": "stopped"}

    async def stop_all(self) -> None:
        for t in self.tasks.values():
            t.cancel()
        self.tasks.clear()

    def restart(self, entry_id: str) -> None:
        t = self.tasks.pop(entry_id, None)
        if t:
            t.cancel()
        self.sync()

    async def _set(self, eid: str, state: str, detail: str = "") -> None:
        self.status[eid] = {"state": state, "detail": detail, "ts": time.time()}
        await self.emit("watch_status", {"id": eid, **self.status[eid]})

    async def _ensure_query(self, entry: dict[str, Any]) -> tuple[str, list[str]]:
        res = await self.session.search(entry["query"])
        entry["query_id"] = res["id"]
        self.wishlist.save()
        return res["id"], res["result"]

    async def _notify(self, entry: dict[str, Any], ids: list[str], query_id: str) -> None:
        if not ids:
            return
        listings = await self.session.fetch(ids[:10], query_id)
        await self.emit(
            "wish_hit", {"entry_id": entry["id"], "name": entry["name"], "listings": listings}
        )

    async def _run(self, eid: str) -> None:
        backoff = 5.0
        while True:
            entry = self.wishlist.get(eid)
            if entry is None or not entry.get("enabled"):
                return
            try:
                if entry["mode"] == "live" and self._get_poesessid():
                    await self._run_live(entry)
                else:
                    await self._run_poll(entry)
                backoff = 5.0
            except asyncio.CancelledError:
                raise
            except TradeError as exc:
                wait = exc.retry_after or backoff
                await self._set(eid, "error", f"{exc}（{wait:.0f} 秒後重試）")
                await asyncio.sleep(wait)
                backoff = min(backoff * 2, 600)
            except Exception as exc:  # noqa: BLE001
                _LOG.exception("watch %s failed", eid)
                await self._set(
                    eid, "error", f"{type(exc).__name__}: {exc}（{backoff:.0f} 秒後重試）"
                )
                await asyncio.sleep(backoff + random.uniform(0, 3))
                backoff = min(backoff * 2, 600)

    async def _run_poll(self, entry: dict[str, Any]) -> None:
        eid = entry["id"]
        _, first = await self._ensure_query(entry)
        seen = set(first)
        await self._set(eid, "polling", f"每 {entry['poll_seconds']} 秒檢查，目前 {len(first)} 筆")
        while True:
            await asyncio.sleep(entry["poll_seconds"] + random.uniform(0, 10))
            prev = entry.pop("prev_query", None)
            if prev:
                # The query was widened (guide level cap went up). Listings that only now
                # match aren't new listings: take what's new under the old query as new, and
                # everything the widened query returns as seen.
                old = await self.session.search(prev)
                fresh = [i for i in old["result"] if i not in seen]
                qid, ids = await self._ensure_query(entry)
                seen.update(ids)
                new = fresh
                if new:
                    await self._notify(entry, new, old["id"])
                await self._set(
                    eid, "polling", f"上次檢查 {time.strftime('%H:%M:%S')}，新 {len(new)} 筆"
                )
                continue
            qid, ids = await self._ensure_query(entry)
            new = [i for i in ids if i not in seen]
            seen.update(ids)
            if new:
                await self._notify(entry, new, qid)
            await self._set(
                eid, "polling", f"上次檢查 {time.strftime('%H:%M:%S')}，新 {len(new)} 筆"
            )

    async def _run_live(self, entry: dict[str, Any]) -> None:
        import aiohttp

        eid = entry["id"]
        s = self._get_settings()
        qid, _ = await self._ensure_query(entry)
        host = site_for(s).split("://", 1)[1]
        url = f"wss://{host}/api/trade2/live/{s.realm}/{quote(s.league, safe='')}/{qid}"
        headers = {
            "User-Agent": s.user_agent,
            "Origin": site_for(s),
            "Cookie": f"POESESSID={self._get_poesessid()}",
        }
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(url, headers=headers, heartbeat=30) as ws:
                await self._set(eid, "live", "已連線，等待新上架")
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        continue
                    try:
                        data = json.loads(msg.data)
                    except ValueError:
                        continue
                    if data.get("auth") is False:
                        await self._set(eid, "error", "live search 未通過驗證（POESESSID 失效？）")
                        return
                    ids = _ids_from_live(data)
                    if ids:
                        await self._notify(entry, ids, qid)
                code = ws.close_code
        await self._set(eid, "reconnecting", f"連線關閉（code {code}），稍後重連")
        await asyncio.sleep(10 + random.uniform(0, 10))


def _ids_from_live(data: dict[str, Any]) -> list[str]:
    new = data.get("new")
    if isinstance(new, list):
        return [str(x) for x in new]
    res = data.get("result")
    if isinstance(res, list):
        return [str(x) for x in res]
    if isinstance(res, str):
        # Some builds send a signed token wrapping ids; fetch accepts it as a single id.
        return [res]
    return []
