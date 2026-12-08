# SPDX-License-Identifier: GPL-3.0-only
"""Local dashboard server for item price-check / buy / want-list.

Binds to 127.0.0.1 only and rejects requests whose Host/Origin isn't this
dashboard, so other web pages can't drive it or read POESESSID status.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
import webbrowser
from pathlib import Path
from typing import Any

from aiohttp import web

from poe2brain.buyer import settings as st
from poe2brain.buyer.build import BuildLink, BuildUnavailable, pob_text_for
from poe2brain.buyer.item_view import (
    SLOT_LABELS,
    NotAnItem,
    build_query,
    parse_item,
    summarize_item,
)
from poe2brain.buyer.keystats import DEFAULT_WEIGHTS, LABELS
from poe2brain.buyer.live import WatchManager, Wishlist
from poe2brain.buyer.stores import Bookmarks, GearStore, SlotPositions
from poe2brain.buyer.trade_session import TradeError, TradeSession, site_for

_LOG = logging.getLogger("poe2buyer")
STATIC = Path(__file__).parent / "static"


def localize_names(item: dict[str, Any]) -> dict[str, Any]:
    """Show an English (PoB) item with the names the Taiwan client uses."""
    from poe2brain.buyer.zh_stats import item_name_to_chinese

    out = dict(item)
    for k in ("name", "base_type"):
        if out.get(k):
            out[k] = item_name_to_chinese(out[k])
    return out


def with_pob_text(item: Any, tolerance: float) -> dict[str, Any]:
    summary = summarize_item(item, tolerance=tolerance)
    try:
        summary["pob_text"] = pob_text_for(item)
    except Exception:  # noqa: BLE001 - only needed for the PoB2 build
        _LOG.debug("pob text failed", exc_info=True)
    return summary


class App:
    def __init__(self) -> None:
        self.settings = st.load_settings()
        self.session = TradeSession(
            get_settings=lambda: self.settings, get_poesessid=st.get_poesessid
        )
        self.wishlist = Wishlist()
        self.clients: set[asyncio.Queue[str]] = set()
        self.watch = WatchManager(
            self.session, self.wishlist, self.emit, lambda: self.settings, st.get_poesessid
        )
        self.last_item: dict[str, Any] | None = None
        self.gear = GearStore()
        self.bookmarks = Bookmarks()
        self.build = BuildLink()
        self.rates: dict[str, float] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.copier: Any = None
        # Is the stored POESESSID a live login? "unknown" until the first check.
        self.login: dict[str, Any] = {"state": "unknown", "checked_at": 0.0}
        self.login_proc: Any = None
        self.poe2db_proc: Any = None
        self.update_info: dict[str, Any] = {}
        self.updating = False
        self.positions = SlotPositions()
        self.last_pos: tuple[int, int] | None = None

    # --- events -------------------------------------------------------------
    async def emit(self, kind: str, data: dict[str, Any]) -> None:
        payload = f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        for q in list(self.clients):
            q.put_nowait(payload)

    def emit_threadsafe(self, kind: str, data: dict[str, Any]) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.emit(kind, data), self.loop)

    # --- item from hotkey (called on the listener thread) ---------------------
    def on_clipboard_item(self, text: str, pos: tuple[int, int] | None = None) -> None:
        try:
            item = parse_item(text)
            summary = with_pob_text(item, self.settings.roll_tolerance)
            self.last_item = summary
            self.last_pos = pos
            self.emit_threadsafe("item", summary)
        except NotAnItem as exc:
            self.emit_threadsafe("notice", {"level": "warn", "message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("parse failed")
            self.emit_threadsafe("notice", {"level": "error", "message": f"解析失敗：{exc}"})

    def on_sweep(self, results: list[tuple[str, str | None]]) -> None:
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.apply_sweep(results), self.loop)

    async def apply_sweep(self, results: list[tuple[str, str | None]]) -> dict[str, Any]:
        """Items read by the one-key sweep -> gear slots (and PoB2 when a build is active)."""
        read, missing, bad = [], [], []
        for slot, text in results:
            if not text:
                missing.append(slot)
                continue
            try:
                summary = with_pob_text(parse_item(text), self.settings.roll_tolerance)
            except Exception:  # noqa: BLE001
                bad.append(slot)
                continue
            if slot not in (summary.get("slots") or []):
                bad.append(slot)  # e.g. the panel moved and we hovered something else
                continue
            entry = self.gear.set(slot, summary)
            read.append(slot)
            if entry.get("pob_text") and self.build.info.get("mode"):
                try:
                    await self.build.equip(slot, entry["pob_text"], self.gear.slots)
                except Exception:  # noqa: BLE001
                    _LOG.debug("pob equip failed", exc_info=True)
        res = {"read": read, "missing": missing, "mismatch": bad}
        await self.emit("gear", {**res, "gear": self.gear.slots, "build": self.build.info})
        return res

    def on_copy_error(self, msg: str) -> None:
        self.emit_threadsafe("notice", {"level": "warn", "message": msg})

    def start_hotkeys(self) -> str | None:
        try:
            from poe2brain.buyer.hotkey import ItemCopier
        except ImportError as exc:
            return f"熱鍵未啟用（缺少套件：{exc.name}）"
        try:
            if self.copier:
                self.copier.stop()
            self.copier = ItemCopier(
                lambda: self.settings,
                self.on_clipboard_item,
                self.on_copy_error,
                get_positions=lambda: dict(self.positions.pos),
                on_sweep=self.on_sweep,
            )
            self.copier.start()
        except Exception as exc:  # noqa: BLE001
            return f"熱鍵未啟用：{exc}"
        return None

    def state(self) -> dict[str, Any]:
        sid = st.get_poesessid()
        return {
            "settings": self.settings.public(),
            "poesessid": st.mask(sid),
            "logged_in": bool(sid),
            "login": {**self.login, "window_open": self.login_proc is not None},
            "update": self.update_info,
            "wishlist": self.wishlist.entries,
            "watch_status": self.watch.status,
            "last_item": self.last_item,
            "rate": self.session.rate_status(),
            "gear": self.gear.slots,
            "slot_labels": SLOT_LABELS,
            "stat_labels": LABELS,
            "weights": {**DEFAULT_WEIGHTS, **(self.settings.weights or {})},
            "rates": self.price_rates(),
            "bookmark_ids": [b["id"] for b in self.bookmarks.items],
            "build": self.build.info,
            "slot_positions": sorted(self.positions.pos),
        }

    def price_rates(self) -> dict[str, float]:
        rates = {"exalted": 1.0, **self.rates}
        if self.settings.divine_in_exalted > 0:
            rates["divine"] = self.settings.divine_in_exalted
        return rates

    async def check_login(self) -> dict[str, Any]:
        ok = await self.session.check_login()
        state = {True: "ok", False: "expired" if st.get_poesessid() else "none"}.get(ok, "unknown")
        changed = state != self.login["state"]
        self.login = {"state": state, "checked_at": time.time()}
        if changed:
            await self.emit("login", self.login)
        return self.login

    async def login_watch(self, every_s: float = 1200) -> None:
        """Check the site login now and then, so an expired POESESSID shows up early."""
        while True:
            try:
                await self.check_login()
            except Exception:  # noqa: BLE001
                _LOG.debug("login check failed", exc_info=True)
            await asyncio.sleep(every_s)

    async def check_update(self) -> dict[str, Any]:
        from poe2brain.buyer import updater

        self.update_info = await asyncio.get_running_loop().run_in_executor(None, updater.check)
        return self.update_info

    async def apply_update(self) -> dict[str, Any]:
        """Pull the new version and restart into it. The page reloads by itself."""
        from poe2brain.buyer import updater

        if self.updating:
            return {"ok": True}
        self.updating = True
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, updater.pull)
        if not res.get("ok"):
            self.updating = False
            await self.emit("notice", {"level": "warn", "message": str(res.get("error"))})
            return res
        root = updater.repo_root()
        msg = "安裝新套件後重開，約需 30 秒" if res.get("deps_changed") else "幾秒後重開"
        try:
            await loop.run_in_executor(
                None, updater.spawn_restart, root, bool(res.get("deps_changed"))
            )
        except Exception as exc:  # noqa: BLE001 - keep running on the old code
            self.updating = False
            _LOG.exception("restart failed")
            await self.emit(
                "notice", {"level": "warn", "message": f"新版已下載，但沒能自動重開：{exc}"}
            )
            return {"ok": False, "error": str(exc)}
        await self.emit("update", {"message": f"儀表板已更新到新版，{msg}"})
        loop.call_later(0.8, os._exit, 0)
        return res

    async def update_watch(self, every_s: float = 600) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                info = await self.check_update()
                if info.get("behind"):
                    await self.emit("update_available", info)
                    if self.settings.auto_update and not self.build_busy():
                        await self.apply_update()
            except Exception:  # noqa: BLE001
                _LOG.exception("update check failed")
            await asyncio.sleep(every_s)

    def build_busy(self) -> bool:
        return self.poe2db_proc is not None or self.login_proc is not None

    def apply_import(self, res: dict[str, Any]) -> None:
        char = dict(res.get("character") or {})
        for k, v in (self.settings.character or {}).items():
            if k.startswith("cap_") and k not in char:
                char[k] = v  # keep caps the player set by hand when PoB doesn't say
        st.update_settings(self.settings, {"character": char})
        if res.get("gear") is not None:
            for slot in [s for s in self.gear.slots if s != "jewel"]:
                self.gear.remove(slot)  # the build replaces what's equipped
            for slot, item in res["gear"].items():
                if self.settings.server == "tw":
                    item = localize_names(item)
                self.gear.set(slot, item)

    async def import_tw_character(self, name: str) -> dict[str, Any]:
        """Fetch the character's PoB2 code from poe2db and load it.

        When poe2db has no code for it yet, open the poe2db window in the background
        (the player logs in with the Taiwan account there once) and report "pending";
        the result then arrives as a "build" event.
        """
        from poe2brain.buyer import poe2db

        got = await poe2db.fetch_code(name)
        if got.get("code"):
            res = await self.build.import_build(got["code"])
            self.apply_import(res)
            return {"updated": got.get("updated"), "source_url": got["url"]}
        if self.poe2db_proc is None:
            asyncio.create_task(self._poe2db_window(name))
        return {"pending": True}

    async def _poe2db_window(self, name: str) -> None:
        import sys

        self.poe2db_proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "poe2brain.buyer.poe2db_window",
            name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await self.poe2db_proc.communicate()
        finally:
            self.poe2db_proc = None
        res: dict[str, Any] = {}
        for line in (out or b"").decode("utf-8", "replace").splitlines()[::-1]:
            try:
                res = json.loads(line)
                break
            except ValueError:
                continue
        if not res.get("code"):
            await self.emit(
                "notice", {"level": "warn", "message": res.get("error") or "沒有讀到角色"}
            )
            return
        try:
            built = await self.build.import_build(res["code"])
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("poe2db import failed")
            await self.emit("notice", {"level": "warn", "message": f"讀取角色失敗：{exc}"})
            return
        self.apply_import(built)
        await self.emit("build", {"message": f"已讀取台服角色 {name}：裝備、天賦、寶石已帶入"})

    async def open_login_window(self) -> None:
        """Run the login window as its own process and take the POESESSID it reports."""
        import sys

        site = site_for(self.settings)
        self.login_proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "poe2brain.buyer.login_window",
            site,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await self.login_proc.communicate()
        finally:
            self.login_proc = None
        res: dict[str, Any] = {}
        for line in (out or b"").decode("utf-8", "replace").splitlines()[::-1]:
            try:
                res = json.loads(line)
                break
            except ValueError:
                continue
        if res.get("poesessid"):
            old = st.get_poesessid()
            st.set_poesessid(res["poesessid"])
            login = await self.check_login()
            if login["state"] != "ok":
                if old:
                    st.set_poesessid(old)
                await self.emit(
                    "notice", {"level": "warn", "message": "看起來還沒登入成功，請再試一次"}
                )
                return
            self.watch.sync()
            await self.emit("login", {**login, "message": "已登入，POESESSID 已自動更新"})
        else:
            await self.emit(
                "notice",
                {"level": "warn", "message": res.get("error") or "登入視窗沒有回傳登入資料"},
            )

    async def load_rates(self) -> None:
        """Best effort: exalted value of common currencies from poe2brain's economy feed."""

        def _get() -> dict[str, float]:
            from poe2brain.trade.economy import EconomyService

            r = EconomyService().get_reference_rates()
            out = {k: float(v) for k, v in (r.rates_in_exalted or {}).items() if v}
            out.setdefault("divine", float(r.divine_exalted))
            out.setdefault("chaos", float(r.chaos_exalted))
            return out

        try:
            self.rates = await asyncio.get_running_loop().run_in_executor(None, _get)
        except Exception as exc:  # noqa: BLE001
            _LOG.info("price rates unavailable (%s); set 神聖石=崇高 rate in settings", exc)


