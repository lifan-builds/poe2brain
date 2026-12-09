# SPDX-License-Identifier: GPL-3.0-only
"""Where the campaign route data comes from, and updating it without a new release.

The dashboard ships exile-appraiser's ``guide.json`` (MIT) in ``data/campaign``. When the
route changes (the 1.0 launch adds acts 5 and 6, quests move), a newer copy can be pulled
from exile-appraiser into the app folder (``%APPDATA%\\poe2brain-buyer\\campaign_data``),
checked, and used instead of the shipped one. Nothing is applied by itself: the dashboard
shows what changed and the player presses "apply".

Also the 1.0 launch date: data made for an older game version is shown as "may be stale".
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

REPO = "Hsiung-Shao/exile-appraiser"
SRC_PATH = "data/poe2/campaign/guide.json"
BUNDLED = Path(__file__).with_name("data") / "campaign"
UA = "poe2-dashboard-route-sync"

# PoE2 1.0 goes live on 2026-12-11 (Taiwan evening; the date is enough here).
LAUNCH_1_0 = dt.date(2026, 12, 11)


def _today() -> dt.date:
    # POE2BUYER_TODAY=2026-12-12 previews the after-launch look (testing only).
    fake = os.environ.get("POE2BUYER_TODAY", "")
    try:
        return dt.date.fromisoformat(fake) if fake else dt.date.today()
    except ValueError:
        return dt.date.today()


def launched(today: dt.date | None = None) -> bool:
    return (today or _today()) >= LAUNCH_1_0


def is_1x(version: str) -> bool:
    return bool(re.match(r"\s*[1-9]\d*\.", str(version or "")))


def stale_for_launch(version: str, today: dt.date | None = None) -> bool:
    """Data made for the early-access game (0.x) once 1.0 is live."""
    return launched(today) and not is_1x(version)


def user_dir() -> Path:
    from poe2brain.buyer.settings import app_dir

    return app_dir() / "campaign_data"


# ----------------------------------------------------------------------------- checks


def problems(g: Any) -> list[str]:
    """Why a guide.json can't be used (empty = fine)."""
    if not isinstance(g, dict):
        return ["不是 JSON 物件"]
    out = []
    if g.get("game") != "poe2":
        out.append("game 不是 poe2")
    if int(g.get("schema") or 0) != 1:
        out.append(f"資料格式版本 {g.get('schema')} 不認得（只認得 1）")
    acts = g.get("acts")
    if not isinstance(acts, list) or not acts:
        out.append("沒有章節")
        return out
    if not isinstance(g.get("areas"), dict):
        out.append("沒有區域表")
    for a in acts:
        if not isinstance(a, dict) or not isinstance(a.get("act"), int):
            out.append("章節格式不對")
            break
        for s in a.get("steps") or []:
            if not isinstance(s, dict) or not isinstance(s.get("area"), str) or "t" not in s:
                out.append(f"第 {a.get('act')} 章有步驟格式不對")
                break
            for m in re.finditer(r"\{(\d+)\}", str(s["t"])):
                if int(m.group(1)) >= len(s.get("p") or []):
                    out.append(f"第 {a.get('act')} 章有步驟的標記對不上")
                    break
    return out


def summary(g: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"acts": {}, "warn": 0, "passive": 0, "spirit": 0, "gem": 0}
    out["areas"] = len(g.get("areas") or {})
    for a in g.get("acts") or []:
        out["acts"][str(a["act"])] = len(a.get("steps") or [])
        for s in a.get("steps") or []:
            out["warn"] += bool(s.get("warn"))
            for p in s.get("p") or []:
                out[p.get("k", "?")] = out.get(p.get("k", "?"), 0) + 1
    return out


def game_version(g: dict[str, Any]) -> str:
    """'0.5.5.10' from source.ggpk 'PoE2 worldareas 0.5.5.10'."""
    m = re.search(r"(\d+\.\d+(?:\.\d+)*)", str((g.get("source") or {}).get("ggpk") or ""))
    return m.group(1) if m else ""


def diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    so, sn = summary(old), summary(new)
    acts = []
    for act in sorted(set(so["acts"]) | set(sn["acts"]), key=int):
        a, b = so["acts"].get(act, 0), sn["acts"].get(act, 0)
        name = (new.get("actNames") or {}).get(act) or (old.get("actNames") or {}).get(act) or {}
        acts.append(
            {"act": int(act), "name": name.get("zh") or name.get("en") or "", "old": a, "new": b}
        )
    new_areas = sorted(set(new.get("areas") or {}) - set(old.get("areas") or {}))
    return {
        "acts": acts,
        "counts": {
            k: [so.get(k, 0), sn.get(k, 0)] for k in ("areas", "warn", "passive", "spirit", "gem")
        },
        "new_areas": [
            {
                "id": a,
                "name": (
                    (new["areas"].get(a) or {}).get("zh")
                    or (new["areas"].get(a) or {}).get("en")
                    or a
                ),
            }
            for a in new_areas[:40]
        ],
        "game_version": [game_version(old), game_version(new)],
    }


# ------------------------------------------------------------------------------ load


def _read(dirpath: Path) -> tuple[dict[str, Any], dict[str, Any]] | None:
    try:
        g = json.loads((dirpath / "guide.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if problems(g):
        return None
    try:
        src = json.loads((dirpath / "SOURCE.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        src = {}
    return g, src


def load() -> tuple[dict[str, Any], dict[str, Any]]:
    """(guide, source) — the downloaded copy when there is a good one, else the shipped one.
    source["origin"] is "downloaded" or "bundled"."""
    try:
        got = _read(user_dir())
    except Exception:  # noqa: BLE001 - no app dir (tests) -> shipped data
        got = None
    if got:
        g, src = got
        return g, {**src, "origin": "downloaded"}
    g = json.loads((BUNDLED / "guide.json").read_text(encoding="utf-8"))
    try:
        src = json.loads((BUNDLED / "SOURCE.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        src = {}
    return g, {**src, "origin": "bundled"}


# ----------------------------------------------------------------------------- fetch


def _get(url: str) -> bytes:
    import httpx

    r = httpx.get(url, timeout=30, follow_redirects=True, headers={"User-Agent": UA})
    r.raise_for_status()
    return r.content


def fetch(ref: str = "main") -> dict[str, Any]:
    """Upstream route at ``ref``: {"sha", "raw", "license", "guide"} (raises on failure)."""
    sha = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{ref}"))["sha"]
    raw = _get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{SRC_PATH}")
    lic = _get(f"https://raw.githubusercontent.com/{REPO}/{sha}/LICENSE")
    return {"sha": sha, "raw": raw, "license": lic, "guide": json.loads(raw), "ref": ref}


def check(
    current: dict[str, Any], current_src: dict[str, Any], ref: str = "main"
) -> dict[str, Any]:
    """Is there a newer route upstream? Keeps the download in the app folder as "pending"
    so applying it doesn't fetch again."""
    got = fetch(ref)
    out: dict[str, Any] = {"checked_at": time.time(), "commit": got["sha"]}
    sha256 = hashlib.sha256(got["raw"]).hexdigest()
    if sha256 == current_src.get("sha256"):
        out["state"] = "same"
        return out
    bad = problems(got["guide"])
    if b"MIT License" not in got["license"]:
        bad.append("授權不是 MIT 了，要重新評估能不能引用")
    if bad:
        out.update(state="bad", problems=bad)
        return out
    pend = user_dir() / "pending"
    pend.mkdir(parents=True, exist_ok=True)
    (pend / "guide.json").write_bytes(got["raw"])
    (pend / "LICENSE.exile-appraiser").write_bytes(got["license"])
    src = {
        "repo": REPO,
        "path": SRC_PATH,
        "ref": ref,
        "commit": got["sha"],
        "sha256": sha256,
        "license": "MIT",
        "fetched_at": int(time.time()),
    }
    (pend / "SOURCE.json").write_text(json.dumps(src, indent=2) + "\n", encoding="utf-8")
    out.update(state="newer", diff=diff(current, got["guide"]))
    return out


def apply_pending() -> tuple[dict[str, Any], dict[str, Any]]:
    """Move the checked download into use. Returns the new (guide, source)."""
    pend, dst = user_dir() / "pending", user_dir()
    got = _read(pend)
    if not got:
        raise ValueError("沒有可套用的新路線（先按檢查更新）")
    for name in ("guide.json", "LICENSE.exile-appraiser", "SOURCE.json"):
        f = pend / name
        if f.is_file():
            (dst / name).write_bytes(f.read_bytes())
            f.unlink()
    return load()


def revert() -> tuple[dict[str, Any], dict[str, Any]]:
    """Back to the route that came with the dashboard."""
    for name in ("guide.json", "LICENSE.exile-appraiser", "SOURCE.json"):
        f = user_dir() / name
        if f.is_file():
            f.unlink()
    return load()
