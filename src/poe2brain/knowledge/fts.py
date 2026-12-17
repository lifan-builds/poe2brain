# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared FTS5 tokenization for the stdlib CLI and the knowledge service."""

from __future__ import annotations

import re

POSSESSIVE_RE = re.compile(r"['\u2019]s\b", re.IGNORECASE)
TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "from",
        "not",
        "or",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "how",
        "does",
        "do",
        "what",
        "why",
        "can",
        "poe",
        "poe1",
        "poe2",
        "work",
        "works",
    }
)

SPELLING_SYNONYMS: dict[str, str] = {
    "armor": "armour",
    "armour": "armor",
    "defense": "defence",
    "defence": "defense",
    "defenses": "defences",
    "defences": "defenses",
    "homogenizing": "homogenising",
    "homogenising": "homogenizing",
    "homogenize": "homogenise",
    "homogenise": "homogenize",
    "crystallization": "crystallisation",
    "crystallisation": "crystallization",
    "catalyzing": "catalysing",
    "catalysing": "catalyzing",
    "scepter": "sceptre",
    "sceptre": "scepter",
    "scepters": "sceptres",
    "sceptres": "scepters",
    "jeweler": "jeweller",
    "jeweller": "jeweler",
    "jewelers": "jewellers",
    "jewellers": "jewelers",
    "color": "colour",
    "colour": "color",
}

TOPIC_ABBREVIATIONS: dict[str, str] = {
    "ci": "Chaos Inoculation",
    "eb": "Eldritch Battery",
    "mom": "Mind Over Matter",
    "aof": "Avatar of Fire",
    "es": "Energy Shield",
    "coc": "Cast on Critical meta energy",
    "6l": "uncut gems jewellers sockets",
    "6-link": "uncut gems jewellers sockets",
    "six-link": "uncut gems jewellers sockets",
}


def extract_query_tokens(query: str) -> list[str]:
    normalized = query.replace("\u2019", "'").replace("\u2018", "'")
    depossessed = POSSESSIVE_RE.sub("", normalized)
    raw_tokens = TOKEN_RE.findall(depossessed)
    expanded: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in TOPIC_ABBREVIATIONS and len(raw_tokens) <= 3:
            expanded.extend(TOKEN_RE.findall(TOPIC_ABBREVIATIONS[low]))
        else:
            expanded.append(tok)
    return expanded


def fts_clauses(
    tokens: list[str], stopwords: frozenset[str], synonyms: dict[str, str]
) -> list[str]:
    """Quote unique query terms and keep spelling alternatives in the same group."""
    filtered = [t for t in tokens if t.lower() not in stopwords]
    active_tokens = filtered if filtered else tokens

    clauses: list[str] = []
    seen: set[str] = set()
    for tok in active_tokens:
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        alt = synonyms.get(low)
        if alt and alt != low:
            seen.add(alt)
            clauses.append(f'("{low}" OR "{alt}")')
        else:
            clauses.append(f'"{low}"')
    return clauses