# --- guards -----------------------------------------------------------------


@web.middleware
async def local_only(request: web.Request, handler: Any) -> web.StreamResponse:
    app: App = request.app["app"]
    allowed = {f"127.0.0.1:{app.settings.port}", f"localhost:{app.settings.port}"}
    if request.host not in allowed:
        return web.json_response({"error": "forbidden host"}, status=403)
    origin = request.headers.get("Origin")
    if request.method != "GET" and origin and origin.split("//", 1)[-1] not in allowed:
        return web.json_response({"error": "forbidden origin"}, status=403)
    return await handler(request)


def _err(exc: Exception) -> web.Response:
    if isinstance(exc, TradeError):
        return web.json_response(
            {"error": str(exc), "status": exc.status, "retry_after": exc.retry_after}, status=502
        )
    return web.json_response({"error": f"{type(exc).__name__}: {exc}"}, status=500)


# --- routes -----------------------------------------------------------------

routes = web.RouteTableDef()


@routes.get("/")
async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "buyer.html")


@routes.get("/events")
async def events(request: web.Request) -> web.StreamResponse:
    app: App = request.app["app"]
    resp = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await resp.prepare(request)
    q: asyncio.Queue[str] = asyncio.Queue()
    app.clients.add(q)
    try:
        await resp.write(b": hello\n\n")
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=20)
                await resp.write(msg.encode("utf-8"))
            except TimeoutError:
                await resp.write(b": ping\n\n")
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        app.clients.discard(q)
    return resp


