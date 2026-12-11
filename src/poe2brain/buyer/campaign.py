# SPDX-License-Identifier: GPL-3.0-only
"""Campaign route: which zone the player is in and what to do there.

The route itself (steps per zone, warnings, passive/spirit/gem marks) is exile-appraiser's
PoE2 ``guide.json`` (MIT, see ``data/campaign/README.md``); this module only follows the
game log and keeps the position.

Client.txt writes ``Generating level 12 area "G1_4" with seed ...`` on every zone change.
The id doesn't depend on the client language, so the Taiwan client needs no name mapping.

Position rules (same idea as exile-appraiser's chapter helper):
- entering a zone looks for that zone near the current position (80 steps ahead, 40 back);
  found -> move there; a town -> keep the position; anything else -> "off route".
- entering the first zone (G1_1) not coming from its neighbours = a new character -> start over.
- right after a login the first zone may be anywhere (another character): search the whole
  route, and a town puts you at the start of its act when you were in another act.
- progress is kept per character (by the name in level-up lines).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from poe2brain.buyer.client_log import _LEVEL

_LOG = logging.getLogger(__name__)

DATA = Path(__file__).with_name("data") / "campaign"
_AREA = re.compile(r'Generating level (?P<alvl>\d+) area "(?P<area>[^"]+)"')
_LOGIN = re.compile(r"Connected to login\.")
# The game's own line when a permanent bonus is granted, e.g.
#   [INFO Client 44820] : OOPPQQ已獲得+10%[Resistances|冰冷抗性]。
_GAIN = re.compile(r"\] : (?P<who>[^\r\n:\]]+?)已獲得(?P<what>[^\r\n]+)")
# The zone's name right after entering it, in the client's language (a few lines after
# "Generating level"; a "(null)" one comes first and is skipped):
#   [INFO Client 44820] [SCENE] Set Source [泥沼陋居]
# Only used to name zones the route data doesn't know yet. ("某某 進入了此區域。" is another
# player arriving, not this.)
_ENTERED = re.compile(
    r"\[SCENE\] Set Source \[(?P<entered>(?!\(null\)\])[^\]\r\n]+)\]"
    r"|\] : (?:You have entered|你已進入)[：:\s]*(?P<entered2>[^\r\n]+?)[。.]?\r?$"
)
_EVENTS = re.compile(
    f"(?m)(?:{_AREA.pattern})|(?:{_LEVEL.pattern})|(?:{_GAIN.pattern})|(?:{_ENTERED.pattern})"
    f"|(?:{_LOGIN.pattern})"
)
_CAMPAIGN_ID = re.compile(r"^(?:G\d+_|P\d+_|C_G\d+_)")
LOCATE_FORWARD = 80
LOCATE_BACKWARD = 40
# Zones next to the first zone: coming back from these is not a new character.
_START_NEIGHBOURS = {"G1_2", "G1_town"}


def _town_act(area: str, towns: list[str]) -> int | None:
    if area not in towns:
        return None
    m = re.match(r"G(\d+)_", area)
    if m:
        return int(m.group(1))
    m = re.match(r"P(\d+)_", area)  # interludes are acts 5-7 in the route
    return 4 + int(m.group(1)) if m else None


def is_endgame(area: str) -> bool:
    return area.startswith("Map") and "Hideout" not in area


def is_hideout(area: str) -> bool:
    return "Hideout" in area


# --- how much a step matters ------------------------------------------------------------
# Permanent character power from the campaign (quest passive points, resistances, spirit,
# life/mana, ascendancy, permanent choices) is "must": it can't be bought or found later.
# Items and gems are "recommended"; what the route itself calls optional is "skip".
# Based on the campaign reward lists (maxroll "Permanent stats from campaign",
# mobalytics "0.5 campaign checklist"); checked against the route text, not per-step ids,
# so a newer route keeps working.
_MUST = (
    (r"天賦點", "永久：任務天賦點"),
    (r"獻祭之心", "永久：換 2 點天賦點"),
    (r"(?<!\d )(?:\+?\d+ ?)?精魂(?:的任務| ?\+\d+)|迷霧之王|精魂技能。", "永久：精魂上限"),
    (r"刺青", "永久：能力值或抗性（選了不能改）"),
    (r"抗性|雷抗", "永久：抗性"),
    (r"最大生命|最大魔力|泰坦贈禮", "永久：生命／魔力上限"),
    (r"昇華", "永久：昇華點"),
    (r"劇毒藥劑(?!巢穴)", "永久：交給瑟維換門檻／回復加成"),
    (r"太陽部族聖物|太陽聖物和蛇聖物", "永久：護符欄位與護符加成"),
    (r"禮拜堂", "永久：藥劑回復加成"),
)
_SKIP = r"可打可不打|可撿可不撿|不太會出好貨|有缺可以撿|可以撿一下|先跳過|想現在昇華"
_RECOMMEND = (
    r"(?:技能|輔助|精魂|\d ?等)寶石|戒指|工匠石|分解工具|高階.{0,2}符文|符文工藝|傳奇|巨靈之幣|"
    r"崇高石|富豪石|顎骨|深淵|護符|護身符|通貨|藥劑|刷到"
)
_NOT_MUST = r"珠光護身符|火抗戒指|電抗戒指|抗性符文|注意一下|速通社群的共識"


def tier(step: dict[str, Any]) -> tuple[str, str] | None:
    """("must" | "rec" | "skip", why) for a step, None for plain directions."""
    t = re.sub(r"\{(\d+)\}", lambda m: step["p"][int(m.group(1))].get("zh", ""), step["t"])
    if step.get("warn") and not re.search(r"務必|必須", t):
        return None  # a warning, not a reward
    if re.search(_SKIP, t):
        return "skip", "攻略說可略過或可有可無"
    if not re.search(_NOT_MUST, t):
        for pat, why in _MUST:
            if re.search(pat, t):
                return "must", why
    if re.search(_RECOMMEND, t):
        return "rec", "物品／寶石：讓開荒更順，之後也拿得到替代品"
    return None


def _done_map(v: Any) -> dict[str, str]:
    if isinstance(v, dict):
        return {str(k): str(x) for k, x in v.items()}
    return {str(k): "manual" for k in v or []}


# What the grant says -> words that find its step in the route.
_GAIN_WORDS = (
    ("冰冷抗性", ("冰冷抗性",)),
    ("閃電抗性", ("雷抗", "閃電抗性")),
    ("火焰抗性", ("火焰抗性",)),
    ("混沌抗性", ("混沌抗性",)),
    ("天賦點", ("天賦點", "獻祭之心")),
    ("精魂", ("精魂",)),
    ("最大生命", ("最大生命", "泰坦贈禮")),
    ("最大魔力", ("最大魔力",)),
)


def gain_text(what: str) -> str:
    """'+10%[Resistances|冰冷抗性]' -> '+10% 冰冷抗性'."""
    return re.sub(r"\[(?:[^|\]]*\|)?([^\]]*)\]", r" \1", what).strip()


def _points(step: dict[str, Any], t: str) -> int:
    """Quest passive points a step hands out (0 = not a points step)."""
    why = (tier(step) or ("", ""))[1]
    if "天賦點" not in why or re.search(r"有機率掉|速通社群", t):
        return 0
    m = re.search(r"([0-9一二兩三]+) ?點天賦點", t)
    if not m:
        return 2
    return {"一": 1, "二": 2, "兩": 2, "三": 3}.get(m.group(1)) or int(m.group(1))


def step_key(step: dict[str, Any]) -> str:
    """Stable id of a step across route updates (zone + text)."""
    import hashlib

    return hashlib.sha1(f"{step['area']}|{step['t']}".encode()).hexdigest()[:10]


class Route:
    def __init__(self, path: Path | None = None, data: dict[str, Any] | None = None) -> None:
        if data is None:
            from poe2brain.buyer import route_data

            data, source = route_data.load()
        else:
            try:
                source = json.loads((DATA / "SOURCE.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                source = {}
            source = {**source, "origin": "bundled"}
        try:
            self.layout = json.loads((DATA / "layout_tips.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.layout = {}
        self._use(data, source)
        if path is None:
            from poe2brain.buyer.settings import app_dir

            path = app_dir() / "campaign.json"
        self.path = path
        self._lock = threading.Lock()
        try:
            st = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        self.ptr: int = int(st.get("ptr") or 0)
        self.char: str | None = st.get("char")
        self.char_level: int = int(st.get("char_level") or 0)
        self.area: str | None = st.get("area")
        self.area_level: int = int(st.get("area_level") or 0)
        self.prev_area: str | None = st.get("prev_area")
        self.off_route: str | None = st.get("off_route")
        self.chars: dict[str, dict[str, Any]] = dict(st.get("chars") or {})
        self.files: dict[str, int] = dict(st.get("files") or {})
        self.after_login: bool = bool(st.get("after_login"))
        # Steps the player ticked off (step_key), for the current character.
        self.done: dict[str, str] = _done_map(st.get("done"))  # key -> "auto" | "manual"
        self.gains: list[str] = list(st.get("gains") or [])  # the log's "已獲得" lines
        # From the passive tree in the game log (set by the server): quest points spent
        # beyond what levels give, and ascendancy points spent.
        self.tree: dict[str, Any] | None = None
        # Zones the game took you to that the route data doesn't know at all (1.0's new
        # acts before the route is updated): id -> {level, seen, after, name}.
        self.unknown: dict[str, dict[str, Any]] = dict(st.get("unknown") or {})
        self._entered: str | None = None  # waiting for the "you have entered" line
        self.ptr = self.block_start(self.ptr)

    def _use(self, data: dict[str, Any], source: dict[str, Any]) -> None:
        self.g = data
        self.source = source
        self.towns: list[str] = list(data.get("towns") or [])
        self.alias: dict[str, str] = dict(data.get("areaAlias") or {})
        self.steps: list[dict[str, Any]] = []
        for a in data["acts"]:
            for i, s in enumerate(a["steps"]):
                if not s.get("t"):  # a zone listed without directions yet (1.0 acts 5-6)
                    s = {**s, "t": self._no_guide(s["area"], data), "p": []}
                self.steps.append({**s, "act": a["act"], "i": i})
        self.start_area: str = data.get("startArea") or "G1_1"

    @staticmethod
    def _no_guide(area: str, data: dict[str, Any]) -> str:
        info = (data.get("areaInfo") or {}).get(area) or {}
        out = "這區還沒有走法攻略。"
        bosses = [b.get("zh") or b.get("en") or "" for b in info.get("bosses") or []]
        if any(bosses):
            out += f"這區的王：{'、'.join(b for b in bosses if b)}。"
        if info.get("wp"):
            out += "有傳送點。"
        return out

    def _anchor(self, ptr: int) -> tuple[int, str] | None:
        if not self.steps:
            return None
        s = self.steps[max(0, min(int(ptr), len(self.steps) - 1))]
        return s["act"], s["area"]

    def _find(self, anchor: tuple[int, str] | None) -> int:
        if anchor is None:
            return 0
        act, area = anchor
        for want_act in (True, False):
            for i, s in enumerate(self.steps):
                if s["area"] == area and (not want_act or s["act"] == act):
                    return self.block_start(i)
        # The zone is gone from the route: the start of the same act, else the start.
        return next((i for i, s in enumerate(self.steps) if s["act"] == act), 0)

    def reload(self, data: dict[str, Any], source: dict[str, Any]) -> None:
        """Switch to other route data, keeping everyone's place by zone (step numbers move
        when steps are added). Ticked steps are keyed by zone+text, so they carry over."""
        with self._lock:
            self._remember_char()
            here = self._anchor(self.ptr)
            others = {n: self._anchor(int(c.get("ptr") or 0)) for n, c in self.chars.items()}
            self._use(data, source)
            self.ptr = self._find(here)
            for n, a in others.items():
                self.chars[n]["ptr"] = self._find(a)
            for area in [a for a in self.unknown if self.known_area(a)]:
                self.unknown.pop(area)
            if self.area and self.locate(self.route_area(self.area), everywhere=True) is not None:
                self.off_route = None
            self._remember_char()

    # --- persistence ---------------------------------------------------------------
    def save(self) -> None:
        st = {
            "ptr": self.ptr,
            "char": self.char,
            "char_level": self.char_level,
            "area": self.area,
            "area_level": self.area_level,
            "prev_area": self.prev_area,
            "off_route": self.off_route,
            "chars": self.chars,
            "files": self.files,
            "after_login": self.after_login,
            "done": dict(self.done),
            "gains": self.gains,
            "unknown": self.unknown,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        except OSError:
            _LOG.debug("campaign save failed", exc_info=True)

    # --- blocks (consecutive steps in one zone of one act) ------------------------
    def block_start(self, i: int) -> int:
        n = len(self.steps)
        if n == 0:
            return 0
        i = max(0, min(i, n - 1))
        s = self.steps[i]
        while i > 0 and (self.steps[i - 1]["area"], self.steps[i - 1]["act"]) == (
            s["area"],
            s["act"],
        ):
            i -= 1
        return i

    def block_end(self, start: int) -> int:
        s = self.steps[start]
        i = start
        while (
            i + 1 < len(self.steps)
            and self.steps[i + 1]["area"] == s["area"]
            and self.steps[i + 1]["act"] == s["act"]
        ):
            i += 1
        return i

    def blocks(self) -> list[dict[str, Any]]:
        out = []
        i = 0
        while i < len(self.steps):
            e = self.block_end(i)
            s = self.steps[i]
            out.append({"start": i, "act": s["act"], "area": s["area"], "n": e - i + 1})
            i = e + 1
        return out

    def locate(self, area: str, *, everywhere: bool = False) -> int | None:
        if not self.steps:
            return None
        cur = self.block_start(self.ptr)
        if self.steps[cur]["area"] == area:
            return cur
        end = self.block_end(cur)
        for i in range(end + 1, min(len(self.steps), end + 1 + LOCATE_FORWARD)):
            if self.steps[i]["area"] == area:
                return self.block_start(i)
        for i in range(cur - 1, max(-1, cur - 1 - LOCATE_BACKWARD), -1):
            if self.steps[i]["area"] == area:
                return self.block_start(i)
        if everywhere:
            for i, s in enumerate(self.steps):
                if s["area"] == area:
                    return self.block_start(i)
        return None

    # --- events ------------------------------------------------------------------
    def _remember_char(self) -> None:
        if self.char:
            self.chars[self.char] = {
                "ptr": self.ptr,
                "level": self.char_level,
                "done": dict(self.done),
            }

    def on_login(self) -> None:
        self._remember_char()
        self.after_login = True
        self.prev_area = None

    def on_level(self, name: str, level: int) -> None:
        if self.char is None:
            self.char = name  # the new character got its name
        elif self.char != name:
            # Playing another character: put this one's progress away, take the other's.
            self._remember_char()
            self.char = name
            got = self.chars.get(name)
            self.done = _done_map(got.get("done")) if got else {}
            if got:
                self.ptr = self.block_start(int(got.get("ptr") or 0))
                if self.area:
                    at = self.locate(self.route_area(self.area))
                    self.off_route = None if at is not None or self._quiet(self.area) else self.area
                    if at is not None:
                        self.ptr = at
        self.char_level = level
        self._remember_char()

    def on_gain(self, who: str, what: str) -> None:
        """A permanent bonus from the game log: tick off the route step that gives it."""
        if self.char and who != self.char:
            return
        text = gain_text(what)
        words = next((w for k, w in _GAIN_WORDS if k in text), None)
        self.gains.append(text)
        del self.gains[:-30]
        if not words:
            return
        cur = self.block_start(self.ptr)
        act = self.steps[cur]["act"]
        cands = []
        for j, s in enumerate(self.steps):
            key = step_key(s)
            if key in self.done or (tier(s) or ("",))[0] != "must":
                continue
            t = "".join(x["text"] for x in self.parts(s))
            if not any(w in t for w in words):
                continue
            # Best: the zone you're in; then this act, behind you first (rewards often come
            # when you hand in the quest in town); then anything nearest.
            rank = (
                0 if s["area"] == self.area else 1,
                0 if s["act"] == act else 1,
                0 if j <= self.block_end(cur) else 1,
                abs(j - cur),
            )
            cands.append((rank, key))
        if cands:
            self.done[min(cands)[1]] = "auto"

    def route_area(self, area: str) -> str:
        return self.alias.get(area, area)

    def _quiet(self, area: str) -> bool:
        """Places that are never "off route": towns, hideouts."""
        return area in self.towns or is_hideout(area)

    def on_area(self, raw: str, level: int) -> None:
        area = self.route_area(raw)
        prev, login = self.prev_area, self.after_login
        self.prev_area = area
        self.after_login = False
        self.area, self.area_level = area, level
        self._entered = None
        if area == self.start_area and prev not in _START_NEIGHBOURS:
            self._remember_char()
            self.ptr, self.off_route, self.char, self.char_level = 0, None, None, 1
            self.done = {}
            self.gains = []
            _LOG.info("campaign: new character, route from the start")
            return
        at = self.locate(area, everywhere=login)
        if at is not None:
            self.ptr, self.off_route = at, None
            return
        act = _town_act(area, self.towns)
        if act is not None:
            self.off_route = None
            if login and self.steps[self.ptr]["act"] != act:
                first = next((i for i, s in enumerate(self.steps) if s["act"] == act), None)
                if first is not None:
                    self.ptr = first
            return
        self.off_route = None if is_hideout(area) else area
        if not self.known_area(area) and not is_endgame(area) and not is_hideout(area):
            here = self.steps[self.block_start(self.ptr)] if self.steps else {}
            u = self.unknown.setdefault(area, {"first": int(time.time())})
            u.update(
                level=level,
                last=int(time.time()),
                after=here.get("area"),
                after_act=here.get("act"),
                n=int(u.get("n") or 0) + 1,
            )
            self._entered = area
            while len(self.unknown) > 60:  # keep it small: oldest out
                self.unknown.pop(min(self.unknown, key=lambda k: self.unknown[k].get("last", 0)))

    def known_area(self, area: str) -> bool:
        """The route data knows this zone (by name or as a town), not only "off route"."""
        return (
            area in (self.g.get("areas") or {})
            or self.route_area(area) in (self.g.get("areas") or {})
            or area in self.towns
            or any(s["area"] == area for s in self.steps)
        )

    def on_entered(self, name: str) -> None:
        if self._entered and self._entered in self.unknown:
            self.unknown[self._entered]["name"] = name.strip()[:60]
        self._entered = None

    def feed(self, text: str) -> bool:
        """Lines from Client.txt in order. True when something changed."""
        hit = False
        with self._lock:
            for m in _EVENTS.finditer(text):
                if m.group("area"):
                    self.on_area(m.group("area"), int(m.group("alvl")))
                elif m.group("name"):
                    self.on_level(m.group("name").strip(), int(m.group("lvl")))
                elif m.group("what"):
                    self.on_gain(m.group("who").strip(), m.group("what").strip().rstrip("。"))
                elif m.group("entered") or m.group("entered2"):
                    self.on_entered(m.group("entered") or m.group("entered2"))
                else:
                    self.on_login()
                hit = True
            if hit:
                self._remember_char()
        return hit

    def catch_up(self, log: Path, chunk: int = 8_000_000) -> bool:
        """Read what was written since last time (first time: the last few MB)."""
        try:
            size = log.stat().st_size
        except OSError:
            return False
        pos = self.files.get(str(log))
        mid_line = False
        if pos is None or pos > size or size - pos > chunk:
            pos = max(0, size - chunk)
            mid_line = pos > 0
        if pos >= size:
            return False
        with log.open("rb") as f:
            f.seek(pos)
            data = f.read(size - pos)
        if mid_line:
            cut = data.find(b"\n")
            pos, data = (pos + cut + 1, data[cut + 1 :]) if cut >= 0 else (size, b"")
        cut = data.rfind(b"\n")  # an unfinished last line waits for the next read
        data = data[: cut + 1] if cut >= 0 else b""
        hit = self.feed(data.decode("utf-8", errors="replace"))
        self.files[str(log)] = pos + len(data)
        return hit

    def feed_at(self, log: Path, text: str, end: int) -> bool:
        """New lines from the tail (ending at byte ``end``); skips what was read already."""
        done = self.files.get(str(log), 0)
        if end <= done:
            return False
        b = text.encode("utf-8")
        start = end - len(b)
        if start < done:
            text = b[done - start :].decode("utf-8", errors="replace")
        hit = self.feed(text)
        self.files[str(log)] = end
        return hit

    # --- moving by hand ----------------------------------------------------------
    def go(self, where: str | int) -> None:
        with self._lock:
            cur = self.block_start(self.ptr)
            if where == "next":
                e = self.block_end(cur)
                self.ptr = e + 1 if e + 1 < len(self.steps) else cur
            elif where == "prev":
                self.ptr = self.block_start(cur - 1) if cur > 0 else 0
            elif where == "restart":
                self.ptr = 0
            else:
                self.ptr = self.block_start(int(where))
            self.off_route = None
            self._remember_char()

    def toggle(self, key: str, done: bool | None = None) -> None:
        with self._lock:
            want = (key not in self.done) if done is None else done
            if want:
                self.done[key] = "manual"
            else:
                self.done.pop(key, None)
            self._remember_char()

    def set_tree(self, info: dict[str, Any] | None) -> bool:
        """{"name", "level", "spent", "asc"} for the character, from the passive log."""
        if info is not None and self.char and info.get("name") != self.char:
            info = None
        changed = info != self.tree
        self.tree = info
        return changed

    def _derived(self, cur: int) -> tuple[dict[str, str], dict[str, Any] | None]:
        """Steps the passive tree proves done (key -> why), and the quest-points summary."""
        t = self.tree
        if not t:
            return {}, None
        out: dict[str, str] = {}
        end = self.block_end(cur)
        quest = max(0, int(t["spent"]) - max(0, int(t["level"]) - 1))
        due = 0
        pts_steps = []
        for s in self.steps[: end + 1]:
            txt = "".join(x["text"] for x in self.parts(s))
            n = _points(s, txt)
            if n:
                due += n
                pts_steps.append(step_key(s))
        free = max(0, int(t["level"]) - 1)
        why = (
            f"天賦樹：你點了 {t['spent']} 點，Lv{t['level']} 只給 {free} 點，"
            f"多的 {quest} 點來自任務"
        )
        if pts_steps and quest >= due:
            for k in pts_steps:
                out[k] = why
        # Ascendancy: 2 points per trial; the first trial is act 2, the second act 3.
        asc = int(t.get("asc") or 0)
        for s in self.steps:
            if (tier(s) or ("", ""))[1] != "永久：昇華點":
                continue
            if (s["act"] <= 2 and asc >= 1) or (s["act"] == 3 and asc >= 3):
                out[step_key(s)] = f"天賦樹：已點 {asc} 個昇華天賦"
        summary = {"quest": quest, "due": due, "spent": t["spent"], "level": t["level"]}
        return out, summary

    def _step_view(
        self, s: dict[str, Any], j: int, cur: int, end: int, derived: dict[str, str] | None = None
    ) -> dict[str, Any]:
        tr = tier(s)
        key = step_key(s)
        proof = (derived or {}).get(key)
        return {
            "key": key,
            "parts": self.parts(s),
            "warn": bool(s.get("warn")),
            "sub": [x.get("zh") or x.get("en") or "" for x in s.get("sub") or []],
            "tier": tr[0] if tr else None,
            "why": tr[1] if tr else "",
            "done": key in self.done or bool(proof),
            "auto": self.done.get(key) == "auto" or bool(proof and key not in self.done),
            "proof": proof or ("遊戲記錄：已獲得" if self.done.get(key) == "auto" else ""),
            "state": "passed" if j < cur else ("here" if j <= end else "todo"),
        }

    # --- what the page shows -----------------------------------------------------
    def area_name(self, area: str) -> str:
        a = self.g["areas"].get(area) or self.g["areas"].get(self.route_area(area))
        if a:
            return a.get("zh") or a.get("en") or area
        if is_hideout(area):
            return "藏身處"
        named = (getattr(self, "unknown", {}).get(area) or {}).get("name")
        if named:
            return str(named)
        if is_endgame(area):
            return "異界地圖"
        return area

    def layout_tip(self, area: str) -> dict[str, Any] | None:
        tip = self.layout.get(area)
        if not isinstance(tip, dict) or not tip.get("t"):
            return None
        m = re.match(r"G(\d)", area)
        return {
            "tips": list(tip["t"]),
            "confidence": tip.get("c") or "",
            "source": self.layout.get("_source") or "",
            "link": (self.layout.get("_links") or {}).get(m.group(1)) if m else None,
        }

    def pending_view(self, area: str | None) -> dict[str, Any] | None:
        """A zone the route data doesn't have yet (likely new in 1.0): say so instead of
        pretending to know the way."""
        if not area or self.known_area(area) or not _CAMPAIGN_ID.match(area):
            return None
        u = self.unknown.get(area) or {}
        return {
            "id": area,
            "name": u.get("name") or "",
            "level": u.get("level") or self.area_level,
            "after": self.area_name(u["after"]) if u.get("after") else "",
            "count": len([a for a in self.unknown if _CAMPAIGN_ID.match(a)]),
        }

    def data_view(self) -> dict[str, Any]:
        from poe2brain.buyer import route_data as rd

        gv = rd.game_version(self.g)
        lv = str(self.layout.get("_game_version") or "0.5")
        return {
            "game_version": gv,
            "stale": rd.stale_for_launch(gv),
            "layout_stale": rd.stale_for_launch(lv),
            "origin": self.source.get("origin") or "bundled",
            "ref": self.source.get("ref") or "",
            "commit": (self.source.get("commit") or "")[:7],
            "launched": rd.launched(),
            "unknown": [
                {
                    "id": a,
                    "name": u.get("name") or "",
                    "level": u.get("level"),
                    "after": self.area_name(u["after"]) if u.get("after") else "",
                }
                for a, u in sorted(self.unknown.items(), key=lambda kv: kv[1].get("first", 0))
                if _CAMPAIGN_ID.match(a)
            ][:30],
        }

    def act_name(self, act: int) -> str:
        n = (self.g.get("actNames") or {}).get(str(act)) or {}
        return n.get("zh") or n.get("en") or f"第 {act} 章"

    @staticmethod
    def parts(step: dict[str, Any]) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for piece in re.split(r"(\{\d+\})", step["t"]):
            m = re.fullmatch(r"\{(\d+)\}", piece)
            if m:
                p = step["p"][int(m.group(1))] if int(m.group(1)) < len(step["p"]) else None
                if p:
                    out.append({"text": p.get("zh") or p.get("en") or "", "k": p["k"]})
            elif piece:
                out.append({"text": piece})
        return out

    def view(self) -> dict[str, Any]:
        with self._lock:
            if not self.steps:
                return {"ok": False}
            cur = self.block_start(self.ptr)
            end = self.block_end(cur)
            s0 = self.steps[cur]
            act = s0["act"]
            derived, qsum = self._derived(cur)
            block = [
                self._step_view(s, j, cur, end, derived)
                for j, s in enumerate(self.steps[cur : end + 1], start=cur)
            ]
            nxt = None
            for j in range(end + 1, len(self.steps)):
                if self.steps[j]["area"] != s0["area"]:
                    nxt = {
                        "area": self.area_name(self.steps[j]["area"]),
                        "act": self.steps[j]["act"],
                        "act_name": self.act_name(self.steps[j]["act"]),
                        "marks": sorted(
                            {p["k"] for p in self.steps[j]["p"]}
                            | ({"warn"} if self.steps[j].get("warn") else set())
                        ),
                    }
                    break
            # This act's permanent rewards: ticked off, here, ahead, or passed without a tick.
            rewards = []
            for j, s in enumerate(self.steps):
                if s["act"] != act:
                    continue
                v = self._step_view(s, j, cur, end, derived)
                if v["tier"] != "must":
                    continue
                kinds = [p["k"] for p in s["p"] if p["k"] in ("passive", "spirit")]
                state = (
                    "done" if v["done"] else ("missed" if v["state"] == "passed" else v["state"])
                )
                rewards.append(
                    {
                        "key": v["key"],
                        "k": kinds[0] if kinds else "perm",
                        "why": v["why"],
                        "area": self.area_name(s["area"]),
                        "text": "".join(x["text"] for x in v["parts"]),
                        "state": state,
                        "auto": v["auto"],
                        "proof": v["proof"],
                        "start": self.block_start(j),
                    }
                )
            blocks = self.blocks()
            bi = next((k for k, b in enumerate(blocks) if b["start"] == cur), 0)
            in_act = [b for b in blocks if b["act"] == act]
            act_bi = next((k for k, b in enumerate(in_act) if b["start"] == cur), 0)
            here = self.area
            area_info = None
            if here:
                area_info = {
                    "id": here,
                    "name": self.area_name(here),
                    "level": self.area_level,
                    "town": here in self.towns,
                    "hideout": is_hideout(here),
                    "on_block": here == s0["area"],
                }
            return {
                "ok": True,
                "act": act,
                "act_name": self.act_name(act),
                "zone": {"id": s0["area"], "name": self.area_name(s0["area"])},
                "layout": self.layout_tip(s0["area"]),
                "start": cur,
                "steps": block,
                "next": nxt,
                "here": area_info,
                "off_route": self.area_name(self.off_route) if self.off_route else None,
                "pending": self.pending_view(self.off_route),
                "data": self.data_view(),
                "endgame": bool(self.off_route and is_endgame(self.off_route)),
                "char": self.char,
                "char_level": self.char_level,
                "gains": self.gains[-8:],
                "quest_points": qsum,
                "rewards": rewards,
                "progress": {
                    "block": bi + 1,
                    "blocks": len(blocks),
                    "act_block": act_bi + 1,
                    "act_blocks": len(in_act),
                },
                "menu": [
                    {
                        "act": a["act"],
                        "name": self.act_name(a["act"]),
                        "zones": [
                            {"start": b["start"], "name": self.area_name(b["area"])}
                            for b in blocks
                            if b["act"] == a["act"]
                        ],
                    }
                    for a in self.g["acts"]
                ],
                "source": self.source,
            }
