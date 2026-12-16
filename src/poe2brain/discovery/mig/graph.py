# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Directed typed multigraph over snapshot eids, fids and abstract quantities."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

EDGE_TYPES: tuple[str, ...] = (
    "produces_resource",
    "consumes_resource",
    "triggers_on_event",
    "inherits_weapon_or_hit",
    "modifies_tag_or_conversion",
    "persists_across_weapon_swap",
    "bypasses_pob2_stat_id",
    "scales_per_stack_or_projectile",
    "stores_and_releases",
    "copies_entity",
    "caps_or_clamps",
    "enables",
)
EXTRACTORS: tuple[str, ...] = (
    "stat_template",
    "stat_id_token",
    "skill_types_rpn",
    "keyword_glossary",
    "pob2_modcache_nil",
    "pob2_statmap_missing",
    "engine_behavior_fact",
)
ABSTRACT_PREFIXES: tuple[str, ...] = ("q:", "ev:", "res:")

EdgeKey = tuple[str, str, str, str, float | None, str | None, str | None]


@dataclass(frozen=True)
class MigEdge:
    src: str
    dst: str
    type: str
    extractor: str
    evidence: tuple[str, ...]
    gain: float | None = None
    bound: str | None = None
    condition: str | None = None
    confidence: float = 0.6

    def __post_init__(self) -> None:
        if self.type not in EDGE_TYPES:
            raise ValueError(f"Unknown MIG edge type: {self.type}")
        if self.extractor not in EXTRACTORS:
            raise ValueError(f"Unknown MIG extractor: {self.extractor}")
        if not self.evidence:
            raise ValueError("MIG edges require verbatim evidence")

    @property
    def key(self) -> EdgeKey:
        return (
            self.src,
            self.dst,
            self.type,
            self.extractor,
            self.gain,
            self.bound,
            self.condition,
        )

    def to_json(self) -> dict:
        return {
            "src": self.src,
            "dst": self.dst,
            "type": self.type,
            "gain": self.gain,
            "bound": self.bound,
            "condition": self.condition,
            "extractor": self.extractor,
            "evidence": list(self.evidence),
            "confidence": self.confidence,
        }


@dataclass
class MechanicGraph:
    nodes: dict[str, dict] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    _edges: dict[EdgeKey, MigEdge] = field(default_factory=dict)

    def add_node(self, nid: str, **attrs: object) -> None:
        self.nodes.setdefault(nid, {}).update(attrs)

    def add(self, edge: MigEdge) -> None:
        prev = self._edges.get(edge.key)
        if prev is None:
            self._edges[edge.key] = edge
            for nid in (edge.src, edge.dst):
                self.nodes.setdefault(nid, {})
            return
        merged = tuple(dict.fromkeys((*prev.evidence, *edge.evidence)))
        self._edges[edge.key] = MigEdge(
            prev.src,
            prev.dst,
            prev.type,
            prev.extractor,
            merged,
            prev.gain,
            prev.bound,
            prev.condition,
            max(prev.confidence, edge.confidence),
        )

    def extend(self, edges: Iterable[MigEdge]) -> None:
        for edge in edges:
            self.add(edge)

    @property
    def edges(self) -> list[MigEdge]:
        return sorted(self._edges.values(), key=lambda e: tuple(str(x) for x in e.key))

    def __iter__(self) -> Iterator[MigEdge]:
        return iter(self.edges)

    def __len__(self) -> int:
        return len(self._edges)

    def of_type(self, edge_type: str) -> list[MigEdge]:
        return [e for e in self.edges if e.type == edge_type]

    def touching(self, nid: str) -> list[MigEdge]:
        return [e for e in self.edges if nid in (e.src, e.dst)]

    def successors(self, nid: str) -> list[MigEdge]:
        return [e for e in self.edges if e.src == nid]

    def predecessors(self, nid: str) -> list[MigEdge]:
        return [e for e in self.edges if e.dst == nid]

    def edge_keys(self) -> frozenset[EdgeKey]:
        return frozenset(self._edges)

    def type_counts(self) -> dict[str, int]:
        counts = dict.fromkeys(EDGE_TYPES, 0)
        for e in self._edges.values():
            counts[e.type] += 1
        return counts

    def to_json(self) -> dict:
        return {"meta": self.meta, "nodes": self.nodes, "edges": [e.to_json() for e in self.edges]}
