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


def _mentions(term: str, lines: list[str]) -> str | None:
    pat = re.compile(rf"(?<![\w']){re.escape(term)}(?:s|ed|d)?(?![\w'])", re.IGNORECASE)
    return next((ln for ln in lines if pat.search(ln)), None)


def extract_glossary(snapshot: dict, mask: Callable[[str], str] = _identity) -> list[MigEdge]:
    out: list[MigEdge] = []
    for fact in snapshot.get("mechanics_facts", []):
        if fact["fact_class"] != "glossary":
            continue
        rules = fact_rule_edges(fact, fact["fid"], "keyword_glossary", mask)
        out.extend(rules)
        for ent in snapshot["entities"]:
            raw = entity_lines(ent)
            hit = _mentions(fact["term"], [mask(ln) for ln in raw])
            if hit is None:
                continue
            line = raw[[mask(ln) for ln in raw].index(hit)]
            out.append(
                MigEdge(
                    fact["fid"],
                    ent["eid"],
                    "enables",
                    "keyword_glossary",
                    (fact["statement"], line),
                    condition="mentions_term",
                    confidence=0.5,
                )
            )
            for r in rules:
                src, dst = (ent["eid"], r.dst) if r.src == fact["fid"] else (r.src, ent["eid"])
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
