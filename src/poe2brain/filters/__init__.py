# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib
from typing import Any

_EXPORTS: dict[str, str] = {
    "OFFLINE_BASELINE_EXALTED": "poe2brain.filters.generator",
    "STRICTNESS_POLICIES": "poe2brain.filters.generator",
    "FilterGenerator": "poe2brain.filters.generator",
    "extract_build_filter_context": "poe2brain.filters.generator",
    "extract_build_filter_context_from_xml": "poe2brain.filters.generator",
    "merge_build_filter_contexts": "poe2brain.filters.generator",
    "POE1_BLOCKED_CONDITIONS": "poe2brain.filters.grammar",
    "POE2_VALID_ACTIONS": "poe2brain.filters.grammar",
    "POE2_VALID_CONDITIONS": "poe2brain.filters.grammar",
    "VALID_COLORS": "poe2brain.filters.grammar",
    "VALID_NAMED_SOUNDS": "poe2brain.filters.grammar",
    "VALID_SHAPES": "poe2brain.filters.grammar",
    "FilterGamedataIndex": "poe2brain.filters.grammar",
    "ParsedFilter": "poe2brain.filters.grammar",
    "ParsedFilterBlock": "poe2brain.filters.grammar",
    "ParsedStatement": "poe2brain.filters.grammar",
    "get_filter_gamedata_index": "poe2brain.filters.grammar",
    "parse_filter_text": "poe2brain.filters.grammar",
    "to_filter_class": "poe2brain.filters.grammar",
    "NeverSinkAdapter": "poe2brain.filters.neversink",
    "heal_filter_text": "poe2brain.filters.neversink",
    "map_neversink_meta_to_semantic_tier": "poe2brain.filters.neversink",
    "detect_poe2_filter_dir": "poe2brain.filters.preview",
    "install_filter_bundle": "poe2brain.filters.preview",
    "render_filter_preview_html": "poe2brain.filters.preview",
    "WARM_NIGHT_DEFAULT_LOWPASS_HZ": "poe2brain.filters.soundpacks",
    "SoundPackGenerator": "poe2brain.filters.soundpacks",
    "apply_lowpass_filter": "poe2brain.filters.soundpacks",
    "detect_rhythmic_pulses": "poe2brain.filters.soundpacks",
    "measure_high_frequency_energy_ratio": "poe2brain.filters.soundpacks",
    "synthesize_tier_waveform": "poe2brain.filters.soundpacks",
    "BUILTIN_THEME_PRESETS": "poe2brain.filters.themes",
    "audit_theme_cvd": "poe2brain.filters.themes",
    "compose_theme": "poe2brain.filters.themes",
    "compute_cie_delta_e": "poe2brain.filters.themes",
    "compute_wcag_contrast": "poe2brain.filters.themes",
    "ensure_wcag_contrast": "poe2brain.filters.themes",
    "get_visual_theme": "poe2brain.filters.themes",
    "list_visual_themes": "poe2brain.filters.themes",
    "rgb_to_cielab": "poe2brain.filters.themes",
    "simulate_cvd_color": "poe2brain.filters.themes",
    "FilterValidator": "poe2brain.filters.validator",
    "FilterSimulator": "poe2brain.filters.simulator",
    "drop_item_from_clipboard": "poe2brain.filters.simulator",
    "get_preset_items": "poe2brain.filters.simulator",
    "resolve_drop_item": "poe2brain.filters.simulator",
    "simulate_drop": "poe2brain.filters.simulator",
    "simulate_preset": "poe2brain.filters.simulator",
    "emit_custom_rule_blocks": "poe2brain.filters.sections",
    "parse_custom_rules": "poe2brain.filters.sections",
    "ColorVisionDeficiency": "poe2brain.models.filters",
    "CvdPairSeparation": "poe2brain.models.filters",
    "CvdThemeAuditReport": "poe2brain.models.filters",
    "FilterCascadeStep": "poe2brain.models.filters",
    "FilterCustomRules": "poe2brain.models.filters",
    "FilterHealReport": "poe2brain.models.filters",
    "FilterSimulationBatchResult": "poe2brain.models.filters",
    "FilterSimulationResult": "poe2brain.models.filters",
    "SimulatedDropItem": "poe2brain.models.filters",
    "SimulatedSoundSpec": "poe2brain.models.filters",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    mod_name = _EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val = getattr(importlib.import_module(mod_name), name)
    globals()[name] = val
    return val
