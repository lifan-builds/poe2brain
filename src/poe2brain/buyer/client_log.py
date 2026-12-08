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


def find_client_log(configured: str = "") -> Path | None:
    cands = [configured] if configured else []
    cands += [str(Path(d) / "logs" / "Client.txt") for d in _GAME_DIRS]
    for c in cands:
        p = Path(os.path.expandvars(c.strip().strip('"'))) if c else None
        if p and p.is_dir():
            p = p / "logs" / "Client.txt" if (p / "logs").is_dir() else p / "Client.txt"
        if p and p.is_file():
            return p
    return None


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


def detect(configured: str = "", chunk: int = 8_000_000) -> dict[str, Any]:
    p = find_client_log(configured)
    if p is None:
        return {
            "found": False,
            "error": "找不到遊戲的 Client.txt，可在「設定」填入遊戲資料夾或 Client.txt 路徑",
        }
    # The log grows to 100+ MB and the last level-up can be months back: read
    # backwards chunk by chunk until a level-up line shows up.
    size = p.stat().st_size
    end = size
    with p.open("rb") as f:
        while end > 0:
            start = max(0, end - chunk)
            f.seek(start)
            data = f.read(end - start + 400)  # overlap so a line split across chunks still matches
            hit = parse_last_level(data.decode("utf-8", errors="replace"))
            if hit:
                return {"found": True, "path": str(p), **hit}
            end = start
    return {"found": False, "path": str(p), "error": "Client.txt 裡還沒有升級紀錄（升一級後再試）"}


class LogTail:
    """Follow Client.txt from its current end and report new level-up lines."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.pos = path.stat().st_size
        except OSError:
            self.pos = 0
        self._rest = b""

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
