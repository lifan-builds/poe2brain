# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Currency and Omen description parsers used by `scripts/sync_gamedata.py`."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from poe2brain.models.enums import AffixSide, ItemRarity


class OperatorKind(StrEnum):
    TRANSMUTE = "transmute"
    AUGMENT = "augment"
    ALCHEMY = "alchemy"
    REGAL = "regal"
    EXALT = "exalt"
    ANNUL = "annul"
    CHAOS = "chaos"
    REGULAR_ESSENCE = "regular_essence"
    PERFECT_ESSENCE_OR_ALLOY = "perfect_essence_or_alloy"
    FRACTURE = "fracture"
    FORGEMARK = "forgemark"
    FRACTURE_TRANSFER = "fracture_transfer"
    MARK_PREPARATION = "mark_preparation"
    UPGRADING_FORGEMARK = "upgrading_forgemark"
    BLOODMARK = "bloodmark"
    RESIST_FLUX = "resist_flux"
    DESECRATION_BONE = "desecration_bone"


class OmenEffect(StrEnum):
    SIDE_ONLY = "side_only"
    MAXIMISE_SIDE = "maximise_side"
    DOUBLE = "double"
    LOWEST_LEVEL = "lowest_level"
    DESECRATED_ONLY = "desecrated_only"
    CONSUME_CATALYST = "consume_catalyst"
    SAME_TYPE = "same_type"
    REROLL_REVEAL = "reroll_reveal"
    GUARANTEE_BOSS = "guarantee_boss"


class LeverLike(Protocol):
    @property
    def lever_id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def category(self) -> str: ...
    @property
    def applies_to_rarities(self) -> str: ...
    @property
    def description(self) -> str: ...


@dataclass(frozen=True, slots=True)
class CurrencyRule:
    kind: OperatorKind
    from_rarities: tuple[ItemRarity, ...]
    to_rarity: ItemRarity | None
    adds: int = 0
    removes: int = 0
    result_mods: int | None = None
    guaranteed: bool = False
    min_mods: int = 0
    excludes_desecrated: bool = False
    adds_fractured: bool = False
    adds_crafted: bool = False
    unmodeled_outcomes: bool = False
    item_classes: tuple[str, ...] = ()
    item_bases: tuple[str, ...] = ()
    chooses_modifier: bool = False
    side: AffixSide | None = None
    min_mod_level: int | None = None
    max_ilvl: int | None = None
    max_per_item: int | None = None
    flux_from_types: tuple[str, ...] = ()
    flux_to_type: str | None = None


@dataclass(frozen=True, slots=True)
class OmenRule:
    lever_id: str
    name: str
    target: OperatorKind
    effects: frozenset[OmenEffect]
    side: AffixSide | None = None
    boss: str | None = None
    item_classes: tuple[str, ...] = ()

    @property
    def is_modeled(self) -> bool:
        return bool(self.effects)

    def applies_to_classes(self, classes: Iterable[str]) -> bool:
        return not self.item_classes or any(c in self.item_classes for c in classes)


_RARITY_WORDS: dict[str, ItemRarity] = {
    "normal": ItemRarity.NORMAL,
    "magic": ItemRarity.MAGIC,
    "rare": ItemRarity.RARE,
}

_OMEN_TARGET_NOUNS: tuple[tuple[re.Pattern[str], OperatorKind], ...] = (
    (re.compile(r"\bOrb of Alchemy\b", re.I), OperatorKind.ALCHEMY),
    (re.compile(r"\bRegal Orb\b", re.I), OperatorKind.REGAL),
    (re.compile(r"\bExalted Orb\b", re.I), OperatorKind.EXALT),
    (re.compile(r"\bChaos Orb\b", re.I), OperatorKind.CHAOS),
    (re.compile(r"\bOrb of Annulment\b", re.I), OperatorKind.ANNUL),
    (
        re.compile(
            r"\b(?:Perfect(?:\s+Essence)?(?:,\s*|\s+or\s+)Corrupted\s+Essences?"
            r"(?:,?\s+or\s+(?:Verisium\s+)?Alloys?)?"
            r"|(?:Verisium\s+)?Alloys?)\b",
            re.I,
        ),
        OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
    ),
    (re.compile(r"\bDesecrat", re.I), OperatorKind.DESECRATION_BONE),
)

