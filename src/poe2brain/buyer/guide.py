# SPDX-License-Identifier: GPL-3.0-only
"""Build guide (流派導引): compare the player's character with a target build.

The target is any PoB2 build (share code, pobb.in, poe.ninja, Mobalytics, Maxroll...).
The current character is the build the dashboard already holds (usually the Taiwan
character read through poe2db). From the two PoB2 XML documents we work out:

- passives: which target nodes are still missing, and in which order to take them —
  the next point is the first missing node on the shortest path (through the target's
  own tree) to the nearest missing notable/keystone of the earliest guide stage;
- ascendancy: missing ascendancy notables in path order;
- gems: per target skill, the active gem and supports the character doesn't have yet,
  with the character level each one needs (from poe2brain's gem table);
- gear: per slot, the target's item next to the one equipped now.

Everything here is pure parsing + graph search; no PoB2 calculation, so it is fast
and works even when the PoB2 runtime isn't installed (tree data then comes from the
PoB2 install if present, otherwise passives are skipped).
"""

from __future__ import annotations

import copy
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections import deque
from functools import lru_cache
from typing import Any

from poe2brain.buyer.build import POB_SLOTS
from poe2brain.buyer.settings import _Store, app_dir

_ROMAN = re.compile(r"\s+(I|II|III|IV|V)$")
_LEVEL_IN_TITLE = re.compile(r"(?:lv|lvl|level|等級|等级)?\s*\.?\s*(\d{1,3})", re.I)


# --- PoB XML ----------------------------------------------------------------------


def to_xml(code_or_xml: str) -> str:
    from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml

    return decode_pob2_code_to_xml(code_or_xml)


def _attr(el: ET.Element | None, name: str, default: str = "") -> str:
    if el is None:
        return default
    v = el.get(name)
    return default if v in (None, "nil") else str(v)


_BUILTIN_SKILLS = ("Player Default", "Ascendancy ")


def _is_support(gem: ET.Element) -> bool:
    gid = _attr(gem, "gemId") + " " + _attr(gem, "skillId")
    return "SupportGem" in gid or _attr(gem, "skillId").startswith("Support")


def _item_head(raw: str) -> dict[str, str]:
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    rarity = ""
    if lines and lines[0].lower().startswith("rarity"):
        rarity = lines[0].split(":", 1)[-1].strip().upper()
        lines = lines[1:]
    name = lines[0] if lines else ""
    base = lines[1] if rarity in ("RARE", "UNIQUE", "RELIC") and len(lines) > 1 else name
    return {"rarity": rarity, "name": name, "base": base}


def parse_build(xml: str) -> dict[str, Any]:
    """The parts of a PoB2 build the guide needs."""
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    b = root.find("Build")
    out: dict[str, Any] = {
        "class_name": _attr(b, "className"),
        "ascendancy": _attr(b, "ascendClassName"),
        "level": int(_attr(b, "level", "0") or 0),
        "main_group": int(_attr(b, "mainSocketGroup", "1") or 1),
        "specs": [],
        "active_spec": 0,
        "skill_sets": [],
        "active_skill_set": 0,
        "items": {},
    }
    tree = root.find("Tree")
    if tree is not None:
        specs = tree.findall("Spec")
        for i, sp in enumerate(specs):
            nodes = {int(n) for n in re.findall(r"\d+", _attr(sp, "nodes"))}
            out["specs"].append(
                {
                    "index": i,
                    "title": _attr(sp, "title") or f"天賦樹 {i + 1}",
                    "tree_version": _attr(sp, "treeVersion"),
                    "nodes": nodes,
                    "min_level": int(_attr(sp, "minLevel", "0") or 0),
                }
            )
        try:
            out["active_spec"] = max(0, int(_attr(tree, "activeSpec", "1")) - 1)
        except ValueError:
            out["active_spec"] = 0
        if out["specs"]:
            out["active_spec"] = min(out["active_spec"], len(out["specs"]) - 1)
    skills = root.find("Skills")
    if skills is not None:
        sets = skills.findall("SkillSet") or [skills]
        for i, ss in enumerate(sets):
            groups = []
            for gi, sk in enumerate(ss.findall("Skill"), start=1):
                if _attr(sk, "enabled", "true") == "false":
                    continue
                if _attr(sk, "source"):
                    continue  # granted by an item (weapon skills, unique gifts)
                gems = []
                seen: set[str] = set()
                builtin = False
                for g in sk.findall("Gem"):
                    name = _attr(g, "nameSpec") or _attr(g, "skillId")
                    if not name or _attr(g, "enabled", "true") == "false" or name in seen:
                        continue
                    if name.startswith(_BUILTIN_SKILLS):
                        builtin = True
                        continue  # every character has these (default attacks, Meditate...)
                    seen.add(name)
                    gems.append(
                        {
                            "name": name,
                            "gem_id": _attr(g, "gemId"),
                            "skill_id": _attr(g, "skillId"),
                            "level": int(_attr(g, "level", "1") or 1),
                            "support": _is_support(g)
                            or str(gem_info(name, _attr(g, "gemId")).get("kind") or "").endswith(
                                "support"
                            ),
                        }
                    )
                if not gems or (builtin and all(g["support"] for g in gems)):
                    continue  # supports for a built-in skill aren't a gem to find
                groups.append(
                    {
                        "index": gi,
                        "label": _attr(sk, "label"),
                        "slot": _attr(sk, "slot"),
                        "gems": gems,
                    }
                )
            out["skill_sets"].append(
                {"index": i, "title": _attr(ss, "title") or f"技能組 {i + 1}", "groups": groups}
            )
        try:
            out["active_skill_set"] = max(0, int(_attr(skills, "activeSkillSet", "1")) - 1)
        except ValueError:
            out["active_skill_set"] = 0
        if out["skill_sets"]:
            out["active_skill_set"] = min(out["active_skill_set"], len(out["skill_sets"]) - 1)
    items = root.find("Items")
    if items is not None:
        by_id = {_attr(it, "id"): (it.text or "") for it in items.findall("Item")}
        sets = items.findall("ItemSet")
        active = _attr(items, "activeItemSet", "1")
        chosen = next((s for s in sets if _attr(s, "id") == active), sets[0] if sets else None)

        def slots_of(el: ET.Element | None) -> dict[str, Any]:
            got: dict[str, Any] = {}
            for sl in el.findall("Slot") if el is not None else items.findall("Slot"):
                key = POB_SLOTS.get(_attr(sl, "name"))
                raw = by_id.get(_attr(sl, "itemId"))
                if key and raw:
                    got[key] = {**_item_head(raw), "raw": raw.strip()}
            return got

        out["items"] = slots_of(chosen)
        out["item_sets"] = [
            {"index": i, "title": _attr(el, "title"), "items": slots_of(el)}
            for i, el in enumerate(sets)
        ]
    return out


