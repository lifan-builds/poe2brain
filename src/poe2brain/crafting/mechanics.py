# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 crafting mechanics derived from GGG's own Currency and Omen descriptions.

Every crafting operator and Omen effect is parsed from the `crafting_levers.description`
text synced from the game client (e.g. "Removes a random modifier and augments a Rare item
with a new random modifier" -> remove 1 + add 1 on Rare). Solvers consume these rules instead
of per-item name tables, so new tiers, Omens, or reworded patches surface as parse gaps
rather than silently stale hard-coded behaviour.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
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


# Community observation BV16hCDzKET9 (1.0.0 HF9), independent of intended mark rules.
FRACTURE_TRANSFER_AVAILABLE = True
TRANSFER_WARNING = "未修复前可用 · BV16hCDzKET9 · 1.0.0 HF9 community report, hotfix risk"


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
    """What one application of a crafting currency does to an item."""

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

    @property
    def rerolls_all(self) -> bool:
        return self.result_mods is not None and self.to_rarity == ItemRarity.RARE


@dataclass(frozen=True, slots=True)
class OmenRule:
    """How an Omen modifies the next application of its target operator."""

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

    def sort_key(self) -> tuple[int, int, str]:
        side_rank = {AffixSide.PREFIX: 0, AffixSide.SUFFIX: 1}.get(self.side, 2)  # type: ignore[arg-type]
        effect_rank = min(_EFFECT_ORDER.index(e) for e in self.effects) if self.effects else 99
        return (side_rank, effect_rank, self.name)


_EFFECT_ORDER: tuple[OmenEffect, ...] = tuple(OmenEffect)

# Player shorthand (normalized) -> canonical `crafting_levers.lever_id`.
LEVER_ALIASES: dict[str, str] = {
    "transmute": "orb_of_transmutation",
    "transmutation": "orb_of_transmutation",
    "greater_transmute": "greater_orb_of_transmutation",
    "perfect_transmute": "perfect_orb_of_transmutation",
    "augment": "orb_of_augmentation",
    "augmentation": "orb_of_augmentation",
    "greater_augment": "greater_orb_of_augmentation",
    "perfect_augment": "perfect_orb_of_augmentation",
    "regal": "regal_orb",
    "greater_regal": "greater_regal_orb",
    "perfect_regal": "perfect_regal_orb",
    "exalt": "exalted_orb",
    "exalted": "exalted_orb",
    "greater_exalt": "greater_exalted_orb",
    "greater_exalted": "greater_exalted_orb",
    "perfect_exalt": "perfect_exalted_orb",
    "perfect_exalted": "perfect_exalted_orb",
    "chaos": "chaos_orb",
    "greater_chaos": "greater_chaos_orb",
    "perfect_chaos": "perfect_chaos_orb",
    "annul": "orb_of_annulment",
    "annulment": "orb_of_annulment",
    "alchemy": "orb_of_alchemy",
    "fracture": "fracturing_orb",
    "破溃石": "fracturing_orb",
    "fracturing": "fracturing_orb",
    "whittling": "omen_of_whittling",
    "sinistral_crystallisation": "omen_of_sinistral_crystallisation",
    "dextral_crystallisation": "omen_of_dextral_crystallisation",
    "sinistral_crystallization": "omen_of_sinistral_crystallisation",
    "dextral_crystallization": "omen_of_dextral_crystallisation",
}

_RARITY_WORDS: dict[str, ItemRarity] = {
    "normal": ItemRarity.NORMAL,
    "magic": ItemRarity.MAGIC,
    "rare": ItemRarity.RARE,
}

# GGG nouns naming each operator in Omen text ("your next <noun> will ...").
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

# GGG item-group words used to scope Omens ("your next Weapon or Jewellery Desecration ...").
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
    """Read linked keyword definitions and the rarity requirements of each mark type."""
    from poe2brain.config import get_gamedata_db_path

    path = db_path or get_gamedata_db_path()
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT id, definition_clean FROM keywords "
            "WHERE id IN ('BasicJewel', 'Forgemark', 'UpgradingForgemark', 'Bloodmark')"
        ).fetchall()
        # The Jewel description specifies only the mark type and base class.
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
        src_types = tuple(
            w.strip() for w in re.split(r", | or ", m["src"]) if w.strip()
        )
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


def parse_currency_rule(lever: LeverLike, *, db_path: Path | None = None) -> CurrencyRule | None:
    """Parse a crafting currency's effect from its in-game description (None = not an operator)."""
    return parse_currency_text(
        lever.category, lever.applies_to_rarities, lever.description, db_path=db_path
    )


@lru_cache(maxsize=2)
def _augment_caps(db_path: str) -> dict[str, tuple[int, int]]:
    effects = {}
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for name, raw in db.execute(
            "SELECT name, slot_effects_json FROM augments WHERE is_live_poe2"
        ):
            for line in json.loads(raw).get("All Equipment", ()):
                if match := re.fullmatch(r"\+(\d+) Suffix Modifier[s]? allowed", line):
                    caps = (int(match[1]), 0)
                elif match := re.fullmatch(r"Can have (\d+) additional Crafted Modifiers?", line):
                    caps = (0, int(match[1]))
                else:
                    continue
                effects[name.casefold()] = effects[line.casefold()] = caps
    return effects


