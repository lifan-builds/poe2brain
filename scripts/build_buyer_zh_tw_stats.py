# SPDX-License-Identifier: GPL-3.0-only
"""Regenerate buyer/data/zh_tw_stat_map.json from an Exiled-Exchange-2 checkout.

zh-TW (cmn-Hant) mod template (spaces stripped) -> English template, keyed by the
same stat ref/id in EE2's renderer/public/data/{cmn-Hant,en}/stats.ndjson.
EE2 is MIT licensed (Copyright (c) 2020 Alexander Drozdov, Kvan7 and contributors).

Usage: python -I scripts/build_buyer_zh_tw_stats.py <path-to-Exiled-Exchange-2>
"""

import json
import sys
from pathlib import Path


def load(p: Path) -> dict:
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            o = json.loads(line)
            out[(o["ref"], o.get("id"))] = o
    return out


def main() -> None:
    root = Path(sys.argv[1]) / "renderer" / "public" / "data"
    zh, en = load(root / "cmn-Hant" / "stats.ndjson"), load(root / "en" / "stats.ndjson")
    out: dict[str, str] = {}
    for key, z in zh.items():
        e = en.get(key)
        if not e:
            continue
        for zm, em in zip(z["matchers"], e["matchers"], strict=False):
            if zm.get("negate") != em.get("negate"):
                continue
            out.setdefault(zm["string"].replace(" ", "").strip(), em["string"])
    dest = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "poe2brain"
        / "buyer"
        / "data"
        / "zh_tw_stat_map.json"
    )
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {len(out)} templates to {dest}")
    names: dict[str, str] = {}
    for line in (root / "cmn-Hant" / "items.ndjson").read_text(encoding="utf-8").splitlines():
        if line.strip():
            o = json.loads(line)
            if o.get("name") and o.get("refName") and o["name"] != o["refName"]:
                names.setdefault(o["name"], o["refName"])
    (dest.parent / "zh_tw_item_names.json").write_text(
        json.dumps(names, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    print(f"wrote {len(names)} item names")


if __name__ == "__main__":
    main()
