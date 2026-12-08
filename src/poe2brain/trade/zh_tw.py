# SPDX-License-Identifier: GPL-3.0-only
"""Traditional Chinese (台服 client) item text <-> the English the matcher and trade site use.

- Ctrl+C from the Taiwan client: mod lines and names go to English before stat matching
  (the EE2 matcher only knows English templates), so a Chinese item is priced on its mods
  instead of silently dropping them.
- Queries sent to pathofexile.tw: base type / unique name go back to Chinese, because the
  Taiwan site rejects English names ("Unknown item base type" / "Unknown item name").

Tables: poe2brain/buyer/data (EE2 cmn-Hant + names read from the Taiwan client).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from poe2brain.buyer.zh_stats import is_cjk, item_name_to_chinese, item_name_to_english, to_english
from poe2brain.models.items import ParsedItem
from poe2brain.trade.servers import get_trade_server, normalize_server

__all__ = ["englishize_item", "is_cjk", "localize_search_body"]


def englishize_item(item: ParsedItem) -> ParsedItem:
    """Copy of `item` with Chinese mod lines / names translated to English (unknown lines kept)."""
    texts = [item.name or "", item.base_type or ""] + [m.raw_text for m in item.mods]
    if not any(is_cjk(t) for t in texts):
        return item
    out = item.model_copy(deep=True)
    if out.name and is_cjk(out.name):
        out.name = item_name_to_english(out.name)
    if out.base_type and is_cjk(out.base_type):
        out.base_type = item_name_to_english(out.base_type) or out.base_type
    for mod in out.mods:
        if is_cjk(mod.raw_text):
            mod.raw_text = to_english(mod.raw_text) or mod.raw_text
    return out


def _zh(value: Any) -> Any:
    if isinstance(value, str):
        return item_name_to_chinese(value) or value
    if isinstance(value, Mapping) and isinstance(value.get("option"), str):
        return {**value, "option": item_name_to_chinese(value["option"]) or value["option"]}
    return value


def localize_search_body(body: dict[str, Any], server: str | None = None) -> dict[str, Any]:
    """For the Taiwan site, put `type` / `name` in Chinese. International: unchanged."""
    if (normalize_server(server) or get_trade_server()) != "tw":
        return body
    inner = body.get("query")
    if not isinstance(inner, dict):
        return body
    inner = dict(inner)
    for key in ("type", "name"):
        if key in inner:
            inner[key] = _zh(inner[key])
    name = inner.get("name")
    if isinstance(name, Mapping):
        name = name.get("option")
    if isinstance(name, str) and is_cjk(name):
        # A unique is found by its name alone on the Taiwan site; with a base type the
        # search came back empty in testing (base names differ between data sources).
        inner.pop("type", None)
    return {**body, "query": inner}
