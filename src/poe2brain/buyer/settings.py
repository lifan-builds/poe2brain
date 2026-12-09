# SPDX-License-Identifier: GPL-3.0-only
"""Local settings and secret storage for the trade buyer dashboard.

Everything lives on this machine only:
- settings.json / wishlist.json under %APPDATA%\\poe2brain-buyer (or ~/.config/poe2brain-buyer).
- POESESSID goes to the OS keyring (Windows Credential Manager) when `keyring` is
  installed, otherwise to a separate `secret.json` in the same folder. It is never
  logged, never returned by the HTTP API, and only ever sent to www.pathofexile.com.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from poe2brain.trade.servers import TRADE_SERVERS, shared_settings_dir, write_mirror

APP_DIR_NAME = "poe2brain-buyer"
KEYRING_SERVICE = "poe2brain-buyer"
KEYRING_USER = "POESESSID"

# "browser": open the official trade page for the listing, you click Travel there.
# "direct": the dashboard sends the site's own travel request with your POESESSID.
TRAVEL_MODES = ("browser", "direct")
SERVERS = tuple(TRADE_SERVERS)


def app_dir() -> Path:
    # Same folder the CLI/MCP read the shared intl/tw trade-server choice from.
    return shared_settings_dir()


@dataclass
class BuyerSettings:
    # "intl" = www.pathofexile.com, "tw" = 台服 pathofexile.tw (separate accounts/POESESSID).
    server: str = "intl"
    league: str = "Standard"
    realm: str = "poe2"
    # Keyboard hotkey that copies the hovered item (pynput GlobalHotKeys syntax).
    # Default avoids WASD (any letter key also reaches the game and moves the character).
    hotkey: str = "<f2>"
    sweep_hotkey: str = "<f3>"  # read all equipped items at once
    auto_gear: bool = False  # hotkey-read gear goes straight into its slot
    auto_update: bool = True  # pull new versions of the branch and restart by itself
    # Mouse trigger: "none", "x1"/"x2" (mouse side buttons), or "alt_left" (Alt + left click).
    mouse_trigger: str = "none"
    # Also trigger on Alt + left click (the click still reaches the game).
    alt_click: bool = False
    # Keys sent to the game to copy the item. Ctrl+Alt+C = advanced text with tiers.
    copy_keys: str = "ctrl+alt+c"
    # Only react while this window title is focused.
    # "|"-separated; any match counts (international and Taiwan client titles).
    game_window_title: str = "Path of Exile 2|流亡黯道 2|流亡黯道2"
    restore_clipboard: bool = True
    travel_mode: str = "direct"
    travel_default_v: int = 2  # bumped when the default travel mode changes
    # Default min roll as a share of the current value when a mod row is ticked.
    roll_tolerance: float = 0.9
    # Live search caps (community-observed site limits: ~20 concurrent).
    live_max_concurrent: int = 20
    # Polite User-Agent sent to GGG. Put your own contact here if you like.
    user_agent: str = "poe2brain-buyer/0.1 (personal dashboard)"
    # Weights for "how much better than my item" (key -> weight). Empty = defaults.
    weights: dict = field(default_factory=dict)
    # Character sheet now (current totals with your gear on), e.g. {"fire": 68, "cold": 80,
    # "lightning": 75, "chaos": -10, "cap_fire": 75, ...}. Missing = not used.
    character: dict = field(default_factory=dict)
    res_cap: int = 75
    # Exalted per Divine for sorting by price; 0 = try the economy feed.
    divine_in_exalted: float = 0.0
    host: str = "127.0.0.1"
    port: int = 8780  # 8765 is commonly taken by other local dev servers
    notify_sound: bool = True
    # After a level-up in the log, re-read the Taiwan character from poe2db (PoB2 stays current).
    auto_char_refresh: bool = True
    client_log: str = ""  # game logs\Client.txt; empty = look in the usual install folders
    # Close the dashboard (server) this many minutes after the last page closed; 0 = never.
    close_after_page_minutes: int = 3

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _Store:
    path: Path
    lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self, default: Any) -> Any:
        with self.lock:
            if not self.path.exists():
                return default
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return default

    def write(self, data: Any) -> None:
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)


def load_settings() -> BuyerSettings:
    raw = _Store(app_dir() / "settings.json").read({})
    s = BuyerSettings()
    for k, v in (raw or {}).items():
        if hasattr(s, k):
            setattr(s, k, v)
    if s.travel_mode not in TRAVEL_MODES:
        s.travel_mode = "direct"
    if s.server not in SERVERS:
        s.server = "intl"
    if int((raw or {}).get("travel_default_v") or 1) < 2:  # user asked for in-game travel
        s.travel_mode = "direct"
        s.travel_default_v = 2
    if s.hotkey == "<ctrl>+d":  # old default moved the character (D = walk right)
        s.hotkey = "<f2>"
    if s.alt_click and s.mouse_trigger == "none":
        s.mouse_trigger = "alt_left"
    write_mirror(s.server, s.league, s.divine_in_exalted)
    return s


def save_settings(s: BuyerSettings) -> None:
    _Store(app_dir() / "settings.json").write(s.public())
    # CLI/MCP read server/league/rate from here too
    write_mirror(s.server, s.league, s.divine_in_exalted)


def update_settings(s: BuyerSettings, patch: dict[str, Any]) -> BuyerSettings:
    for k, v in patch.items():
        if k in ("host",):  # never let the web UI rebind the server off localhost
            continue
        if hasattr(s, k):
            cur = getattr(s, k)
            if isinstance(cur, dict):
                v = {str(a): float(b) for a, b in dict(v).items()}
            elif isinstance(cur, bool):
                v = bool(v)
            elif isinstance(cur, int):
                v = int(v)
            elif isinstance(cur, float):
                v = float(v)
            else:
                v = str(v)
            setattr(s, k, v)
    if s.travel_mode not in TRAVEL_MODES:
        s.travel_mode = "direct"
    if s.server not in SERVERS:
        s.server = "intl"
    save_settings(s)
    return s


# --- POESESSID -------------------------------------------------------------


def _keyring():
    try:
        import keyring  # type: ignore[import-not-found]

        return keyring
    except Exception:  # noqa: BLE001
        return None


def get_poesessid() -> str | None:
    env = os.environ.get("POE2BUYER_POESESSID")
    if env:
        return env.strip() or None
    kr = _keyring()
    if kr is not None:
        try:
            val = kr.get_password(KEYRING_SERVICE, KEYRING_USER)
            if val:
                return val
        except Exception:  # noqa: BLE001
            pass
    data = _Store(app_dir() / "secret.json").read({})
    val = (data or {}).get("poesessid")
    return str(val) if val else None


def set_poesessid(value: str | None) -> str:
    """Store (or clear with None/empty). Returns where it was stored."""
    value = (value or "").strip()
    secret = app_dir() / "secret.json"
    kr = _keyring()
    if kr is not None:
        try:
            if value:
                kr.set_password(KEYRING_SERVICE, KEYRING_USER, value)
            else:
                try:
                    kr.delete_password(KEYRING_SERVICE, KEYRING_USER)
                except Exception:  # noqa: BLE001
                    pass
            if secret.exists():
                secret.unlink()
            return "keyring"
        except Exception:  # noqa: BLE001
            pass
    if value:
        _Store(secret).write({"poesessid": value})
        try:
            os.chmod(secret, 0o600)
        except OSError:
            pass
    elif secret.exists():
        secret.unlink()
    return "file"


def mask(value: str | None) -> str | None:
    if not value:
        return None
    return f"{value[:4]}…{value[-2:]}" if len(value) > 8 else "set"