# --- names, gem data -----------------------------------------------------------------


@lru_cache(maxsize=1)
def _db() -> sqlite3.Connection | None:
    try:
        from poe2brain.knowledge.db import get_gamedata_db_path

        path = get_gamedata_db_path()
    except Exception:  # noqa: BLE001
        from pathlib import Path

        path = Path(__file__).resolve().parents[3] / "data" / "poe2.sqlite"
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    except Exception:  # noqa: BLE001
        return None


@lru_cache(maxsize=4096)
def zh_name(en: str, category: str) -> str:
    db = _db()
    if db is None or not en:
        return ""
    row = db.execute(
        "select zh_name from entity_names where category=? and en_name=? and locale='zh-TW'",
        (category, en),
    ).fetchone()
    if row:
        return str(row[0])
    base = _ROMAN.sub("", en)
    if base != en:
        row = db.execute(
            "select zh_name from entity_names where category=? and en_name=? and locale='zh-TW'",
            (category, base),
        ).fetchone()
        if row:
            return f"{row[0]} {en[len(base) :].strip()}"
    from poe2brain.buyer.zh_stats import names_1_0

    return names_1_0().get(en, "")


@lru_cache(maxsize=4096)
def gem_info(name: str, gem_id: str) -> dict[str, Any]:
    db = _db()
    if db is None:
        return {}
    row = None
    if gem_id:
        row = db.execute(
            "select required_level, uncut_gem_tier, support_tier, gem_kind, dds_file from gems "
            "where id=?",
            (gem_id,),
        ).fetchone()
    if row is None and name:
        row = db.execute(
            "select required_level, uncut_gem_tier, support_tier, gem_kind, dds_file from gems "
            "where name=? order by is_live_poe2 desc limit 1",
            (name,),
        ).fetchone()
    if row is None:
        return {}
    return {
        "required_level": row[0],
        "uncut_tier": row[1],
        "support_tier": row[2],
        "kind": row[3],
        "dds": row[4] or "",
    }


# --- passive tree ---------------------------------------------------------------------


@lru_cache(maxsize=4)
def _tree(version: str) -> Any:
    from poe2brain.knowledge.tree import try_load_passive_tree

    t = try_load_passive_tree(version=version or None) if version else None
    return t or try_load_passive_tree()


_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")
_CJK = re.compile(r"[㐀-鿿]")


@lru_cache(maxsize=1)
def _stat_zh() -> dict[str, str]:
    from poe2brain.buyer.zh_stats import _map

    out: dict[str, str] = {}
    for zh, en in _map().items():
        k = en.replace(" ", "").lower().strip()
        out.setdefault(k, zh)
    return out


@lru_cache(maxsize=8192)
def stat_to_chinese(line: str) -> str:
    nums = _NUM.findall(line)
    key = _NUM.sub("#", line).replace(" ", "").lower().strip()
    tpl = _stat_zh().get(key) or _stat_zh().get(key.replace("+#", "#"))
    if not tpl:
        return line
    it = iter(nums)
    return re.sub(r"[+-]?#", lambda _m: next(it, "0"), tpl)


