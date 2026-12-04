# SPDX-License-Identifier: GPL-3.0-only
"""One-off check: can the Taiwan site give us a whole character (gear + passive tree)?

Uses the POESESSID the dashboard already stores locally (never printed or saved),
asks pathofexile.tw for your own character list, gear and passives, saves the JSON to
.buyer-debug/tw_*.json and prints only URLs, status codes and the shape of the data.

    uv run python scripts/tw_character_probe.py
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from poe2brain.buyer import settings as st

SITE = "https://pathofexile.tw"
OUT = Path.cwd() / ".buyer-debug"


def main() -> None:
    sid = st.get_poesessid()
    if not sid:
        print("POESESSID 沒有設定：先在儀表板「設定」填入台服的 POESESSID")
        return
    OUT.mkdir(exist_ok=True)
    headers = {
        "Cookie": f"POESESSID={sid}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": f"{SITE}/",
        "X-Requested-With": "XMLHttpRequest",
    }
    client = httpx.Client(headers=headers, timeout=20, follow_redirects=True)

    def get(path: str):
        time.sleep(2)
        r = client.get(SITE + path)
        ctype = r.headers.get("content-type", "")
        print(f"{r.status_code} {ctype[:30]:30} {len(r.content):>8}  {path}")
        if r.status_code == 200 and "json" in ctype:
            return r.json()
        if r.status_code != 200:
            print("    ", r.text[:150].replace("\n", " "))
        return None

    def first(step: str, paths: list[str]):
        for p in paths:
            data = get(p)
            if data:  # [] / {} means "nothing for this variant", keep trying
                (OUT / f"tw_{step}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
                )
                return data
            if data is not None:
                print("     (空的)", json.dumps(data)[:80])
        return None

    account = ""
    page = client.get(SITE + "/my-account")
    for marker in ("/account/view-profile/", "view-profile/"):
        i = page.text.find(marker)
        if i >= 0:
            account = page.text[i + len(marker) :].split('"')[0].split("/")[0]
            break
    print("account:", account or "(not found)")
    # TW account names show as "name-1234" in URLs but are "name#1234" on the API.
    acct_names = []
    if account:
        acct_names.append(account)
        if "-" in account:
            head, _, tail = account.rpartition("-")
            if tail.isdigit():
                acct_names.append(f"{head}#{tail}")
    acct = f"&accountName={quote(acct_names[-1])}" if acct_names else ""

    variants = ["/character-window/get-characters?realm=poe2"]
    for a in acct_names:
        q = quote(a)
        variants += [
            f"/character-window/get-characters?accountName={q}&realm=poe2",
            f"/character-window/get-characters?accountName={q}",
            f"/character-window/get-characters?accountName={q}&realm=pc",
        ]
    variants += [
        "/character-window/get-characters",
        "/character-window/get-characters?realm=pc",
        "/api/character/poe2",
        "/api/characters/poe2",
    ]
    chars = first("characters", variants)
    lst = (chars if isinstance(chars, list) else (chars or {}).get("characters", [])) or []
    for c in lst:
        print("  ", c.get("name"), c.get("class"), c.get("level"), c.get("league"))
    if lst:
        top = max(lst, key=lambda c: c.get("level") or 0)["name"]
    else:
        from poe2brain.buyer.client_log import detect

        top = detect(st.load_settings().client_log).get("character") or ""
        print("讀不到角色清單，改用遊戲紀錄裡的角色名：", top or "(沒有)")
        if not top:
            return
    name = quote(top)
    items = first(
        "items",
        [
            f"/character-window/get-items?character={name}&realm=poe2{acct}",
            f"/character-window/get-items?character={name}{acct}",
            f"/character-window/get-items?character={name}&realm=pc{acct}",
            f"/api/character/poe2/{name}",
        ],
    )
    if items:
        its = items.get("items") or (items.get("character") or {}).get("equipment") or []
        print("items keys:", list(items)[:10], "count:", len(its))
        print("  inventoryId:", sorted({str(i.get("inventoryId")) for i in its}))
    passives = first(
        "passives",
        [
            f"/character-window/get-passive-skills?character={name}&realm=poe2{acct}",
            f"/character-window/get-passive-skills?character={name}{acct}",
            f"/character-window/get-passive-skills?character={name}&realm=pc{acct}",
        ],
    )
    if passives:
        print("passives keys:", list(passives)[:10], "hashes:", len(passives.get("hashes") or []))
    print("JSON 存在", OUT)


if __name__ == "__main__":
    main()
