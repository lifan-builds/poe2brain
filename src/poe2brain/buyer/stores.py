# SPDX-License-Identifier: GPL-3.0-only
"""Local JSON stores: equipped gear per slot, and bookmarked listings."""

from __future__ import annotations

import time
from typing import Any

from poe2brain.buyer.settings import _Store, app_dir

GEAR_FIELDS = (
    "name",
    "base_type",
    "item_class",
    "rarity",
    "item_level",
    "trade_category",
    "keystats",
    "pob_text",
)
BOOKMARK_LIMIT = 300


class GearStore:
    def __init__(self) -> None:
        self._store = _Store(app_dir() / "gear.json")
        self.slots: dict[str, dict[str, Any]] = self._store.read({}) or {}

    def set(self, slot: str, item: dict[str, Any]) -> dict[str, Any]:
        # Keep the whole parsed item (rows, base query...) so the slot can be opened
        # again for searching; GEAR_FIELDS are the ones every entry must have.
        entry = {**item, **{k: item.get(k) for k in GEAR_FIELDS}}
        entry["saved_at"] = time.time()
        self.slots[slot] = entry
        self._store.write(self.slots)
        return entry

    def remove(self, slot: str) -> None:
        self.slots.pop(slot, None)
        self._store.write(self.slots)


class Bookmarks:
    def __init__(self) -> None:
        self._store = _Store(app_dir() / "bookmarks.json")
        self.items: list[dict[str, Any]] = self._store.read([]) or []

    def add(self, listing: dict[str, Any], *, note: str = "") -> dict[str, Any]:
        lid = str(listing.get("id") or "")
        self.items = [b for b in self.items if b["listing"].get("id") != lid]
        entry = {
            "id": lid,
            "saved_at": time.time(),
            "note": note,
            "listing": listing,
            "gone": False,
        }
        self.items.insert(0, entry)
        del self.items[BOOKMARK_LIMIT:]
        self._store.write(self.items)
        return entry

    def remove(self, lid: str) -> bool:
        before = len(self.items)
        self.items = [b for b in self.items if b["id"] != lid]
        self._store.write(self.items)
        return len(self.items) != before

    def mark(self, fresh: dict[str, dict[str, Any]], checked: list[str]) -> None:
        """Update bookmarks from a re-fetch: refresh price/token, flag missing ones as gone."""
        for b in self.items:
            if b["id"] not in checked:
                continue
            if b["id"] in fresh:
                b["listing"] = fresh[b["id"]]
                b["gone"] = False
            else:
                b["gone"] = True
            b["checked_at"] = time.time()
        self._store.write(self.items)


class SlotPositions:
    """Screen position of each equipment slot, learned from hotkey reads."""

    def __init__(self) -> None:
        self._store = _Store(app_dir() / "slot_positions.json")
        self.pos: dict[str, list[int]] = self._store.read({}) or {}

    def set(self, slot: str, xy: list[int] | tuple[int, int]) -> None:
        self.pos[slot] = [int(xy[0]), int(xy[1])]
        self._store.write(self.pos)

    def clear(self) -> None:
        self.pos = {}
        self._store.write(self.pos)
