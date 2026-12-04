# SPDX-License-Identifier: GPL-3.0-only
"""Read a Taiwan-server character as a PoB2 code from poe2db.tw.

poe2db's "角色匯入PoB" logs in with the Taiwan site's official OAuth and keeps each
character's build on a public page (``/tw/poe_build?name=...``). We fetch that page
once per click and pull the PoB2 code out of it. If the page has no code (the
character was never imported there, or the code is only filled in by script), the
dashboard opens ``poe2db_window`` so the player can log in there once.
"""

from __future__ import annotations

import base64
import re
import zlib
from typing import Any
from urllib.parse import quote, urljoin

import httpx

BASE = "https://poe2db.tw"
ACCOUNT_URL = f"{BASE}/tw/account"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# A PoB2 code is zlib data in url-safe base64, so it starts with "eN" and is long.
_CODE = re.compile(r"(?<![A-Za-z0-9_\-+/])eN[A-Za-z0-9_\-+/=]{200,}")
_ANY_B64 = re.compile(r"[A-Za-z0-9_\-+/]{200,}={0,2}")
_XML = re.compile(r"<PathOfBuilding2?\b.*?</PathOfBuilding2?>", re.S)
_WHEN = re.compile(r"20\d\d-\d\d-\d\d \d\d:\d\d(?::\d\d)?")
_HREF = re.compile(r"""href=["']([^"']+)["']""", re.I)


def build_url(name_or_url: str) -> str:
    s = name_or_url.strip()
    if s.startswith(("http://", "https://")):
        return s
    return f"{BASE}/tw/poe_build?name={quote(s)}"


def is_poe2db(source: str) -> bool:
    return "poe2db.tw" in source and "poe_build" in source


def decode(code: str) -> str | None:
    """PoB2 build XML inside a share code, or None if it isn't one."""
    c = code.strip().replace("+", "-").replace("/", "_")
    c = c.rstrip("=")
    try:
        raw = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4))
        xml = zlib.decompress(raw).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    return xml if "<PathOfBuilding" in xml[:500] else None


def best_code(candidates: list[str]) -> str | None:
    """The first candidate (longest first) that really decodes to a PoB2 build."""
    for c in sorted(set(candidates), key=len, reverse=True):
        if decode(c):
            return c
    return None


def xml_to_code(xml: str) -> str:
    return base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"), 9)).decode("ascii")


def extract(html: str) -> dict[str, Any]:
    """Find the PoB2 code (or build XML) and the 'updated' time in a poe_build page."""
    import html as htmlmod

    text = htmlmod.unescape(html)
    out: dict[str, Any] = {}
    if m := _WHEN.search(text):
        out["updated"] = m.group(0)
    code = best_code(_CODE.findall(text)) or best_code(_ANY_B64.findall(text))
    if code:
        out["code"] = code
        return out
    if m := _XML.search(text):
        out["code"] = xml_to_code(m.group(0))
        return out
    links = [h for h in _HREF.findall(html) if ".build" in h or "download" in h.lower()]
    if links:
        out["download"] = links[0]
    return out


async def fetch_code(name_or_url: str, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Return {"code", "url", "updated"?} or {"url", "error"}."""
    url = build_url(name_or_url)
    own = client is None
    client = client or httpx.AsyncClient(
        headers={"User-Agent": UA}, timeout=20, follow_redirects=True
    )
    try:
        r = await client.get(url)
        if r.status_code != 200:
            return {"url": url, "error": f"poe2db 回應 {r.status_code}"}
        got = extract(r.text)
        if not got.get("code") and got.get("download"):
            d = await client.get(urljoin(url, got["download"]))
            if d.status_code == 200:
                body = d.text.strip()
                if body.startswith("<"):
                    got["code"] = xml_to_code(body)
                elif decode(body):
                    got["code"] = body
        if not got.get("code"):
            return {"url": url, "error": "poe2db 頁面上沒有找到 PoB2 碼"}
        return {"url": url, **{k: got[k] for k in ("code", "updated") if k in got}}
    finally:
        if own:
            await client.aclose()


# Run in the page by the poe2db window: look everywhere a copy button might keep it.
FIND_JS = r"""
(() => {
  const re = /[A-Za-z0-9_\-+\/]{200,}={0,2}/g;
  const out = new Set();
  const add = s => { for (const m of (s || '').match(re) || []) out.add(m); };
  for (const el of document.querySelectorAll('textarea,input')) add(el.value);
  for (const el of document.querySelectorAll('*')) for (const a of el.attributes) add(a.value);
  add(document.documentElement.innerHTML);
  return [...out].slice(0, 200);
})()
"""
