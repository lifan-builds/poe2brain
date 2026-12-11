# SPDX-License-Identifier: GPL-3.0-only
"""「挑流派」: build guides by class/ascendancy, one click to make one the guide target.

Sources, all public pages fetched once and cached:

* Maxroll's build-guide index (``maxroll.gg/poe2/build-guides``). The page embeds every guide
  (title, author, classes, leveling/endgame, patch tag, planner id) in ``window.__remixContext``.
  A guide with a planner id imports *every* planner stage (Campaign → Maps → Endgame...) so the
  dashboard can follow the build while leveling, not only at the end.
* Mobalytics sits behind a Cloudflare check, so it's link-out only (its per-ascendancy page).
* poe.ninja: link-out to the ladder filtered by ascendancy; the league comes from its public
  ``build-index-state``.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote

import httpx

from poe2brain.buyer.settings import _Store, app_dir

MAXROLL_INDEX = "https://maxroll.gg/poe2/build-guides"
MAXROLL_TIERLIST = "https://maxroll.gg/poe2/tierlists/league-starter-build-tier-list"
DEVILCAT_BUILDS = "https://devilcatpoe.com/builds/"
MAXROLL_PROFILE_API = "https://planners.maxroll.gg/profiles/poe2"
NINJA_INDEX = "https://poe.ninja/poe2/api/data/build-index-state"
NINJA_NEW_LEAGUE = "Conquerors of Wraeclast"
UA = "poe2brain-buyer (+https://github.com/lifan-builds/poe2brain)"
CACHE_SECONDS = 6 * 3600
NINJA_CACHE_SECONDS = 3600

_REMIX = re.compile(r"window\.__remixContext\s*=\s*")
_PATCH = re.compile(r"(\d+\.\d+(?:\.\d+)?)")

# Maxroll "metas" slug -> dashboard label.
META_LABELS = {
    "leveling": "練等",
    "endgame": "終局",
    "league-starter": "開荒",
    "budget": "平民",
    "ssf": "SSF",
    "hardcore": "HC",
    "bossing": "打王",
    "mapping": "刷圖",
}


# --------------------------------------------------------------------------------- parsing


def remix_context(html: str) -> dict[str, Any]:
    m = _REMIX.search(html)
    if not m:
        raise ValueError("Maxroll 頁面裡找不到攻略資料（__remixContext）")
    obj, _ = json.JSONDecoder().raw_decode(html, m.end())
    return obj


def _search_data(ctx: dict[str, Any]) -> dict[str, Any]:
    loader = (ctx.get("state") or {}).get("loaderData") or {}
    for v in loader.values():
        if isinstance(v, dict) and isinstance(v.get("searchData"), dict):
            return v["searchData"]
    raise ValueError("Maxroll 頁面的資料格式變了（找不到 searchData）")


def _patch_of(hit: dict[str, Any]) -> tuple[str, str]:
    """(short patch like "0.5.5", full tag name) from the hit's post tags."""
    for t in hit.get("tags") or []:
        name = str((t or {}).get("name") or "")
        m = _PATCH.search(name)
        if m:
            return m.group(1), name
    for slug in ((hit.get("taxonomies") or {}).get("post_tag")) or []:
        m = re.search(r"(\d+)-(\d+)(?:-(\d+))?$", str(slug))
        if m:
            return ".".join(x for x in m.groups() if x), str(slug)
    # Since 1.0 the patch is a "game version" instead of a tag:
    # "conquerors-of-wraeclast-1-0" in the index, "Conquerors of Wraeclast 1.0" on a post.
    tax = hit.get("taxonomies") or {}
    for v in [*(tax.get("game_version") or []), *(tax.get("gameVersion") or [])]:
        m = re.search(r"(\d+)[.-](\d+)(?:[.-](\d+))?$", str(v))
        if m:
            return ".".join(x for x in m.groups() if x), str(v)
    return "", ""