_ITEM_GROUP_WORDS: dict[str, tuple[str, ...]] = {
    "weapon": ("Weapon",),
    "jewellery": ("Amulet", "Ring", "Belt"),
}

_UPGRADE_RE = re.compile(
    r"^upgrades an? (?P<src>[a-z ]+?) item to an? (?P<dst>[a-z]+) item"
    r"(?:,? (?P<verb>with|adding) (?P<n>\d+|a) (?P<what>guaranteed )?(?:random )?modifiers?)?$"
)
_AUGMENT_RE = re.compile(
    r"^(?P<remove>removes a random modifi?er and )?augments an? (?P<rar>[a-z]+) "
    r"(?P<what>item|basic jewel|time-lost jewel|martial weapon|caster weapon) "
    r"with a new (?P<how>random|guaranteed) "
    r"(?P<traits>fractured (?:crafted )?|crafted (?:fractured )?)?modifier$"
)
_MARK_RE = re.compile(
    r"^appl(?:y|ies) an? (?:(?P<tier>greater|perfect|upgrading) )?"
    r"(?P<mark>forgemark|bloodmark) (?:in place of|to) a (?:(?P<side>suffix|prefix) )?"
    r"modifier of your choice on an? (?P<what>[a-z ]+)"
    r"(?:, allowing you to upgrade the tier of the modifier at the reforging bench)?$"
)
_REMOVE_RE = re.compile(r"^removes a random modifier from an item$")
_FRACTURE_RE = re.compile(
    r"^fractures? a random (?:fracturable )?modifier on an? (?P<rar>[a-z]+) item "
    r"with at least (?P<n>\d+) (?P<qual>(?:fracturable|non-desecrated) )?modifiers?"
)
_DESECRATE_RE = re.compile(
    r"^desecrates an? (?P<rar>[a-z]+) (?P<what>.+?)(?P<extra> with a chance for .+)?$"
)
_FLUX_RE = re.compile(
    r"^transforms a random (?P<src>(?:fire|cold|lightning|chaos)"
    r"(?:(?:, | or )(?:fire|cold|lightning|chaos))+) resistance modifier on an item "
    r"to an equivalent (?P<dst>fire|cold|lightning|chaos) resistance modifier$"
)
_OMEN_RE = re.compile(
    r"(?:your next (?P<target>.+?) will (?P<clause>.+)"
    r"|the next time you (?P<target_alt>reveal desecrated modifiers) you can (?P<clause_alt>.+))$",
    re.I,
)
_SIDE_RE = re.compile(r"\b(?:only|maximum number of) (prefix|suffix) modifiers\b", re.I)
_BOSS_RE = re.compile(r"\bguarantee an? random (\w+) modifier\b", re.I)


def _normalize(text: str) -> str:
    return " ".join(text.split()).strip().rstrip(".").lower()


def _rarities_from_words(words: str) -> tuple[ItemRarity, ...]:
    return tuple(r for w, r in _RARITY_WORDS.items() if re.search(rf"\b{w}\b", words))


def _rarities_from_applies_to(applies_to: str) -> tuple[ItemRarity, ...]:
    return _rarities_from_words(applies_to.split("->", 1)[0].replace("|", " "))


