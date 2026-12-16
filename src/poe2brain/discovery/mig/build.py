# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Assemble the Layer 1 MIG for one spoiler-free snapshot."""

from __future__ import annotations

from pathlib import Path

from poe2brain.discovery.mig.extract_glossary import extract_engine_behavior, extract_glossary
from poe2brain.discovery.mig.extract_statid import extract_entity_statids
from poe2brain.discovery.mig.extract_text import (
    extract_entity_text,
    link_alt_quality,
    name_masker,
)
from poe2brain.discovery.mig.extract_types import extract_entity_types, link_resources
from poe2brain.discovery.mig.graph import MechanicGraph
from poe2brain.discovery.mig.pob2_blindspot import blindspot_edges, load_blindspots


def build_mig(
    snapshot: dict, *, pob2_src: Path | None = None, use_pob2: bool = True
) -> MechanicGraph:
    """Build the typed MIG; keys only on eids/fids, text templates, stat ids and skill types."""
    graph = MechanicGraph()
    name_to_eid = {e["name"].strip().lower(): e["eid"] for e in snapshot["entities"]}
    for ent in snapshot["entities"]:
        graph.add_node(ent["eid"], kind=ent["kind"])
    for fact in snapshot.get("mechanics_facts", []):
        graph.add_node(fact["fid"], kind=fact["fact_class"])
    mask = name_masker(snapshot)
    text_edges = [
        e for ent in snapshot["entities"] for e in extract_entity_text(ent, name_to_eid, mask)
    ]
    graph.extend(text_edges)
    graph.extend(link_alt_quality(snapshot, text_edges))
    for ent in snapshot["entities"]:
        graph.extend(extract_entity_statids(ent))
        graph.extend(extract_entity_types(ent))
    graph.extend(extract_glossary(snapshot, mask))
    graph.extend(extract_engine_behavior(snapshot, mask))
    graph.extend(link_resources(graph.edges))
    spots = load_blindspots(pob2_src) if use_pob2 else None
    if spots is not None:
        graph.extend(blindspot_edges(snapshot, spots, mask))
    graph.meta = {
        "snapshot_id": snapshot.get("snapshot_id"),
        "rules_epoch": snapshot.get("rules_context", {}).get("rules_epoch"),
        "pob2_blindspot": {
            "available": bool(spots and spots.available),
            "reason": None
            if spots and spots.available
            else (spots.reason if spots else "disabled"),
        },
        "edge_type_counts": graph.type_counts(),
    }
    return graph