def parse_maxroll_index(html: str) -> dict[str, Any]:
    sd = _search_data(remix_context(html))
    classes = []
    for c in (sd.get("terms") or {}).get("classes") or []:
        classes.append(
            {
                "en": c.get("name", ""),
                "slug": c.get("slug", ""),
                "ascendancies": [
                    {"en": a.get("name", ""), "slug": a.get("slug", "")}
                    for a in c.get("childTerms") or []
                ],
            }
        )
    hits = (sd.get("initialSearchResponse") or {}).get("hits") or []
    guides = []
    for h in hits:
        tax = h.get("taxonomies") or {}
        patch, patch_name = _patch_of(h)
        guides.append(
            {
                "id": str(h.get("id", "")),
                "title": h.get("post_title", ""),
                "author": (h.get("post_author") or {}).get("display_name", ""),
                "url": h.get("permalink", ""),
                "classes": list(tax.get("classes") or []),
                "metas": list(tax.get("metas") or []),
                "patch": patch,
                "patch_name": patch_name,
                "updated": int(h.get("post_modified_unix") or h.get("post_date_unix") or 0),
                "planner_id": h.get("plannerId") or (h.get("skills") or {}).get("embed_id") or "",
                "sticky": bool(h.get("sticky")),
                "source": "maxroll",
            }
        )
    return {"classes": classes, "guides": guides}


def _norm_url(u: str) -> str:
    return re.sub(r"[?#].*$", "", str(u or "")).rstrip("/").lower()


def _move(v: Any) -> str:
    """A tier list item's up/down mark: "isUp1", or {"value": "isUp1", "label": ...}."""
    if isinstance(v, dict):
        v = v.get("value")
    return str(v or "none")


def parse_maxroll_tierlist(html: str) -> dict[str, Any]:
    """Maxroll's league-starter tier list: guide url -> tier, plus which patch it's for.

    The page's ``__remixContext`` has the post with a ``maxroll/tierlist`` block whose items
    carry ``link`` (the guide), ``tier`` (S..D) and up/down/new marks."""
    ctx = remix_context(html)
    post = None
    for v in ((ctx.get("state") or {}).get("loaderData") or {}).values():
        if isinstance(v, dict) and isinstance(v.get("post"), dict):
            post = v["post"]
            break
    if post is None:
        raise ValueError("Maxroll 強度榜頁面格式變了（找不到 post）")
    patch, patch_name = _patch_of(post)
    tiers: dict[str, dict[str, Any]] = {}
    for b in post.get("gutenbergBlock") or []:
        if (b or {}).get("blockName") != "maxroll/tierlist":
            continue
        for it in ((b.get("attributes") or b.get("attrs") or {}).get("items")) or []:
            link, tier = it.get("link"), str(it.get("tier") or "")
            if not link or not tier:
                continue
            tiers[_norm_url(link)] = {
                "tier": tier,
                "new": bool(it.get("isNew")),
                "move": _move(it.get("tierIndicator")),  # isUp1 / isDown2 / none
            }
    return {
        "tiers": tiers,
        "patch": patch,
        "patch_name": patch_name,
        "modified": str(post.get("modifiedIso") or post.get("modified") or ""),
        "url": MAXROLL_TIERLIST,
    }


_DC_ROW = re.compile(
    r'<a class="row" href="(?P<href>[^"]*?/builds/(?P<slug>[\w-]+))"(?P<body>.*?)</a>', re.S
)
_TAG = re.compile(r"<[^>]+>")


def parse_devilcat_builds(html: str) -> list[dict[str, Any]]:
    """惡魔貓「流亡者典籍」的流派列表 (devilcatpoe.com/builds/): Taiwanese build guides,
    link-out only. Each row: title (version in front, e.g. "1.0 ..."), class, summary."""
    out = []
    seen = set()
    for m in _DC_ROW.finditer(html):
        slug, body = m.group("slug"), m.group("body")
        if slug in seen:
            continue
        seen.add(slug)
        tm = re.search(r'<span class="row-title">(.*?)<span class="row-class"', body, re.S)
        raw_title = tm.group(1) if tm else ""
        ver = ""
        vm = re.search(r'<span class="ver-tag">([^<]+)</span>', raw_title)
        title = re.sub(
            r"\s+", " ", _TAG.sub("", re.sub(r'<span class="ver-tag">[^<]*</span>', "", raw_title))
        ).strip()
        if vm:
            ver = vm.group(1).strip()
        else:
            lead = re.match(r"(\d+\.\d+(?:\.\d+)?)\s*", title)
            if lead:
                ver, title = lead.group(1), title[lead.end() :]
        if not title:
            continue
        cm = re.search(r'<span class="row-class">(.*?)</span>', body, re.S)
        sm = re.search(r'<span class="row-sum">(.*?)</span>', body, re.S)
        am = re.search(r'<span class="row-author">(.*?)</span>', body, re.S)
        clean = lambda x: re.sub(r"\s+", " ", _TAG.sub("", x)).strip() if x else ""  # noqa: E731
        out.append(
            {
                "url": f"https://devilcatpoe.com/builds/{slug}",
                "title": title,
                "patch": ver,
                "classes": clean(cm.group(1) if cm else ""),
                "summary": clean(sm.group(1) if sm else "")[:160],
                "author": clean(am.group(1) if am else ""),
                "review": 'title="審稿中"' in body,
            }
        )
    return out