def _node_view(tree: Any, nid: int) -> dict[str, Any]:
    n = tree.nodes.get(nid)
    if n is None:
        return {"id": nid, "name": f"#{nid}", "kind": "unknown"}
    kind = (
        "keystone"
        if n.is_keystone
        else "notable"
        if n.is_notable
        else "jewel"
        if n.is_jewel_socket
        else "small"
    )
    zh = zh_name(n.name, "passive") if kind in ("keystone", "notable") else ""
    if kind == "jewel":
        zh = "珠寶插槽"
    stats = [stat_to_chinese(x) for x in list(n.stats)[:4]]
    if kind == "small" and stats and _CJK.search(stats[0]):
        zh = stats[0]  # small nodes have generic names; what they give says more
    return {
        "id": nid,
        "name": n.name,
        "zh": zh,
        "kind": kind,
        "ascendancy": bool(n.is_ascendancy),
        "stats": stats,
    }


def _skip(n: Any) -> bool:
    return bool(
        n is None
        or n.is_class_start
        or n.is_ascendancy_start
        or n.is_only_image
        or getattr(n, "is_mastery", False)
    )


def _spec_rank(target: dict[str, Any]) -> dict[int, int]:
    """Earliest stage (spec index) each target node appears in."""
    rank: dict[int, int] = {}
    for sp in target["specs"]:
        for nid in sp["nodes"]:
            rank.setdefault(nid, sp["index"])
    return rank


def _bfs(
    adjacency: Any, sources: set[int], allowed: set[int]
) -> tuple[dict[int, int], dict[int, int]]:
    """Distance (missing nodes to take) and parent from the allocated set."""
    dist = {s: 0 for s in sources}
    parent: dict[int, int] = {}
    q = deque(sources)
    while q:
        u = q.popleft()
        for v in adjacency.get(u, ()):
            if v in dist or v not in allowed:
                continue
            dist[v] = dist[u] + 1
            parent[v] = u
            q.append(v)
    return dist, parent


def auto_stage(specs: list[dict[str, Any]], have: set[int], tree: Any, level: int = 0) -> int:
    # Guides that say from which level each stage applies (Maxroll): go by level.
    lv = [int(sp.get("min_level") or 0) for sp in specs]
    if (
        level
        and len(specs) > 1
        and all(lv[1:])
        and lv[-1] > lv[0]
        and all(b >= a for a, b in zip(lv, lv[1:], strict=False))
    ):
        fit = [sp for sp in specs if int(sp.get("min_level") or 0) <= level]
        return int((fit[-1] if fit else specs[0])["index"])

    def real(nodes: set[int]) -> set[int]:
        return {n for n in nodes if n in tree.nodes and not _skip(tree.nodes.get(n))}

    mine = real(have)
    done = [i for i, sp in enumerate(specs) if not real(sp["nodes"]) - mine]
    if done:  # never send a character back to a stage before one it already finished
        specs = specs[done[-1] :]
    open_ = [sp for sp in specs if real(sp["nodes"]) - mine]
    if not open_:
        return int(specs[0]["index"])
    for sp in open_:
        if len(real(sp["nodes"])) > len(mine) * 0.9:
            return int(sp["index"])
    return int(open_[-1]["index"])


def stage_ascendancy(tree: Any, nodes: set[int]) -> str:
    """The ascendancy most of a node set's ascendancy nodes belong to."""
    count: dict[str, int] = {}
    for nid in nodes:
        n = tree.nodes.get(nid)
        if n is not None and n.ascendancy_name:
            count[n.ascendancy_name] = count.get(n.ascendancy_name, 0) + 1
    return max(count, key=lambda k: count[k]) if count else ""


