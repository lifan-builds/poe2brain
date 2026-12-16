# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared generator context: entity read/write ports over MIG quantities, links and grounding.

Every generator reads only the MIG (eids, fids, abstract `q:`/`ev:`/`res:` nodes, edge types,
gains, bounds, conditions) plus verbatim snapshot lines for evidence. Entity names are never read.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from poe2brain.discovery.mig.extract_text import restriction_condition
from poe2brain.discovery.mig.graph import MechanicGraph, MigEdge

ABSTRACT = ("q:", "ev:", "res:")
# Above this fanout an event is too common for two listeners to imply a connection.
MAX_LISTENERS = 24
MAX_FANOUT = 16
MAX_NEIGHBORS = 8
# Abstract supertypes. Generic and specific quantities interact (a writer of the supertype feeds
# readers of any subtype; a subtype writer feeds readers of the supertype), but sibling subtypes
# never match through their shared parent.
SUPERTYPES: dict[str, tuple[str, ...]] = {
    "q:ailment_magnitude": (
        "q:ignite_magnitude",
        "q:bleeding_magnitude",
        "q:bleed_magnitude",
        "q:poison_magnitude",
    ),
    "q:skill_cost": ("q:life_cost", "q:mana_cost"),
    "ev:kill": ("ev:death",),
}
# Property-only nodes: shared by most entities, carry no directed flow between two entities.
PROPERTY_NODES = frozenset(
    {
        "q:tag_or_conversion",
        "q:cap",
        "q:weapon_set_state",
        "q:pob2_unmodeled_mod",
        "q:pob2_unmapped_stat",
        "q:per_stat",
        "q:per_count",
        "ev:stat_event",
        "ev:event",
        "res:recovery",
        "q:socketed_skill",
        "q:supported_skill",
        "q:granted_skill",
        "q:alt_quality_effect",
        "q:at_maximum",
        "q:quality_breakpoint",
    }
)
_CLAUSE_RE = re.compile(r"[^.;]+")
_NEGATED_RE = re.compile(r"\bcannot (?:inflict |apply |build up |be |deal )?([a-z]+)", re.I)


def _tokens(node: str) -> set[str]:
    return {t.rstrip("s") for t in re.split(r"[:_]", node) if t}


_AILMENT_STATES = ("freeze", "ignite", "shock", "chill", "poison", "bleed")


def _equivalents(node: str) -> set[str]:
    """Same concept under another node kind (an ailment state is both a resource and an event)."""
    out = {node}
    head, _, name = node.partition(":")
    if name in _AILMENT_STATES and head in ("res", "ev"):
        out.add(("ev:" if head == "res" else "res:") + name)
    return out


def _write_matches(node: str) -> set[str]:
    """Reader nodes a writer of `node` feeds: itself, its supertype or its subtypes."""
    out = _equivalents(node)
    for sup, subs in SUPERTYPES.items():
        if node == sup:
            out.update(subs)
        elif node in subs:
            out.add(sup)
    return out


def reads_of_per(node: str) -> set[str]:
    """`q:per_life_cost` reads `q:life_cost`; `q:per_mana_spent` reads `res:mana` spent."""
    subj = node[len("q:per_") :]
    head = subj.split("_")[0]
    return {f"q:{subj}", f"res:{subj}", f"res:{head}", f"ev:{subj}"}


@dataclass
class Port:
    node: str
    edge: MigEdge
    role: str  # "write" | "read"


@dataclass
class Link:
    src: str
    dst: str
    node: str
    weight: float
    edges: tuple[MigEdge, ...]
    kind: str = "flow"  # "flow" | "co" (co-listeners) | "direct"

    @property
    def directed(self) -> bool:
        return self.kind != "co" and self.weight > 0


