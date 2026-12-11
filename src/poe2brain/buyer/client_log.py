# SPDX-License-Identifier: GPL-3.0-only
"""Read the character's class and level from the game's own log (logs/Client.txt).

The game writes a line on every level-up, e.g.
  2026/12/04 18:00:00 123 abc [INFO Client 1234] : MyChar (Amazon) is now level 92
The Taiwan client writes the same line in Chinese; the regex accepts both and the
class name is mapped back to the English name PoB2 uses.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

ZH_CLASS = {
    "遊俠": "Ranger",
    "女獵人": "Huntress",
    "女巫": "Witch",
    "女術者": "Sorceress",
    "戰士": "Warrior",
    "傭兵": "Mercenary",
    "僧侶": "Monk",
    "德魯伊": "Druid",
    "暗影刺客": "Shadow",
    "野蠻人": "Marauder",
    "聖騎士": "Templar",
    "決鬥者": "Duelist",
    "銳眼": "Deadeye",
    "追獵者": "Pathfinder",
    "亞馬遜": "Amazon",
    "魂靈行者": "Spirit Walker",
    "儀式行者": "Ritualist",
    "獄火師": "Infernalist",
    "血法師": "Blood Mage",
    "巫妖": "Lich",
    "深淵妖巫": "Abyssal Lich",
    "風暴編織者": "Stormweaver",
    "時空幻術師": "Chronomancer",
    "瓦拉什塔門徒": "Disciple of Varashta",
    "泰坦": "Titan",
    "戰爭使者": "Warbringer",
    "奇塔弗工匠": "Smith of Kitava",
    "智勇軍師": "Tactician",
    "女巫獵人": "Witchhunter",
    "古靈軍團": "Gemling Legionnaire",
    "武聖": "Martial Artist",
    "祈靈者": "Invoker",
    "夏烏拉侍僧": "Acolyte of Chayula",
    "天啟先知": "Oracle",
    "狂徒薩滿": "Shaman",
    "斷罪驍騎": "Knight",
    "萬兵之主": "Master at Arms",
    "刺客": "Assassin",
    "潛伏者": "Infiltrator",
}

# Taiwan client: "] : 名字（武聖）目前等級： 92" (full-width parens/colon).
_LEVEL = re.compile(
    r"\] : (?P<name>[^:()（）\r\n]+?)\s?[（(](?P<cls>[^()（）\r\n]+)[）)]\s*"
    r"(?:is now level|目前等級|当前等级|現在等級)[：:]?\s*(?P<lvl>\d{1,3})"
)

_GAME_DIRS = (
    r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2 Taiwan",
    r"C:\Program Files\Grinding Gear Games\Path of Exile 2 Taiwan",
    r"D:\\Program Files (x86)\\Grinding Gear Games\\Path of Exile 2 Taiwan",
    r"C:\Program Files (x86)\Grinding Gear Games\Path of Exile 2",
    r"C:\Program Files\Grinding Gear Games\Path of Exile 2",
    r"C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2",
    r"D:\SteamLibrary\steamapps\common\Path of Exile 2",
    r"E:\SteamLibrary\steamapps\common\Path of Exile 2",
    r"C:\Program Files (x86)\Garena\Games\Path of Exile 2",
    r"C:\Program Files\Garena\Games\Path of Exile 2",
    r"D:\Garena\Games\Path of Exile 2",
    r"C:\Program Files (x86)\流亡黯道2",
    r"D:\Program Files (x86)\Grinding Gear Games\Path of Exile 2",
)


# Steam app ids: the Taiwan release (流亡黯道2, Taiwan realm) and the international one.
STEAM_APPS = ("3260140", "2694490")
_VDF_PATH = re.compile(r'"path"\s+"([^"]+)"')
_ACF_DIR = re.compile(r'"installdir"\s+"([^"]+)"')


def _steam_roots() -> list[Path]:
    roots: list[str] = []
    if os.name == "nt":
        try:
            import winreg

            for hive, key in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
            ):
                for name in ("SteamPath", "InstallPath"):
                    try:
                        with winreg.OpenKey(hive, key) as k:
                            roots.append(str(winreg.QueryValueEx(k, name)[0]))
                    except OSError:
                        pass
        except ImportError:
            pass
        roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    else:
        roots += [str(Path.home() / ".steam" / "steam"), str(Path.home() / ".local/share/Steam")]
    out: list[Path] = []
    for r in roots:
        p = Path(r.replace("/", os.sep))
        if p.is_dir() and p not in out:
            out.append(p)
    return out


def steam_game_dirs() -> list[Path]:
    """PoE2 install folders from every Steam library (libraryfolders.vdf + app manifests),
    Taiwan release first."""
    libs: list[Path] = []
    for root in _steam_roots():
        libs.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _VDF_PATH.finditer(text):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    out: list[Path] = []
    for app in STEAM_APPS:
        for lib in dict.fromkeys(libs):
            acf = lib / "steamapps" / f"appmanifest_{app}.acf"
            try:
                m = _ACF_DIR.search(acf.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if m:
                d = lib / "steamapps" / "common" / m.group(1)
                if d.is_dir() and d not in out:
                    out.append(d)
    return out


def _resolve(c: str) -> Path | None:
    p = Path(os.path.expandvars(c.strip().strip('"'))) if c and c.strip() else None
    if p and p.is_dir():
        p = p / "logs" / "Client.txt" if (p / "logs").is_dir() else p / "Client.txt"
    return p if p and p.is_file() else None


def all_client_logs(configured: str = "") -> list[Path]:
    """Every Client.txt found: the configured one first (if it exists), then the rest
    newest-written first (Steam libraries and the usual install folders)."""
    found: list[Path] = []
    for d in [*steam_game_dirs(), *(Path(x) for x in _GAME_DIRS)]:
        q = _resolve(str(d))
        if q is not None and q not in found:
            found.append(q)
    found.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    p = _resolve(configured)
    if p is not None:
        found = [p, *(f for f in found if f != p)]
    return found


def find_client_log(configured: str = "") -> Path | None:
    """The game's Client.txt to follow: the configured one if it exists, else the most
    recently written one (so switching between the standalone and the Steam client just
    works, and an uninstalled folder is skipped)."""
    logs = all_client_logs(configured)
    return logs[0] if logs else None


def parse_last_level(text: str) -> dict[str, Any] | None:
    last = None
    for m in _LEVEL.finditer(text):
        last = m
    if not last:
        return None
    cls = last.group("cls").strip()
    return {
        "character": last.group("name").strip(),
        "class_raw": cls,
        "class_en": ZH_CLASS.get(cls, cls),
        "level": int(last.group("lvl")),
    }


def _last_level_in(p: Path, chunk: int) -> dict[str, Any] | None:
    # The log grows to 100+ MB and the last level-up can be months back: read
    # backwards chunk by chunk until a level-up line shows up.
    end = p.stat().st_size
    with p.open("rb") as f:
        while end > 0:
            start = max(0, end - chunk)
            f.seek(start)
            data = f.read(end - start + 400)  # overlap so a line split across chunks still matches
            hit = parse_last_level(data.decode("utf-8", errors="replace"))
            if hit:
                return hit
            end = start
    return None


def _cache_path() -> Path:
    from poe2brain.buyer.settings import app_dir

    return app_dir() / "last_character.json"


def remember(hit: dict[str, Any]) -> None:
    """Keep the last character seen, so a fresh log (new client, old one uninstalled)
    doesn't make the dashboard forget who you play."""
    import json

    try:
        keep = {k: hit[k] for k in ("character", "class_raw", "class_en", "level") if k in hit}
        _cache_path().write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def detect(configured: str = "", chunk: int = 8_000_000) -> dict[str, Any]:
    """The last level-up line: from the newest log that has one (a client just switched to
    has none yet), else the last character remembered."""
    import json

    logs = all_client_logs(configured)
    for p in logs:
        try:
            hit = _last_level_in(p, chunk)
        except OSError:
            continue
        if hit:
            remember(hit)
            return {"found": True, "path": str(p), **hit}
    try:
        cached = json.loads(_cache_path().read_text(encoding="utf-8"))
        if cached.get("character"):
            return {"found": True, "cached": True, "path": "", **cached}
    except (OSError, ValueError):
        pass
    if not logs:
        return {
            "found": False,
            "error": "找不到遊戲的 Client.txt，可在「設定」填入遊戲資料夾或 Client.txt 路徑",
        }
    return {
        "found": False,
        "path": str(logs[0]),
        "error": "Client.txt 裡還沒有升級紀錄（升一級後再試）",
    }


