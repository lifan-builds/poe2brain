# SPDX-License-Identifier: GPL-3.0-only
"""Which official trade site to talk to: international (pathofexile.com) or Taiwan (pathofexile.tw).

One setting shared by every entry point: the buyer dashboard, the `poe2` CLI and the MCP
server all read it from here, so switching to 台服 in one place switches all of them.

Resolution order:
1. `POE2BRAIN_TRADE_SERVER` environment variable (`intl` / `tw`), for one-off overrides.
2. `server` in the shared settings file `settings.json` under %APPDATA%\\poe2brain-buyer
   (or ~/.config/poe2brain-buyer) -- the same file the dashboard writes.
3. `intl`.

Taiwan has its own accounts and POESESSID; the trade API paths are the same as international.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

APP_DIR_NAME = "poe2brain-buyer"
TRADE_SERVERS: dict[str, str] = {
    "intl": "https://www.pathofexile.com",
    "tw": "https://pathofexile.tw",
}
SERVER_LABELS: dict[str, str] = {"intl": "國際服", "tw": "台服"}
DEFAULT_SERVER = "intl"
_TRADE_HOSTS = ("pathofexile.com", "pathofexile.tw")


def shared_settings_dir() -> Path:
    override = os.environ.get("POE2BUYER_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"]) / APP_DIR_NAME
    else:
        base = Path.home() / ".config" / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def _settings_path() -> Path:
    return shared_settings_dir() / "settings.json"


def normalize_server(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    if v in TRADE_SERVERS:
        return v
    if v in {"international", "global", "com", "國際服", "国际服"}:
        return "intl"
    if v in {"taiwan", "台服", "台灣", "台湾", "zh-tw"}:
        return "tw"
    return None


def _mirror_path() -> Path:
    """Copy of server/league outside AppData.

    Apps installed as Windows packages (e.g. the Claude desktop app and the MCP servers it
    starts) can see their own private copy of AppData, so the dashboard's settings.json may
    look stale to them. The user profile root is not redirected, so both sides also keep
    this small file in sync and readers take whichever was written last.
    """
    override = os.environ.get("POE2BUYER_HOME")
    return (Path(override) if override else Path.home() / ".poe2brain") / "trade_server.json"


def _read_json(path: Path) -> tuple[float, dict[str, Any]] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return (path.stat().st_mtime, data) if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _shared_values() -> dict[str, Any]:
    """server/league from the most recently written of settings.json and the mirror."""
    found = [x for x in (_read_json(_settings_path()), _read_json(_mirror_path())) if x]
    found = [x for x in found if normalize_server(x[1].get("server"))]
    return max(found, key=lambda x: x[0])[1] if found else {}


def write_mirror(
    server: str | None, league: str | None, divine_in_exalted: float | None = None
) -> None:
    path = _mirror_path()
    data: dict[str, Any] = {"server": server, "league": league}
    if divine_in_exalted:
        data["divine_in_exalted"] = divine_in_exalted
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def shared_divine_in_exalted() -> float | None:
    """The player's own divine->exalted rate from the dashboard settings (0/unset = none)."""
    try:
        val = float(_shared_values().get("divine_in_exalted") or 0)
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def get_trade_server() -> str:
    env = normalize_server(os.environ.get("POE2BRAIN_TRADE_SERVER"))
    if env:
        return env
    return normalize_server(_shared_values().get("server")) or DEFAULT_SERVER


def set_trade_server(server: str) -> str:
    """Persist the server into the shared settings file, keeping every other key."""
    norm = normalize_server(server)
    if norm is None:
        raise ValueError(f"unknown trade server {server!r}; use 'intl' or 'tw'")
    path = _settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data["server"] = norm
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    write_mirror(norm, data.get("league"), data.get("divine_in_exalted"))
    return norm


def trade_site(server: str | None = None) -> str:
    return TRADE_SERVERS[normalize_server(server) or get_trade_server()]


def trade2_api_base(server: str | None = None) -> str:
    return f"{trade_site(server)}/api/trade2"


def trade2_web_base(server: str | None = None) -> str:
    return f"{trade_site(server)}/trade2/search/poe2"


def trade2_exchange_web_base(server: str | None = None) -> str:
    return f"{trade_site(server)}/trade2/exchange/poe2"


def is_trade_host(host: str | None) -> bool:
    h = (host or "").lower().split(":")[0]
    return any(h == d or h.endswith("." + d) for d in _TRADE_HOSTS)


# --- league names ---------------------------------------------------------
# The Taiwan site names leagues in Chinese (e.g. 標準模式 / 專家模式), so an international
# league id sent to pathofexile.tw is rejected with "400 Invalid query".

TW_STANDARD = "標準模式"
TW_HARDCORE = "專家模式"
_LEAGUE_TTL_SECONDS = 6 * 3600.0
_league_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _fetch_leagues(server: str) -> list[dict[str, Any]]:
    """Live league list from the site's own `/api/trade2/data/leagues` (cached 6h, best effort)."""
    now = time.time()
    hit = _league_cache.get(server)
    if hit and now - hit[0] < _LEAGUE_TTL_SECONDS:
        return hit[1]
    leagues: list[dict[str, Any]] = []
    try:
        import httpx

        from poe2brain.config import USER_AGENT

        r = httpx.get(
            f"{TRADE_SERVERS[server]}/api/trade2/data/leagues",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=10.0,
            follow_redirects=True,
        )
        if r.status_code == 200:
            leagues = [x for x in (r.json().get("result") or []) if isinstance(x, dict)]
    except Exception:  # noqa: BLE001 - offline / blocked: fall back to fixed names
        leagues = []
    _league_cache[server] = (now, leagues)
    return leagues


def _settings_league() -> str | None:
    val = _shared_values().get("league")
    return val.strip() if isinstance(val, str) and val.strip() else None


def trade_league(league: str | None, server: str | None = None) -> str:
    """Map a league name to the id the chosen trade site accepts.

    International: returned unchanged. Taiwan: a league the site lists is kept as is;
    Standard / Hardcore map to 標準模式 / 專家模式; anything else (the international
    challenge-league name, SC/HC shorthands) maps to the Taiwan challenge league, taken
    from the dashboard's league setting when the site lists it, else from the site's list.
    """
    srv = normalize_server(server) or get_trade_server()
    raw = (league or "").strip()
    if srv != "tw":
        return raw
    listed = [str(x.get("id") or "") for x in _fetch_leagues("tw")]
    listed = [x for x in listed if x]
    if raw in listed or (raw and not listed and _has_cjk(raw)):
        return raw
    low = raw.lower()
    hardcore = low.startswith(("hc", "hardcore")) or "專家" in raw or "专家" in raw
    if low in {"standard", "sc standard", "標準", "标准", TW_STANDARD}:
        return TW_STANDARD
    if low in {"hardcore", "hc", "hc standard", TW_HARDCORE}:
        return TW_HARDCORE
    pref = _settings_league()
    if pref and pref in listed and (TW_HARDCORE in pref or "專家" in pref) == hardcore:
        return pref
    fixed = {TW_STANDARD, TW_HARDCORE}
    challenge = [x for x in listed if x not in fixed and "獨" not in x and "SSF" not in x]
    for cand in challenge:
        if ("專家" in cand) == hardcore:
            return cand
    return TW_HARDCORE if hardcore else TW_STANDARD


def _has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)
