# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Guide URL matching, passive share payloads and Maxroll allocation history."""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.pob.guide_xml import (
    GuideBuildSpec,
    _norm_key,
    encode_pob2_xml_to_code,
    synthesize_pob2_xml,
)

GuideSourceKind = Literal[
    "mobalytics_guide", "maxroll_planner", "passive_tree_url", "d2core_planner"
]

MOBALYTICS_BUILD_URL_RE = re.compile(
    r"^https?://(?:www\.)?mobalytics\.gg/poe-2/(?:profile/[^/?#]+/)?builds/([^/?#]+)(?:/[^?#]*)?$",
    re.IGNORECASE,
)
MAXROLL_PLANNER_URL_RE = re.compile(
    r"^https?://(?:www\.)?maxroll\.gg/poe2/planner/([A-Za-z0-9_-]+)/?$",
    re.IGNORECASE,
)
MAXROLL_GUIDE_URL_RE = re.compile(
    r"^https?://(?:www\.)?maxroll\.gg/poe2/build-guides/([^/?#]+)/?$",
    re.IGNORECASE,
)
PASSIVE_TREE_URL_RE = re.compile(
    r"^https?://(?:www\.)?(?:pathofexile2?\.com|poe2db\.tw)/"
    r"(?:[a-z]{2}(?:-[a-z]{2})?/|poe2/)?"
    r"(?:fullscreen-)?passive-skill-tree/(?:[^/?#]+/)*([A-Za-z0-9_=-]{8,})/?$",
    re.IGNORECASE,
)
# Any d2core.com planner path routes to the d2core importer, which rejects non-PoE2 games.
D2CORE_PLANNER_URL_RE = re.compile(
    r"^https?://(?:www\.)?d2core\.com/(?:[a-z0-9]+/)?planner/*$",
    re.IGNORECASE,
)


class GuideImportError(ValueError):
    """Structured error raised when a third-party PoE2 guide/planner URL cannot be imported."""

    def __init__(
        self,
        message: str,
        *,
        site: str,
        url: str,
        reason: str,
        hint: str = "",
    ) -> None:
        self.site = site
        self.url = url
        self.reason = reason
        self.hint = hint
        full_msg = f"[{site}:{reason}] {message}"
        if hint:
            full_msg = f"{full_msg} Hint: {hint}"
        super().__init__(full_msg)


@dataclass(slots=True)
class GuideImportResult:
    source_kind: GuideSourceKind
    resolved_url: str
    pob_xml: str
    pob_code: str
    build_name: str
    notes: list[str] = field(default_factory=list)


def match_guide_url(
    url: str,
) -> (
    tuple[
        Literal[
            "mobalytics_guide",
            "maxroll_planner",
            "maxroll_guide",
            "passive_tree_url",
            "d2core_planner",
        ],
        str,
        str | None,
    ]
    | None
):
    """Return `(kind, slug_or_id, variant_hint)` for guide/planner or passive-tree share URLs."""
    raw = url.strip()
    if "://" not in raw:
        return None
    parsed = urlparse(raw)
    clean_no_qs = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    if D2CORE_PLANNER_URL_RE.match(clean_no_qs):
        qs = parse_qs(parsed.query)
        return ("d2core_planner", (qs.get("bd") or [""])[0], (qs.get("var") or [None])[0])
    variant_hint: str | None = parsed.fragment.strip() or None
    if not variant_hint and parsed.query:
        qs = parse_qs(parsed.query)
        for key in ("variant", "step", "profile", "tab"):
            vals = qs.get(key)
            if vals and vals[0].strip():
                variant_hint = vals[0].strip()
                break

    m_moba = MOBALYTICS_BUILD_URL_RE.match(clean_no_qs)
    if m_moba:
        return ("mobalytics_guide", m_moba.group(1), variant_hint)
    m_plan = MAXROLL_PLANNER_URL_RE.match(clean_no_qs)
    if m_plan:
        return ("maxroll_planner", m_plan.group(1), variant_hint)
    m_guide = MAXROLL_GUIDE_URL_RE.match(clean_no_qs)
    if m_guide:
        return ("maxroll_guide", m_guide.group(1), variant_hint)
    m_tree = PASSIVE_TREE_URL_RE.match(clean_no_qs)
    if m_tree:
        return ("passive_tree_url", m_tree.group(1), variant_hint)
    return None