@dataclass
class Context:
    snapshot: dict
    graph: MechanicGraph
    eids: list[str]
    kinds: dict[str, str]
    skill_types: dict[str, list[str]]
    corpus: dict[str, set[str]]
    fact_by_statement: dict[str, str]
    writes: dict[str, list[Port]] = field(default_factory=lambda: defaultdict(list))
    reads: dict[str, list[Port]] = field(default_factory=lambda: defaultdict(list))
    props: dict[str, list[MigEdge]] = field(default_factory=lambda: defaultdict(list))
    idf: dict[str, float] = field(default_factory=dict)
    links: dict[tuple[str, str], list[Link]] = field(default_factory=dict)
    blocked: dict[str, set[str]] = field(default_factory=dict)
    incident: dict[str, list[MigEdge]] = field(default_factory=lambda: defaultdict(list))
    incoming: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def entity_edges(self, eid: str) -> list[MigEdge]:
        return self.incident[eid]

    def link_weight(self, a: str, b: str) -> float:
        return sum(lk.weight for lk in self.links.get((a, b), []))

    def strong_neighbors(self, min_weight: float = 0.6) -> dict[str, list[str]]:
        """Specific directed flows for path search. A resource join repeats its flow."""
        fanout = Counter(
            (a, lk.node) for (a, _), links in self.links.items() for lk in links if lk.directed
        )
        ranked = defaultdict(list)
        for (a, b), links in self.links.items():
            weight = sum(
                lk.weight for lk in links if lk.directed and fanout[a, lk.node] <= MAX_FANOUT
            )
            if weight and weight >= min_weight:
                ranked[a].append((-weight, b))
        return {a: [b for _, b in sorted(row)[:MAX_NEIGHBORS]] for a, row in ranked.items()}

    def port_nodes(self, eid: str) -> frozenset[str]:
        return frozenset(f"{p.role}:{p.node}" for p in (*self.writes[eid], *self.reads[eid]))

    def lookalike(self, a: str, b: str, threshold: float = 0.5) -> bool:
        """Near-duplicate entities (same read/write ports); composing them is rarely novel."""
        pa, pb = self.port_nodes(a), self.port_nodes(b)
        if not pa or not pb:
            return False
        return len(pa & pb) / len(pa | pb) >= threshold


def line_key(line: str) -> str:
    return " ".join(line.split()).lower()


def _role(edge: MigEdge, eid: str) -> tuple[str, str] | None:
    """(role, node) of `eid` on `edge`, or None for property-only edges."""
    t = edge.type
    if edge.dst == eid:
        other = edge.src
        if other.startswith(ABSTRACT) and t in ("triggers_on_event", "modifies_tag_or_conversion"):
            return "read", other
        return None
    other = edge.dst
    if not other.startswith(ABSTRACT):
        return None
    if t in ("bypasses_pob2_stat_id", "persists_across_weapon_swap", "enables"):
        return None
    if t == "consumes_resource":
        return "read", other
    if t == "scales_per_stack_or_projectile" and other.startswith("q:per_"):
        return "read", other
    if t == "caps_or_clamps":
        if edge.bound == "linked_maximum":
            return "read", other
        if edge.bound == "reduced_maximum":
            return "write", other
        return None
    return "write", other


def ground_line(edge: MigEdge, eid: str, ctx: Context) -> str | None:
    lines = ctx.corpus.get(eid, set())
    return next((ln for ln in edge.evidence if line_key(ln) in lines), None)


def chain_edge(edge: MigEdge, ctx: Context, owner: str | None = None) -> dict | None:
    """Hypothesis chain edge citing a complete source line; fact-derived edges move to the fid."""
    src, dst = edge.src, edge.dst
    refs = [r for r in (src, dst) if r in ctx.corpus]
    cited = [ln for r in refs if (ln := ground_line(edge, r, ctx))]
    if refs and len(cited) == len(refs):
        return {"src": src, "dst": dst, "type": edge.type, "evidence_lines": cited}
    fid = next(
        (ctx.fact_by_statement[ln] for ln in edge.evidence if ln in ctx.fact_by_statement), None
    )
    if fid is None:
        return None
    eid = owner or next((r for r in (src, dst) if r in ctx.corpus), None)
    stmt = next(ln for ln in edge.evidence if ln in ctx.fact_by_statement)
    s, d = (fid, dst) if src == eid else (src, fid)
    return {"src": s, "dst": d, "type": edge.type, "evidence_lines": [stmt]}


def negated_concepts(edges: list[MigEdge]) -> set[str]:
    """Unconditional `cannot X` restrictions of an entity (never_ignite-style pruner input).

    Each `cannot X` clause is judged on its own (`;`/`.` delimited), so a conditional clause
    sharing a line with an unconditional one ("Cannot Ignite; cannot Freeze if you have Rage")
    only blocks the unconditional concept. Evidence lines stay whole for citations.
    """
    out: set[str] = set()
    for e in edges:
        if e.type != "caps_or_clamps" or e.bound != "cannot":
            continue
        for ln in e.evidence:
            for clause in _CLAUSE_RE.findall(ln):
                for m in _NEGATED_RE.finditer(clause):
                    if restriction_condition(clause[: m.start()], clause[m.end() :]) is None:
                        out.add(m.group(1).lower().rstrip("s"))
    return out


