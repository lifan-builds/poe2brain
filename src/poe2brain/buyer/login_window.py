# SPDX-License-Identifier: GPL-3.0-only
"""Small login window for the trade site, run as its own process by the dashboard.

It shows the official login page in an embedded Edge (WebView2) window. Once the
player has logged in, it reads the site's POESESSID cookie from that window and
writes one JSON line to stdout for the dashboard, then closes. The window keeps its
own browser profile under the dashboard's data folder, so the next time a login has
expired the site usually just needs one click.

    python -m poe2brain.buyer.login_window https://pathofexile.tw
"""

from __future__ import annotations

import json
import sys
import threading
import time

LOGIN_PATH = "/login"
TIMEOUT_S = 600


def _poesessid(window) -> str | None:
    try:
        cookies = window.get_cookies() or []
    except Exception:  # noqa: BLE001 - window closing
        return None
    for c in cookies:
        # pywebview gives http.cookies.SimpleCookie objects
        for name, morsel in getattr(c, "items", lambda: [])():
            if name == "POESESSID" and morsel.value:
                return morsel.value
    return None


def _logged_in_page(url: str | None) -> bool:
    return bool(url) and "/login" not in url and "/oauth" not in url


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    site = (argv[0] if argv else "https://pathofexile.tw").rstrip("/")
    try:
        import webview
    except ImportError:
        print(
            json.dumps({"error": "缺少 pywebview，請在 poe2brain 資料夾執行 uv sync --extra buyer"})
        )
        return 2

    from poe2brain.buyer.settings import app_dir

    result: dict[str, str] = {}
    window = webview.create_window(
        "登入交易站（登入後會自動關閉）", site + LOGIN_PATH, width=520, height=760
    )

    def watch() -> None:
        start = time.monotonic()
        while time.monotonic() - start < TIMEOUT_S:
            time.sleep(1.0)
            try:
                url = window.get_current_url()
            except Exception:  # noqa: BLE001
                return  # window closed by the player
            sid = _poesessid(window)
            # The site sets POESESSID even for guests; only take it once the page has
            # moved off the login form (it redirects after a successful login). The
            # dashboard then checks the session with the site before using it.
            if sid and _logged_in_page(url):
                result["poesessid"] = sid
                time.sleep(0.5)
                window.destroy()
                return
        result["error"] = "等太久沒有登入，視窗已關閉"
        window.destroy()

    threading.Thread(target=watch, daemon=True).start()
    profile = app_dir() / "login-webview"
    profile.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(profile))
    if "poesessid" not in result and "error" not in result:
        result["error"] = "登入視窗被關閉"
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0 if "poesessid" in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