def pick_ninja_league(index: dict[str, Any]) -> dict[str, str]:
    """The trade league poe.ninja's ladder links should point at: the 1.0 league once it's
    listed, else the newest softcore trade league (poe.ninja lists newest first)."""
    rows = [r for r in index.get("leagueBuilds") or [] if isinstance(r, dict)]
    for r in rows:
        if str(r.get("leagueName", "")).lower() == NINJA_NEW_LEAGUE.lower():
            return {"name": r["leagueName"], "url": r.get("leagueUrl", "")}
    for r in rows:
        name = str(r.get("leagueName", ""))
        low = name.lower()
        if (
            r.get("category") in (0, 1)
            and r.get("status") != 2  # finished events (Exilecon qualifiers)
            and low != "standard"
            and not low.startswith(("hc ", "ssf ", "hardcore"))
            and r.get("leagueUrl")
        ):
            return {"name": name, "url": r["leagueUrl"]}
    return {"name": "Standard", "url": "standard"}


def ninja_url(league_url: str, ascendancy_or_class: str) -> str:
    base = f"https://poe.ninja/poe2/builds/{quote(league_url or 'standard')}"
    return f"{base}?class={quote(ascendancy_or_class)}" if ascendancy_or_class else base


def mobalytics_url(slug: str) -> str:
    return (
        f"https://mobalytics.gg/poe-2/{slug}-builds"
        if slug
        else "https://mobalytics.gg/poe-2/builds"
    )


# ------------------------------------------------------------------------------ chinese


def _skill_names() -> list[tuple[str, str]]:
    from poe2brain.buyer.guide import _db

    db = _db()
    if db is None:
        return []
    rows = db.execute(
        "select en_name, zh_name from entity_names where category='skill' and locale='zh-TW'"
    ).fetchall()
    out = [(str(en), str(zh)) for en, zh in rows if en and zh and len(en) >= 4]
    out.sort(key=lambda r: -len(r[0]))
    return out


_SKILLS: list[tuple[str, str]] | None = None


def title_skills(title: str, limit: int = 3) -> list[dict[str, str]]:
    """Skill names in an English guide title, with their Taiwan names (longest match first)."""
    global _SKILLS
    if _SKILLS is None:
        _SKILLS = _skill_names()
    low = f" {title.lower()} "
    found: list[dict[str, str]] = []
    for en, zh in _SKILLS:
        key = en.lower()
        i = low.find(key)
        if i < 0 or low[i - 1].isalnum() or low[i + len(key)].isalnum():
            continue
        found.append({"en": en, "zh": zh})
        low = low[:i] + " " * len(key) + low[i + len(key) :]  # don't match inside it again
        if len(found) >= limit:
            break
    return found


def localize(data: dict[str, Any]) -> dict[str, Any]:
    from poe2brain.buyer.guide import zh_name

    for c in data.get("classes") or []:
        c["zh"] = zh_name(c["en"], "class")
        for a in c["ascendancies"]:
            a["zh"] = zh_name(a["en"], "ascendancy")
    for g in data.get("guides") or []:
        g["skills"] = title_skills(g["title"])
        g["meta_labels"] = [META_LABELS.get(m, m) for m in g["metas"]]
    return data


# ---------------------------------------------------------------------------------- fetch


def _get(url: str, *, accept: str = "text/html,application/xhtml+xml,*/*") -> httpx.Response:
    with httpx.Client(
        timeout=30, follow_redirects=True, headers={"User-Agent": UA, "Accept": accept}
    ) as c:
        r = c.get(url)
        r.raise_for_status()
        return r


