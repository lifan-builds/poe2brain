# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from poe2brain.ninja.heatmap import (
    HeatmapTrapAuditReport,
    PassiveHeatmapReport,
    SkillPopulationReport,
    SkillSlotCheck,
    TrapAuditCandidate,
    audit_heatmap_traps,
    build_passive_heatmap,
    build_skill_population,
    classify_ab_verdict,
    load_pob2_xml_corpus,
    render_heatmap_markdown,
    validate_xml_skill_slots,
)
from poe2brain.ninja.protobuf import (
    decode_ndic_dictionary,
    decode_search_result,
    encode_ndic_dictionary,
    encode_varint,
    parse_protobuf_fields,
    read_packed_varints,
    read_varint,
)
from poe2brain.ninja.service import (
    POENINJA_BUILD_INDEX_URL,
    POENINJA_CHAR_POB_RAW_URL,
    POENINJA_DICTIONARY_BASE_URL,
    POENINJA_INDEX_STATE_URL,
    POENINJA_SNAPSHOT_VERSIONS_URL,
    NinjaBuildsService,
)
from poe2brain.ninja.store import (
    DEFAULT_BUILD_INDEX_SYNC_TTL_SECONDS,
    BuildStore,
    compute_pob_hash,
    normalize_league_slug,
)
from poe2brain.ninja.xml_inspector import (
    InspectedPob2Build,
    decode_pob2_code_to_xml,
    inspect_pob2_xml_or_code,
)

__all__ = [
    "BuildStore",
    "DEFAULT_BUILD_INDEX_SYNC_TTL_SECONDS",
    "HeatmapTrapAuditReport",
    "InspectedPob2Build",
    "NinjaBuildsService",
    "POENINJA_BUILD_INDEX_URL",
    "POENINJA_CHAR_POB_RAW_URL",
    "POENINJA_DICTIONARY_BASE_URL",
    "POENINJA_INDEX_STATE_URL",
    "POENINJA_SNAPSHOT_VERSIONS_URL",
    "PassiveHeatmapReport",
    "SkillPopulationReport",
    "SkillSlotCheck",
    "TrapAuditCandidate",
    "audit_heatmap_traps",
    "build_passive_heatmap",
    "build_skill_population",
    "classify_ab_verdict",
    "compute_pob_hash",
    "decode_ndic_dictionary",
    "decode_pob2_code_to_xml",
    "decode_search_result",
    "encode_ndic_dictionary",
    "encode_varint",
    "inspect_pob2_xml_or_code",
    "load_pob2_xml_corpus",
    "normalize_league_slug",
    "parse_protobuf_fields",
    "read_packed_varints",
    "read_varint",
    "render_heatmap_markdown",
    "validate_xml_skill_slots",
]
