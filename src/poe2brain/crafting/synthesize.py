# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Render the successful branch of a finishing plan for a PoB2 item swap."""

from __future__ import annotations

import re
from typing import Any

from poe2brain.crafting.pool_catalog import _RANGE_OR_NUM_TOKEN_RE, ModEntry, _split_stat_clauses
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem, ParsedMod
from poe2brain.trade.item_parser import parsed_item_to_pob2_text


def median_roll(text: str, bounds: dict[str, float]) -> str:
    """Use a central successful roll, respecting the average on paired damage ranges."""
    matches = list(_RANGE_OR_NUM_TOKEN_RE.finditer(text))
    ranges = [(float(m["lo"] or m["num"]), float(m["hi"] or m["num"])) for m in matches]
    values = [(a + b) / 2 for a, b in ranges]
    if len(values) == 1:
        a, b = ranges[0]
        values[0] = (max(a, bounds.get("min", a)) + min(b, bounds.get("max", b))) / 2
    for i, (a, b) in enumerate(ranges):
        if a.is_integer() and b.is_integer():
            values[i] = round(values[i])
    if values and len(values) > 1 and bounds:
        total = sum(values)
        target = min(
            max(total, bounds.get("min", -float("inf")) * len(values)),
            bounds.get("max", float("inf")) * len(values),
        )
        for i, (a, b) in enumerate(ranges):
            delta = min(b - values[i], max(a - values[i], target - total))
            values[i] += delta
            total += delta
    rolls = iter(values)

    def replace(m: re.Match[str]) -> str:
        value = next(rolls)
        return m[0] if m["num"] else f"{value:g}"

    return _RANGE_OR_NUM_TOKEN_RE.sub(replace, text)


def apply_finishing_step(item: ParsedItem, step: dict[str, Any]) -> ParsedItem:
    mods = [m for i, m in enumerate(item.mods) if i not in step["remove_indices"]]
    text = step["rolled_mod"]
    # PoB2 scales {rune} lines itself from Socketed Augment Item Effect. Explicit
    # resistance magnitudes, in contrast, enter Item.lua as already scaled values.
    magnitude = re.fullmatch(
        r"(\d+)% increased Explicit Resistance Modifier magnitudes", text, re.I
    )
    if magnitude:
        factor = 100 + int(magnitude[1])
        for i, m in enumerate(mods):
            if m.domain not in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED):
                continue
            if re.search(r" to .*Resistance[s]?$", m.raw_text, re.I):
                scaled = re.sub(
                    r"(?<!\d)\d+(?=% to )", lambda x: str(int(x[0]) * factor // 100), m.raw_text
                )
                mods[i] = m.model_copy(update={"raw_text": scaled})
    mods.extend(
        ParsedMod(raw_text=line, domain=step["domain"]) for line in _split_stat_clauses(text)
    )
    return item.model_copy(update={"rarity": ItemRarity(step["rarity"]), "mods": mods})


def synthesize_expected_item(parsed_item: ParsedItem, finishing_plan: dict[str, Any]) -> str:
    """Preserve sockets, implicits and fractures, removing only the selected affix."""
    item = parsed_item
    for step in finishing_plan["steps"]:
        item = apply_finishing_step(item, step)
    return parsed_item_to_pob2_text(item)


def apply_minimum_roll(item: ParsedItem, entry: ModEntry, remove_indices: list[int]) -> ParsedItem:
    """Synthesize a guaranteed floor with each variable on its lowest roll."""
    return apply_finishing_step(
        item,
        {
            "remove_indices": remove_indices,
            "rolled_mod": _RANGE_OR_NUM_TOKEN_RE.sub(lambda m: m["lo"] or m[0], entry.stat_text),
            "domain": ModDomain.DESECRATED
            if entry.source_pool == "desecrated"
            else ModDomain.EXPLICIT,
            "rarity": item.rarity,
        },
    )