class BuildPicker:
    def __init__(self) -> None:
        self._store = _Store(app_dir() / "build_picker_cache.json")

    def load(self, *, refresh: bool = False) -> dict[str, Any]:
        cache = self._store.read({}) or {}
        now = time.time()
        errors: list[str] = []
        mx = cache.get("maxroll")
        if refresh or not mx or now - float(mx.get("fetched_at", 0)) > CACHE_SECONDS:
            try:
                mx = parse_maxroll_index(_get(MAXROLL_INDEX).text)
                mx["fetched_at"] = now
                cache["maxroll"] = mx
            except Exception as exc:  # noqa: BLE001
                errors.append(f"Maxroll 攻略清單讀取失敗：{exc}")
        tl = cache.get("tierlist")
        if refresh or not tl or now - float(tl.get("fetched_at", 0)) > CACHE_SECONDS:
            try:
                tl = parse_maxroll_tierlist(_get(MAXROLL_TIERLIST).text)
                tl["fetched_at"] = now
                cache["tierlist"] = tl
            except Exception as exc:  # noqa: BLE001 - the list still works without tiers
                errors.append(f"Maxroll 開荒強度榜讀取失敗：{exc}")
        dc = cache.get("devilcat")
        if refresh or not dc or now - float(dc.get("fetched_at", 0)) > CACHE_SECONDS:
            try:
                dc = {
                    "builds": parse_devilcat_builds(_get(DEVILCAT_BUILDS).text),
                    "fetched_at": now,
                }
                cache["devilcat"] = dc
            except Exception as exc:  # noqa: BLE001
                errors.append(f"惡魔貓流亡者典籍讀取失敗：{exc}")
        nl = cache.get("ninja")
        if refresh or not nl or now - float(nl.get("fetched_at", 0)) > NINJA_CACHE_SECONDS:
            try:
                nl = pick_ninja_league(_get(NINJA_INDEX, accept="application/json").json())
                nl["fetched_at"] = now
                cache["ninja"] = nl
            except Exception as exc:  # noqa: BLE001
                errors.append(f"poe.ninja 聯盟讀取失敗：{exc}")
        if not errors or mx or nl or tl or dc:
            self._store.write(cache)
        data = localize(
            {
                "classes": json.loads(json.dumps((mx or {}).get("classes") or [])),
                "guides": json.loads(json.dumps((mx or {}).get("guides") or [])),
            }
        )
        tiers = (tl or {}).get("tiers") or {}
        for g in data["guides"]:
            t = tiers.get(_norm_url(g.get("url", "")))
            if t:
                g["tier"] = t
        data["devilcat"] = list((dc or {}).get("builds") or [])
        data["tierlist"] = {k: v for k, v in (tl or {}).items() if k not in ("tiers", "fetched_at")}
        data["ninja_league"] = {k: v for k, v in (nl or {}).items() if k != "fetched_at"} or {
            "name": "Standard",
            "url": "standard",
        }
        data["fetched_at"] = (mx or {}).get("fetched_at", 0)
        data["errors"] = errors
        return data


def _min_level(obj: Any) -> int:
    try:
        return int(((obj or {}).get("buildMetadata") or {}).get("minLevel") or 0)
    except (TypeError, ValueError):
        return 0


def _pick_by_level(options: list[dict[str, Any]], level: int, pos: float) -> dict[str, Any]:
    """The skill step / gear set that goes with a tree stage: the last one whose minLevel is
    at or below the stage's level; without levels, the one at the same relative position."""
    if level and any(_min_level(o) for o in options):
        fit = [o for o in options if _min_level(o) <= level]
        return fit[-1] if fit else options[0]
    return options[min(len(options) - 1, round(pos * (len(options) - 1)))]


