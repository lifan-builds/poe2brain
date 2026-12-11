# SPDX-License-Identifier: GPL-3.0-only
"""Local dashboard server for item price-check / buy / want-list.

Binds to 127.0.0.1 only and rejects requests whose Host/Origin isn't this
dashboard, so other web pages can't drive it or read POESESSID status.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import logging
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

from aiohttp import web

from poe2brain.buyer import settings as st
from poe2brain.buyer.build import BuildLink, BuildUnavailable, pob_text_for
from poe2brain.buyer.build_picker import BuildPicker, maxroll_stage_xml
from poe2brain.buyer.guide import Guide, level_tips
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


_NO_WINDOW: dict[str, Any] = (
    {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
)


def _child_python() -> str:
    """python.exe for helper windows even when we run windowless under pythonw.exe (their
    result comes back on stdout, which pythonw doesn't give them)."""
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        alt = exe[: -len("pythonw.exe")] + "python.exe"
        if os.path.exists(alt):
            return alt
    return exe


class App:
    def __init__(self) -> None:
        self.settings = st.load_settings()
        self.session = TradeSession(
            get_settings=lambda: self.settings, get_poesessid=st.get_poesessid
        )
        self.wishlist = Wishlist()
        self.clients: set[asyncio.Queue[str]] = set()
        self.last_page_seen = time.time()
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
        self.guide = Guide()
        self.picker = BuildPicker()
        self.guide_plan: dict[str, Any] | None = None
        # Character/level as the game log last reported it.
        self.char_live: dict[str, Any] = {}
        from poe2brain.buyer.passive_log import PassiveLog

        self.passive_log = PassiveLog()
        self._passives_dirty = False
        from poe2brain.buyer.campaign import Route

        self.route = Route()
        self._route_dirty = False
        self.route_check: dict[str, Any] | None = None  # last upstream route check
        self.char_refresh: dict[str, Any] = {}
        self._refresh_task: asyncio.Task[None] | None = None
        self._last_refresh = 0.0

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
        """Items read by the one-key sweep -> gear slots (and PoB2 when a build is active).

        A learned slot that gives nothing while others read fine is empty (a new character
        wears little), so it's cleared instead of keeping what was there before.
        """
        read, missing, bad, emptied = [], [], [], []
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
        if read:
            learned = set(self.positions.pos)
            for slot in missing:
                if slot in learned and slot in self.gear.slots:
                    self.gear.remove(slot)
                    emptied.append(slot)
        unknown = [s for s in SLOT_LABELS if s != "jewel" and s not in self.positions.for_sweep()]
        res = {
            "read": read,
            "missing": [s for s in missing if s not in emptied],
            "emptied": emptied,
            "mismatch": bad,
            "unknown": unknown,
        }
        await self.emit("gear", {**res, "gear": self.gear.slots, "build": self.build.info})
        if self.guide.has_target:
            try:
                await self.emit("guide", await self.compute_guide())
            except Exception:  # noqa: BLE001
                _LOG.debug("guide after sweep failed", exc_info=True)
        return res

    def _build_class_is(self, cls_en: str) -> bool:
        """Does a character of class `cls_en` (base class or ascendancy) fit the read build?
        Unknown either way counts as yes."""
        info = self.build.info
        mine = {str(info.get("class_name") or ""), str(info.get("ascendancy") or "")} - {""}
        return not mine or not cls_en or cls_en in mine

    def _build_class_known(self) -> bool:
        return bool(self.build.info.get("class_name") or self.build.info.get("ascendancy"))

    def owner_of_build(self, name: str, cls_en: str) -> str:
        """Whose is the read build, when it was saved without a name: the live character if
        its class is the build's, else the highest character of that class in the log."""
        if self._build_class_known() and cls_en and self._build_class_is(cls_en):
            return name
        return self.guess_build_character()

    def guess_build_character(self) -> str:
        """Whose build was read, for builds saved before names were kept: the highest
        character in the game log with the build's class."""
        from poe2brain.buyer.client_log import ZH_CLASS

        best, lvl = "", -1
        for name, ch in self.passive_log.chars.items():
            cls = str(ch.get("cls") or "")
            level = int(ch.get("level") or 0)
            if cls and self._build_class_is(ZH_CLASS.get(cls, cls)) and level > lvl:
                best, lvl = name, level
        return best

    async def set_live_character(self, name: str, cls_en: str = "") -> None:
        """The game shows `name`: its gear (each character keeps its own) and guide."""
        if not name:
            return
        if not self.gear.owner and self.gear.slots:
            # Gear from before characters were told apart: it's the read build's character,
            # or this one if the class fits; otherwise park it under a placeholder.
            owner = str(self.build.info.get("character_name") or "")
            if not owner:
                owner = self.owner_of_build(name, cls_en) if self.build.info.get("mode") else name
            self.gear.claim(owner or "（之前的角色）")
        if self.gear.switch(name):
            await self.emit(
                "gear", {"switched": name, "gear": self.gear.slots, "build": self.build.info}
            )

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
                get_positions=self.positions.for_sweep,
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
            "gear_owner": self.gear.owner,
            "slot_labels": SLOT_LABELS,
            "stat_labels": LABELS,
            "weights": {**DEFAULT_WEIGHTS, **(self.settings.weights or {})},
            "rates": self.price_rates(),
            "bookmark_ids": [b["id"] for b in self.bookmarks.items],
            "build": self.build.info,
            "slot_positions": sorted(self.positions.pos),
            "char_live": self.char_live,
            "char_refresh": self.char_refresh,
            "guide": self.guide_plan,
            "campaign": self.route.view(),
            "route_check": self.route_check,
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

    def quit_soon(self, reason: str) -> None:
        _LOG.info("closing the dashboard: %s", reason)
        asyncio.get_running_loop().call_later(0.8, os._exit, 0)

    async def _game_active(self, within_s: float = 600) -> bool:
        """The game wrote its log recently: it's running, so keep the dashboard up even if
        the browser put the page to sleep (notifications and hotkeys keep working)."""
        from poe2brain.buyer.client_log import find_client_log

        try:
            p = await asyncio.get_running_loop().run_in_executor(
                None, find_client_log, self.settings.client_log
            )
            return bool(p) and time.time() - p.stat().st_mtime < within_s
        except OSError:
            return False

    async def page_watch(self) -> None:
        """Close the dashboard a few minutes after its last page was closed (the desktop
        shortcut starts it again). Reloads and update restarts reconnect well within that."""
        while True:
            await asyncio.sleep(20)
            if self.clients or self.updating or await self._game_active():
                self.last_page_seen = time.time()
                continue
            mins = int(self.settings.close_after_page_minutes or 0)
            if mins > 0 and time.time() - self.last_page_seen > mins * 60:
                self.quit_soon(f"no page open for {mins} min")
                return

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

    async def guide_watch(self) -> None:
        """When the target guide (a Maxroll planner) is updated by its author, fetch it and
        tell the player what changed in the tree and gems. Every 3 hours after launch."""
        from poe2brain.buyer import route_data

        await asyncio.sleep(90)
        while True:
            try:
                await self.check_guide_update()
            except Exception:  # noqa: BLE001
                _LOG.info("guide update check failed", exc_info=True)
            await asyncio.sleep(3 * 3600 if route_data.launched() else 24 * 3600)

    async def check_guide_update(self, *, refresh: bool = False) -> dict[str, Any]:
        meta = self.guide.meta() if self.guide.has_target else {}
        pid = meta.get("planner_id")
        src = str(self.guide.data.get("source") or "")
        if not pid and "maxroll.gg/poe2/build-guides/" not in src:
            return {"state": "no_planner"}
        loop = asyncio.get_running_loop()
        data = await loop.run_in_executor(None, lambda: self.picker.load(refresh=refresh))
        if not pid:
            # Picked before the dashboard kept a guide's version: find it by its address.
            from poe2brain.buyer.build_picker import _norm_url

            hit = next(
                (x for x in data.get("guides") or [] if _norm_url(x.get("url")) == _norm_url(src)),
                None,
            )
            if not hit or not hit.get("planner_id"):
                return {"state": "no_planner"}
            pid, set_at = hit["planner_id"], int(self.guide.data.get("set_at") or 0)
            fresh = int(hit.get("updated") or 0) <= set_at
            meta = {"planner_id": pid, "updated": set_at}
            meta["patch"] = hit.get("patch") or "" if fresh else ""
            meta["tier"] = (hit.get("tier") or {}).get("tier")
            self.guide.set_meta(**meta)
        g = next((x for x in data.get("guides") or [] if x.get("planner_id") == pid), None)
        if g and g.get("tier"):
            self.guide.set_meta(tier=g["tier"].get("tier"))
        if not g or int(g.get("updated") or 0) <= int(meta.get("updated") or 0):
            return {"state": "same"}
        xml, _ = await loop.run_in_executor(None, maxroll_stage_xml, pid)
        info = {"updated": int(g.get("updated") or 0), "patch": g.get("patch") or ""}
        diff = await loop.run_in_executor(None, self.guide.offer_update, xml, info)
        if diff is None:
            return {"state": "text_only"}
        bits = []
        if diff["passives_added"] or diff["passives_removed"]:
            bits.append(f"天賦 +{diff['passives_added']}／-{diff['passives_removed']}")
        if diff["gems_added"] or diff["gems_removed"]:
            bits.append(f"寶石 +{len(diff['gems_added'])}／-{len(diff['gems_removed'])}")
        await self.emit(
            "notice",
            {
                "message": f"目標流派攻略更新了（{info['patch'] or '新版'}）："
                f"{'、'.join(bits) or '階段有變'}。到流派導引看差異、決定要不要套用。",
                "level": "ok",
            },
        )
        await self.emit("guide", await self.compute_guide())
        return {"state": "newer", "diff": diff}

    async def route_watch(self) -> None:
        """Look for a newer campaign route upstream (every 3 hours once 1.0 is out, daily
        before). Only tells the page; the player applies it."""
        from poe2brain.buyer import route_data

        await asyncio.sleep(60)
        loop = asyncio.get_running_loop()
        while True:
            try:
                res = await loop.run_in_executor(
                    None, route_data.check, self.route.g, self.route.source
                )
                self.route_check = res
                if res.get("state") == "newer":
                    await self.emit("route_update", res)
            except Exception:  # noqa: BLE001 - offline / GitHub rate limit: try later
                _LOG.info("route update check failed", exc_info=True)
            await asyncio.sleep(3 * 3600 if route_data.launched() else 24 * 3600)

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
            self.mark_build_character(name)
            return {"updated": got.get("updated"), "source_url": got["url"]}
        if self.poe2db_proc is None:
            asyncio.create_task(self._poe2db_window(name))
        return {"pending": True}

    async def _poe2db_window(self, name: str) -> None:

        self.poe2db_proc = await asyncio.create_subprocess_exec(
            _child_python(),
            "-m",
            "poe2brain.buyer.poe2db_window",
            name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **_NO_WINDOW,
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

        site = site_for(self.settings)
        self.login_proc = await asyncio.create_subprocess_exec(
            _child_python(),
            "-m",
            "poe2brain.buyer.login_window",
            site,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **_NO_WINDOW,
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

    # --- build guide ------------------------------------------------------------
    async def current_xml(self) -> str | None:
        """The player's build as PoB2 XML: straight from its share code when there is one
        (tree and gems don't change when gear is swapped), else exported from PoB2."""
        from poe2brain.buyer.guide import to_xml

        src = str(self.build.info.get("source") or "")
        if src and not src.lower().startswith(("http://", "https://")):
            try:
                return to_xml(src)
            except Exception:  # noqa: BLE001
                _LOG.debug("current build code unreadable", exc_info=True)
        if self.build.info.get("mode"):
            try:
                return await self.build.export_xml(self.gear.slots)
            except Exception:  # noqa: BLE001
                _LOG.debug("export xml failed", exc_info=True)
        return None

    def mark_build_character(self, name: str) -> None:
        """Remember whose build was imported (poe2db), to notice a different character."""
        self.build.info["character_name"] = name
        self.build._store.write(self.build.info)

    def other_character(self) -> str:
        """The imported build's character if the game now shows a different one."""
        mine = str(self.build.info.get("character_name") or "")
        live = str(self.char_live.get("character") or "")
        return mine if mine and live and mine != live else ""

    def route_tree(self) -> bool:
        """Give the campaign route what the game log says about the current character's
        tree: points spent on the main tree and on the ascendancy (only when the log saw
        the character from level 1-2, so nothing is missing)."""
        name = self.route.char
        ch = self.passive_log.chars.get(name) if name else None
        info = None
        if ch and ch.get("complete"):
            try:
                from poe2brain.buyer.guide import _tree
                from poe2brain.buyer.tree_layout import layout

                tree = _tree("")
                lay = layout(str(tree.source_path)) if tree is not None else None
            except Exception:  # noqa: BLE001
                lay = None
            if lay:
                ids, nodes = lay["string_ids"], lay["nodes"]
                spent = asc = 0
                for sid in ch.get("nodes") or []:
                    nid = ids.get(sid)
                    if nid is None:
                        continue
                    if (nodes.get(nid) or [0, 0, "", ""])[3]:
                        asc += 1
                    else:
                        spent += 1
                level = int(ch.get("level") or self.route.char_level or 1)
                info = {"name": name, "level": level, "spent": spent, "asc": asc}
        return self.route.set_tree(info)

    async def compute_guide(self) -> dict[str, Any]:
        if not self.guide.has_target:
            self.guide_plan = {"has_target": False}
            return self.guide_plan
        other = self.other_character()
        # Playing another character than the imported build: don't compare the guide with
        # that build's tree/gems/gear; treat the new character as fresh until it's read.
        xml = None if other else await self.current_xml()
        live = str(self.char_live.get("character") or "")
        # Gear is kept per character, so what's stored is the live character's.
        gear = self.gear.slots if (not other or self.gear.owner == live) else {}
        lvl = int(self.char_live.get("level") or 0)
        ch = self.passive_log.chars.get(live) if live else None
        # The game log's passives for a character whose tree wasn't read (a new one); a read
        # build stays the source for its own character (the log can't see a full reset).
        # A read build lags behind once the character levels on (poe2db updates late): then
        # the log, which follows every point, is the newer picture of the tree.
        build_lvl = int(self.build.info.get("level") or 0)
        stale = (
            not other
            and str(self.build.info.get("character_name") or "") == live
            and lvl > build_lvl
        )
        use_log = ch and ch.get("complete") and (xml is None or stale)
        log_passives = list(ch["nodes"]) if use_log else None
        plan = await asyncio.get_running_loop().run_in_executor(
            None, self.guide.plan, xml, gear, lvl, log_passives
        )
        if other:
            plan["other_build"] = {"imported": other, "playing": self.char_live.get("character")}
            self.guide_plan = plan
            return plan
        cur = plan.get("current") or {}
        if not cur.get("class_name"):  # poe2db codes leave the class out
            cur["class_name"] = self.build.info.get("class_name") or ""
            cur["ascendancy"] = cur.get("ascendancy") or self.build.info.get("ascendancy") or ""
        self.guide_plan = plan
        return plan

    async def set_guide_target(
        self,
        source: str,
        name: str = "",
        *,
        planner_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from poe2brain.buyer.guide import to_xml

        source = source.strip()
        if not source:
            raise ValueError("請貼上攻略的 PoB2 分享碼或連結")
        xml = ""
        if planner_id:
            # A Maxroll guide picked from the list: take every planner stage, not only one.
            try:
                xml, _stages = await asyncio.get_running_loop().run_in_executor(
                    None, maxroll_stage_xml, planner_id
                )
            except Exception:  # noqa: BLE001 - the guide page import below still works
                _LOG.warning("maxroll stages for %s failed", planner_id, exc_info=True)
                xml = ""
        xml_from_planner = bool(xml)
        if xml:
            pass
        elif poe2db.is_poe2db(source):
            got = await poe2db.fetch_code(source)
            if not got.get("code"):
                raise ValueError(got.get("error") or "poe2db 頁面沒有 PoB2 碼")
            xml = to_xml(got["code"])
        elif source.lower().startswith(("http://", "https://")):
            xml = await self.build.source_xml(source)
        else:
            xml = to_xml(source)
        await asyncio.get_running_loop().run_in_executor(
            None,
            self.guide.set_target,
            xml,
            source,
            name,
            # Only a Maxroll planner import can be re-fetched when the guide updates.
            {**(meta or {}), "planner_id": planner_id if xml_from_planner else ""},
        )
        # A new guide: the old guide's gear notifications no longer apply.
        stale = [e["id"] for e in self.wishlist.entries if e.get("guide_slot")]
        for eid in stale:
            self.wishlist.remove(eid)
        if stale:
            self.watch.sync()
        return await self.compute_guide()

    async def log_watch(self) -> None:
        """Follow Client.txt: level-ups refresh the guide (and the character); spent
        passive points update the tree."""
        from poe2brain.buyer.client_log import LogTail, all_client_logs, detect, find_client_log

        loop = asyncio.get_running_loop()
        tail: LogTail | None = None
        # The game log first: it says which passives each character took, and its classes
        # tell whose build an older import was.
        try:
            for p in await loop.run_in_executor(None, all_client_logs, self.settings.client_log):
                await loop.run_in_executor(None, self.passive_log.catch_up, p)
        except Exception:  # noqa: BLE001
            _LOG.exception("passive log catch-up failed")
        try:
            last = await loop.run_in_executor(None, detect, self.settings.client_log)
            if last.get("found"):
                self.char_live = {k: last[k] for k in ("character", "class_en", "level")}
                # Builds imported before names were recorded: the build's class says whose.
                if self.build.info.get("mode") == "import" and not self.build.info.get(
                    "character_name"
                ):
                    who = self.owner_of_build(last["character"], str(last.get("class_en") or ""))
                    if who:
                        self.mark_build_character(who)
                await self.set_live_character(last["character"], str(last.get("class_en") or ""))
        except Exception:  # noqa: BLE001
            _LOG.debug("initial log read failed", exc_info=True)
        if self.guide.has_target:
            try:
                await self.compute_guide()
            except Exception:  # noqa: BLE001
                _LOG.debug("guide at startup failed", exc_info=True)

        def on_text(text: str, pos: int) -> None:
            if tail is not None and self.passive_log.feed(str(tail.path), text, pos):
                self._passives_dirty = True
            if tail is not None and self.route.feed_at(tail.path, text, pos):
                self._route_dirty = True

        last_look = 0.0
        last_save = time.time()
        while True:
            try:
                # Look for the log again now and then: the player may switch clients
                # (standalone -> Steam) or uninstall one; the newest Client.txt wins.
                if tail is None or time.time() - last_look > 60:
                    last_look = time.time()
                    p = await loop.run_in_executor(None, find_client_log, self.settings.client_log)
                    if p is not None and (tail is None or tail.path != p):
                        _LOG.info("following %s", p)
                        await loop.run_in_executor(None, self.passive_log.catch_up, p)
                        await loop.run_in_executor(None, self.route.catch_up, p)
                        await loop.run_in_executor(None, self.route_tree)
                        await self.emit("campaign", self.route.view())
                        tail = LogTail(p, pos=self.passive_log.offset(p), on_text=on_text)
                    elif p is None:
                        tail = None
                if tail is not None:
                    events = await loop.run_in_executor(None, tail.poll)
                    for ev in events:
                        await self.on_level_up(ev)
                    tree_moved = self._passives_dirty
                    if self._passives_dirty:
                        self._passives_dirty = False
                        if not events and self.guide.has_target:
                            await self.emit("guide", await self.compute_guide())
                    if tree_moved or self._route_dirty or events:
                        if await loop.run_in_executor(None, self.route_tree):
                            self._route_dirty = True
                    if self._route_dirty:
                        self._route_dirty = False
                        await self.emit("campaign", self.route.view())
                        await loop.run_in_executor(None, self.route.save)
                    if time.time() - last_save > 30:
                        last_save = time.time()
                        await loop.run_in_executor(None, self.passive_log.save)
            except Exception:  # noqa: BLE001
                _LOG.exception("log watch failed")
            await asyncio.sleep(2 if tail else 60)

    async def on_level_up(self, ev: dict[str, Any]) -> None:
        same = self.char_live.get("character") == ev["character"]
        old = int(self.char_live.get("level") or 0) if same else ev["level"] - 1
        self.char_live = {k: ev[k] for k in ("character", "class_en", "level")}
        from poe2brain.buyer.client_log import remember

        remember(ev)
        await self.set_live_character(ev["character"], str(ev.get("class_en") or ""))
        data: dict[str, Any] = {**ev, "old_level": old}
        if self.guide.has_target:
            try:
                plan = await self.compute_guide()
                data["tips"] = level_tips(plan, old, ev["level"])
                data["guide"] = plan
            except Exception:  # noqa: BLE001
                _LOG.exception("guide after level-up failed")
            # The player asked to be notified about the guide's gear: keep that list in step
            # (new stage -> that stage's items; same stage -> level cap follows the level).
            pref = self.guide.want_pref()
            if pref["all"] or pref["slots"]:
                try:
                    res = await guide_want(self, {}, auto=True)
                    data["wants"] = {"added": len(res["added"]), "replaced": res["replaced"]}
                except Exception:  # noqa: BLE001
                    _LOG.exception("guide wants after level-up failed")
        data["wishlist"] = self.wishlist.entries
        await self.emit("level_up", data)
        if self.settings.auto_char_refresh and self.settings.server == "tw":
            self.schedule_char_refresh(ev["character"])

    def schedule_char_refresh(self, name: str, delay: float = 15) -> None:
        if self._refresh_task and not self._refresh_task.done():
            return  # one already waiting; it reads the newest state anyway
        self._refresh_task = asyncio.create_task(self._refresh_char(name, delay))

    async def _refresh_char(self, name: str, delay: float) -> None:
        # Level-ups come in bursts; read the character at most every 2 minutes.
        await asyncio.sleep(max(delay, 120 - (time.time() - self._last_refresh)))
        if self.build_busy():
            return
        self._last_refresh = time.time()
        self.char_refresh = {"state": "running", "name": name, "at": time.time()}
        try:
            got = await poe2db.fetch_code(name)
            if not got.get("code"):
                self.char_refresh = {
                    "state": "failed",
                    "name": name,
                    "at": time.time(),
                    "error": got.get("error") or "poe2db 沒有這個角色的 PoB2 碼",
                }
                await self.emit("char_refresh", self.char_refresh)
                return
            res = await self.build.import_build(got["code"])
            self.apply_import(res)
            self.mark_build_character(name)
            self.char_refresh = {
                "state": "ok",
                "name": name,
                "at": time.time(),
                "updated": got.get("updated"),
                "level": res.get("level"),
            }
            if self.guide.has_target:
                await self.compute_guide()
            await self.emit(
                "char_refresh", {**self.char_refresh, "guide": self.guide_plan, **self.state()}
            )
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("character refresh failed")
            self.char_refresh = {
                "state": "failed",
                "name": name,
                "at": time.time(),
                "error": f"{type(exc).__name__}: {exc}",
            }
            await self.emit("char_refresh", self.char_refresh)

    async def load_rates(self) -> None:
        """Best effort: exalted value of common currencies from poe2brain's economy feed."""

        def _get() -> dict[str, float]:
            # Same rates the CLI/MCP price check uses: poe.ninja, and on the Taiwan site the
            # site's own currency exchange for divine (never an international divine rate).
            from poe2brain.trade.trade2_client import Trade2Client

            with Trade2Client() as client:
                rates, _ = client._resolve_currency_rates(self.settings.league)
                if client.last_rate_note:
                    _LOG.info("rates: %s", client.last_rate_note)
            return {k: float(v) for k, v in rates.items() if v}

        while True:
            try:
                self.rates = await asyncio.get_running_loop().run_in_executor(None, _get)
            except Exception as exc:  # noqa: BLE001
                _LOG.info("price rates unavailable (%s); set 神聖石=崇高 rate in settings", exc)
            await asyncio.sleep(1800)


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
    app.last_page_seen = time.time()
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
        app.last_page_seen = time.time()
    return resp


@routes.get("/api/ping")
async def get_ping(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "app": "poe2-buyer"})


@routes.post("/api/shutdown")
async def post_shutdown(request: web.Request) -> web.Response:
    """The page's 「關閉儀表板」 button."""
    app: App = request.app["app"]
    await app.emit("closing", {"message": "儀表板已關閉"})
    app.quit_soon("closed from the page")
    return web.json_response({"ok": True})


@routes.post("/api/shortcut")
async def post_shortcut(request: web.Request) -> web.Response:
    """Put a 「POE2 儀表板」 shortcut on the desktop: starts the dashboard hidden if it isn't
    running, then opens the page."""
    from poe2brain.buyer import launcher

    app: App = request.app["app"]
    try:
        path = await asyncio.get_running_loop().run_in_executor(
            None, launcher.create_desktop_shortcut, app.settings.port
        )
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"error": f"建立捷徑失敗：{exc}"}, status=500)
    return web.json_response({"ok": True, "path": str(path)})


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


@routes.get("/api/guide")
async def get_guide(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    try:
        return web.json_response(await app.compute_guide())
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("guide failed")
        return web.json_response({"error": f"流派導引計算失敗：{exc}"}, status=500)


_ICON_PATH = __import__("re").compile(r"^Art/[A-Za-z0-9_/\-]{3,160}$")
_ICON_CDN = "https://cdn.poe2db.tw/image/{}.webp"


def _fetch_icon(path: str) -> bytes | None:
    """A game picture (skill icon, gem) by its art path, kept on disk after the first time."""
    import httpx

    from poe2brain.buyer.build_picker import UA

    local = st.app_dir() / "icons" / (path + ".webp")
    if local.is_file():
        return local.read_bytes()
    miss = local.with_suffix(".miss")
    if miss.is_file() and time.time() - miss.stat().st_mtime < 86400:
        return None
    local.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = httpx.get(
            _ICON_CDN.format(path), timeout=15, follow_redirects=True, headers={"User-Agent": UA}
        )
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
            local.write_bytes(r.content)
            return r.content
        miss.write_text(str(r.status_code))
    except Exception:  # noqa: BLE001
        _LOG.debug("icon %s failed", path, exc_info=True)
    return None


@routes.get("/api/icon")
async def get_icon(request: web.Request) -> web.Response:
    path = request.query.get("p", "").removesuffix(".dds")
    if not _ICON_PATH.match(path) or ".." in path:
        return web.Response(status=400)
    data = await asyncio.get_running_loop().run_in_executor(None, _fetch_icon, path)
    if data is None:
        return web.Response(status=404)
    return web.Response(
        body=data, content_type="image/webp", headers={"Cache-Control": "max-age=2592000"}
    )


@routes.get("/api/guide/tree")
async def get_guide_tree(request: web.Request) -> web.Response:
    """The passive tree picture: node positions plus names (cached by the page), and the
    guide's taken / wanted / next nodes."""
    from poe2brain.buyer.guide import _node_view, _tree
    from poe2brain.buyer.tree_layout import layout

    app: App = request.app["app"]
    plan = app.guide_plan if (app.guide_plan or {}).get("has_target") else await app.compute_guide()
    p = plan.get("passives") or {}
    t = app.guide.target()
    version = (t["specs"][0]["tree_version"] if t and t["specs"] else "") or ""
    loop = asyncio.get_running_loop()
    tree = await loop.run_in_executor(None, _tree, version)
    if tree is None or not getattr(tree, "source_path", None):
        return web.json_response({"error": "找不到天賦樹資料"}, status=404)
    state = {
        "version": tree.tree_version,
        "have": p.get("have_ids") or [],
        "want": p.get("want_ids") or [],
        "path": p.get("path_ids") or [],
        "goals": p.get("goal_ids") or [],
        "next": (p.get("next") or {}).get("id"),
        "estimated": p.get("estimated") or 0,
        "from_log": bool(p.get("from_log")),
        "ascendancy": p.get("ascendancy_name")
        or (plan.get("target") or {}).get("ascendancy")
        or "",
        "stage_title": ((p.get("stages") or [{}])[p.get("stage") or 0] or {}).get("title", "")
        if p.get("stages")
        else "",
    }
    if request.query.get("state_only"):
        return web.json_response({"state": state})

    def build() -> dict[str, Any]:
        lay = layout(str(tree.source_path))
        names = {}
        for nid in lay["nodes"]:
            v = _node_view(tree, nid)
            names[nid] = [v.get("zh") or v.get("name") or "", v.get("stats") or []]
        return {"nodes": lay["nodes"], "edges": lay["edges"], "names": names}

    data = await loop.run_in_executor(None, build)
    return web.json_response({"state": state, **data})


@routes.get("/api/picker")
async def get_picker(request: web.Request) -> web.Response:
    """Build guides by class/ascendancy for the 「挑流派」 dialog."""
    app: App = request.app["app"]
    refresh = request.query.get("refresh") == "1"
    data = await asyncio.get_running_loop().run_in_executor(
        None, lambda: app.picker.load(refresh=refresh)
    )
    info = app.build.info or {}
    live = app.char_live or {}
    target = app.guide.data if app.guide.has_target else {}
    data["mine"] = {
        "class_name": info.get("class_name") or live.get("class_en") or "",
        "ascendancy": info.get("ascendancy") or "",
        "level": live.get("level") or info.get("level") or 0,
    }
    data["target_source"] = target.get("source", "")
    return web.json_response(data)


@routes.post("/api/guide/target")
async def post_guide_target(request: web.Request) -> web.Response:
    """Set the build to follow (a guide's PoB2 code or link)."""
    app: App = request.app["app"]
    body = await request.json()
    if body.get("clear"):
        app.guide.clear()
        return web.json_response(await app.compute_guide())
    try:
        plan = await app.set_guide_target(
            str(body.get("source") or ""),
            str(body.get("name") or ""),
            planner_id=str(body.get("planner_id") or ""),
            meta={
                "patch": str(body.get("patch") or "")[:20],
                "updated": int(body.get("updated") or 0),
                "tier": str(body.get("tier") or "")[:3] or None,
            },
        )
    except (BuildUnavailable, ValueError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("guide target failed")
        return web.json_response({"error": f"讀取攻略失敗：{exc}"}, status=500)
    return web.json_response(plan)


@routes.post("/api/guide/update")
async def post_guide_update(request: web.Request) -> web.Response:
    """{"do": "check"} looks now; {"do": "apply" | "dismiss"} answers a found update."""
    app: App = request.app["app"]
    body = await request.json()
    do = body.get("do")
    try:
        if do == "check":
            res = await app.check_guide_update(refresh=True)
            return web.json_response({**res, "plan": await app.compute_guide()})
        if do in ("apply", "dismiss"):
            await asyncio.get_running_loop().run_in_executor(
                None, app.guide.apply_update, do == "apply"
            )
            plan = await app.compute_guide()
            await app.emit("guide", plan)
            return web.json_response(plan)
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("guide update %s failed", do)
        return web.json_response({"error": f"攻略更新失敗：{exc}"}, status=502)
    return web.json_response({"error": "do = check / apply / dismiss"}, status=400)


@routes.post("/api/guide/choose")
async def post_guide_choose(request: web.Request) -> web.Response:
    """Pick the guide stage (passive tree) or skill set; "auto" = follow progress."""
    app: App = request.app["app"]
    body = await request.json()
    app.guide.choose(stage=body.get("stage", "keep"), skill_set=body.get("skill_set", "keep"))
    return web.json_response(await app.compute_guide())


# Trade category per gear slot (weapons/off-hands vary, so they keep what the parser found).
SLOT_CATEGORY = {
    "helmet": ("Helmets", "armour.helmet"),
    "body": ("Body Armours", "armour.chest"),
    "gloves": ("Gloves", "armour.gloves"),
    "boots": ("Boots", "armour.boots"),
    "belt": ("Belts", "accessory.belt"),
    "amulet": ("Amulets", "accessory.amulet"),
    "ring1": ("Rings", "accessory.ring"),
    "ring2": ("Rings", "accessory.ring"),
}


def _guide_item(app: App, slot: str) -> dict[str, Any]:
    from poe2brain.buyer.build import pob_raw_to_clipboard

    raw = app.guide.target_item_raw(slot)
    if not raw:
        raise ValueError("攻略在這格沒有裝備")
    last: Exception | None = None
    item_class = SLOT_CATEGORY.get(slot, ("", ""))[0]
    for candidate in (pob_raw_to_clipboard(raw, item_class), pob_raw_to_clipboard(raw), raw):
        try:
            summary = with_pob_text(parse_item(candidate), app.settings.roll_tolerance)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("guide item %s: %s", slot, exc, exc_info=True)
            last = exc
            continue
        summary["pob_text"] = raw
        cat = SLOT_CATEGORY.get(slot, ("", ""))[1]
        tf = (
            summary["base_query"]["query"]
            .setdefault("filters", {})
            .setdefault("type_filters", {"filters": {}})
        )
        if cat and not tf.setdefault("filters", {}).get("category"):
            tf["filters"]["category"] = {"option": cat}
        if app.settings.server == "tw":
            summary = localize_names(summary)
        return summary
    raise ValueError(f"讀不出攻略這格的裝備（{last}）")


def _want_query(it: dict[str, Any], opts: dict[str, Any]) -> dict[str, Any]:
    """Search for a guide item. Uniques: by name. Rares: same base class, and "at least
    60% of the guide's mods at 80% of its rolls" — an exact copy is almost never listed."""
    import math

    rows = [dict(r) for r in it.get("rows") or []]
    if (it.get("rarity") or "").lower() == "unique":
        for r in rows:
            r["checked"] = False  # the name is enough; rolls are up to the buyer
        return build_query(it["base_query"], rows, opts)
    filters = []
    for r in rows:
        stat = r.get("stat") or {}
        if not r.get("checked") or not stat.get("trade_ids") or stat.get("trade_inverted"):
            continue
        r["checked"] = False
        f: dict[str, Any] = {"id": stat["trade_ids"][0]}
        v = stat.get("value")
        if stat.get("option_value") is not None:
            f["option"] = stat["option_value"]
        elif isinstance(v, (int, float)) and v > 0 and stat.get("better", 1) != -1:
            lo = round(v * 0.8, 2) if stat.get("is_decimal") else math.floor(v * 0.8)
            if lo > 0:
                f["min"] = lo
        filters.append(f)
    groups = []
    if filters:
        need = max(1, math.ceil(len(filters) * 0.6))
        groups.append({"type": "count", "min": need, "filters": filters})
    opts = {**opts, "use_base_type": False}  # any base of the same item class
    return build_query(it["base_query"], rows, opts, groups)


@routes.get("/api/guide/item")
async def get_guide_item(request: web.Request) -> web.Response:
    """The guide's item for a slot, ready for the item panel (search / compare / want)."""
    app: App = request.app["app"]
    try:
        return web.json_response(_guide_item(app, request.query.get("slot", "")))
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)


def _set_level_cap(query: dict[str, Any], level: int) -> bool:
    """Cap the item level requirement (leveling: what the character can wear, +2 slack).
    Returns True if the query changed."""
    inner = query.setdefault("query", {})
    req = inner.setdefault("filters", {}).setdefault("req_filters", {"filters": {}})
    flt = req.setdefault("filters", {})
    want = {"max": level + 2}
    if flt.get("lvl") == want:
        return False
    flt["lvl"] = want
    return True


async def guide_want(app: App, body: dict[str, Any], *, auto: bool = False) -> dict[str, Any]:
    """Put the guide's items for these slots on the want-list (notify when listed).

    Entries remember the guide stage they're for. Asking again after a stage change swaps
    the old stage's entries for the new stage's (and drops old ones the new stage doesn't
    need); asking again in the same stage just raises the level cap to the current level."""
    plan = app.guide_plan or await app.compute_guide()
    missing = [g["slot"] for g in plan.get("gear") or [] if g.get("state") in ("unique", "rare")]
    pref = app.guide.want_pref()
    if auto:
        # Level-up: only what the player asked for (all, or the slots they picked).
        missing_all = bool(pref["all"])
        picked = missing if missing_all else [x for x in pref["slots"] if x in missing]
        slots = [x for x in picked if x not in pref["skip"]]
    else:
        slots = body.get("slots") or []
        missing_all = slots == "missing" or bool(body.get("missing"))
        if missing_all:
            slots = missing
            app.guide.set_want_pref(all=True, slots=[], skip=[])
        else:
            app.guide.set_want_pref(
                slots=sorted(set(pref["slots"]) | set(slots)),
                skip=[x for x in pref["skip"] if x not in slots],
            )
    mode = body.get("mode") or ("live" if st.get_poesessid() else "poll")
    max_price = body.get("max_price")
    added, errors = [], []
    names = {g["slot"]: g for g in plan.get("gear") or []}
    stage = plan.get("gear_stage") or ""
    level = int((plan.get("current") or {}).get("level") or app.char_live.get("level") or 0)
    removed = 0
    for e in list(app.wishlist.entries):
        if not e.get("guide_slot"):
            continue
        if (e.get("guide_stage") or "") != stage and (
            missing_all or auto or e["guide_slot"] in slots
        ):
            app.wishlist.remove(e["id"])  # an earlier stage's item
            removed += 1
        elif level and stage and e["guide_slot"] in slots:
            before = copy.deepcopy(e["query"])
            if not _set_level_cap(e["query"], level):
                continue
            if e.get("mode") != "live":
                e.setdefault("prev_query", before)  # the poller diffs against it once
            app.wishlist.save()
            # Polling re-reads the query each round (and keeps what it has seen), so a new
            # cap needs no restart. Live search has to reconnect: do that every 5 levels.
            if e.get("mode") == "live" and level - int(e.get("live_cap_level") or 0) >= 5:
                e["live_cap_level"] = level
                app.watch.restart(e["id"])
    have = {e["guide_slot"] for e in app.wishlist.entries if e.get("guide_slot")}
    for slot in slots:
        if slot in have:
            continue  # already watching this stage's item
        try:
            it = _guide_item(app, slot)
        except ValueError as exc:
            errors.append(f"{SLOT_LABELS.get(slot, slot)}：{exc}")
            continue
        opts = dict(it.get("options") or {})
        if max_price:
            opts["max_price"] = float(max_price)
            opts["max_price_currency"] = body.get("currency") or "exalted"
        query = _want_query(it, opts)
        if level and stage:
            _set_level_cap(query, level)
        if app.settings.server == "tw":
            from poe2brain.buyer.trade_session import localize_query_names

            query = localize_query_names(query)
        t = (names.get(slot) or {}).get("target") or {}
        if (t.get("rarity") or "") == "UNIQUE":
            label = t.get("zh_name") or it.get("name") or t.get("name")
        else:  # a rare's own name is random; the base says what to look for
            label = f"稀有 {t.get('zh_base') or it.get('base_type') or t.get('base')}"
        entry = app.wishlist.add(
            name=f"流派・{SLOT_LABELS.get(slot, slot)}：{label}",
            query=query,
            mode=mode,
            poll_seconds=int(body.get("poll_seconds") or 180),
        )
        entry["guide_slot"] = slot
        entry["guide_stage"] = stage
        app.wishlist.save()
        added.append(entry)
    app.watch.sync()
    return {"added": added, "replaced": removed, "errors": errors}


@routes.post("/api/guide/want")
async def post_guide_want(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    res = await guide_want(app, await request.json())
    return web.json_response({**res, "wishlist": app.wishlist.entries})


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


@routes.get("/api/campaign")
async def get_campaign(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    return web.json_response({**app.route.view(), "update": app.route_check})


@routes.post("/api/campaign/go")
async def post_campaign_go(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    where = body.get("where")
    if where not in ("next", "prev", "restart") and not isinstance(where, int):
        return web.json_response({"error": "where = next / prev / restart / 步驟索引"}, status=400)
    app.route.go(where)
    app.route.save()
    view = app.route.view()
    await app.emit("campaign", view)
    return web.json_response(view)


@routes.post("/api/campaign/done")
async def post_campaign_done(request: web.Request) -> web.Response:
    app: App = request.app["app"]
    body = await request.json()
    key = str(body.get("key") or "")
    if not key:
        return web.json_response({"error": "key"}, status=400)
    done = body.get("done")
    app.route.toggle(key, None if done is None else bool(done))
    app.route.save()
    view = app.route.view()
    await app.emit("campaign", view)
    return web.json_response(view)


@routes.post("/api/campaign/data")
async def post_campaign_data(request: web.Request) -> web.Response:
    """Route data from exile-appraiser: {"do": "check" | "apply" | "revert"}."""
    from poe2brain.buyer import route_data

    app: App = request.app["app"]
    body = await request.json()
    do = body.get("do")
    loop = asyncio.get_running_loop()
    try:
        if do == "check":
            res = await loop.run_in_executor(None, route_data.check, app.route.g, app.route.source)
            app.route_check = res
            return web.json_response(res)
        if do in ("apply", "revert"):
            fn = route_data.apply_pending if do == "apply" else route_data.revert
            g, src = await loop.run_in_executor(None, fn)
            app.route.reload(g, src)
            app.route.save()
            app.route_check = None
            view = app.route.view()
            await app.emit("campaign", view)
            return web.json_response(view)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:  # noqa: BLE001
        _LOG.exception("route data %s failed", do)
        return web.json_response({"error": f"路線資料更新失敗：{exc}"}, status=502)
    return web.json_response({"error": "do = check / apply / revert"}, status=400)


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
    e = app.wishlist.get(request.match_info["eid"])
    ok = app.wishlist.remove(request.match_info["eid"])
    if e and e.get("guide_slot"):
        # Removed by hand: don't bring this slot back on the next level-up.
        pref = app.guide.want_pref()
        app.guide.set_want_pref(
            slots=[x for x in pref["slots"] if x != e["guide_slot"]],
            skip=sorted(set(pref["skip"]) | {e["guide_slot"]}),
        )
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
            app.log_task = asyncio.create_task(app.log_watch())
            app.update_task = asyncio.create_task(app.update_watch())
            app.page_task = asyncio.create_task(app.page_watch())
            app.route_task = asyncio.create_task(app.route_watch())
            app.guide_task = asyncio.create_task(app.guide_watch())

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
    fmt = "%(asctime)s %(levelname)s %(message)s"
    windowless = sys.stderr is None or os.path.basename(sys.executable).lower() == "pythonw.exe"
    if windowless:  # started from the desktop shortcut (pythonw): log to a file
        logging.basicConfig(
            level=logging.INFO,
            format=fmt,
            filename=str(st.app_dir() / "dashboard.log"),
            encoding="utf-8",
        )
    else:
        logging.basicConfig(level=logging.INFO, format=fmt)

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
