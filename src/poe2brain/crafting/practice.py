# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Local, seeded crafting sessions. Each successful action saves one undo point."""

from __future__ import annotations

import json
import random
import re
from dataclasses import replace
from typing import Any

from pydantic import TypeAdapter

from poe2brain.config import get_cache_dir
from poe2brain.crafting import mechanics
from poe2brain.crafting.pool import CraftingState, ModPoolEngine
from poe2brain.crafting.steps import resolve_step, roll_text, rolled_state
from poe2brain.models.enums import ItemRarity
from poe2brain.models.items import ParsedItem, ParsedMod
from poe2brain.output_guard import _atomic_write_text
from poe2brain.trade.item_parser import _extract_inline_rolls, parse_clipboard_item

_STATE = TypeAdapter(CraftingState)


def _start(
    engine: ModPoolEngine, base: str, ilvl: int, mods: list[str], rarity: str | None
) -> CraftingState:
    item = ParsedItem(
        base_type=base, item_level=ilvl, rarity=rarity or ("rare" if mods else "normal")
    )
    if item.rarity not in (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE):
        raise ValueError("Use normal, magic or rare rarity.")
    for text in mods:
        raw, values, ranges = _extract_inline_rolls(text)
        item.mods.append(ParsedMod(raw_text=raw, values=values, roll_ranges=ranges))
    state = rolled_state(engine, item)
    families = set()
    for mod in state.mods:
        if mod.mod_id.startswith("Unknown_") or mod.required_level > ilvl:
            raise ValueError(f"Unrecognized or ineligible modifier: {mod.stat_text}")
        if families.intersection(mod.families):
            raise ValueError(f"Duplicate modifier family: {mod.family_id}")
        families.update(mod.families)
    prefixes, suffixes = state.max_slots_for_rarity()
    if state.prefix_count > prefixes or state.suffix_count > suffixes:
        raise ValueError("Too many modifiers for this base and rarity.")
    return state


def _view(engine: ModPoolEngine, state: CraftingState) -> dict[str, Any]:
    # Normal items gain their first affix on becoming Magic.
    rarity = ItemRarity.MAGIC if state.rarity == ItemRarity.NORMAL else state.rarity
    pool = engine.eligible_pool(state, target_rarity=rarity)
    groups = {}
    for mod, weight in pool:
        key = mod.affix_side, mod.family_id
        group = groups.setdefault(
            key,
            {
                "side": mod.affix_side.value,
                "family": mod.family_id,
                "weight": 0,
                "tiers": [],
            },
        )
        group["weight"] += weight
        group["tiers"].append([mod.display_tier, weight, mod.stat_text])
    max_p, max_s = state.max_slots_for_rarity()
    known = not state.unresolved_sides
    return {
        "occupancy": {
            "explicit": len(state.mods),
            "prefixes": state.prefix_count if known else None,
            "suffixes": state.suffix_count if known else None,
            "open_prefixes": max_p - state.prefix_count if known else None,
            "open_suffixes": max_s - state.suffix_count if known else None,
            "fractured": sum(m.fractured for m in state.mods),
            "desecrated": sum(m.is_desecrated for m in state.mods),
            "rune_sockets": state.rune_sockets,
            "socketed_runes": list(state.socketed_runes)
            if state.socketed_runes is not None
            else None,
            "open_sockets": (
                max(0, state.rune_sockets - len(state.socketed_runes))
                if state.socketed_runes is not None
                else None
            ),
        },
        "base": state.base.name,
        "ilvl": state.ilvl,
        "rarity": state.rarity.value,
        "mods": [
            {
                "id": m.mod_id,
                "side": m.affix_side.value,
                "tier": None
                if m.pending_mark or m.mod_type == mechanics.OperatorKind.BLOODMARK.value
                else m.display_tier,
                "text": m.stat_text,
                "fractured": m.fractured,
                "pending_mark": m.pending_mark,
                "reforged_by": m.reforged_by,
                "desecrated": m.is_desecrated,
            }
            for m in state.mods
        ],
        "pool_rarity": rarity.value,
        "pool_weight": sum(w for _, w in pool),
        "tier_columns": ["tier", "weight", "text"],
        "pool": list(groups.values()),
    }


