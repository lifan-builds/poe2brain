# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Generic stat-description template rules -> typed MIG edges (`gain`, `bound`, `condition`).

Rules match GGG tooltip grammar ("adds N% of this Attack's ... Damage to the Ignite", "per Stage",
"Consumes ...", "When ...", "cannot", ...). Captured words are mapped through closed generic
vocabularies so destination quantities never embed entity names.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache

from poe2brain.discovery.mig.graph import MigEdge

_RESOURCES = (
    r"energy shield|infernal flame|life|mana|energy|rage|fuel|glory|flame|ward|"
    r"freeze|corpses?|infusions?|remnants?|charges?|grenades?|oil|ground|ice crystals?|"
    r"minions?|darkness|spirit|valour"
)
_AILMENTS = r"ignite|bleeding|bleed|poison|chill|shock|freeze|damaging ailments?"
_PER_SUBJECTS = (
    ("life cost", "life_cost"),
    ("mana spent", "mana_spent"),
    ("stage", "stage"),
    ("stack", "stack"),
    ("charge", "charge"),
    ("pierce", "pierce"),
    ("fragment", "fragment"),
    ("projectile", "projectile"),
    ("minion", "minion"),
    ("corpse", "corpse"),
    ("remnant", "remnant"),
    ("enemy", "enemy"),
    ("energy shield", "energy_shield"),
    ("mana", "mana"),
    ("life", "life"),
    ("time", "occurrence"),
)
_EVENTS = (
    ("killed", "kill"),
    ("kill", "kill"),
    ("death", "death"),
    ("dies", "death"),
    ("die", "death"),
    ("use", "use"),
    ("reach", "reach_threshold"),
    ("hitting", "hit"),
    ("hit", "hit"),
    ("expire", "expire"),
    ("impact", "impact"),
    ("ignit", "ignite"),
    ("consum", "consume"),
    ("block", "block"),
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _res(word: str) -> str:
    w = _slug(word)
    return "res:" + (w[:-1] if w.endswith("s") and not w.endswith("ss") else w)


def _per(text: str) -> str:
    low = text.lower()
    return "q:per_" + next((v for k, v in _PER_SUBJECTS if k in low), "count")


def _event(text: str) -> str:
    low = text.lower()
    return "ev:" + next((v for k, v in _EVENTS if k in low), "event")


def _num(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


@dataclass(frozen=True)
class TextRule:
    rule_id: str
    edge_type: str
    pattern: re.Pattern[str]
    dst: Callable[[re.Match[str]], str]
    inbound: bool = False
    gain: Callable[[re.Match[str]], float | None] | None = None
    bound: Callable[[re.Match[str]], str | None] | None = None
    condition: str | None = None
    skip_hypothetical: bool = False


_EXCEPTION_RE = re.compile(r"\b(?:unless|except|whether)\b[^.;,]*$", re.IGNORECASE)
_CONDITION_RE = re.compile(r"\b(if|while)\b([^.;]*)$", re.IGNORECASE)
_POSTFIX_CONDITION_RE = re.compile(r"^[^.;]*?\b(if|unless|while)\b([^.;]*)", re.IGNORECASE)
_REPORTED_RE = re.compile(r"\b(?:states?|stated|specif\w*|says?|would|could)\b", re.IGNORECASE)
_RANGE = r"\(?(?:\d+(?:\.\d+)?-)?(\d+(?:\.\d+)?)\)?"


def restriction_condition(prefix: str, suffix: str = "") -> str | None | bool:
    """`False` for a hypothetical exception, `None` if unconditional, else the condition slug.

    "unless the source states it cannot Ignite" is an exception; "If/While you have Rage[,] you
    cannot Ignite" and "You cannot Ignite if you have Rage" hold under a condition.
    """
    if _EXCEPTION_RE.search(prefix):
        return False
    cond = _CONDITION_RE.search(prefix)
    if cond is not None:
        if _REPORTED_RE.search(cond.group(2)):
            return False
        head = "" if cond.group(1).lower() == "if" else "while_"
        return "conditional:" + ((head + _slug(cond.group(2)))[:48] or "unspecified")
    post = _POSTFIX_CONDITION_RE.search(suffix)
    if post is None:
        return None
    head = "" if post.group(1).lower() == "if" else f"{post.group(1).lower()}_"
    return "conditional:" + ((head + _slug(post.group(2)))[:48] or "unspecified")


def _r(
    rule_id: str,
    edge_type: str,
    pattern: str,
    dst: str | Callable[[re.Match[str]], str],
    **kw: object,
) -> TextRule:
    fn = dst if callable(dst) else (lambda _m, d=dst: d)
    return TextRule(rule_id, edge_type, re.compile(pattern), fn, **kw)  # type: ignore[arg-type]


def _pct(group: int, sign: float = 1.0) -> Callable[[re.Match[str]], float | None]:
    def fn(m: re.Match[str]) -> float | None:
        v = _num(m.group(group))
        return None if v is None else round(sign * v / 100.0, 4)

    return fn


def _count(group: int) -> Callable[[re.Match[str]], float | None]:
    return lambda m: _num(m.group(group))


def _ail(m: re.Match[str], group: int = 2) -> str:
    return (
        "q:"
        + _slug(m.group(group)).replace("damaging_ailments", "ailment").rstrip("s")
        + ("_magnitude")
    )


RULES: tuple[TextRule, ...] = (
    # inherits_weapon_or_hit
    _r(
        "add_damage_to_ailment",
        "inherits_weapon_or_hit",
        rf"adds? (\d+(?:\.\d+)?)% of (?:this \w+'s|its|the|your) (?:\w+ )?damage as "
        rf"(?:unscalable )?"
        rf"damage to (?:the |an? )?({_AILMENTS})",
        lambda m: _ail(m),
        gain=_pct(1),
    ),
    _r(
        "ailment_magnitude_from_hit",
        "inherits_weapon_or_hit",
        rf"({_AILMENTS})s? (?:inflicted|whose magnitude is computed) (?:by|from) (?:the )?igniting",
        "q:ignite_magnitude",
    ),
    # modifies_tag_or_conversion
    _r(
        "ailment_to_hit",
        "modifies_tag_or_conversion",
        rf"deals? (\d+(?:\.\d+)?)% of ({_AILMENTS}) magnitude as",
        lambda m: _ail(m),
        inbound=True,
        gain=_pct(1),
    ),
    _r(
        "cost_conversion",
        "modifies_tag_or_conversion",
        r"\b(?:mana|life) costs? (?:are )?converted to (life|mana)",
        lambda m: f"q:{_slug(m.group(1))}_cost",
    ),
    _r(
        "cost_modifier",
        "scales_per_stack_or_projectile",
        r"\b(?:increased|reduced|more|less) (?:mana |life )?costs? of skills\b|"
        r"\b(?:increased|reduced|more|less) skill (?:mana |life )?costs?\b",
        "q:skill_cost",
    ),
    _r(
        "conversion",
        "modifies_tag_or_conversion",
        r"\bconvert(?:s|ed)? \d+% of|\bas extra\b|\balso apply to you\b|\bcounts? as\b|"
        r"\btreated as\b|\bin place of\b|\battributed to\b|\bmodified by your damage modifiers\b|"
        r"\bcount as having\b",
        "q:tag_or_conversion",
    ),
    # scales_per_stack_or_projectile
    _r(
        "per_subject",
        "scales_per_stack_or_projectile",
        r"\b(?:per|for each|for every) (?:\d+(?:\.\d+)? )?(?:total )?"
        r"((?!second\b)[a-z]+(?: [a-z]+){0,3})",
        lambda m: _per(m.group(1)),
    ),
    _r(
        "fires_n",
        "scales_per_stack_or_projectile",
        r"\bfires? (\d+) (?:additional )?(?:fragments|projectiles|bolts|arrows)|"
        r"(\d+) fragments per shot",
        "q:projectile_count",
        gain=lambda m: _num(m.group(1) or m.group(2)),
    ),
    _r(
        "magnitude_amp",
        "scales_per_stack_or_projectile",
        rf"\b(?:increased|more) (?:magnitude of ({_AILMENTS})|({_AILMENTS}) magnitude)",
        lambda m: (
            "q:"
            + _slug(m.group(1) or m.group(2)).replace("damaging_ailments", "ailment").rstrip("s")
            + "_magnitude"
        ),
    ),
    _r(
        "per_quality_count",
        "scales_per_stack_or_projectile",
        r"^\s*[a-z][a-z0-9_%+]*(?:number_of|maximum|limit|additional|_count|chains|pierce)"
        r"[a-z0-9_%+]*\s*:\s*(\d+(?:\.\d+)?) per 1% quality\s*$",
        "q:quality_breakpoint",
        gain=_count(1),
    ),
    _r(
        "pierce_source",
        "scales_per_stack_or_projectile",
        r"\bchance to pierce\b|\bpierces? (?:an additional|all|\d+)\b|"
        r"\bcount as having pierced\b|\binherit its pierce count\b",
        "q:pierce",
    ),
    _r(
        "compound",
        "scales_per_stack_or_projectile",
        r"\bcompound|\bmultiplying (?:its|their) magnitude by",
        "q:per_stack",
    ),
    # consumes_resource
    _r(
        "consumes",
        "consumes_resource",
        rf"\bconsum(?:e|es|ing)s? (?:the |an? |all |\d+ |up to \d+ (?:additional )?)?"
        rf"(?:[a-z']+ ){{0,3}}?"
        rf"({_RESOURCES})\b",
        lambda m: _res(m.group(1)),
    ),
    _r(
        "consumable",
        "consumes_resource",
        rf"\b({_RESOURCES}) can be consumed",
        lambda m: _res(m.group(1)),
    ),
    _r(
        "spend",
        "consumes_resource",
        rf"\bspend(?:s|ing)? (?:\w+ )?({_RESOURCES})\b",
        lambda m: _res(m.group(1)),
    ),
    _r(
        "removes_pool",
        "consumes_resource",
        r"\bremoves? (\d+)% of (?:your )?(?:maximum )?(life|mana|energy shield)|"
        r"\bdrain(?:s|ing)? (?:the )?(life|mana)",
        lambda m: _res(m.group(2) or m.group(3)),
        gain=_pct(1, -1.0),
    ),
    _r(
        "gate_bypass",
        "consumes_resource",
        r"\binsufficient (mana|life|energy)\b",
        lambda m: _res(m.group(1)),
        condition="gate_bypass",
    ),
    _r(
        "detonate_area",
        "consumes_resource",
        r"\bcause (?:any )?(?:grenades?|oil|corpses?)\b[^.]*\bexplode",
        "res:detonatable",
    ),
    # produces_resource
    _r(
        "gain_resource",
        "produces_resource",
        rf"\bgains? (?:(\d+) )?(?:base )?(?:\w+ )?({_RESOURCES})\b(?! damage)",
        lambda m: _res(m.group(2)),
        gain=_count(1),
    ),
    _r(
        "grant_that_much",
        "produces_resource",
        rf"\binstead grant that much ({_RESOURCES})",
        lambda m: _res(m.group(1)),
    ),
    _r(
        "recovery",
        "produces_resource",
        r"\b(life|mana|energy shield)? ?(?:flasks? )?(?:used [a-z ]+ )?(?:apply )?"
        r"recover(?:y|s)?\b",
        lambda m: _res(m.group(1) or "recovery"),
    ),
    _r("revive", "produces_resource", r"\brevive", "res:minion"),
    _r(
        "ailment_apply",
        "produces_resource",
        r"\b(freeze|chill|shock|ignite|poison|bleed)(?:ing)? buildup\b|"
        r"\b(?:chance to|always) (freeze|chill|shock|ignite|poison|bleed)\b|"
        r"\b(freez|chill|shock|ignit|poison)(?:es|s|ing) enemies\b",
        lambda m: _res(
            {"freez": "freeze", "ignit": "ignite"}.get(
                (m.group(1) or m.group(2) or m.group(3)).lower(),
                (m.group(1) or m.group(2) or m.group(3)).lower(),
            )
        ),
    ),
    _r(
        "creates",
        "produces_resource",
        r"\bcreat(?:e|es|ing) (?:an? )?(?:\w+ ){0,2}?"
        r"(ground|remnants?|corpses?|ice crystals?|runes?)",
        lambda m: _res(m.group(1)),
    ),
    # triggers_on_event
    _r(
        "when_event",
        "triggers_on_event",
        r"\b(?:when|whenever|upon|on|once) "
        r"(?:(?:you|an|one|of|your|a|the|enemies|enemy|by)\s+){0,4}"
        r"(?:[a-z]+ ){0,2}?(killed|kill|death|dies|use|reaching|reach|hitting|hit|expir\w*|impact|"
        r"ignited|consum\w*|block\w*)\b",
        # Inflicting an ailment on an enemy cannot fire a self-ailment trigger.
        lambda m: (
            "ev:self_ignite"
            if m.group(1) == "ignited" and re.search(r"\byou (?:are|become) ignited$", m[0])
            else _event(m.group(1))
        ),
        inbound=True,
    ),
    _r(
        "reach_threshold",
        "triggers_on_event",
        r"\breach(?:ing|es)? (?:low|full|maximum) ",
        "ev:reach_threshold",
        inbound=True,
    ),
    _r(
        "on_kill",
        "triggers_on_event",
        r"\benem(?:y|ies) killed\b|\bon kill\b|\boverkill",
        "ev:kill",
        inbound=True,
    ),
    _r(
        "minion_life_drain",
        "triggers_on_event",
        r"\bremoves? (\d+)% of [^.]*\blife from (?:a |an |one )?(?:nearby )?minion",
        # Only a full-pool drain is lethal; partial Life removal is a nonlethal Life loss.
        lambda m: "ev:death" if (_num(m.group(1)) or 0) >= 100 else "q:minion_life_loss",
        gain=_pct(1),
    ),
    _r(
        "self_damage",
        "triggers_on_event",
        r"\btake (?:[a-z]+ )?damage equal to\b",
        "ev:hit",
        condition="self_damage",
    ),
    _r(
        "triggers_skill",
        "triggers_on_event",
        r"\btrigger(?:s|ing|ed)? (?:[\w']+ ){0,3}?(?:spells?|skills?|explosions?)\b|"
        r"\bsecondary explosion",
        "q:triggered_effect",
    ),
    _r(
        "hits_for_ailment",
        "triggers_on_event",
        rf"\bare hits for the purpose of inflicting ({_AILMENTS})",
        lambda m: _ail(m, 1),
    ),
    # stores_and_releases
    _r(
        "stores",
        "stores_and_releases",
        r"\bstores? (?:a |an )?(?:percentage|portion|\d+%)|\bstored\b|\babsorb(?:s|ed)?\b|"
        r"\binstead (?:that|the) damage feeds|\bdo not take damage from",
        "q:stored_value",
    ),
    _r(
        "releases",
        "stores_and_releases",
        r"\bexplodes?, dealing all the damage|\bunleash(?:es)? the stored|"
        r"\bconsumes the \w+ you've",
        "q:released_value",
    ),
    # copies_entity
    _r(
        "copies",
        "copies_entity",
        r"\bcop(?:y|ied|ies)\b|\bduplicat\w*|\badditional projectiles\b|\bcreated from another\b|"
        r"\b(?:grant|apply) their effects twice\b|\bcreate an additional\b",
        "q:copies",
    ),
    # caps_or_clamps
    _r(
        "max_equals",
        "caps_or_clamps",
        r"\bmaximum [a-z ]+ is equal to your maximum (life|mana|energy shield)",
        lambda m: "q:max_" + _slug(m.group(1)),
        bound=lambda m: "linked_maximum",
    ),
    _r(
        "reduced_maximum",
        "caps_or_clamps",
        rf"{_RANGE}% reduced maximum (life|mana|energy shield)",
        lambda m: "q:max_" + _slug(m.group(2)),
        gain=_pct(1, -1.0),
        bound=lambda m: "reduced_maximum",
    ),
    _r(
        "at_maximum",
        "caps_or_clamps",
        r"\breach(?:es|ing)? maximum\b|\bupon reaching maximum\b",
        "q:at_maximum",
        bound=lambda m: "at_maximum",
    ),
    _r(
        "extra_consume",
        "caps_or_clamps",
        r"\bconsumed (\d+) additional times?",
        "q:consume_limit",
        gain=_count(1),
        bound=lambda m: "extra_consume",
    ),
    _r(
        "hard_caps",
        "caps_or_clamps",
        r"\b(cannot|only one|limit \d+|maximum (?:of )?\d+|\d+ maximum|up to \d+|no maximum|"
        r"can only)\b",
        "q:cap",
        bound=lambda m: _slug(re.sub(r"\d+", "n", m.group(1))),
        skip_hypothetical=True,
    ),
    # persists_across_weapon_swap
    _r(
        "weapon_set",
        "persists_across_weapon_swap",
        r"\bweapon sets?\b|\bswap(?:ping)? (?:away|back|weapon)",
        "q:weapon_set_state",
    ),
    _r(
        "keeps_modifiers",
        "persists_across_weapon_swap",
        r"\bkeep the [a-z ]*modifiers\b|\bremain(?:s)? active\b",
        "q:weapon_set_state",
    ),
    # enables
    _r("supports", "enables", r"\bsupports? [a-z ]*?skills\b", "q:supported_skill"),
    _r(
        "additional_effect",
        "enables",
        r"\bgrants? [a-z ]*an additional effect\b",
        "q:alt_quality_effect",
    ),
)


def extract_line(
    src: str, line: str, extractor: str, evidence: Iterable[str] = ()
) -> list[MigEdge]:
    """Apply every template rule to one (name-masked) line; `src` is the owning eid/fid."""
    out: list[MigEdge] = []
    ev = tuple(dict.fromkeys(evidence)) or (line,)
    # The templates use lowercase grammar. Fold once for all rules, keeping the citation intact.
    line = line.lower()
    for rule in RULES:
        m = rule.pattern.search(line)
        while m:
            cond = (
                restriction_condition(line[: m.start()], line[m.end() :])
                if rule.skip_hypothetical
                else None
            )
            if cond is False:
                m = rule.pattern.search(line, m.end())
                continue
            dst = rule.dst(m)
            a, b = (dst, src) if rule.inbound else (src, dst)
            out.append(
                MigEdge(
                    a,
                    b,
                    rule.edge_type,
                    extractor,
                    ev,
                    gain=rule.gain(m) if rule.gain else None,
                    bound=rule.bound(m) if rule.bound else None,
                    condition=cond or rule.condition or rule.rule_id,
                    confidence=0.7,
                )
            )
            break
    return out


_GRANTS_SKILL_RE = re.compile(
    r"^grants skill: (?:level \([^)]*\) |level \d+ )?(.+)$", re.IGNORECASE
)


ENTITY_PLACEHOLDER = "ENTITYREF"


def entity_lines(entity: dict) -> list[str]:
    return [
        *entity.get("text", []),
        *entity.get("quality_text", []),
        *entity.get("alt_quality_text", []),
    ]


def name_masker(snapshot: dict) -> Callable[[str], str]:
    """Mask every snapshot entity name in a line so parsing is rename-invariant by design."""
    names = sorted(
        {e["name"] for e in snapshot["entities"] if e["name"].strip()}, key=len, reverse=True
    )
    if not names:
        return lambda line: line
    # Factor the common prefixes so each word tries only names with the same initial.
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(name[0], []).append(re.escape(name[1:]))
    choices = "|".join(re.escape(c) + "(?:" + "|".join(rest) + ")" for c, rest in groups.items())
    pattern = re.compile(r"(?<![\w'])(?:" + choices + r")(?![\w'])")
    return cache(lambda line: pattern.sub(ENTITY_PLACEHOLDER, line))


def extract_entity_text(
    entity: dict, name_to_eid: dict[str, str], mask: Callable[[str], str] = lambda s: s
) -> list[MigEdge]:
    eid = entity["eid"]
    out: list[MigEdge] = []
    for line in entity_lines(entity):
        out.extend(extract_line(eid, mask(line), "stat_template", (line,)))
        m = _GRANTS_SKILL_RE.match(line.strip())
        if m:
            target = name_to_eid.get(m.group(1).strip().lower(), "q:granted_skill")
            out.append(
                MigEdge(
                    eid,
                    target,
                    "enables",
                    "stat_template",
                    (line,),
                    condition="grants_skill",
                    confidence=0.9,
                )
            )
    return out


def link_alt_quality(snapshot: dict, edges: Iterable[MigEdge]) -> list[MigEdge]:
    """`grants ... an additional effect` enablers point at every entity with alt-quality text."""
    holders = [e for e in snapshot["entities"] if e.get("alt_quality_text")]
    out = []
    for edge in edges:
        if edge.type == "enables" and edge.dst == "q:alt_quality_effect":
            for h in holders:
                if h["eid"] != edge.src:
                    out.append(
                        MigEdge(
                            edge.src,
                            h["eid"],
                            "enables",
                            edge.extractor,
                            (*edge.evidence, h["alt_quality_text"][0]),
                            condition="alt_quality_unlock",
                            confidence=0.5,
                        )
                    )
    return out