@routes.get("/api/state")
async def get_state(request: web.Request) -> web.Response:
    return web.json_response(request.app["app"].state())


@routes.post("/api/settings")
async def post_settings(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    patch = await request.json()

    def _keys():
        s = app.settings
        return (s.hotkey, s.sweep_hotkey, s.alt_click, s.mouse_trigger)

    old_keys = _keys()
    st.update_settings(app.settings, patch)
    warn = None
    if _keys() != old_keys:
        warn = app.start_hotkeys()
    app.watch.sync()
    return web.json_response({"ok": True, "warning": warn, **app.state()})


@routes.get("/api/leagues")
async def get_leagues(request: web.Request) -> web.Response:
    try:
        return web.json_response({"leagues": await request.app["app"].session.leagues()})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.get("/api/stats")
async def get_stats(request: web.Request) -> web.Response:
    try:
        return web.json_response({"stats": await request.app["app"].session.stats()})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.get("/api/currencies")
async def get_currencies(request: web.Request) -> web.Response:
    try:
        return web.json_response({"currencies": await request.app["app"].session.currencies()})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.post("/api/fetch")
async def post_fetch(request: web.Request) -> web.Response:
    """More details for ids from an earlier search (\"載入更多\")."""
    app: App = request.app["app"]
    body = await request.json()
    ids = [str(x) for x in body.get("ids") or []][:20]
    try:
        return web.json_response({"listings": await app.session.fetch(ids, body.get("query_id"))})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.post("/api/gear")
async def post_gear(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    slot = str(body.get("slot") or "")
    if slot not in SLOT_LABELS:
        return web.json_response({"error": "unknown slot"}, status=400)
    warn = None
    if body.get("remove"):
        app.gear.remove(slot)
    else:
        entry = app.gear.set(slot, body.get("item") or {})
        item = body.get("item") or {}
        last = app.last_item or {}
        if (
            app.last_pos
            and slot in (item.get("slots") or [])
            and item.get("pob_text")
            and item.get("pob_text") == last.get("pob_text")
        ):
            # The item came from the hotkey just now: remember where this slot is on screen.
            app.positions.set(slot, app.last_pos)
        if entry.get("pob_text") and app.build.info.get("mode"):
            try:
                await app.build.equip(slot, entry["pob_text"], app.gear.slots)
            except Exception as exc:  # noqa: BLE001 - gear is saved either way
                warn = f"PoB2 沒能裝上這件：{exc}"
    return web.json_response({"gear": app.gear.slots, "build": app.build.info, "warning": warn})


@routes.get("/api/gear/open")
async def get_gear_open(request: web.Request) -> web.Response:
    """A gear slot as a full item for the item panel, rebuilt from its text if needed."""
    from poe2brain.buyer.build import pob_raw_to_clipboard

    app: App = request.app["app"]
    slot = request.query.get("slot", "")
    entry = app.gear.slots.get(slot)
    if not entry:
        return web.json_response({"error": "這格沒有裝備"}, status=404)
    if entry.get("rows") and entry.get("base_query"):
        return web.json_response(entry)
    text = str(entry.get("pob_text") or "")
    errors = []
    for candidate in (text, pob_raw_to_clipboard(text)):
        if not candidate:
            continue
        try:
            summary = with_pob_text(parse_item(candidate), app.settings.roll_tolerance)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            continue
        if not summary.get("rows"):
            errors.append("沒有詞綴")
            continue
        summary["pob_text"] = text or summary.get("pob_text")
        if app.settings.server == "tw":
            summary = localize_names(summary)
        entry = app.gear.set(
            slot, {**entry, **summary, "name": entry.get("name") or summary.get("name")}
        )
        return web.json_response(entry)
    _LOG.warning("gear open failed for %s: %s / %r", slot, errors, text[:300])
    return web.json_response(
        {"error": "這格的資料讀不出詞綴" + (f"（{errors[-1]}）" if errors else "")}, status=422
    )


@routes.post("/api/gear/positions/clear")
async def clear_positions(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    app.positions.clear()
    return web.json_response({"slot_positions": []})


@routes.get("/api/build/classes")
async def get_build_classes(request: web.Request) -> web.Response:
    try:
        return web.json_response({"classes": await request.app["app"].build.classes()})
    except BuildUnavailable as exc:
        return web.json_response({"error": str(exc)}, status=400)


@routes.get("/api/build/detect")
async def get_build_detect(request: web.Request) -> web.Response:
    """Class and level from the game's Client.txt (last level-up line)."""
    from poe2brain.buyer.client_log import detect

    app: App = request.app["app"]
    res = await asyncio.get_running_loop().run_in_executor(None, detect, app.settings.client_log)
    return web.json_response(res)


@routes.post("/api/build/new")
async def post_build_new(request: web.Request) -> web.Response:
    """Start a PoB2 character from scratch; gear comes from the game slot by slot."""
    app: App = request.app["app"]
    body = await request.json()
    try:
        await app.build.new_character(
            str(body.get("class_name") or ""),
            body.get("ascendancy") or None,
            int(body.get("level") or 1),
            app.gear.slots,
        )
    except (BuildUnavailable, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("new character failed")
        return web.json_response({"error": f"建立人物失敗：{exc}"}, status=500)
    return web.json_response({"ok": True, **app.state()})


@routes.get("/api/build/export")
async def get_build_export(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    try:
        return web.json_response({"code": await app.build.export_code(app.gear.slots)})
    except (BuildUnavailable, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"error": f"匯出失敗：{exc}"}, status=500)


from poe2brain.buyer import poe2db  # noqa: E402


@routes.post("/api/update/check")
async def post_update_check(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    return web.json_response(await app.check_update())


@routes.post("/api/update/apply")
async def post_update_apply(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    return web.json_response(await app.apply_update())


@routes.post("/api/build/import")
async def post_build_import(request: web.Request) -> web.Response:
    """Load a PoB2 build: fills the character sheet and every gear slot."""
    app: App = request.app["app"]
    body = await request.json()
    try:
        keep = app.gear.slots if body.get("keep_gear") else None
        source = str(body.get("source") or "")
        if poe2db.is_poe2db(source):
            got = await poe2db.fetch_code(source)
            if not got.get("code"):
                raise ValueError(got.get("error") or "poe2db 頁面沒有 PoB2 碼")
            source = got["code"]
        res = await app.build.import_build(source, keep)
    except (BuildUnavailable, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("build import failed")
        return web.json_response({"error": f"讀取流派失敗：{exc}"}, status=500)
    app.apply_import(res)
    return web.json_response({"ok": True, **app.state()})


@routes.post("/api/build/tw_char")
async def post_build_tw_char(request: web.Request) -> web.Response:
    """Whole Taiwan character (gear, tree, gems) via poe2db's OAuth-backed build page."""
    from poe2brain.buyer.client_log import detect

    app: App = request.app["app"]
    body = await request.json() if request.can_read_body else {}
    name = str(body.get("name") or "").strip()
    if not name:
        found = await asyncio.get_running_loop().run_in_executor(
            None, detect, app.settings.client_log
        )
        name = str(found.get("character") or "")
    if not name:
        return web.json_response(
            {"error": "找不到角色名：在遊戲裡升一次級，或在設定填 Client.txt 位置"}, status=400
        )
    try:
        res = await app.import_tw_character(name)
    except (BuildUnavailable, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    if res.get("pending"):
        return web.json_response({"pending": True, "name": name})
    return web.json_response({"ok": True, "name": name, **res, **app.state()})


@routes.get("/api/bookmarks")
async def get_bookmarks(request: web.Request) -> web.Response:
    return web.json_response({"bookmarks": request.app["app"].bookmarks.items})


@routes.post("/api/bookmarks")
async def post_bookmark(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    if body.get("remove"):
        app.bookmarks.remove(str(body["remove"]))
    elif body.get("listing"):
        app.bookmarks.add(body["listing"], note=str(body.get("note") or ""))
    return web.json_response({"bookmark_ids": [b["id"] for b in app.bookmarks.items]})


@routes.post("/api/bookmarks/check")
async def check_bookmarks(request: web.Request) -> web.Response:
    """Re-fetch bookmarked listings: refresh price/token, flag ones no longer listed."""
    app: App = request.app["app"]
    items = [b for b in app.bookmarks.items if not b.get("gone")][:20]
    ids = [b["id"] for b in items]
    try:
        by_q: dict[str | None, list[str]] = {}
        for b in items:
            by_q.setdefault(b["listing"].get("query_id"), []).append(b["id"])
        fresh: dict[str, dict[str, Any]] = {}
        for qid, group in by_q.items():
            for listing in await app.session.fetch(group, qid):
                fresh[listing["id"]] = listing
        app.bookmarks.mark(fresh, ids)
        return web.json_response({"bookmarks": app.bookmarks.items, "checked": len(ids)})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.post("/api/poesessid")
async def post_poesessid(request: web.Request) -> web.Response:
    body = await request.json()
    where = st.set_poesessid(body.get("value"))
    request.app["app"].watch.sync()
    asyncio.create_task(request.app["app"].check_login())
    return web.json_response(
        {"ok": True, "stored_in": where, "poesessid": st.mask(st.get_poesessid())}
    )


@routes.post("/api/login/check")
async def post_login_check(request: web.Request) -> web.Response:
    return web.json_response(await request.app["app"].check_login())


@routes.post("/api/login/start")
async def post_login_start(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    if app.login_proc is None:
        asyncio.create_task(app.open_login_window())
    return web.json_response({"ok": True})


@routes.post("/api/parse")
async def post_parse(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    try:
        item = parse_item(body.get("text", ""))
    except NotAnItem as exc:
        return web.json_response({"error": str(exc)}, status=400)
    app.last_item = with_pob_text(item, app.settings.roll_tolerance)
    return web.json_response(app.last_item)


@routes.post("/api/search")
async def post_search(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    try:
        query = body.get("query") or build_query(
            body["base_query"], body.get("rows", []), body.get("options")
        )
        res = await app.session.search_and_fetch(query, limit=int(body.get("limit", 20)))
        res["query"] = query
        return web.json_response(res)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@routes.post("/api/travel")
async def post_travel(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    if app.settings.travel_mode != "direct":
        return web.json_response({"ok": False, "open_url": body.get("page_url"), "mode": "browser"})
    try:
        res = await app.session.travel(
            body["token"], cont=bool(body.get("continue")), referer=body.get("page_url")
        )
        return web.json_response(res)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, TradeError) and exc.status in (401, 403):
            asyncio.create_task(app.check_login())
        return _err(exc)


@routes.get("/api/wishlist")
async def get_wishlist(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    return web.json_response({"entries": app.wishlist.entries, "status": app.watch.status})


@routes.post("/api/wishlist")
async def add_wishlist(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    query = body.get("query") or build_query(
        body["base_query"], body.get("rows", []), body.get("options"), body.get("groups")
    )
    entry = app.wishlist.add(
        name=body.get("name", ""),
        query=query,
        mode=body.get("mode", "poll"),
        poll_seconds=int(body.get("poll_seconds", 120)),
    )
    app.watch.sync()
    return web.json_response(entry)


@routes.patch("/api/wishlist/{eid}")
async def patch_wishlist(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    e = app.wishlist.update(request.match_info["eid"], await request.json())
    if e is None:
        return web.json_response({"error": "not found"}, status=404)
    app.watch.restart(e["id"])
    return web.json_response(e)


@routes.delete("/api/wishlist/{eid}")
async def delete_wishlist(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    ok = app.wishlist.remove(request.match_info["eid"])
    app.watch.sync()
    return web.json_response({"ok": ok})


def build_app(app: App | None = None) -> web.Application:
    app = app or App()
    wa = web.Application(middlewares=[local_only])
    wa["app"] = app
    wa.add_routes(routes)
    wa.router.add_static("/static", STATIC)

    async def on_start(_: web.Application) -> None:
        app.loop = asyncio.get_running_loop()
        app.watch.sync()
        if app.settings.server == "tw":
            # Gear imported before Chinese names were available: rename it in place.
            for slot, item in list(app.gear.slots.items()):
                named = localize_names(item)
                if named.get("name") != item.get("name") or named.get("base_type") != item.get(
                    "base_type"
                ):
                    app.gear.slots[slot] = named
                    app.gear.set(slot, named)
        if not os.environ.get("POE2BUYER_NO_RATES"):
            asyncio.create_task(app.load_rates())
            app.login_task = asyncio.create_task(app.login_watch())
            app.update_task = asyncio.create_task(app.update_watch())

    async def on_stop(_: web.Application) -> None:
        await app.watch.stop_all()
        await app.session.aclose()
        app.build.close()
        if app.copier:
            app.copier.stop()

    wa.on_startup.append(on_start)
    wa.on_cleanup.append(on_stop)
    return wa


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="poe2-buyer", description="POE2 查價購買儀表板（本機）")
    ap.add_argument("--port", type=int)
    ap.add_argument("--league")
    ap.add_argument("--server", choices=["intl", "tw"], help="intl=國際服, tw=台服")
    ap.add_argument("--no-hotkey", action="store_true", help="不啟用熱鍵（只用貼上）")
    ap.add_argument("--no-browser", action="store_true", help="啟動時不自動開網頁")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    app = App()
    if args.port:
        app.settings.port = args.port
    if args.league:
        app.settings.league = args.league
    if args.server:
        app.settings.server = args.server
    if args.league or args.server:
        st.save_settings(app.settings)
    if not args.no_hotkey:
        warn = app.start_hotkeys()
        if warn:
            _LOG.warning(warn)
    url = f"http://127.0.0.1:{app.settings.port}/"
    _LOG.info("儀表板：%s", url)
    if not args.no_browser:
        webbrowser.open(url)
    web.run_app(build_app(app), host="127.0.0.1", port=app.settings.port, print=None)


if __name__ == "__main__":
    main()
