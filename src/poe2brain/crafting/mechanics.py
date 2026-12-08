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

import os
import re
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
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
    unmodeled_outcomes: bool = False
    item_classes: tuple[str, ...] = ()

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
    "fracturing": "fracturing_orb",
    "whittling": "omen_of_whittling",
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
    r"^(?P<remove>removes a random modifi?er and )?augments an? (?P<rar>[a-z]+) item "
    r"with a new (?P<how>random|guaranteed) (?P<frac>fractured )?modifier$"
)
_REMOVE_RE = re.compile(r"^removes a random modifier from an item$")
_FRACTURE_RE = re.compile(
    r"^fractures? a random (?:fracturable )?modifier on an? (?P<rar>[a-z]+) item "
    r"with at least (?P<n>\d+) (?P<qual>(?:fracturable|non-desecrated) )?modifiers?"
)
_DESECRATE_RE = re.compile(
    r"^desecrates an? (?P<rar>[a-z]+) (?P<what>.+?)(?P<extra> with a chance for .+)?$"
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


@lru_cache(maxsize=1024)
def parse_currency_text(category: str, applies_to: str, description: str) -> CurrencyRule | None:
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
        return CurrencyRule(
            kind,
            (rar,),
            rar,
            adds=1,
            removes=removes,
            guaranteed=guaranteed,
            adds_fractured=bool(m["frac"]),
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

    return None


def parse_currency_rule(lever: LeverLike) -> CurrencyRule | None:
    """Parse a crafting currency's effect from its in-game description (None = not an operator)."""
    return parse_currency_text(lever.category, lever.applies_to_rarities, lever.description)


def _clean_patch_str(raw: object) -> str | None:
    s = str(raw or "").strip()
    if s[:1] in {"v", "V"} and len(s) > 1 and s[1].isdigit():
        s = s[1:]
    if not s or "." not in s:
        return None
    parts = s.split(".")
    return s if all(p.isdigit() for p in parts) else None


def _patch_tuple(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return (0, 0, 0)
    nums = [int(p) for p in raw.split(".") if p.isdigit()]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _fast_cache_dir_stdlib() -> str:
    env_dir = os.environ.get("POE2BRAIN_CACHE_DIR", "").strip()
    if env_dir:
        return os.path.expanduser(env_dir)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "poe2brain")
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = os.path.expanduser(xdg) if xdg else os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "poe2brain")


OFFICIAL_1_0_PATCH_NOTES_URL = "https://pathofexile2.com/community/post/683"


def is_1_0_patch_active() -> bool:
    """Return True when effective live/local PoE2 patch is >= 1.0.0 (pure stdlib, cold-start)."""
    updater_mod = sys.modules.get("poe2brain.setup.updater")
    if updater_mod is not None:
        return bool(updater_mod.is_effective_patch_at_least((1, 0, 0), cached_only=True))
    override = _clean_patch_str(os.environ.get("POE2BRAIN_LIVE_PATCH"))
    if override is not None:
        return _patch_tuple(override) >= (1, 0, 0)
    cfg = sys.modules.get("poe2brain.config")
    fast_craft = sys.modules.get("poe2brain.cli._fast_craft")
    if cfg is not None:
        local_patch = _clean_patch_str(getattr(cfg, "POE2_PATCH", None)) or "0.5.5"
    elif fast_craft is not None:
        local_patch = _clean_patch_str(fast_craft._fast_patch()) or "0.5.5"
    else:
        local_patch = _clean_patch_str(os.environ.get("POE2BRAIN_PATCH")) or "0.5.5"
    if _patch_tuple(local_patch) >= (1, 0, 0):
        return True
    cache_path = os.path.join(_fast_cache_dir_stdlib(), "update_check.json")
    if os.path.isfile(cache_path):
        import json

        try:
            with open(cache_path, encoding="utf-8") as fh:
                cached = json.load(fh)
        except (OSError, ValueError):
            cached = {}
        if isinstance(cached, dict):
            live = _clean_patch_str(cached.get("live_poe2_patch")) or _clean_patch_str(
                cached.get("latest_poe2_patch")
            )
            if live and _patch_tuple(live) >= (1, 0, 0):
                return True
    return False


def local_gamedata_is_pre_1_0() -> bool:
    """Return True when the local SQLite gamedata patch is still < 1.0.0 (pure stdlib)."""
    cfg = sys.modules.get("poe2brain.config")
    fast_craft = sys.modules.get("poe2brain.cli._fast_craft")
    if cfg is not None:
        local_patch = _clean_patch_str(getattr(cfg, "POE2_PATCH", None)) or "0.5.5"
    elif fast_craft is not None:
        local_patch = _clean_patch_str(fast_craft._fast_patch()) or "0.5.5"
    else:
        local_patch = _clean_patch_str(os.environ.get("POE2BRAIN_PATCH")) or "0.5.5"
    return _patch_tuple(local_patch) < (1, 0, 0)


def fracture_excludes_desecrated(rule: CurrencyRule | None) -> bool:
    """Whether Fracturing Orb excludes Desecrated modifiers (official PoE2 1.0.0 rule)."""
    if rule is not None and rule.excludes_desecrated:
        return True
    return is_1_0_patch_active()


def forced_mod_is_fractured(
    rule: CurrencyRule | None,
    stat_text: str | None = None,
) -> bool:
    """Whether a guaranteed currency/liquid modifier lands as Fractured (official PoE2 1.0.0).

    Derived directly from synced GGG description text (`rule.adds_fractured`), with a 1.0.0
    stat-text check for pre-1.0 SQLite snapshots (`+20% to Maximum Quality` from Essence of
    the Breach and `+1 Prefix/Suffix Modifier allowed` on Jewels from Ancient/Potent Liquid
    Contempt; https://pathofexile2.com/community/post/683).
    """
    if rule is not None and rule.adds_fractured:
        return True
    if not is_1_0_patch_active() or not stat_text:
        return False
    low = stat_text.lower()
    return (
        "to maximum quality" in low
        or "prefix modifier allowed" in low
        or "suffix modifier allowed" in low
    )


def max_item_quality_cap() -> int:
    """On-item Quality hard cap: 50% in PoE2 1.0.0+ (was 40% in 0.5.5; excludes external grants)."""
    return 50 if is_1_0_patch_active() else 40


def sanctification_roll_range() -> tuple[float, float]:
    """Sanctification roll multiplier bounds: 78%-122% in PoE2 1.0.0+ (was 80%-120% in 0.5.5)."""
    return (0.78, 1.22) if is_1_0_patch_active() else (0.80, 1.20)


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
    "is_1_0_patch_active",
    "local_gamedata_is_pre_1_0",
    "max_item_quality_cap",
    "omen_target_phrase",
    "omen_variants",
    "parse_currency_rule",
    "parse_currency_text",
    "parse_omen_rule",
    "sanctification_roll_range",
]