def plan_passives(
    target: dict[str, Any], current: dict[str, Any], stage: int | None, tree: Any, level: int = 0
) -> dict[str, Any]:
    specs = target["specs"]
    if not specs:
        return {"error": "目標流派沒有天賦樹"}
    have: set[int] = set()
    if current.get("specs"):
        have = set(current["specs"][current["active_spec"]]["nodes"])
    # Stage: the one asked for, else the first unfinished one that is still ahead of the
    # character (an early leveling tree a high-level character never followed is skipped).
    if stage is None:
        stage = auto_stage(specs, have, tree, level)
    stage = max(0, min(stage, len(specs) - 1))
    want = set(specs[stage]["nodes"])
    rank = _spec_rank(target)

    def real(nid: int) -> bool:
        return not _skip(tree.nodes.get(nid))

    missing = {n for n in want - have if real(n) and n in tree.nodes}
    extra = sorted(n for n in have - want if real(n) and n in tree.nodes)

    # Main tree: search from what's allocated (+ class start) through target nodes.
    start_nodes: set[int] = set()
    cls = tree.get_class(target["class_name"]) if target["class_name"] else None
    if cls and cls.start_node_id is not None:
        start_nodes.add(cls.start_node_id)
    main_have = {n for n in have if n in tree.nodes and not tree.nodes[n].is_ascendancy}
    main_missing = {n for n in missing if not tree.nodes[n].is_ascendancy}
    sources = main_have | start_nodes
    dist, parent = _bfs(tree.adjacency, sources, main_missing)

    def path_to(nid: int) -> list[int]:
        p = [nid]
        while p[-1] in parent and parent[p[-1]] not in sources:
            p.append(parent[p[-1]])
        return p[::-1]

    goals = []
    for nid in main_missing:
        n = tree.nodes[nid]
        if not (n.is_notable or n.is_keystone or n.is_jewel_socket):
            continue
        if nid not in dist:
            continue
        # Notables/keystones before jewel sockets at equal distance.
        goals.append((rank.get(nid, stage), dist[nid], 1 if n.is_jewel_socket else 0, nid))
    if not goals:  # only small nodes left
        goals = [(rank.get(n, stage), dist[n], 0, n) for n in main_missing if n in dist]
    goals.sort()
    picked, jewels = [], 0
    for gl in goals:
        if gl[2]:
            jewels += 1
            if jewels > 1:
                continue  # one jewel socket goal is enough to show
        picked.append(gl)
    goal_views = []
    for _, steps, _j, nid in picked[:6]:
        path = path_to(nid)
        goal_views.append(
            {
                **_node_view(tree, nid),
                "steps": steps,
                "path": [_node_view(tree, p) for p in path],
            }
        )
    unreachable = sorted(n for n in main_missing if n not in dist)

    # Ascendancy: from the ascendancy start node + what's taken.
    asc_view: list[dict[str, Any]] = []
    # The stage's own ascendancy: a leveling stage may use another one than the final build.
    asc_name = stage_ascendancy(tree, want) or target["ascendancy"]
    asc = tree.get_ascendancy(asc_name) if asc_name else None
    asc_missing = {n for n in missing if tree.nodes[n].is_ascendancy}
    if asc and asc_missing:
        a_have = {n for n in have if n in asc.nodes} | (
            {asc.start_node_id} if asc.start_node_id is not None else set()
        )
        a_dist, a_parent = _bfs(asc.adjacency, a_have, asc_missing)
        notables = [n for n in asc_missing if tree.nodes[n].is_notable]
        for nid in sorted(notables, key=lambda n: (a_dist.get(n, 99), n)):
            asc_view.append({**_node_view(tree, nid), "steps": a_dist.get(nid)})
    asc_points_missing = len(asc_missing)

    return {
        "stage": stage,
        "stages": [
            {
                "index": sp["index"],
                "title": sp["title"],
                "count": len(sp["nodes"]),
                "min_level": sp.get("min_level") or 0,
            }
            for sp in specs
        ],
        "have_count": len([n for n in have if real(n)]),
        "want_count": len([n for n in want if real(n)]),
        "missing_count": len(main_missing),
        "asc_missing_count": asc_points_missing,
        "next": goal_views[0]["path"][0] if goal_views and goal_views[0]["path"] else None,
        "goals": goal_views,
        "ascendancy": asc_view,
        "extra": [_node_view(tree, n) for n in extra[:30]],
        "extra_count": len(extra),
        "unreachable": [_node_view(tree, n) for n in unreachable[:20]],
        # For the tree picture: what's taken, what this stage wants, the way to the next.
        "ascendancy_name": asc_name or "",
        "have_ids": sorted(n for n in have if n in tree.nodes),
        "want_ids": sorted(n for n in want if n in tree.nodes),
        "path_ids": [p["id"] for p in goal_views[0]["path"]] if goal_views else [],
        "goal_ids": [g["id"] for g in goal_views],
    }


# --- gems -----------------------------------------------------------------------------


def _gem_key(name: str) -> str:
    return name.strip().lower()


def _gem_base(name: str) -> str:
    return _ROMAN.sub("", name.strip()).lower()


def _gem_view(g: dict[str, Any]) -> dict[str, Any]:
    from poe2brain.buyer.skill_icons import icon_for

    info = gem_info(g["name"], g.get("gem_id", ""))
    icon = "" if g["support"] else icon_for(g["name"], g.get("gem_id", ""), g.get("skill_id", ""))
    if not icon and info.get("dds"):
        icon = "Art/" + str(info["dds"]).removeprefix("Art/")  # the gem's own picture
    return {
        "name": g["name"],
        "icon": icon,
        "zh": zh_name(g["name"], "skill"),
        "support": g["support"],
        "level": g.get("level"),
        "required_level": info.get("required_level"),
        "uncut_tier": info.get("uncut_tier"),
    }