def is_passive_tree_share_url(url: str) -> bool:
    """Return True for GGG (`pathofexile*.com`) or `poe2db.tw` passive-skill-tree share URLs."""
    matched = match_guide_url(url)
    return matched is not None and matched[0] == "passive_tree_url"


def _decode_tree_payload(token: str, url: str) -> tuple[int, int, int, list[int], dict[int, int]]:
    """Read the big-endian version, class, ascendancy bits, nodes and mastery selections."""
    padded = token + ("=" * ((4 - len(token) % 4) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise GuideImportError(
            "Invalid base64 payload in passive-skill-tree URL.",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        ) from exc

    if len(raw) < 6:
        raise GuideImportError(
            f"Passive tree link payload too short ({len(raw)} bytes).",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        )

    ver = int.from_bytes(raw[0:4], "big")
    if ver > 6:
        raise GuideImportError(
            f"Unsupported passive tree URL format version ({ver}).",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        )

    class_id = raw[4]
    ascendancy_bits = raw[5] if ver >= 4 else 0

    node_ids: list[int] = []
    mastery_selections: dict[int, int] = {}
    if ver >= 5:
        if len(raw) < 7:
            raise GuideImportError(
                "Truncated passive tree URL (missing node count byte).",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        node_count = raw[6]
        nodes_end = 7 + (node_count * 2)
        if nodes_end > len(raw):
            raise GuideImportError(
                f"Truncated passive tree URL (expected {node_count} nodes, got {len(raw)} bytes).",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        for offset in range(7, nodes_end, 2):
            node_ids.append(int.from_bytes(raw[offset : offset + 2], "big"))
        pos = nodes_end
        if pos < len(raw):
            cluster_count = raw[pos]
            cluster_end = pos + 1 + (cluster_count * 2)
            if cluster_end <= len(raw):
                for offset in range(pos + 1, cluster_end, 2):
                    node_ids.append(int.from_bytes(raw[offset : offset + 2], "big") + 65536)
                pos = cluster_end
        if ver >= 6 and pos < len(raw):
            mastery_count = raw[pos]
            mastery_end = pos + 1 + (mastery_count * 4)
            if mastery_end <= len(raw):
                for offset in range(pos + 1, mastery_end, 4):
                    effect_id = int.from_bytes(raw[offset : offset + 2], "big")
                    mastery_node_id = int.from_bytes(raw[offset + 2 : offset + 4], "big")
                    mastery_selections[mastery_node_id] = effect_id
    else:
        start = 7 if ver >= 4 else 6
        end = start + ((len(raw) - start) // 2) * 2
        for offset in range(start, end, 2):
            node_ids.append(int.from_bytes(raw[offset : offset + 2], "big"))

    return ver, class_id, ascendancy_bits, node_ids, mastery_selections


def decode_passive_tree_url(
    url: str,
    *,
    tree: Any = None,
) -> GuideImportResult:
    """Decode a GGG or PoE2DB passive-skill-tree share URL offline into PoB2 XML + code.

    Matches PoB2 `PassiveSpec:DecodeURL` binary framing (big-endian v0-v6 header:
    uint32 version, uint8 class integerId, uint8 ascendancy bits, uint8 node count +
    uint16 node IDs, optional cluster nodes, optional mastery effects).
    """
    matched = match_guide_url(url)
    if matched is None or matched[0] != "passive_tree_url":
        raise GuideImportError(
            f"Not a supported passive-skill-tree URL: {url!r}",
            site="passive_tree",
            url=url,
            reason="unsupported_url",
            hint=(
                "Expected https://www.pathofexile.com/passive-skill-tree/<token> "
                "or https://poe2db.tw/us/passive-skill-tree/<token>."
            ),
        )
    token = matched[1]
    ver, class_id, ascendancy_bits, node_ids, mastery_selections = _decode_tree_payload(token, url)
    ascend_id = ascendancy_bits & 0x03
    secondary_ascend_id = (ascendancy_bits & 0x0C) >> 2
    loaded_tree = tree if tree is not None else try_load_passive_tree()
    class_name = "Witch"
    ascendancy_name: str | None = None
    matched_via_full_bits = False
    if loaded_tree is not None and loaded_tree.classes:
        matched_cls = next(
            (ci for ci in loaded_tree.classes.values() if int(ci.class_id) == class_id),
            None,
        )
        if matched_cls is None:
            raise GuideImportError(
                f"Unknown class ID ({class_id}) in passive-skill-tree URL.",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        class_name = matched_cls.name
        if ascend_id > 0:
            for ai in loaded_tree.ascendancies.values():
                if ai.class_name == class_name and int(ai.ascendancy_id) == ascend_id:
                    ascendancy_name = ai.name
                    break
        elif ascendancy_bits > 0:
            # PoE2 4th ascendancy (e.g. Witch [4] Abyssal Lich) sets bit 2 (value 4).
            for ai in loaded_tree.ascendancies.values():
                if ai.class_name == class_name and int(ai.ascendancy_id) == ascendancy_bits:
                    ascendancy_name = ai.name
                    matched_via_full_bits = True
                    break
    else:
        fallback_by_int_id = {
            1: "Witch",
            2: "Ranger",
            3: "Duelist",
            4: "Shadow",
            6: "Warrior",
            7: "Sorceress",
            8: "Huntress",
            9: "Mercenary",
            10: "Monk",
            11: "Druid",
        }
        if class_id not in fallback_by_int_id:
            raise GuideImportError(
                f"Unknown class ID ({class_id}) in passive-skill-tree URL.",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        class_name = fallback_by_int_id[class_id]

    dedup_nodes = list(dict.fromkeys(node_ids))
    build_name = f"{ascendancy_name or class_name} Passive Tree ({len(dedup_nodes)} nodes)"
    spec = GuideBuildSpec(
        title=build_name,
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=90,
        passive_node_ids=dedup_nodes,
        mastery_effects=mastery_selections,
    )
    xml_txt = synthesize_pob2_xml(spec)
    pob_code = encode_pob2_xml_to_code(xml_txt)
    notes = [
        f"Decoded passive-skill-tree URL offline (format v{ver}, {class_name}"
        + (f" / {ascendancy_name}" if ascendancy_name else "")
        + f", {len(dedup_nodes)} passive node(s))."
    ]
    if secondary_ascend_id > 0 and not matched_via_full_bits:
        notes.append(f"Secondary ascendancy bitfield present (id={secondary_ascend_id}).")
    if mastery_selections:
        notes.append(f"Parsed {len(mastery_selections)} mastery/variant selection pair(s).")
    return GuideImportResult(
        source_kind="passive_tree_url",
        resolved_url=url,
        pob_xml=xml_txt,
        pob_code=pob_code,
        build_name=build_name,
        notes=notes,
    )


def is_supported_guide_url(url: str) -> bool:
    return match_guide_url(url) is not None


def _extract_int_nodes(raw: Any) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [int(tok) for tok in re.findall(r"\d+", raw) if int(tok) > 0]
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        out: list[int] = []
        for item in raw:
            if isinstance(item, int) and item > 0:
                out.append(item)
            elif isinstance(item, str) and item.strip().isdigit():
                val = int(item.strip())
                if val > 0:
                    out.append(val)
            elif isinstance(item, Mapping):
                for key in ("id", "nodeId", "hash", "skill"):
                    val = item.get(key)
                    if isinstance(val, int) and val > 0:
                        out.append(val)
                        break
                    if isinstance(val, str) and val.strip().isdigit():
                        iv = int(val.strip())
                        if iv > 0:
                            out.append(iv)
                            break
        return out
    if isinstance(raw, Mapping):
        for key in ("allocated", "allocatedNodes", "nodes", "nodeIds", "hashes", "passives"):
            if key in raw:
                found = _extract_int_nodes(raw[key])
                if found:
                    return found
        # Mapping of nodeId -> bool/int
        dict_nodes = [
            int(k) for k, v in raw.items() if str(k).isdigit() and int(str(k)) > 0 and bool(v)
        ]
        if dict_nodes:
            return dict_nodes
    return []


def _select_variant(variants: Sequence[Any], variant_hint: str | None) -> Mapping[str, Any] | None:
    dict_variants = [v for v in variants if isinstance(v, Mapping)]
    if not dict_variants:
        return None
    if variant_hint:
        hint_clean = variant_hint.strip()
        if hint_clean.isdigit():
            idx = int(hint_clean)
            if 1 <= idx <= len(dict_variants):
                return dict_variants[idx - 1]
            if 0 <= idx < len(dict_variants):
                return dict_variants[idx]
        hint_norm = _norm_key(hint_clean)
        for v in dict_variants:
            for key in ("id", "slug", "name", "title", "label"):
                if _norm_key(str(v.get(key) or "")) == hint_norm:
                    return v
    # For Maxroll v2 multi-stage profiles (Campaign / Maps / Endgame / Min-Max), prefer Endgame.
    is_maxroll_v2_profiles = len(dict_variants) > 1 and all(
        isinstance(v.get("skills"), Mapping)
        or isinstance(v.get("passives"), Mapping)
        or isinstance(v.get("equipment"), Mapping)
        for v in dict_variants
    )
    if is_maxroll_v2_profiles:
        for v in dict_variants:
            if "endgame" in str(v.get("name") or "").lower():
                return v
        return dict_variants[-1]
    # Prefer the first variant that carries skills, items, or passive nodes.
    for v in dict_variants:
        if any(
            v.get(k)
            for k in (
                "skills",
                "skillGroups",
                "gemGroups",
                "equipment",
                "gear",
                "items",
                "passiveTree",
                "passives",
                "nodes",
            )
        ):
            return v
    return dict_variants[0]


def _replay_maxroll_passive_history(
    raw_passives: Mapping[str, Any],
    variant_hint: str | None = None,
) -> tuple[list[int], list[int], list[int], list[int]]:
    """Replay Maxroll PoE2 planner v2 `passives.variants[*].history` into node lists."""
    variants = raw_passives.get("variants")
    if not isinstance(variants, list) or not variants:
        return [], [], [], []
    dict_vars = [v for v in variants if isinstance(v, Mapping)]
    if not dict_vars:
        return [], [], [], []
    chosen = _select_variant(dict_vars, variant_hint) if variant_hint else None
    if chosen is None:
        non_empty = [v for v in dict_vars if v.get("history")]
        chosen = non_empty[-1] if non_empty else dict_vars[-1]

    history = chosen.get("history")
    if not isinstance(history, list):
        return [], [], [], []

    main_nodes: dict[int, None] = {}
    sets: dict[int, dict[int, None]] = {1: {}, 2: {}, 3: {}}
    allocations = (main_nodes, *sets.values())
    for entry in history:
        if isinstance(entry, int) and entry > 0:
            main_nodes[entry] = None
            continue
        if not isinstance(entry, Mapping):
            continue
        target = sets.get(entry.get("set"), main_nodes)
        for nid in _extract_int_nodes(entry.get("add")):
            target[nid] = None
        for nid in _extract_int_nodes(entry.get("remove")):
            for nodes in allocations:
                nodes.pop(nid, None)
        single_id = entry.get("id")
        if isinstance(single_id, int) and single_id > 0:
            for nodes in allocations:
                if nodes is not target:
                    nodes.pop(single_id, None)
            target[single_id] = None

    return list(main_nodes), list(sets[1]), list(sets[2]), list(sets[3])
