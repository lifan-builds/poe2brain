# SPDX-License-Identifier: GPL-3.0-only
"""Pull the PoE2 campaign route from exile-appraiser (MIT) into the dashboard's data.

    uv run python scripts/sync_campaign_route.py [--ref main|v0.6.3|<sha>] [--dry-run]

Writes src/poe2brain/buyer/data/campaign/{guide.json,LICENSE.exile-appraiser,SOURCE.json}
and prints what changed (steps per act, warnings, marks) so it can be reviewed before commit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REPO = "Hsiung-Shao/exile-appraiser"
SRC_PATH = "data/poe2/campaign/guide.json"
OUT = Path(__file__).resolve().parents[1] / "src/poe2brain/buyer/data/campaign"


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "poe2-dashboard-sync"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _summary(g: dict) -> dict:
    out = {"acts": {}, "warn": 0, "passive": 0, "spirit": 0, "gem": 0, "areas": len(g["areas"])}
    for a in g["acts"]:
        out["acts"][a["act"]] = len(a["steps"])
        for s in a["steps"]:
            out["warn"] += bool(s.get("warn"))
            for p in s.get("p", []):
                out[p["k"]] = out.get(p["k"], 0) + 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sha = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{a.ref}"))["sha"]
    raw = _get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{SRC_PATH}")
    lic = _get(f"https://raw.githubusercontent.com/{REPO}/{sha}/LICENSE")
    new = json.loads(raw)
    if new.get("game") != "poe2" or not new.get("acts"):
        print("不是 PoE2 路線資料，停止", file=sys.stderr)
        return 1
    if b"MIT License" not in lic:
        print("授權不是 MIT 了，停止（要重新評估能不能引用）", file=sys.stderr)
        return 1
    try:
        old = json.loads((OUT / "guide.json").read_text(encoding="utf-8"))
    except OSError:
        old = {"acts": [], "areas": {}}
    so, sn = _summary(old), _summary(new)
    print(f"{REPO}@{a.ref} = {sha[:10]}")
    for k in ("areas", "warn", "passive", "spirit", "gem"):
        print(f"  {k}: {so.get(k, 0)} -> {sn.get(k, 0)}")
    for act in sorted(set(so["acts"]) | set(sn["acts"])):
        print(f"  act {act}: {so['acts'].get(act, 0)} -> {sn['acts'].get(act, 0)} 步")
    if a.dry_run:
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "guide.json").write_bytes(raw)
    (OUT / "LICENSE.exile-appraiser").write_bytes(lic)
    src = {
        "repo": REPO,
        "path": SRC_PATH,
        "ref": a.ref,
        "commit": sha,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "license": "MIT",
    }
    (OUT / "SOURCE.json").write_text(json.dumps(src, indent=2) + "\n", encoding="utf-8")
    print("已更新；看過差異再 commit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
