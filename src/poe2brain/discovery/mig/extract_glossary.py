# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Keyword glossary + neutral engine-behavior facts -> engine rule nodes and entity edges.

Glossary facts become rule nodes (`fid`) whose statements are parsed with the same template
rules as entity text. Any entity whose text mentions the glossary term inherits those rule edges
(the term comes from the snapshot fact itself). Engine-behavior facts apply to their
`applies_to_eids` set.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable

from poe2brain.discovery.mig.extract_text import entity_lines, extract_line
from poe2brain.discovery.mig.graph import MigEdge


def _sentences(statement: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", statement) if s.strip()]


def _identity(line: str) -> str:
    return line


def fact_rule_edges(
    fact: dict, src: str, extractor: str, mask: Callable[[str], str] = _identity
) -> list[MigEdge]:
    return [
        e
        for sent in _sentences(fact["statement"])
        for e in extract_line(src, mask(sent), extractor, (fact["statement"],))
    ]


def _mentions(entities: list[dict], terms: set[str], mask: Callable[[str], str]) -> dict:
    """Index the first original line per term and entity, including overlapping terms."""
    by_word: dict[str, list[tuple[str, re.Pattern]]] = defaultdict(list)
    for term in terms:
        pattern = re.compile(rf"(?<![\w']){re.escape(term)}(?:s|ed|d)?(?![\w'])", re.I)
        first = re.match(r"\w+", term)
        word = first[0].lower() if first else ""
        for suffix in ("", "s", "ed", "d") if word == term.lower() else ("",):
            by_word[word + suffix].append((term, pattern))
    hits: dict[str, dict[str, str]] = defaultdict(dict)
    for ent in entities:
        for raw in entity_lines(ent):
            masked = mask(raw)
            words = set(re.findall(r"(?<![\w'])\w+", masked.lower()))
            for word in words | {""}:  # Non-word initial terms still need an exact check.
                for term, pattern in by_word.get(word, ()):
                    if pattern.search(masked):
                        hits[term].setdefault(ent["eid"], raw)
    return hits


def extract_glossary(snapshot: dict, mask: Callable[[str], str] = _identity) -> list[MigEdge]:
    out: list[MigEdge] = []
    facts = [f for f in snapshot.get("mechanics_facts", []) if f["fact_class"] == "glossary"]
    if not facts:
        return out
    hits = _mentions(snapshot["entities"], {f["term"] for f in facts}, mask)
    for fact in facts:
        rules = fact_rule_edges(fact, fact["fid"], "keyword_glossary", mask)
        out.extend(rules)
        for eid, line in hits[fact["term"]].items():
            out.append(
                MigEdge(
                    fact["fid"],
                    eid,
                    "enables",
                    "keyword_glossary",
                    (fact["statement"], line),
                    condition="mentions_term",
                    confidence=0.5,
                )
            )
            for r in rules:
                src, dst = (eid, r.dst) if r.src == fact["fid"] else (r.src, eid)
                out.append(
                    MigEdge(
                        src,
                        dst,
                        r.type,
                        "keyword_glossary",
                        (*r.evidence, line),
                        r.gain,
                        r.bound,
                        r.condition,
                        0.5,
                    )
                )
    return out


def extract_engine_behavior(
    snapshot: dict, mask: Callable[[str], str] = _identity
) -> list[MigEdge]:
    out: list[MigEdge] = []
    for fact in snapshot.get("mechanics_facts", []):
        if fact["fact_class"] == "glossary":
            continue
        for eid in fact.get("applies_to_eids", []):
            out.extend(fact_rule_edges(fact, eid, "engine_behavior_fact", mask))
    return out
