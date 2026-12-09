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
    """What the character wears, per character: switching characters keeps each one's gear."""

    def __init__(self) -> None:
        self._store = _Store(app_dir() / "gear.json")
        self._chars = _Store(app_dir() / "gear_chars.json")
        self.slots: dict[str, dict[str, Any]] = self._store.read({}) or {}
        meta = self._chars.read({}) or {}
        self.owner: str = str(meta.get("owner") or "")
        self.others: dict[str, dict[str, Any]] = dict(meta.get("chars") or {})

    def _save_meta(self) -> None:
        self._chars.write({"owner": self.owner, "chars": self.others})

    def claim(self, name: str) -> None:
        """Gear saved before characters were told apart belongs to `name`."""
        if name and not self.owner:
            self.owner = name
            self._save_meta()

    def switch(self, name: str) -> bool:
        """Show `name`'s gear (empty for a new character). True when it changed."""
        if not name or name == self.owner:
            return False
        if self.owner:
            self.others[self.owner] = self.slots
        self.slots = dict(self.others.pop(name, {}) or {})
        self.owner = name
        self._store.write(self.slots)
        self._save_meta()
        return True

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
        p = [int(xy[0]), int(xy[1])]
        # One spot is one slot: a ring read again elsewhere must not leave both rings on it.
        for other in [s for s, q in self.pos.items() if s != slot and _near(q, p)]:
            self.pos.pop(other, None)
        self.pos[slot] = p
        self._store.write(self.pos)

    def clear(self) -> None:
        self.pos = {}
        self._store.write(self.pos)

    def for_sweep(self) -> dict[str, list[int]]:
        """Learned spots, plus mirrored guesses for the other side of the panel.

        The equipment panel is symmetric around the body armour: the off-hand mirrors the
        weapon and the left ring mirrors the right one. A guess that hovers the wrong thing
        is dropped by the slot check of the sweep, so guessing costs nothing.
        """
        pos = {s: list(p) for s, p in self.pos.items()}
        # Two slots on one spot (older versions saved that): keep neither guess-free.
        seen: dict[tuple[int, int], str] = {}
        for s in sorted(pos):
            k = (pos[s][0], pos[s][1])
            if k in seen:
                pos.pop(s)
            else:
                seen[k] = s
        body = pos.get("body")
        if body:
            cx = body[0]
            pairs = (
                ("weapon", "offhand"),
                ("offhand", "weapon"),
                ("ring2", "ring1"),
                ("ring1", "ring2"),
            )
            for a, b in pairs:
                if a in pos and b not in pos:
                    pos[b] = [2 * cx - pos[a][0], pos[a][1]]
            if "ring1" not in pos and "ring2" not in pos:
                ring = next((p for s, p in self.pos.items() if s.startswith("ring")), None)
                if ring:
                    pos["ring2"] = list(ring)
                    pos["ring1"] = [2 * cx - ring[0], ring[1]]
        return pos


def _near(a: list[int], b: list[int], d: int = 12) -> bool:
    return abs(a[0] - b[0]) <= d and abs(a[1] - b[1]) <= d