def rune_affix_bonuses(db_path: str, runes: Sequence[str]) -> tuple[int, int]:
    """These socket-limited effects can appear both by name and as combined rune stats."""
    effects = _augment_caps(db_path)
    keys = {name.replace("’", "'").casefold() for name in runes}
    bonuses = {effects[key] for key in keys & effects.keys()}
    return sum(s for s, _ in bonuses), sum(c for _, c in bonuses)


OFFICIAL_1_0_PATCH_NOTES_URL = "https://pathofexile2.com/community/post/683"


def fracture_excludes_desecrated(rule: CurrencyRule | None = None) -> bool:
    """Whether Fracturing Orb excludes Desecrated modifiers (unconditional PoE2 1.0.0 rule)."""
    _ = rule
    return True


def forced_mod_is_fractured(
    rule: CurrencyRule | None,
    stat_text: str | None = None,
) -> bool:
    """Whether a guaranteed currency/liquid modifier lands as Fractured (PoE2 1.0.0).

    Derived directly from synced GGG description text (`rule.adds_fractured`), plus
    1.0.0 stat-text matching for pre-1.0 SQLite snapshots (`+20% to Maximum Quality`
    and `+1 Prefix/Suffix Modifier allowed` on Jewels;
    https://pathofexile2.com/community/post/683).
    """
    if rule is not None and rule.adds_fractured:
        return True
    if not stat_text:
        return False
    low = stat_text.lower()
    return (
        "to maximum quality" in low
        or "prefix modifier allowed" in low
        or "suffix modifier allowed" in low
    )


def max_item_quality_cap() -> int:
    """On-item Quality hard cap in PoE2 1.0.0 (50%; excludes external grants)."""
    return 50


def sanctification_roll_range() -> tuple[float, float]:
    """Sanctification roll multiplier bounds in PoE2 1.0.0 (78%-122%)."""
    return (0.78, 1.22)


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
    """Parse which operator an Omen modifies and how, from its in-game description."""
    return _parse_omen(lever.lever_id, lever.name, lever.category, lever.description)


def omen_target_phrase(description: str) -> str | None:
    """Return the currency/action an Omen modifies ("your next <target> will ...")."""
    m = _OMEN_RE.search(" ".join(description.split()))
    return (m["target"] or m["target_alt"]) if m else None


@dataclass(frozen=True, slots=True)
class OmenFlags:
    """Combined effect of the Omens active for one operator application."""

    side_con: AffixSide | None = None
    boss_con: str | None = None
    has_whittling: bool = False
    has_light: bool = False
    has_echoes: bool = False
    has_catalysing: bool = False
    has_greater_exalt: bool = False
    has_greater_annul: bool = False

    @classmethod
    def from_rules(cls, rules: Iterable[OmenRule]) -> OmenFlags:
        side_con: AffixSide | None = None
        boss_con: str | None = None
        effects: set[tuple[OperatorKind, OmenEffect]] = set()
        for r in rules:
            side_con = r.side or side_con
            boss_con = r.boss or boss_con
            effects.update((r.target, e) for e in r.effects)
        kinds_with = {e: {k for k, ee in effects if ee == e} for e in OmenEffect}
        return cls(
            side_con=side_con,
            boss_con=boss_con,
            has_whittling=bool(kinds_with[OmenEffect.LOWEST_LEVEL]),
            has_light=bool(kinds_with[OmenEffect.DESECRATED_ONLY]),
            has_echoes=bool(kinds_with[OmenEffect.REROLL_REVEAL]),
            has_catalysing=bool(kinds_with[OmenEffect.CONSUME_CATALYST]),
            has_greater_exalt=OperatorKind.EXALT in kinds_with[OmenEffect.DOUBLE],
            has_greater_annul=OperatorKind.ANNUL in kinds_with[OmenEffect.DOUBLE],
        )

    @classmethod
    def from_levers(cls, omens: Iterable[LeverLike]) -> OmenFlags:
        return cls.from_rules(r for om in omens if (r := parse_omen_rule(om)) is not None)


def omen_variants(
    rules: Sequence[OmenRule], allow: Callable[[OmenRule], bool]
) -> list[tuple[OmenRule, ...]]:
    """Enumerate Omen sets for one operator: none, each allowed Omen, and stacking pairs.

    Omens acting on different stages stack: a boss-guarantee Omen picks the Desecrated pool
    while a reveal-reroll Omen acts later when the Desecrated modifier is revealed.
    """
    allowed = [r for r in sorted(rules, key=OmenRule.sort_key) if allow(r)]
    rerolls = [r for r in allowed if OmenEffect.REROLL_REVEAL in r.effects]
    stacked = [(r, e) for r in allowed if OmenEffect.GUARANTEE_BOSS in r.effects for e in rerolls]
    return [(), *((r,) for r in allowed), *stacked]


__all__ = [
    "LEVER_ALIASES",
    "OFFICIAL_1_0_PATCH_NOTES_URL",
    "CurrencyRule",
    "LeverLike",
    "OmenEffect",
    "OmenFlags",
    "OmenRule",
    "OperatorKind",
    "forced_mod_is_fractured",
    "fracture_excludes_desecrated",
    "max_item_quality_cap",
    "omen_target_phrase",
    "omen_variants",
    "parse_currency_rule",
    "parse_currency_text",
    "parse_omen_rule",
    "sanctification_roll_range",
]
