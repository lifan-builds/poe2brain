# SPDX-License-Identifier: GPL-3.0-only
"""Which passives each character has taken, from the game's own log.

Client.txt writes ``Successfully allocated passive skill id: projectiles18, name: ...`` (and
``unallocated``) whenever a point is spent or refunded. The line doesn't say whose tree it
is, so it goes to the character of the last level-up line; after a new login and before
that character levels, lines wait (``pending``) and go to whoever levels next, or are
dropped at the next login. A character is only trusted (``complete``) when its log starts at
level 1-2, i.e. every point it spent is in the log.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from poe2brain.buyer.client_log import _LEVEL

_LOG = logging.getLogger(__name__)

_PASSIVE = re.compile(
    r"Successfully (?P<act>allocated|unallocated) passive skill id: (?P<id>[^,\s]+)"
)
_LOGIN = re.compile(r"Connected to login\.")
_EVENTS = re.compile(f"(?:{_LEVEL.pattern})|(?:{_PASSIVE.pattern})|(?:{_LOGIN.pattern})")


class PassiveLog:
    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            from poe2brain.buyer.settings import app_dir

            path = app_dir() / "passive_log.json"
        self.path = path
        self._lock = threading.Lock()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.files: dict[str, dict[str, Any]] = dict(data.get("files") or {})
        self.chars: dict[str, dict[str, Any]] = dict(data.get("chars") or {})

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps({"files": self.files, "chars": self.chars}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            _LOG.debug("passive log save failed", exc_info=True)

    # --- reading -------------------------------------------------------------------

    def offset(self, log: Path) -> int:
        return int(self.files.get(str(log), {}).get("pos") or 0)

    def catch_up(self, log: Path, chunk: int = 16_000_000) -> int:
        """Read what's new in `log` since last time; returns the offset reached."""
        key = str(log)
        st = self.files.setdefault(key, {"pos": 0, "char": "", "pending": []})
        try:
            size = log.stat().st_size
        except OSError:
            return int(st["pos"])
        if size < int(st["pos"]):  # log cleared
            st.update(pos=0, char="", pending=[])
        rest = b""
        with log.open("rb") as f:
            f.seek(int(st["pos"]))
            while int(st["pos"]) < size:
                data = f.read(min(chunk, size - int(st["pos"])))
                if not data:
                    break
                st["pos"] = int(st["pos"]) + len(data)
                data = rest + data
                cut = data.rfind(b"\n")
                if cut < 0:
                    rest = data
                    continue
                rest = data[cut + 1 :]
                self.feed(key, data[: cut + 1].decode("utf-8", errors="replace"))
        st["pos"] = int(st["pos"]) - len(rest)  # an unfinished last line is read next time
        self.save()
        return int(st["pos"])

    def feed(self, key: str, text: str, pos: int | None = None) -> bool:
        """Apply log text (whole lines). True when some character's passives changed."""
        changed = False
        with self._lock:
            st = self.files.setdefault(key, {"pos": 0, "char": "", "pending": []})
            for m in _EVENTS.finditer(text):
                if m.group("name"):
                    name = m.group("name").strip()
                    lvl = int(m.group("lvl"))
                    ch = self.chars.get(name)
                    if ch is None:
                        ch = self.chars[name] = {"nodes": [], "complete": lvl <= 2, "level": lvl}
                    ch["level"] = lvl
                    ch["cls"] = m.group("cls").strip()
                    st["char"] = name
                    for act, sid in st.get("pending") or []:
                        changed |= _apply(ch, act, sid)
                    st["pending"] = []
                elif m.group("act"):
                    act, sid = m.group("act"), m.group("id")
                    if st.get("char") and st["char"] in self.chars:
                        changed |= _apply(self.chars[st["char"]], act, sid)
                    else:
                        st.setdefault("pending", []).append([act, sid])
                else:  # a new login: whose tree the next lines are is unknown again
                    st["char"] = ""
                    st["pending"] = []
            if pos is not None:
                st["pos"] = pos
        return changed

    # --- results -------------------------------------------------------------------

    def nodes(self, name: str, string_ids: dict[str, int]) -> set[int] | None:
        """Tree node ids `name` has taken, or None when the log doesn't know the whole tree."""
        ch = self.chars.get(name)
        if not ch or not ch.get("complete"):
            return None
        return {string_ids[s] for s in ch.get("nodes") or [] if s in string_ids}


def _apply(ch: dict[str, Any], act: str, sid: str) -> bool:
    nodes: list[str] = ch.setdefault("nodes", [])
    if act == "allocated":
        if sid in nodes:
            return False  # the game sometimes writes the same line twice
        nodes.append(sid)
        return True
    if sid in nodes:
        nodes.remove(sid)
        return True
    return False
