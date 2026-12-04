# SPDX-License-Identifier: GPL-3.0-only
"""Window that opens poe2db's character page and hands its PoB2 code to the dashboard.

Used when the page can't be read directly: the character hasn't been imported on
poe2db yet (the player logs in there with the Taiwan account once), or the code is
only put on the page by script. Prints one JSON line and closes itself.

    python -m poe2brain.buyer.poe2db_window <character name>
"""

from __future__ import annotations

import json
import sys
import threading
import time

from poe2brain.buyer.poe2db import ACCOUNT_URL, FIND_JS, best_code, build_url

TIMEOUT_S = 600


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    name = argv[0] if argv else ""
    try:
        import webview
    except ImportError:
        print(
            json.dumps({"error": "缺少 pywebview，請在 poe2brain 資料夾執行 uv sync --extra buyer"})
        )
        return 2

    from poe2brain.buyer.settings import app_dir

    result: dict[str, str] = {}
    start_url = build_url(name) if name else ACCOUNT_URL
    window = webview.create_window(
        "讀取台服角色（找到 PoB2 碼後會自動關閉）", start_url, width=1000, height=800
    )

    def watch() -> None:
        start = time.monotonic()
        while time.monotonic() - start < TIMEOUT_S:
            time.sleep(1.5)
            try:
                url = window.get_current_url() or ""
                found = window.evaluate_js(FIND_JS) if "poe_build" in url else None
                code = best_code(list(found or []))
            except Exception:  # noqa: BLE001 - window closed by the player
                return
            if code:
                result["code"] = code
                result["url"] = url
                time.sleep(0.3)
                window.destroy()
                return
        result["error"] = "等太久沒有找到 PoB2 碼，視窗已關閉"
        window.destroy()

    threading.Thread(target=watch, daemon=True).start()
    profile = app_dir() / "poe2db-webview"
    profile.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(profile))
    if "code" not in result and "error" not in result:
        result["error"] = "視窗被關閉，沒有讀到角色"
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0 if "code" in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