@lru_cache
def _currency_constraints(
    db_path: Path | None,
) -> tuple[dict[str, str], dict[str, tuple[ItemRarity, ...]]]:
    from poe2brain.config import get_gamedata_db_path

    path = db_path or get_gamedata_db_path()
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT id, definition_clean FROM keywords "
            "WHERE id IN ('BasicJewel', 'Forgemark', 'UpgradingForgemark', 'Bloodmark')"
        ).fetchall()
        marks = db.execute(
            "SELECT DISTINCT category, applies_to_rarities FROM crafting_levers "
            "WHERE category IN ('forgemark', 'bloodmark') AND applies_to_rarities LIKE '%->%'"
        ).fetchall()
    keywords = {row["id"]: _normalize(row["definition_clean"]) for row in rows}
    rarities = {
        row["category"]: _rarities_from_applies_to(row["applies_to_rarities"]) for row in marks
    }
    return keywords, rarities


@lru_cache(maxsize=1024)
def parse_currency_text(
    category: str, applies_to: str, description: str, *, db_path: Path | None = None
) -> CurrencyRule | None:
    text = _normalize(description)
    if not text or category == "omen":
        return None

    if m := _UPGRADE_RE.match(text):
        src = _rarities_from_words(m["src"])
        dst = _RARITY_WORDS.get(m["dst"])
        if not src or dst is None:
            return None
        n = 1 if m["n"] in (None, "a") else int(m["n"])
        if m["what"]:
            return CurrencyRule(OperatorKind.REGULAR_ESSENCE, src, dst, adds=n, guaranteed=True)
        if m["verb"] == "adding":
            return CurrencyRule(OperatorKind.REGAL, src, dst, adds=n)
        kind = OperatorKind.TRANSMUTE if dst == ItemRarity.MAGIC else OperatorKind.ALCHEMY
        return CurrencyRule(kind, src, dst, adds=n, result_mods=n)

    if m := _AUGMENT_RE.match(text):
        rar = _RARITY_WORDS.get(m["rar"])
        if rar is None:
            return None
        guaranteed = m["how"] == "guaranteed"
        removes = 1 if m["remove"] else 0
        if guaranteed:
            kind = OperatorKind.PERFECT_ESSENCE_OR_ALLOY
        elif removes:
            kind = OperatorKind.CHAOS
        else:
            kind = OperatorKind.AUGMENT if rar == ItemRarity.MAGIC else OperatorKind.EXALT
        bases: tuple[str, ...] = ()
        if m["what"] == "basic jewel":
            keywords, _ = _currency_constraints(db_path)
            definition = keywords["BasicJewel"]
            plurals = definition.partition("basic jewels are ")[2]
            bases = tuple(
                re.sub(r"ies$", "y", name).removesuffix("s").title()
                for name in re.split(r", | and ", plurals)
            )
        return CurrencyRule(
            kind,
            (rar,),
            rar,
            adds=1,
            removes=removes,
            guaranteed=guaranteed,
            adds_fractured="fractured" in (m["traits"] or ""),
            adds_crafted="crafted" in (m["traits"] or ""),
            item_classes=() if m["what"] == "item" else (m["what"].title(),),
            item_bases=bases,
        )

    if m := _MARK_RE.match(text):
        keywords, mark_rarities = _currency_constraints(db_path)
        kind = OperatorKind(m["mark"])
        min_level = max_ilvl = max_per_item = None
        if m["tier"] == "upgrading":
            kind = OperatorKind.UPGRADING_FORGEMARK
            cap = re.search(r"higher than item level (\d+)", keywords["UpgradingForgemark"])
            if cap:
                max_ilvl = int(cap[1])
        elif m["tier"]:
            floor = re.search(
                rf"{m['tier']} forgemarks [^.]*minimum modifier level of (\d+)",
                keywords["Forgemark"],
            )
            if floor:
                min_level = int(floor[1])
        elif kind == OperatorKind.BLOODMARK:
            if "may only have a single bloodmark" in keywords["Bloodmark"]:
                max_per_item = 1
        return CurrencyRule(
            kind,
            mark_rarities[m["mark"]],
            None,
            adds=1,
            removes=1,
            chooses_modifier=True,
            side=AffixSide(m["side"]) if m["side"] else None,
            item_classes=tuple(w.removesuffix(" item").title() for w in m["what"].split(" or ")),
            min_mod_level=min_level,
            max_ilvl=max_ilvl,
            max_per_item=max_per_item,
            unmodeled_outcomes=True,
        )

    if _REMOVE_RE.match(text):
        rars = _rarities_from_applies_to(applies_to)
        return CurrencyRule(OperatorKind.ANNUL, rars, None, removes=1) if rars else None

    if m := _FRACTURE_RE.match(text):
        rar = _RARITY_WORDS.get(m["rar"])
        if rar is None:
            return None
        excl_desec = bool(m["qual"]) or (
            "desecrated" in text
            and (
                "cannot" in text
                or "can't" in text
                or "exclud" in text
                or "not be fractured" in text
            )
        )
        return CurrencyRule(
            OperatorKind.FRACTURE,
            (rar,),
            rar,
            min_mods=int(m["n"]),
            excludes_desecrated=excl_desec,
        )

    if m := _DESECRATE_RE.match(text):
        rar = _RARITY_WORDS.get(m["rar"])
        if rar is None:
            return None
        return CurrencyRule(
            OperatorKind.DESECRATION_BONE,
            (rar,),
            rar,
            adds=1,
            unmodeled_outcomes=bool(m["extra"]),
            item_classes=tuple(
                w.strip().title() for w in re.split(r",| or ", m["what"]) if w.strip()
            ),
        )

    if m := _FLUX_RE.match(text):
        src_types = tuple(w.strip() for w in re.split(r", | or ", m["src"]) if w.strip())
        return CurrencyRule(
            OperatorKind.RESIST_FLUX,
            (ItemRarity.MAGIC, ItemRarity.RARE),
            None,
            adds=1,
            removes=1,
            flux_from_types=src_types,
            flux_to_type=m["dst"],
        )

    return None