def planner_stages(obj: dict[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    """Split a Maxroll planner profile payload into single-stage payloads, in order.

    Within a profile, every level where the tree *or* the skill setup changes starts a stage
    (a campaign with one tree but nine skill steps gives nine stages); each stage takes the
    tree / skill step / gear set in effect at that level. Without levels, one stage per tree
    variant. Each payload keeps one profile with exactly one of each, so the importer can't
    pick another. Returns [(name, min_level, payload)]."""
    data = obj.get("data")
    as_text = isinstance(data, str)
    if as_text:
        data = json.loads(data)
    if not isinstance(data, dict):
        return []
    profiles = [p for p in data.get("profiles") or [] if isinstance(p, dict)]
    out: list[tuple[str, int, dict[str, Any]]] = []
    for p in profiles:
        pv = [v for v in ((p.get("passives") or {}).get("variants") or []) if isinstance(v, dict)]
        steps = [
            v
            for v in ((p.get("skills") or {}).get("steps") or [])
            if isinstance(v, dict) and v.get("skills")
        ]
        eq = [
            v
            for v in ((p.get("equipment") or {}).get("variants") or [])
            if isinstance(v, dict) and v.get("items")
        ]
        if not pv:
            continue
        base_lvl = _min_level(p)
        levels = sorted({max(_min_level(o), base_lvl) for o in pv + steps if _min_level(o)})
        # (level, label, tree, step) per stage
        plan: list[tuple[int, str, dict[str, Any], dict[str, Any] | None]] = []
        if len(levels) > 1:
            for lvl in levels:
                tree = _pick_by_level(pv, lvl, 0)
                step = _pick_by_level(steps, lvl, 0) if steps else None
                starts_tree = _min_level(tree) == lvl
                label = str((tree if starts_tree or step is None else step).get("name") or "")
                if re.fullmatch(r"(?i)variant \d+", label) and step is not None:
                    label = str(step.get("name") or label)
                plan.append((lvl, label, tree, step))
        else:
            for k, tree in enumerate(pv):
                pos = k / max(1, len(pv) - 1)
                lvl = _min_level(tree) or (base_lvl if k == 0 else 0)
                step = _pick_by_level(steps, lvl, pos) if steps else None
                plan.append((lvl, str(tree.get("name") or ""), tree, step))
        pname = str(p.get("name") or "")
        for k, (lvl, label, tree, step) in enumerate(plan):
            one = dict(p)
            one["passives"] = {**(p.get("passives") or {}), "variants": [tree]}
            if step is not None:
                one["skills"] = {**(p.get("skills") or {}), "steps": [step]}
            if eq:
                pos = k / max(1, len(plan) - 1)
                one["equipment"] = {
                    **(p.get("equipment") or {}),
                    "variants": [_pick_by_level(eq, lvl, pos)],
                }
            for key in ("activePassiveVariant", "activeSkillStep", "activeEquipmentVariant"):
                one.pop(key, None)
            if re.fullmatch(r"(?i)variant \d+", label):
                label = ""
            if (
                pname
                and label
                and label.lower() != pname.lower()
                and (len(profiles) > 1 or len(plan) > 1)
            ):
                name = f"{pname}・{label}" if len(profiles) > 1 else label
            else:
                name = label or pname or f"階段 {len(out) + 1}"
            new_data = {**data, "profiles": [one]}
            payload = {**obj, "data": json.dumps(new_data) if as_text else new_data}
            out.append((name, lvl or (base_lvl if k == 0 else 0), payload))
    return out


def maxroll_stage_xml(planner_id: str) -> tuple[str, list[str]]:
    """Every stage of a Maxroll planner as one PoB2 XML (a tree + skill set per stage, with
    the level each stage starts at). Returns (xml, stage names)."""
    from poe2brain.buyer.guide import merge_stage_xmls, parse_build
    from poe2brain.pob.guide_importers import parse_maxroll_planner_payload

    url = f"{MAXROLL_PROFILE_API}/{planner_id}"
    text = _get(url, accept="application/json, */*").text
    try:
        stages = planner_stages(json.loads(text))
    except (ValueError, TypeError, AttributeError):
        stages = []
    if len(stages) <= 1:
        xml = parse_maxroll_planner_payload(text, url=url, planner_id=planner_id)[0]
        return xml, [s[0] for s in stages]
    kept: list[tuple[str, str]] = []
    levels: list[int] = []
    seen: set[tuple[frozenset[int], frozenset[str]]] = set()
    for name, lvl, payload in stages:
        try:
            xml = parse_maxroll_planner_payload(
                json.dumps(payload), url=url, planner_id=planner_id
            )[0]
        except Exception:  # noqa: BLE001 - one odd stage shouldn't sink the guide
            continue
        b = parse_build(xml)
        nodes = frozenset(b["specs"][0]["nodes"]) if b["specs"] else frozenset()
        gems = frozenset(
            g["name"] for ss in b["skill_sets"][:1] for grp in ss["groups"] for g in grp["gems"]
        )
        if not nodes or (nodes, gems) in seen:
            continue
        seen.add((nodes, gems))
        kept.append((name, xml))
        levels.append(lvl)
    if not kept:
        xml = parse_maxroll_planner_payload(text, url=url, planner_id=planner_id)[0]
        return xml, []
    if len(kept) == 1:
        return kept[0][1], [kept[0][0]]
    # Stages in level order (profiles normally already are).
    order = (
        sorted(range(len(kept)), key=lambda i: (levels[i] or 0, i))
        if all(levels[1:])
        else list(range(len(kept)))
    )
    kept = [kept[i] for i in order]
    levels = [levels[i] for i in order]
    if not (
        levels[-1] > levels[0] and all(b >= a for a, b in zip(levels, levels[1:], strict=False))
    ):
        levels = [0] * len(levels)  # the guide's levels say nothing (e.g. all 1)
    return merge_stage_xmls(kept, levels), [n for n, _ in kept]