def execute_practice(
    engine: ModPoolEngine,
    *,
    session: str,
    base: str | None = None,
    ilvl: int | None = None,
    mods: list[str] | None = None,
    rarity: str | None = None,
    seed: int | None = None,
    item_text: str | None = None,
    apply: str | None = None,
    undo: bool = False,
    omens: list[str] | None = None,
    mod_index: int | None = None,
    exploit_mode: bool = False,
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session):
        raise ValueError("Use letters, digits, underscores or hyphens for the session name.")
    path = get_cache_dir() / "craft_practice" / f"{session}.json"
    start = base is not None or item_text is not None
    if sum((start, apply is not None, undo)) > 1:
        raise ValueError("Choose one of start, apply or undo.")
    if start:
        if item_text is not None:
            state = rolled_state(engine, parse_clipboard_item(item_text))
        else:
            if ilvl is None:
                raise ValueError("Provide ilvl to start from a base.")
            state = _start(engine, base, ilvl, mods or [], rarity)
        seed = random.SystemRandom().getrandbits(32) if seed is None else seed
        records = [{"action": "start", "state": _STATE.dump_python(state, mode="json")}]
    else:
        if not path.exists():
            raise ValueError(f"Unknown practice session {session!r}. Start it first.")
        saved = json.loads(path.read_text(encoding="utf-8"))
        seed, records = saved["seed"], saved["records"]
        if undo:
            if len(records) == 1:
                raise ValueError("No practice step to undo.")
            records.pop()
        state = _STATE.validate_python(records[-1]["state"])
        if apply is not None:
            if state.unresolved_sides:
                raise ValueError("Cannot roll with unknown affix sides. Paste advanced item text.")
            rng = random.Random(f"{seed}:{len(records)}")
            if apply.lower() == "reforge":
                if omens or mod_index is not None:
                    raise ValueError("Reforge reveals all marks together without Omens")
                action = "reforge"
                nxt = engine.kernel.reforge(state, rng, exploit_mode=exploit_mode)
            elif mod_index is not None:
                if omens:
                    raise ValueError("Marks do not take Omens")
                lever = engine.resolve_lever(apply)
                action = f"{lever.name} #{mod_index}"
                nxt = engine.kernel.mark(state, lever, mod_index - 1)
            else:
                lever = engine.resolve_lever(apply)
                if (op := engine.kernel.operator_for(lever)) and op.rule.chooses_modifier:
                    raise ValueError(f"Choose a modifier for {lever.name} with --mod-index")
                spec, _ = resolve_step(engine, state, apply, omens or [])
                action = spec.lever.name
                if (
                    spec.kind == mechanics.OperatorKind.FRACTURE
                    and any(m.pending_mark for m in state.mods)
                    and not (exploit_mode and mechanics.FRACTURE_TRANSFER_AVAILABLE)
                ):
                    raise ValueError(
                        f"Mark transfer needs exploit_mode. {mechanics.TRANSFER_WARNING}"
                    )
                nxt = engine.sample_transition(state, action, omens, set(), rng)
            if nxt == state and all(a is b for a, b in zip(state.mods, nxt.mods, strict=True)):
                raise ValueError(f"No eligible modifiers for {action}.")
            nxt.mods = [replace(m, stat_text=roll_text(m.stat_text, rng)) for m in nxt.mods]
            state = nxt
            records.append(
                {
                    "action": action,
                    "exploit_mode": exploit_mode,
                    "omens": omens or [],
                    "state": _STATE.dump_python(state, mode="json"),
                }
            )
    if start or apply is not None or undo:
        _atomic_write_text(path, json.dumps({"seed": seed, "records": records}))
    return {
        "session": session,
        "warnings": [mechanics.TRANSFER_WARNING]
        if any(r.get("exploit_mode") for r in records)
        else [],
        "seed": seed,
        "step": len(records) - 1,
        "history": [
            {
                "action": r["action"],
                "exploit_mode": r.get("exploit_mode", False),
                "omens": r.get("omens", []),
                "mods": [m["stat_text"] for m in r["state"]["mods"]],
            }
            for r in records
        ],
        **_view(engine, state),
    }