@lru_cache(maxsize=512)
def _parse_omen(lever_id: str, name: str, category: str, description: str) -> OmenRule | None:
    if category != "omen":
        return None
    text = " ".join(description.split())
    m = _OMEN_RE.search(text)
    if m is None:
        return None
    target_text = m["target"] or m["target_alt"]
    clause = m["clause"] or m["clause_alt"]
    if re.search(r"\bwaystone\b", clause, re.I):
        return None
    target = next((k for pat, k in _OMEN_TARGET_NOUNS if pat.search(target_text)), None)
    if target is None:
        return None

    effects: set[OmenEffect] = set()
    side: AffixSide | None = None
    boss: str | None = None
    if sm := _SIDE_RE.search(clause):
        side = AffixSide(sm.group(1).lower())
        effects.add(
            OmenEffect.MAXIMISE_SIDE
            if "maximum number" in sm.group(0).lower()
            else OmenEffect.SIDE_ONLY
        )
    low = clause.lower()
    if re.search(r"\btwo\b", low):
        effects.add(OmenEffect.DOUBLE)
    if "lowest level modifier" in low:
        effects.add(OmenEffect.LOWEST_LEVEL)
    if "only desecrated modifiers" in low:
        effects.add(OmenEffect.DESECRATED_ONLY)
    if "catalyst quality" in low:
        effects.add(OmenEffect.CONSUME_CATALYST)
    if "same type as an existing modifier" in low:
        effects.add(OmenEffect.SAME_TYPE)
    if "reroll the options" in low:
        effects.add(OmenEffect.REROLL_REVEAL)
    if bm := _BOSS_RE.search(clause):
        effects.add(OmenEffect.GUARANTEE_BOSS)
        boss = bm.group(1).lower()

    classes: list[str] = []
    for word in re.findall(r"[A-Za-z]+", target_text.split("Desecrat")[0]):
        classes.extend(_ITEM_GROUP_WORDS.get(word.lower(), ()))

    return OmenRule(
        lever_id=lever_id,
        name=name,
        target=target,
        effects=frozenset(effects),
        side=side,
        boss=boss,
        item_classes=tuple(classes),
    )


def parse_omen_rule(lever: LeverLike) -> OmenRule | None:
    return _parse_omen(lever.lever_id, lever.name, lever.category, lever.description)