class LogTail:
    """Follow Client.txt from its current end and report new level-up lines."""

    def __init__(
        self,
        path: Path,
        pos: int | None = None,
        on_text: Callable[[str, int], Any] | None = None,
    ) -> None:
        self.path = path
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        self.pos = size if pos is None or pos > size else pos
        self._rest = b""
        self.on_text = on_text  # every new chunk of whole lines, with the offset after it

    def poll(self) -> list[dict[str, Any]]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.pos:  # log rotated / cleared
            self.pos, self._rest = 0, b""
        if size == self.pos:
            return []
        with self.path.open("rb") as f:
            f.seek(self.pos)
            data = f.read(min(size - self.pos, 4_000_000))
        self.pos += len(data)
        data = self._rest + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._rest = data
            return []
        self._rest = data[cut + 1 :]
        text = data[: cut + 1].decode("utf-8", errors="replace")
        if self.on_text is not None:
            try:
                self.on_text(text, self.pos - len(self._rest))
            except Exception:  # noqa: BLE001
                pass
        out = []
        for m in _LEVEL.finditer(text):
            cls = m.group("cls").strip()
            out.append(
                {
                    "character": m.group("name").strip(),
                    "class_raw": cls,
                    "class_en": ZH_CLASS.get(cls, cls),
                    "level": int(m.group("lvl")),
                }
            )
        return out