def build_context(snapshot: dict, graph: MechanicGraph) -> Context:
    ents = snapshot["entities"]
    corpus = {
        e["eid"]: {
            line_key(x)
            for x in (
                *e.get("text", []),
                *e.get("quality_text", []),
                *e.get("alt_quality_text", []),
                *e.get("stat_ids", []),
            )
        }
        for e in ents
    }
    facts = snapshot.get("mechanics_facts", [])
    corpus.update({f["fid"]: {line_key(f["statement"])} for f in facts})
    ctx = Context(
        snapshot=snapshot,
        graph=graph,
        eids=[e["eid"] for e in ents],
        kinds={e["eid"]: e["kind"] for e in ents},
        skill_types={e["eid"]: list(e.get("skill_types", [])) for e in ents},
        corpus=corpus,
        fact_by_statement={f["statement"]: f["fid"] for f in facts},
    )
    eidset = set(ctx.eids)
    edges = graph.edges
    for e in edges:
        for eid in (e.src, e.dst):
            if eid not in eidset:
                continue
            ctx.incident[eid].append(e)
            rn = _role(e, eid)
            if rn is None:
                ctx.props[eid].append(e)
                continue
            role, node = rn
            if node in PROPERTY_NODES:
                ctx.props[eid].append(e)
                continue
            nodes = reads_of_per(node) if node.startswith("q:per_") and role == "read" else {node}
            expand = _write_matches if role == "write" else _equivalents
            for n in sorted(nodes):
                for key in sorted(expand(n)):
                    (ctx.writes if role == "write" else ctx.reads)[eid].append(Port(key, e, role))
    for eid in ctx.eids:
        neg = negated_concepts(ctx.props[eid] + [p.edge for p in ctx.writes[eid]])
        if neg:
            ctx.blocked[eid] = neg
            ctx.writes[eid] = [p for p in ctx.writes[eid] if not neg & _tokens(p.node)]
    # A ubiquitous glossary definition describes a general rule. Merely mentioning
    # its term doesn't make every such entity a producer (e.g. every charge spender).
    inherited = Counter(
        p.node
        for ports in ctx.writes.values()
        for p in ports
        if p.edge.extractor == "keyword_glossary"
    )
    touch: dict[str, set[str]] = defaultdict(set)
    for ent in ents:
        eid = ent["eid"]
        ctx.writes[eid] = [
            p
            for p in ctx.writes[eid]
            if not (p.edge.extractor == "keyword_glossary" and inherited[p.node] > MAX_FANOUT)
            # Private pools cannot feed other skills' resource costs.
            and not (p.node == "res:energy" and "GeneratesEnergy" in ctx.skill_types[eid])
            and not (p.node == "res:charge" and "charm" in ent.get("tags", []))
        ]
        for p in (*ctx.writes[eid], *ctx.reads[eid]):
            touch[p.node].add(eid)
    n = max(len(ctx.eids), 1)
    ctx.idf = {node: math.log(1.0 + n / (1.0 + len(es))) for node, es in touch.items()}
    readers: dict[str, list[tuple[str, Port]]] = defaultdict(list)
    for eid in ctx.eids:
        for p in ctx.reads[eid]:
            readers[p.node].append((eid, p))
    # Prefer a grounding line over an abstract skill-type match on the same port.
    for rs in readers.values():
        rs.sort(key=lambda pair: pair[1].edge.extractor == "skill_types_rpn")
    for a in ctx.eids:
        for wp in sorted(ctx.writes[a], key=lambda p: p.edge.extractor == "skill_types_rpn"):
            for b, rp in readers.get(wp.node, []):
                if a == b:
                    continue
                key = (a, b)
                lks = ctx.links.setdefault(key, [])
                if any(lk.node == wp.node for lk in lks):
                    continue
                weight = ctx.idf[wp.node]
                if "skill_types_rpn" in (wp.edge.extractor, rp.edge.extractor):
                    weight *= min(wp.edge.confidence, rp.edge.confidence)
                lks.append(Link(a, b, wp.node, weight, (wp.edge, rp.edge)))
    for node, rs in readers.items():
        if not node.startswith("ev:") or len({eid for eid, _ in rs}) > MAX_LISTENERS:
            continue
        # co-listeners: effects reacting to the same event compose on every occurrence
        for a, ap in rs:
            for b, bp in rs:
                if a == b:
                    continue
                lks = ctx.links.setdefault((a, b), [])
                if not any(lk.node == node for lk in lks):
                    lks.append(Link(a, b, node, 0.5 * ctx.idf[node], (ap.edge, bp.edge), kind="co"))
    for e in edges:
        if e.src in eidset and e.dst in eidset and e.src != e.dst:
            # resource link (consumer -> producer) and enables (enabler -> enabled)
            a, b = (e.dst, e.src) if e.type == "consumes_resource" else (e.src, e.dst)
            res = (e.condition or "").partition("resource_link:")[2]
            if res and not any(p.node == res for p in ctx.writes[a]):
                continue  # the producer's write of this resource was pruned by a restriction
            lks = ctx.links.setdefault((a, b), [])
            node = f"direct:{e.type}"
            if not any(lk.node == node for lk in lks):
                # Resource joins cite both endpoints of an existing flow. Keep the
                # evidence without counting the same quantity twice in the ranking.
                weight = 0.0 if res else 1.0
                lks.append(Link(a, b, node, weight, (e,), kind="direct"))
    for a, b in ctx.links:
        ctx.incoming[b].append(a)
    return ctx