def plan_gems(
    target: dict[str, Any], current: dict[str, Any], skill_set: int | None, level: int
) -> dict[str, Any]:
    sets = target["skill_sets"]
    if not sets:
        return {"groups": [], "error": "目標流派沒有技能寶石"}
    idx = target["active_skill_set"] if skill_set is None else skill_set
    idx = max(0, min(idx, len(sets) - 1))
    cur_groups: list[dict[str, Any]] = []
    if current.get("skill_sets"):
        cur_groups = current["skill_sets"][current["active_skill_set"]]["groups"]
    cur_all = {_gem_key(g["name"]) for grp in cur_groups for g in grp["gems"]}
    cur_bases = {_gem_base(g["name"]) for grp in cur_groups for g in grp["gems"]}

    def actives(grp: dict[str, Any]) -> set[str]:
        return {_gem_key(g["name"]) for g in grp["gems"] if not g["support"]}

    groups = []
    for grp in sets[idx]["groups"]:
        act = actives(grp)
        mine = next((c for c in cur_groups if act and act & actives(c)), None)
        mine_keys = {_gem_key(g["name"]) for g in mine["gems"]} if mine else set()
        mine_bases = {_gem_base(g["name"]) for g in mine["gems"]} if mine else set()
        gems = []
        for g in grp["gems"]:
            v = _gem_view(g)
            k = _gem_key(g["name"])
            if g["support"]:
                if k in mine_keys:
                    v["state"] = "have"
                elif _gem_base(g["name"]) in mine_bases:
                    v["state"] = "upgrade"  # same support, different tier
                else:
                    v["state"] = "missing"
            else:
                if k in cur_all:
                    v["state"] = "have"
                elif _gem_base(g["name"]) in cur_bases:
                    v["state"] = "upgrade"
                else:
                    v["state"] = "missing"
            req = v.get("required_level")
            v["usable"] = req is None or level <= 0 or int(req) <= level
            gems.append(v)
        first_active = next((g for g in gems if not g["support"]), None)
        groups.append(
            {
                "index": grp["index"],
                "main": grp["index"] == target["main_group"],
                "label": grp["label"]
                or (first_active["zh"] or first_active["name"] if first_active else ""),
                "gems": gems,
                "missing": sum(1 for g in gems if g["state"] != "have"),
            }
        )
    groups.sort(key=lambda g: (not g["main"], g["missing"] == 0, g["index"]))
    todo = [
        {**g, "group": grp["index"], "group_main": grp["main"]}
        for grp in groups
        for g in grp["gems"]
        if g["state"] != "have"
    ]
    now = [g for g in todo if g["usable"]]
    later = sorted(
        (g for g in todo if not g["usable"]), key=lambda g: int(g.get("required_level") or 999)
    )
    return {
        "skill_set": idx,
        "skill_sets": [{"index": s["index"], "title": s["title"]} for s in sets],
        "groups": groups,
        "now": now,
        "next_level": later[0]["required_level"] if later else None,
        "later": later[:8],
    }


# --- gear -----------------------------------------------------------------------------


def plan_gear(
    target: dict[str, Any], current: dict[str, Any], gear: dict[str, Any]
) -> list[dict[str, Any]]:
    from poe2brain.buyer.zh_stats import item_name_to_chinese

    out = []
    for slot in POB_SLOTS.values():
        t = target["items"].get(slot)
        if not t:
            continue
        g = gear.get(slot) or {}
        # The dashboard's gear (game/hotkey or import) is what's worn now; the build's
        # own items only when the slot hasn't been read.
        c = (
            _item_head(g["pob_text"])
            if g.get("pob_text")
            else (current.get("items") or {}).get(slot)
        )
        state = "unique" if t["rarity"] == "UNIQUE" else "rare"
        if c and t["rarity"] == "UNIQUE":
            if c["name"] == t["name"]:
                state = "have"
        elif c and t["rarity"] != "UNIQUE":
            if c["base"] == t["base"] and c["rarity"] == t["rarity"]:
                state = "base"  # same base; the mods may still be far apart
        out.append(
            {
                "slot": slot,
                "target": {
                    "rarity": t["rarity"],
                    "name": t["name"],
                    "base": t["base"],
                    "zh_name": item_name_to_chinese(t["name"]) if t["rarity"] == "UNIQUE" else "",
                    "zh_base": item_name_to_chinese(t["base"]),
                },
                "current": {
                    "name": g.get("name") or (c or {}).get("name") or "",
                    "rarity": (g.get("rarity") or (c or {}).get("rarity") or "").upper(),
                },
                "state": state,
            }
        )
    return out


# --- store + whole plan -----------------------------------------------------------------


