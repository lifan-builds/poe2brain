"""Probe build-listing sources (poe.ninja / Mobalytics / Maxroll) and print their shape.

Dev helper for the dashboard's build picker: run on a machine that can reach the sites.
Raw bodies go to .buyer-debug/probe/ so the parsers can be checked against real pages.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from poe2brain.http import Poe2HttpClient

OUT = Path(".buyer-debug/probe")
URLS = {
    "ninja_index": "https://poe.ninja/poe2/api/data/build-index-state",
    "moba_monk": "https://mobalytics.gg/poe-2/monk-builds",
    "moba_all": "https://mobalytics.gg/poe-2/builds",
    "maxroll_index": "https://maxroll.gg/poe2/build-guides",
    "maxroll_monk": "https://maxroll.gg/poe2/build-guides?filter[classes][taxonomy]=taxonomies.classes&filter[classes][value]=monk",
}


def shape(obj: Any, depth: int = 0, max_depth: int = 3) -> Any:
    if depth >= max_depth:
        return type(obj).__name__
    if isinstance(obj, dict):
        return {k: shape(v, depth + 1, max_depth) for k, v in list(obj.items())[:25]}
    if isinstance(obj, list):
        return [shape(obj[0], depth + 1, max_depth), f"...len={len(obj)}"] if obj else []
    if isinstance(obj, str):
        return obj[:80]
    return obj


def scripts_summary(html: str) -> list[str]:
    out = []
    for m in re.finditer(r"<script([^>]*)>(.*?)</script>", html, re.S):
        attrs, body = m.group(1), m.group(2)
        if len(body) < 2000:
            continue
        head = re.sub(r"\s+", " ", body[:160])
        out.append(f"attrs={attrs.strip()[:80]!r} len={len(body)} head={head!r}")
    return out[:15]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cli = Poe2HttpClient(timeout=30)
    for key, url in URLS.items():
        print(f"\n===== {key}: {url}")
        try:
            resp = cli.get_response(url, browser_url=url)
        except Exception as exc:  # noqa: BLE001
            print("ERROR", type(exc).__name__, str(exc)[:300])
            continue
        body = resp.text
        print(
            "status", resp.status_code, "len", len(body), "ctype", resp.headers.get("content-type")
        )
        (OUT / f"{key}.txt").write_text(body, encoding="utf-8")
        if body.lstrip().startswith(("{", "[")):
            try:
                print(json.dumps(shape(json.loads(body), max_depth=4), ensure_ascii=False)[:2500])
            except ValueError:
                pass
            continue
        for s in scripts_summary(body):
            print("  script", s)
        links = sorted(
            set(re.findall(r'href="(/poe-?2/(?:builds|build-guides|profile)/[^"#?]+)"', body))
        )
        print("  build links", len(links), links[:12])
        for marker in (
            "__NEXT_DATA__",
            "__APOLLO_STATE__",
            "__PRELOADED_STATE__",
            "__remixContext",
            "__NUXT__",
            "graphql",
            "wp-json",
            "api/",
        ):
            print(f"  {marker}: {body.count(marker)}")
        idx = body.find("Updated")
        if idx >= 0:
            print("  near 'Updated':", re.sub(r"\s+", " ", body[max(0, idx - 400) : idx + 200]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
