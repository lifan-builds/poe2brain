# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Extract only observed session facts from a supplied Client.txt excerpt."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

_RECORD = re.compile(
    r"^(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\s+"
    r"(?:\d+\s+[0-9a-fA-F]+\s+)?\[([^\]]+)\]\s*:?\s*(.*)$"
)
_ZONE = re.compile(r"You have entered (.+?)\.?")
# PoE2 logs no "You have entered"; each zone change sets the scene source instead.
_SCENE = re.compile(r"\[SCENE\] Set Source \[(.+)\]")
# Loading transitions and client startup set these placeholders between real zones.
_SCENE_PLACEHOLDER = re.compile(r"\((?:null|unknown)\)|Act \d+")
_DEATH = re.compile(r"You (?:(?:have )?died|(?:have been|were) (?:slain|killed)(?: by .+)?)[.!]?")
# Byte prefilters for callers that scan raw lines before decoding them.
ZONE_MARKERS = (b"You have entered ", b"[SCENE] Set Source [")


def _zone(message: str) -> str | None:
    if entered := _ZONE.fullmatch(message):
        return entered[1]
    if (scene := _SCENE.fullmatch(message)) and not _SCENE_PLACEHOLDER.fullmatch(scene[1]):
        return scene[1]
    return None


def _records(lines: Iterable[str]) -> Iterator[tuple[datetime, str | None]]:
    for line in lines:
        record = _RECORD.fullmatch(line.strip())
        if not record:
            continue
        try:
            timestamp = datetime.fromisoformat(record[1].replace("/", "-"))
        except ValueError:
            continue
        yield timestamp, record[3] if record[2].startswith("INFO Client") else None


def zone_entries(lines: Iterable[str]) -> Iterator[tuple[datetime, str]]:
    """Yield timestamped system zone entries without retaining chat or other log data."""
    for timestamp, message in _records(lines):
        if message and (zone := _zone(message)):
            yield timestamp, zone


def parse_client_log(text: str, character_name: str | None = None) -> dict[str, Any]:
    """Use the observed time span. Only whole system messages can change zone or death state.

    PoE2 1.0 logs the player's own death as ``<name> has been slain.``, the same line a party
    member's death produces, so named deaths only count for an explicit ``character_name``.
    """
    name = (character_name or "").strip()
    own_death = f"{name} has been slain." if name else None
    start = end = None
    zones: deque[str] = deque(maxlen=10)
    deaths = []
    for timestamp, message in _records(text.splitlines()):
        start = start or timestamp
        end = timestamp
        if not message:
            continue
        if zone := _zone(message):
            zones.append(zone)
        elif _DEATH.fullmatch(message) or message == own_death:
            deaths.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "zone": zones[-1] if zones else None,
                    "damage_type": None,
                    "amount": None,
                    "killer": None,
                }
            )
    return {
        "session_start": start.isoformat() if start else None,
        "session_end": end.isoformat() if end else None,
        "observed_duration_seconds": int((end - start).total_seconds()) if start and end else None,
        "recent_zones": list(zones),
        "death_count": len(deaths),
        "deaths": deaths,
    }