class Guide:
    """The target build and the player's choices (stage, skill set)."""

    def __init__(self) -> None:
        self._store = _Store(app_dir() / "guide.json")
        self.data: dict[str, Any] = self._store.read({}) or {}
        self._parsed: dict[str, Any] | None = None
        self._stage: int | None = None  # tree stage of the last plan (gear follows it)

    @property
    def has_target(self) -> bool:
        return bool(self.data.get("xml"))

    def set_target(
        self, xml: str, source: str, name: str = "", meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`meta`: what the guide list said about it (patch, updated, planner_id), so the
        page can say how old it is and later notice when the author updates it."""
        parsed = parse_build(xml)  # raises on bad XML
        self.data = {
            "xml": xml,
            "source": source,
            "name": name,
            "set_at": time.time(),
            "stage": None,
            "skill_set": None,
            "meta": dict(meta or {}),
        }
        self._parsed = parsed
        self._store.write(self.data)
        return parsed

    def want_pref(self) -> dict[str, Any]:
        """What the player asked to be notified about: all missing gear, or picked slots
        (minus slots they removed by hand). Level-ups keep only that in step."""
        w = self.data.get("want") or {}
        return {
            "all": bool(w.get("all")),
            "slots": list(w.get("slots") or []),
            "skip": list(w.get("skip") or []),
        }

    def set_want_pref(self, **kw: Any) -> None:
        w = self.want_pref()
        w.update(kw)
        self.data["want"] = w
        self._store.write(self.data)

    def meta(self) -> dict[str, Any]:
        return dict(self.data.get("meta") or {})

    def set_meta(self, **kw: Any) -> None:
        m = self.meta()
        m.update(kw)
        self.data["meta"] = m
        self._store.write(self.data)

    def offer_update(self, xml: str, info: dict[str, Any]) -> dict[str, Any] | None:
        """A newer version of the target guide: what changed, kept until the player applies
        or dismisses it. None when the tree and gems are the same (only the text changed)."""
        d = compare_builds(self.data.get("xml") or "", xml)
        if not d["changed"]:
            self.set_meta(
                updated=info.get("updated"), patch=info.get("patch") or self.meta().get("patch")
            )
            return None
        self.data["pending_update"] = {"xml": xml, **info, "diff": d, "found_at": time.time()}
        self._store.write(self.data)
        return d

    def apply_update(self, apply: bool) -> None:
        up = self.data.pop("pending_update", None)
        if up and apply:
            keep = {k: self.data.get(k) for k in ("stage", "skill_set", "want")}
            meta = {**self.meta(), "updated": up.get("updated"), "patch": up.get("patch")}
            self.set_target(up["xml"], self.data.get("source", ""), self.data.get("name", ""), meta)
            self.data.update({k: v for k, v in keep.items() if v is not None})
        self._store.write(self.data)

    def clear(self) -> None:
        self.data = {}
        self._parsed = None
        self._store.write(self.data)

    def choose(self, *, stage: Any = "keep", skill_set: Any = "keep") -> None:
        if stage != "keep":
            self.data["stage"] = None if stage in (None, "", "auto") else int(stage)
        if skill_set != "keep":
            self.data["skill_set"] = None if skill_set in (None, "", "auto") else int(skill_set)
        self._store.write(self.data)

    def meta_view(self) -> dict[str, Any]:
        from poe2brain.buyer.route_data import is_1x, launched

        m = self.meta()
        patch = str(m.get("patch") or "")
        up = self.data.get("pending_update")
        return {
            "patch": patch,
            "updated": m.get("updated") or 0,
            "planner_id": m.get("planner_id") or "",
            "tier": m.get("tier"),
            # Guides picked from the list say their patch; pasted codes don't (unknown).
            "stale": bool(patch) and launched() and not is_1x(patch),
            "launched": launched(),
            "update": (
                {k: up.get(k) for k in ("updated", "patch", "diff", "found_at")} if up else None
            ),
        }

    def target(self) -> dict[str, Any] | None:
        if not self.has_target:
            return None
        if self._parsed is None:
            self._parsed = parse_build(self.data["xml"])
        return self._parsed

    def stage_items(self, stage: int | None) -> dict[str, Any]:
        """The gear the guide wants at this stage (staged guides carry a set per stage)."""
        t = self.target() or {}
        sets = t.get("item_sets") or []
        if stage is not None and len(sets) == len(t.get("specs") or []) > 1:
            return sets[max(0, min(stage, len(sets) - 1))]["items"]
        return t.get("items") or {}

    def target_item_raw(self, slot: str) -> str | None:
        it = self.stage_items(self._stage).get(slot)
        return it["raw"] if it else None

    def plan(
        self,
        current_xml: str | None,
        gear: dict[str, Any],
        level: int = 0,
        log_passives: list[str] | None = None,
    ) -> dict[str, Any]:
        """`log_passives`: the game log's passive ids for this character (whole tree known),
        which beat the imported build's tree (that one is only as new as its last read)."""
        t = self.target()
        if t is None:
            return {"has_target": False}
        current = parse_build(current_xml) if current_xml else {"specs": [], "skill_sets": []}
        lvl = level or int(current.get("level") or 0)
        out: dict[str, Any] = {
            "has_target": True,
            "name": self.data.get("name") or "",
            "source": self.data.get("source", "")[:500],
            "target": {
                "class_name": t["class_name"],
                "ascendancy": t["ascendancy"],
                "zh_ascendancy": zh_name(t["ascendancy"], "ascendancy"),
                "level": t["level"],
            },
            "current": {
                "class_name": current.get("class_name", ""),
                "ascendancy": current.get("ascendancy", ""),
                "level": lvl,
                "has_tree": bool(current.get("specs")),
                # A fresh character's read build can have skill sets with no gems in them.
                "has_gems": any(
                    grp.get("gems")
                    for ss in current.get("skill_sets") or []
                    for grp in ss.get("groups") or []
                ),
            },
            "computed_at": time.time(),
            "meta": self.meta_view(),
        }
        version = t["specs"][0]["tree_version"] if t["specs"] else ""
        try:
            tree = _tree(version)
        except Exception:  # noqa: BLE001
            tree = None
        from_log = False
        if tree is not None and log_passives is not None:
            from poe2brain.buyer.tree_layout import string_id_map

            ids = string_id_map(getattr(tree, "source_path", None))
            if ids:
                nodes = {ids[s] for s in log_passives if s in ids}
                current = {**current, "specs": [{"index": 0, "title": "", "nodes": nodes}]}
                current["active_spec"] = 0
                out["current"]["has_tree"] = True
                from_log = True
        if tree is None:
            out["passives"] = {
                "error": "找不到 PoB2 天賦樹資料（先安裝 PoB2：uv run poe2 bootstrap pob2）"
            }
        else:
            out["passives"] = plan_passives(t, current, self.data.get("stage"), tree, lvl)
            if not current.get("specs") and lvl > 1:
                # No tree to read (a new character poe2db doesn't have yet): assume the
                # points so far went along the guide, one per level, and go on from there.
                guessed = _follow_guide(t, self.data.get("stage"), tree, lvl, lvl - 1)
                if guessed is not None:
                    out["passives"] = guessed
                    out["passives"]["estimated"] = lvl - 1
            out["passives"]["tree_version"] = getattr(tree, "tree_version", "")
            out["passives"]["from_log"] = from_log
            if not current.get("specs"):
                out["passives"]["no_current"] = True
        skill_set = self.data.get("skill_set")
        p_stage = (out.get("passives") or {}).get("stage")
        if (
            skill_set is None
            and p_stage is not None
            and len(t["skill_sets"]) == len(t["specs"]) > 1
        ):
            skill_set = p_stage  # staged guide: gems follow the tree stage
        out["gems"] = plan_gems(t, current, skill_set, lvl)
        self._stage = p_stage
        staged = {**t, "items": self.stage_items(p_stage)}
        out["gear"] = plan_gear(staged, current, gear)
        sets = t.get("item_sets") or []
        if p_stage is not None and len(sets) == len(t["specs"]) > 1:
            out["gear_stage"] = t["specs"][p_stage]["title"]
            # Slots the guide fills later but leaves empty now (e.g. unarmed leveling).
            now = {g["slot"] for g in out["gear"]}
            later = {k for st in sets for k in st["items"]}
            for slot in POB_SLOTS.values():
                if (
                    slot in later
                    and slot not in now
                    and slot not in {g["slot"] for g in out["gear"]}
                ):
                    out["gear"].append({"slot": slot, "state": "none"})
        out["stage_choice"] = self.data.get("stage")
        return out


def compare_builds(old_xml: str, new_xml: str) -> dict[str, Any]:
    """What a guide update changed: passives (all stages together) and gems by name."""
    try:
        a = parse_build(old_xml) if old_xml else {"specs": [], "skill_sets": []}
    except ET.ParseError:
        a = {"specs": [], "skill_sets": []}
    b = parse_build(new_xml)

    def nodes(x: dict[str, Any]) -> set[int]:
        return set().union(*[sp["nodes"] for sp in x["specs"]]) if x["specs"] else set()

    def gems(x: dict[str, Any]) -> dict[str, bool]:
        return {
            gm["name"]: gm["support"]
            for ss in x["skill_sets"]
            for grp in ss["groups"]
            for gm in grp["gems"]
        }

    na, nb = nodes(a), nodes(b)
    ga, gb = gems(a), gems(b)
    added_g = sorted(set(gb) - set(ga))
    removed_g = sorted(set(ga) - set(gb))
    gem_v = lambda n, sup: {"name": n, "zh": zh_name(n, "skill"), "support": sup}  # noqa: E731
    stages = [sp["title"] for sp in b["specs"]]
    return {
        "changed": bool(na ^ nb or added_g or removed_g or len(a["specs"]) != len(b["specs"])),
        "passives_added": len(nb - na),
        "passives_removed": len(na - nb),
        "gems_added": [gem_v(n, gb[n]) for n in added_g][:20],
        "gems_removed": [gem_v(n, ga[n]) for n in removed_g][:20],
        "stages": [len(a["specs"]), len(b["specs"])],
        "stage_titles": stages[:8],
        "ascendancy": [a.get("ascendancy", ""), b.get("ascendancy", "")],
    }


def level_tips(plan: dict[str, Any], old_level: int, new_level: int) -> dict[str, Any]:
    """What a level-up just unlocked: passive points to spend and gems now usable."""
    gems = plan.get("gems") or {}
    unlocked = [
        g
        for g in (gems.get("now") or [])
        if g.get("required_level") and old_level < int(g["required_level"]) <= new_level
    ]
    p = plan.get("passives") or {}
    return {
        "level": new_level,
        "next_node": p.get("next"),
        "goal": (p.get("goals") or [None])[0],
        "gems_unlocked": unlocked,
        "gems_now": len(gems.get("now") or []),
    }


def _follow_guide(
    t: dict[str, Any], stage: int | None, tree: Any, level: int, points: int
) -> dict[str, Any] | None:
    have: set[int] = set()
    fake = {"specs": [{"index": 0, "title": "", "nodes": have}], "active_spec": 0}
    plan: dict[str, Any] | None = None
    cur = stage
    last = len(t["specs"]) - 1
    for _ in range(max(0, points) + len(t["specs"]) + 1):
        fake["specs"][0]["nodes"] = set(have)
        plan = plan_passives(t, fake, cur, tree, level)
        nxt = plan.get("next")
        if not nxt or nxt.get("id") is None:
            # This stage has nothing reachable left: go on to the next one (unless the
            # player picked a stage by hand).
            if stage is None and int(plan.get("stage") or 0) < last and len(have) <= points:
                cur = int(plan.get("stage") or 0) + 1
                continue
            break
        if len(have) >= points:
            break
        have.add(int(nxt["id"]))
    return plan


def merge_stage_xmls(stages: list[tuple[str, str]], min_levels: list[int] | None = None) -> str:
    """Several single-stage PoB2 XMLs (Campaign, Maps, Endgame...) -> one XML with a Spec and a
    SkillSet per stage, in order. Gear comes from the last stage (the long-term target)."""
    if not stages:
        raise ValueError("no stages")
    roots = [(name, ET.fromstring(xml.encode("utf-8"))) for name, xml in stages]
    base = copy.deepcopy(roots[-1][1])  # a copy: the loop below still reads the last stage
    tree_el = base.find("Tree")
    skills_el = base.find("Skills")
    if tree_el is None or skills_el is None:
        raise ValueError("stage XML lacks Tree/Skills")
    for el in list(tree_el):
        if el.tag == "Spec":
            tree_el.remove(el)
    for el in list(skills_el):
        skills_el.remove(el)
    for i, (name, root) in enumerate(roots, start=1):
        t = root.find("Tree")
        specs = t.findall("Spec") if t is not None else []
        if specs:
            act = int(t.get("activeSpec", "1") or 1) - 1
            sp = copy.deepcopy(specs[max(0, min(act, len(specs) - 1))])
            sp.set("title", name)
            if min_levels and i - 1 < len(min_levels) and min_levels[i - 1]:
                sp.set("minLevel", str(min_levels[i - 1]))
            tree_el.append(sp)
        s_el = root.find("Skills")
        ss = ET.SubElement(skills_el, "SkillSet", {"id": str(i), "title": name})
        if s_el is not None:
            sets = s_el.findall("SkillSet")
            src = sets[max(0, int(s_el.get("activeSkillSet", "1") or 1) - 1)] if sets else s_el
            for sk in src.findall("Skill"):
                ss.append(copy.deepcopy(sk))
    items_el = base.find("Items")
    if items_el is not None:
        for el in list(items_el):
            if el.tag in ("Item", "ItemSet", "Slot"):
                items_el.remove(el)
        next_id = 1
        for i, (name, root) in enumerate(roots, start=1):
            src = root.find("Items")
            iset = ET.Element("ItemSet", {"id": str(i), "title": name})
            if src is not None:
                ids: dict[str, str] = {}
                for it in src.findall("Item"):
                    new = copy.deepcopy(it)
                    ids[it.get("id", "")] = str(next_id)
                    new.set("id", str(next_id))
                    items_el.append(new)
                    next_id += 1
                sets = src.findall("ItemSet")
                act = src.get("activeItemSet", "1")
                chosen = next((x for x in sets if x.get("id") == act), sets[0] if sets else src)
                for sl in chosen.findall("Slot"):
                    if sl.get("itemId") in ids:
                        nsl = copy.deepcopy(sl)
                        nsl.set("itemId", ids[sl.get("itemId", "")])
                        iset.append(nsl)
            items_el.append(iset)
        items_el.set("activeItemSet", str(len(roots)))
    tree_el.set("activeSpec", str(len(tree_el.findall("Spec")) or 1))
    skills_el.set("activeSkillSet", str(len(roots)))
    return ET.tostring(base, encoding="unicode")
