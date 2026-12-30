# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import hashlib
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from poe2brain.config import (
    CN_FILTER_DIR_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    GameRealm,
    get_cache_dir,
    get_game_realm,
)
from poe2brain.filters.preview import (
    detect_poe2_filter_dir,
    filter_install_path,
    resolve_filter_install_dir,
    resolve_preview_path,
)
from poe2brain.mcp import common
from poe2brain.models.common import write_atomic
from poe2brain.models.filters import (
    BuildFilterContext,
    SoundPackManifest,
    SoundPackStyle,
    SoundSynthesisParams,
    StrictnessTier,
    VisualThemeSpec,
)
from poe2brain.trade.price_snapshot import INTERNATIONAL_PROXY

_NEVERSINK_STRICTNESS_ALIASES: dict[str, StrictnessTier] = {
    "soft": StrictnessTier.SOFT,
    "0_soft": StrictnessTier.SOFT,
    "regular": StrictnessTier.REGULAR,
    "1_regular": StrictnessTier.REGULAR,
    "semi_strict": StrictnessTier.SEMI_STRICT,
    "semistrict": StrictnessTier.SEMI_STRICT,
    "2_semi_strict": StrictnessTier.SEMI_STRICT,
    "neversink": StrictnessTier.SEMI_STRICT,
    "strict": StrictnessTier.STRICT,
    "3_strict": StrictnessTier.STRICT,
    "very_strict": StrictnessTier.VERY_STRICT,
    "verystrict": StrictnessTier.VERY_STRICT,
    "4_very_strict": StrictnessTier.VERY_STRICT,
    "uber_strict": StrictnessTier.UBER_STRICT,
    "uberstrict": StrictnessTier.UBER_STRICT,
    "5_uber_strict": StrictnessTier.UBER_STRICT,
    "uber_plus_strict": StrictnessTier.UBER_PLUS_STRICT,
    "6_uber_plus_strict": StrictnessTier.UBER_PLUS_STRICT,
}

_SOUND_STYLE_DESCRIPTIONS: dict[SoundPackStyle, str] = {
    SoundPackStyle.CELESTIAL_CHIME: (
        "5-voice stereo-panned FM crystalline bell arpeggio with detuned shimmer."
    ),
    SoundPackStyle.RITUAL_GONG: (
        "Inharmonic bronze gong partials with sub-bass transient punch and stereo beating."
    ),
    SoundPackStyle.CYBER_SYNTH: (
        "Detuned band-limited sawtooth synthwave lead with octave sub-bass."
    ),
    SoundPackStyle.ARCADE_RETRO: (
        "25%/50% duty-cycle chiptune pulse arpeggio with triangle sub-bass."
    ),
    SoundPackStyle.ZEN_MINIMAL: (
        "Low-fatigue Rhodes-style electric piano tine ticks for marathon mapping."
    ),
    SoundPackStyle.VOICE_CALLOUT: (
        "Instant 140ms FM chime attack mixed with auto-ducked spoken tier callouts."
    ),
}


def _resolve_strictness_tier(raw: str) -> StrictnessTier:
    cleaned = raw.strip().lower()
    if cleaned.startswith("neversink:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    norm = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    if norm in _NEVERSINK_STRICTNESS_ALIASES:
        return _NEVERSINK_STRICTNESS_ALIASES[norm]
    valid = ", ".join(t.value for t in StrictnessTier)
    raise ValueError(f"Unsupported strictness {raw!r} (expected one of: {valid}).")


def _normalize_cvd_flag(cvd_safe: str | bool | None) -> str | bool | None:
    if cvd_safe is None or cvd_safe is False:
        return None
    if cvd_safe is True:
        return True
    s_val = str(cvd_safe).strip().lower()
    if s_val in ("", "false", "0", "none", "off"):
        return None
    if s_val in ("true", "1", "yes", "on", "cvd", "colorblind", "colorblind_safe"):
        return True
    if s_val in ("deuteranopia", "protanopia", "tritanopia"):
        return s_val
    raise ValueError(
        f"Unsupported cvd_safe {cvd_safe!r} "
        "(expected 'deuteranopia', 'protanopia', 'tritanopia', or true)."
    )


def _resolve_visual_theme(
    theme: str | None,
    look: str | None,
    *,
    cvd_safe: str | bool | None = None,
    default_preset: str | None = "forbidden_abyss",
) -> VisualThemeSpec | None:
    from poe2brain.filters.themes import BUILTIN_THEME_PRESETS, compose_theme, get_visual_theme

    eff_cvd = _normalize_cvd_flag(cvd_safe)
    has_look = bool(look is not None and look.strip())
    if has_look or eff_cvd is not None:
        base_p: str | None = None
        if theme and theme.strip() and theme.strip().lower() != "none":
            norm_base = theme.strip().lower().replace("-", "_")
            base_p = norm_base if norm_base in BUILTIN_THEME_PRESETS else get_visual_theme(theme).id
        return compose_theme(
            look.strip() if (look and look.strip()) else None,
            base_preset=base_p,
            cvd_safe=eff_cvd,
        )
    if theme is not None and theme.strip():
        if theme.strip().lower() == "none":
            return None
        return get_visual_theme(theme)
    if default_preset is not None:
        return get_visual_theme(default_preset)
    return None


def _try_decode_pob_source_to_xml_fast(raw_source: str) -> str | None:
    """Resolve a PoB2 code, XML string, file path, or remote URL to XML without LuaJIT."""
    from poe2brain.filters.coop import build_input_file
    from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml

    trimmed = raw_source.strip()
    if not trimmed or trimmed.startswith("{"):
        return None
    if (path := build_input_file(trimmed)) is not None:
        trimmed = path.read_text(encoding="utf-8").strip()
        if trimmed.startswith("{"):
            return None
    if trimmed.lower().startswith(("http://", "https://")):
        import httpx

        from poe2brain.ninja.service import NinjaBuildsService

        ninja_svc = NinjaBuildsService(meta_service=common.get_meta_service())
        try:
            imp = ninja_svc.fetch_character(trimmed, load_into_pob=False)
            return decode_pob2_code_to_xml(imp.pob_code)
        except (OSError, RuntimeError, ValueError, httpx.HTTPError):
            return None
        finally:
            ninja_svc.close()
    try:
        return decode_pob2_code_to_xml(trimmed)
    except ValueError:
        return None


def _extract_slot_filter_context_fast(s_name: str) -> BuildFilterContext:
    """Extract BuildFilterContext from a persisted XML snapshot without LuaJIT."""
    from poe2brain.config import get_pob_slot_snapshot_path
    from poe2brain.filters.coop import extract_build_filter_context_from_xml

    snap_path = get_pob_slot_snapshot_path(s_name)
    if snap_path.is_file():
        xml_text = snap_path.read_text(encoding="utf-8")
        return extract_build_filter_context_from_xml(xml_text)

    raise ValueError(
        f"No saved PoB2 XML snapshot found in slot {s_name!r}. "
        "Pass pob=<share_code_or_xml_file> or pob='archetype:<name>' directly."
    )


def _resolve_build_filter_context(
    *,
    pob: str | None,
    slot: str | None,
    slots: Sequence[str] | str | None = None,
    build_profile: Mapping[str, Any] | str | Path | None = None,
    milestone_profile: Mapping[str, Any] | str | Path | None = None,
) -> tuple[BuildFilterContext | None, tuple[Path, str] | None, dict[str, Any] | None]:
    from poe2brain.config import get_pob_slot_snapshot_path
    from poe2brain.filters.build_profile import (
        build_milestone_diff_context,
        parse_build_profile,
    )
    from poe2brain.filters.coop import (
        extract_build_filter_context_from_xml,
        get_archetype_filter_context,
        merge_build_filter_contexts,
    )

    contexts: list[BuildFilterContext] = []
    new_slot = None
    extra_slots = common._coerce_csv_or_list(slots)

    if build_profile is not None:
        if not (isinstance(build_profile, str) and not build_profile.strip()):
            contexts.append(parse_build_profile(build_profile))

    if pob is not None and pob.strip():
        pob_trimmed = pob.strip()
        target_slot = slot.strip() if slot and "," not in slot else None
        if pob_trimmed.startswith("{"):
            contexts.append(parse_build_profile(pob_trimmed))
        else:
            profile = pob_trimmed.startswith("archetype:")
            fast_xml = None if profile else _try_decode_pob_source_to_xml_fast(pob_trimmed)
            if profile:
                contexts.append(
                    get_archetype_filter_context(pob_trimmed.removeprefix("archetype:"))
                )
            elif fast_xml is not None:
                contexts.append(extract_build_filter_context_from_xml(fast_xml))
            else:
                raise ValueError(
                    "Could not decode PoB2 share code, XML, URL, or JSON build profile for filter "
                    "tailoring. Pass a PoB2 share code, XML file, poe.ninja URL, build_profile "
                    "JSON, or archetype:<name>."
                )
            if target_slot and fast_xml:
                new_slot = (get_pob_slot_snapshot_path(target_slot), fast_xml)
        for s_name in extra_slots:
            if s_name == target_slot:
                continue
            contexts.append(_extract_slot_filter_context_fast(s_name))
    else:
        combined_slots = list(dict.fromkeys([*common._coerce_csv_or_list(slot), *extra_slots]))
        for s_name in combined_slots:
            contexts.append(_extract_slot_filter_context_fast(s_name))

    base_ctx: BuildFilterContext | None = None
    if contexts:
        base_ctx = contexts[0] if len(contexts) == 1 else merge_build_filter_contexts(contexts)

    if milestone_profile is not None and not (
        isinstance(milestone_profile, str) and not milestone_profile.strip()
    ):
        diff_ctx, diff_summary = build_milestone_diff_context(base_ctx, milestone_profile)
        return diff_ctx, new_slot, diff_summary

    return base_ctx, new_slot, None


def _maybe_synthesize_sound_pack(
    *,
    sound_style: str | None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    voice_language: str = "en",
    sound_dir: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
) -> SoundPackManifest | None:
    if sound_style is not None and sound_style.strip().lower() == "none":
        return None

    callout_map = common._parse_callouts_arg(custom_callouts)

    if sound_style is None or not sound_style.strip():
        if callout_map:
            style_enum = SoundPackStyle.VOICE_CALLOUT
        elif (
            warm_night_mode
            or lowpass_hz is not None
            or sound_dir is not None
            or preview_html is not None
            or install
        ):
            style_enum = SoundPackStyle.CELESTIAL_CHIME
        else:
            return None
    else:
        norm_style = sound_style.strip().lower().replace("-", "_")
        try:
            style_enum = SoundPackStyle(norm_style)
        except ValueError as exc:
            valid = ", ".join([s.value for s in SoundPackStyle] + ["none"])
            raise ValueError(
                f"Unsupported sound_style {sound_style!r} (expected one of: {valid})."
            ) from exc

    from poe2brain.filters.soundpacks import (
        SCALE_INTERVALS,
        SoundPackGenerator,
        prepare_filter_audio,
    )

    norm_scale = scale.strip().lower()
    if norm_scale not in SCALE_INTERVALS:
        valid_scales = ", ".join(SCALE_INTERVALS)
        raise ValueError(f"Unsupported scale {scale!r} (expected one of: {valid_scales}).")

    params = SoundSynthesisParams(
        musical_key=musical_key.strip().upper() or "D",
        scale=norm_scale,  # type: ignore[arg-type]
        warm_night_mode=bool(warm_night_mode),
        lowpass_hz=lowpass_hz,
        voice_language="zh" if voice_language == "zh" else "en",
        custom_callouts=callout_map,
    )

    folder = Path(sound_dir).expanduser() if sound_dir is not None else None
    pack_id = folder.name if folder and folder.name.startswith("poe2brain_") else None
    # Render previews from the cache. Only publish named packs after preview succeeds.
    with tempfile.TemporaryDirectory() as staging:
        pack = SoundPackGenerator().generate_pack(
            Path(staging), style=style_enum, pack_id=pack_id, params=params
        )
        # Optional encoders and speech engines can change the files for the same request.
        variant = hashlib.sha256(params.model_dump_json().encode())
        for clip in sorted(Path(pack.pack_dir).iterdir()):
            if clip.suffix in {".wav", ".mp3"}:
                variant.update(clip.name.encode())
                variant.update(clip.read_bytes())
        output_root = get_cache_dir() / "soundpacks" / variant.hexdigest()[:16]
        prepare_filter_audio(output_root, pack)
        pack.pack_dir = str(output_root / pack.pack_id)
        return pack


def execute_filter_presets() -> dict[str, Any]:
    from poe2brain.filters.cn_very_strict import PRESET
    from poe2brain.filters.generator import STRICTNESS_POLICIES
    from poe2brain.filters.soundpacks import SCALE_INTERVALS
    from poe2brain.filters.themes import list_visual_themes

    cn = get_game_realm() == GameRealm.CN
    filter_dir = None if cn else detect_poe2_filter_dir()
    themes = list_visual_themes()
    return {
        "patch": POE2_PATCH,
        "default_league": None if cn else DEFAULT_LEAGUE,
        "detected_poe2_filter_dir": str(filter_dir) if filter_dir else None,
        "detected_poe2_filter_dir_exists": bool(filter_dir and filter_dir.is_dir()),
        **({"game_realm": "cn", "install_hint": CN_FILTER_DIR_HELP} if cn else {}),
        "theme_count": len(themes),
        "generator_presets": [PRESET],
        "visual_themes": [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "min_contrast_ratio": t.min_contrast_ratio,
                "s_plus_style": {
                    "font_size": t.tiers["s_plus"].font_size,
                    "text_hex": t.tiers["s_plus"].text_color.to_hex(),
                    "border_hex": t.tiers["s_plus"].border_color.to_hex(),
                    "background_hex": t.tiers["s_plus"].background_color.to_hex(),
                    "contrast_ratio": t.tiers["s_plus"].contrast_ratio,
                },
            }
            for t in themes
        ],
        "strictness_count": len(StrictnessTier),
        "strictness_tiers": [
            {
                "id": st.value,
                "min_currency_ex": pol.min_currency_ex,
                "min_endgame_waystone_tier": pol.min_endgame_waystone_tier,
                "min_gold_stack_endgame": pol.min_gold_stack_endgame,
                "min_uncut_gem_level": pol.min_uncut_gem_level,
                "min_unid_tier_generic": pol.min_unid_tier_generic,
                "min_unid_tier_build": pol.min_unid_tier_build,
                "hide_endgame_normal_magic_gear": pol.hide_endgame_normal_magic_gear,
                "hide_endgame_untiered_rares": pol.hide_endgame_untiered_rares,
            }
            for st, pol in STRICTNESS_POLICIES.items()
        ],
        "sound_style_count": len(SoundPackStyle),
        "sound_styles": [
            {
                "id": s.value,
                "description": _SOUND_STYLE_DESCRIPTIONS[s],
            }
            for s in SoundPackStyle
        ],
        "musical_keys": ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"],
        "synth_scales": list(SCALE_INTERVALS.keys()),
    }


def _finish_filter_output(
    out: dict[str, Any],
    *,
    text: str,
    text_key: str,
    resolved_out: Path | None,
    include_text: bool,
    new_slot: tuple[Path, str] | None = None,
) -> dict[str, Any]:
    out["filter_bytes"] = len(text.encode("utf-8"))
    out["line_count"] = len(text.splitlines())
    if resolved_out is not None:
        out["out_path"] = str(resolved_out)
        if not include_text:
            out.pop(text_key, None)
    # Publish only after generation, preview and installation have succeeded.
    if new_slot and out["validation"]["valid"]:
        snapshot, xml = new_slot
        try:
            if any(
                snapshot.with_suffix(ext).exists()
                for ext in (".source.json", ".checkpoints.json")
            ):
                raise FileExistsError(snapshot)
            write_atomic(snapshot, xml, overwrite=False)
        except FileExistsError:
            out["pob_slot"] = {"name": snapshot.stem, "status": "kept_existing"}
        except OSError as exc:
            out["pob_slot"] = {"name": snapshot.stem, "status": "not_saved", "reason": str(exc)}
        else:
            out["pob_slot"] = {"name": snapshot.stem, "status": "saved"}
    return out


def execute_filter_generate(
    *,
    strictness: str | None = None,
    preset: str | None = None,
    min_currency_ex: float | None = None,
    min_unique_ex: float | None = None,
    sound_mode: str = "native",
    offline_snapshot: str | Path | None = None,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: Sequence[str] | str | None = None,
    build_profile: Mapping[str, Any] | str | Path | None = None,
    milestone_profile: Mapping[str, Any] | str | Path | None = None,
    highlight_bases: Sequence[str] | str | None = None,
    hide_classes: Sequence[str] | str | None = None,
    min_gem_level: int | None = None,
    chancing_bases: Sequence[str] | str | None = None,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
    install_dir: str | Path | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    include_text: bool = False,
    bypass_cache: bool = False,
) -> dict[str, Any]:
    from poe2brain.filters.build_profile import BUDGET_TIER_STRICTNESS, summarize_build_tailoring
    from poe2brain.filters.cn_very_strict import DEFAULT_NAME, PRESET
    from poe2brain.filters.preview import render_filter_preview_html, save_filter_files
    from poe2brain.filters.sections import parse_custom_rules
    from poe2brain.filters.themes import audit_theme_cvd, get_visual_theme, parse_look_intent

    cn = get_game_realm() == GameRealm.CN
    target_dir = resolve_filter_install_dir(install_dir) if install else None
    build_ctx, new_slot, milestone_diff = _resolve_build_filter_context(
        pob=pob,
        slot=slot,
        slots=slots,
        build_profile=build_profile,
        milestone_profile=milestone_profile,
    )
    if strictness is not None:
        strict_tier = _resolve_strictness_tier(strictness)
    elif build_ctx is not None and build_ctx.budget_tier is not None:
        strict_tier = BUDGET_TIER_STRICTNESS[build_ctx.budget_tier]
    else:
        strict_tier = StrictnessTier.SEMI_STRICT
    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    if preset is not None and preset != PRESET:
        raise ValueError(f"Unknown generator preset {preset!r}. Expected {PRESET}.")
    use_preset = preset == PRESET or strictness == "very-strict"
    if use_preset and strictness and strict_tier != StrictnessTier.VERY_STRICT:
        raise ValueError(f"{PRESET} requires very-strict")
    filter_name = (
        filter_name
        or (resolved_out.stem if resolved_out else None)
        or (DEFAULT_NAME if use_preset else f"poe2brain_{strict_tier.value}")
    )
    installed = filter_install_path(target_dir, filter_name) if target_dir else None
    preview_path = resolve_preview_path(preview_html, resolved_out, installed)
    if sound_mode not in {"native", "neversink-custom"}:
        raise ValueError("sound_mode must be native or neversink-custom")
    look_intent = parse_look_intent(look)
    eff_cvd = _normalize_cvd_flag(cvd_safe if cvd_safe is not None else look_intent["cvd_safe"])
    eff_warm_night = bool(warm_night_mode or look_intent["warm_night_mode"])
    eff_sound_style = sound_style if sound_style is not None else look_intent["sound_style"]
    requested_theme = _resolve_visual_theme(theme, look, cvd_safe=eff_cvd, default_preset=None)
    if use_preset and preview_html is not None and requested_theme is None:
        raise ValueError("Choose a visual theme for the HTML preview of cn-very-strict.")
    resolved_theme = requested_theme or get_visual_theme("forbidden_abyss")
    if sound_mode == "neversink-custom":
        if eff_sound_style or custom_callouts or eff_warm_night or lowpass_hz or sound_dir:
            raise ValueError("Choose either neversink-custom clips or a generated sound pack.")
        if not use_preset or preview_html is not None:
            from poe2brain.filters.themes import with_neversink_sounds

            resolved_theme = with_neversink_sounds(resolved_theme)
    custom_rules = parse_custom_rules(
        highlight_bases=highlight_bases,
        hide_classes=hide_classes,
        min_gem_level=min_gem_level,
        chancing_bases=chancing_bases,
    )
    if (use_preset or sound_mode == "neversink-custom") and not (
        eff_sound_style or custom_callouts or eff_warm_night or lowpass_hz or sound_dir
    ):
        eff_sound_style = "none"
    sound_pack = _maybe_synthesize_sound_pack(
        sound_style=eff_sound_style,
        musical_key=musical_key,
        scale=scale,
        warm_night_mode=eff_warm_night,
        lowpass_hz=lowpass_hz,
        custom_callouts=custom_callouts,
        voice_language=look_intent.get("voice_language", "en"),
        sound_dir=sound_dir,
        preview_html=preview_html,
        install=install,
    )

    gen = common.get_filter_generator()
    snapshot = Path(offline_snapshot).expanduser() if offline_snapshot else None
    if use_preset:
        result = gen.generate_cn_very_strict(
            league=league,
            min_currency_ex=1.0 if min_currency_ex is None else min_currency_ex,
            min_unique_ex=3.0 if min_unique_ex is None else min_unique_ex,
            sound_mode=sound_mode,
            use_live_economy=not offline,
            bypass_cache=bypass_cache,
            offline_snapshot=snapshot,
            filter_name=filter_name,
            install_dir=resolved_out.parent if resolved_out else target_dir,
            build_context=build_ctx,
            custom_rules=custom_rules,
            theme=resolved_theme if requested_theme else None,
            sound_pack=sound_pack,
        )
    else:
        result = gen.generate(
            filter_name=filter_name,
            strictness=strict_tier,
            theme=resolved_theme,
            sound_pack=sound_pack,
            league=league,
            use_live_economy=not offline,
            bypass_cache=bypass_cache,
            offline_snapshot=snapshot,
            min_currency_ex=min_currency_ex,
            min_unique_ex=min_unique_ex,
            build_context=build_ctx,
            custom_rules=custom_rules,
        )

    if cn:
        result.league = None

    if preview_path is not None:
        render_filter_preview_html(
            resolved_theme,
            result=result,
            sound_pack=sound_pack,
            output_path=preview_path,
        )

    save_filter_files(
        result, installed=installed, export=resolved_out, sound_pack=sound_pack, sound_dir=sound_dir
    )

    out = result.model_dump(mode="json")
    if cn:
        out.update(game_realm="cn", price_region=INTERNATIONAL_PROXY)
    if result.theme_id != PRESET:
        out["theme"] = {
            "id": resolved_theme.id,
            "name": resolved_theme.name,
            "style_prompt": resolved_theme.style_prompt,
            "min_contrast_ratio": resolved_theme.min_contrast_ratio,
        }
        if (
            eff_cvd is not None
            or resolved_theme.id == "colorblind_safe"
            or resolved_theme.base_preset == "colorblind_safe"
        ):
            out["cvd_audit"] = audit_theme_cvd(resolved_theme).model_dump(mode="json")
    if result.theme_id != PRESET or sound_pack is not None:
        out["sound_pack"] = sound_pack.model_dump(mode="json") if sound_pack is not None else None
    if build_ctx is not None:
        out["build_tailoring"] = summarize_build_tailoring(build_ctx, gen.index)
    if milestone_diff is not None:
        out["milestone_diff"] = milestone_diff
    return _finish_filter_output(
        out,
        text=result.filter_text,
        text_key="filter_text",
        resolved_out=resolved_out,
        include_text=include_text,
        new_slot=new_slot,
    )


def execute_filter_restyle(
    *,
    source: str,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: Mapping[str, str] | Sequence[str] | str | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: Sequence[str] | str | None = None,
    build_profile: Mapping[str, Any] | str | Path | None = None,
    milestone_profile: Mapping[str, Any] | str | Path | None = None,
    highlight_bases: Sequence[str] | str | None = None,
    hide_classes: Sequence[str] | str | None = None,
    min_gem_level: int | None = None,
    chancing_bases: Sequence[str] | str | None = None,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    preview_html: str | Path | None = None,
    install: bool = False,
    install_dir: str | Path | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    base_only: bool = True,
    overwrite: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    from poe2brain.filters.build_profile import summarize_build_tailoring
    from poe2brain.filters.preview import render_filter_preview_html, save_filter_files
    from poe2brain.filters.sections import parse_custom_rules
    from poe2brain.filters.themes import audit_theme_cvd, get_visual_theme, parse_look_intent

    cn = get_game_realm() == GameRealm.CN
    target_dir = resolve_filter_install_dir(install_dir) if install else None
    base_only = base_only or cn
    raw_src = source.strip()
    if not raw_src:
        raise ValueError("source filter path or NeverSink strictness cannot be empty.")

    source_text: str | None = None
    source_path: Path | None = None
    inferred_strictness = StrictnessTier.SEMI_STRICT

    if "\n" in raw_src or raw_src.lstrip().startswith(("Show", "Hide", "Minimal")):
        source_text = source
    else:
        cand_path = Path(raw_src).expanduser()
        if cand_path.is_file():
            source_path = cand_path
            fname_norm = re.sub(r"[^a-z0-9]+", "_", cand_path.stem.lower())
            for alias_key, st_val in sorted(
                _NEVERSINK_STRICTNESS_ALIASES.items(),
                key=lambda kv: len(kv[0]),
                reverse=True,
            ):
                if alias_key in fname_norm:
                    inferred_strictness = st_val
                    break
        else:
            norm_src = re.sub(
                r"[^a-z0-9]+",
                "_",
                raw_src.lower().removeprefix("neversink:"),
            ).strip("_")
            if norm_src in _NEVERSINK_STRICTNESS_ALIASES:
                inferred_strictness = _NEVERSINK_STRICTNESS_ALIASES[norm_src]
            elif raw_src.endswith(".filter") or "/" in raw_src or "\\" in raw_src:
                raise FileNotFoundError(f"Source filter file not found: {raw_src}")
            else:
                inferred_strictness = _resolve_strictness_tier(raw_src)

    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    eff_name = (
        filter_name
        or (resolved_out.stem if resolved_out is not None else None)
        or f"poe2brain_neversink_{inferred_strictness.value}"
    )
    installed = filter_install_path(target_dir, eff_name) if target_dir else None
    preview_path = resolve_preview_path(preview_html, resolved_out, installed, source_path)
    if source_path is not None and not overwrite:
        src_resolved = source_path.expanduser().resolve()
        if resolved_out is not None and src_resolved == resolved_out.expanduser().resolve():
            raise ValueError(
                f"Refusing to overwrite source filter in place ({resolved_out}). "
                "Choose a separate output path or pass overwrite=True."
            )
        if installed is not None and src_resolved == installed.resolve():
            raise ValueError(
                f"Refusing to overwrite source filter in place ({installed}). "
                "Choose a separate --name / --install-dir or pass overwrite=True."
            )

    look_intent = parse_look_intent(look)
    eff_cvd = _normalize_cvd_flag(cvd_safe if cvd_safe is not None else look_intent["cvd_safe"])
    eff_warm_night = bool(warm_night_mode or look_intent["warm_night_mode"])
    eff_sound_style = sound_style if sound_style is not None else look_intent["sound_style"]
    resolved_theme = _resolve_visual_theme(theme, look, cvd_safe=eff_cvd, default_preset=None)
    if not (eff_sound_style or custom_callouts or eff_warm_night or lowpass_hz is not None):
        eff_sound_style = "none"
    build_ctx, new_slot, milestone_diff = _resolve_build_filter_context(
        pob=pob,
        slot=slot,
        slots=slots,
        build_profile=build_profile,
        milestone_profile=milestone_profile,
    )
    custom_rules = parse_custom_rules(
        highlight_bases=highlight_bases,
        hide_classes=hide_classes,
        min_gem_level=min_gem_level,
        chancing_bases=chancing_bases,
    )
    sound_pack = _maybe_synthesize_sound_pack(
        sound_style=eff_sound_style,
        musical_key=musical_key,
        scale=scale,
        warm_night_mode=eff_warm_night,
        lowpass_hz=lowpass_hz,
        custom_callouts=custom_callouts,
        voice_language=look_intent.get("voice_language", "en"),
        sound_dir=sound_dir,
        preview_html=preview_html,
        install=install,
    )

    adapter = common.get_neversink_adapter()
    result = adapter.restyle_and_heal(
        source_filter_text=source_text,
        source_filter_path=source_path,
        strictness=inferred_strictness,
        theme=resolved_theme,
        sound_pack=sound_pack,
        base_only=base_only,
        league=league,
        use_live_economy=not offline,
        build_context=build_ctx,
        custom_rules=custom_rules,
        filter_name=eff_name,
        overwrite=overwrite,
    )

    if cn:
        result.league = None
    if sound_pack is not None:
        result.validation = adapter.validator.validate_text(
            result.filter_text,
            filter_dir=Path(sound_pack.pack_dir).parent,
        )

    if preview_path is not None:
        preview_theme = resolved_theme or get_visual_theme("forbidden_abyss")
        render_filter_preview_html(
            preview_theme,
            result=result,
            sound_pack=sound_pack,
            output_path=preview_path,
        )

    save_filter_files(
        result, installed=installed, export=resolved_out, sound_pack=sound_pack, sound_dir=sound_dir
    )

    out = result.model_dump(mode="json")
    if cn:
        out.update(game_realm="cn", price_source="source_filter_priorities")
    if resolved_theme is not None and (
        eff_cvd is not None
        or resolved_theme.id == "colorblind_safe"
        or resolved_theme.base_preset == "colorblind_safe"
    ):
        out["cvd_audit"] = audit_theme_cvd(resolved_theme).model_dump(mode="json")
    out["sound_pack"] = sound_pack.model_dump(mode="json") if sound_pack is not None else None
    if build_ctx is not None:
        out["build_tailoring"] = summarize_build_tailoring(build_ctx, adapter.generator.index)
    if milestone_diff is not None:
        out["milestone_diff"] = milestone_diff
    return _finish_filter_output(
        out,
        text=result.filter_text,
        text_key="filter_text",
        resolved_out=resolved_out,
        include_text=include_text,
        new_slot=new_slot,
    )


def execute_filter_heal(
    *,
    filter_file_or_text: str,
    out_path: str | Path | None = None,
    sound_dir: str | Path | None = None,
    include_text: bool = False,
) -> dict[str, Any]:
    if not filter_file_or_text or not filter_file_or_text.strip():
        raise ValueError("filter_file_or_text cannot be empty.")

    stripped = filter_file_or_text.strip()
    source_path: Path | None = None
    base_dir: Path | None = None

    if "\n" not in stripped and len(stripped) < 1024:
        cand = Path(stripped).expanduser()
        if cand.is_file():
            source_path = cand
            base_dir = cand.parent
            text = cand.read_text(encoding="utf-8")
        elif stripped.endswith(".filter") or "/" in stripped or "\\" in stripped:
            raise FileNotFoundError(f"Filter file not found: {stripped}")
        else:
            text = filter_file_or_text
    else:
        text = filter_file_or_text

    resolved_out = Path(out_path).expanduser() if out_path is not None else None
    resolved_dir = resolved_out.parent if resolved_out is not None else base_dir
    if sound_dir is not None:
        sd = Path(sound_dir).expanduser()
        if (sd / "manifest.json").is_file() and sd.name.startswith("poe2brain_"):
            resolved_dir = sd.parent
        else:
            resolved_dir = sd

    from poe2brain.filters.neversink import heal_filter_text

    report = heal_filter_text(text, filter_dir=resolved_dir)
    if resolved_out is not None:
        resolved_out.parent.mkdir(parents=True, exist_ok=True)
        resolved_out.write_text(report.healed_text, encoding="utf-8", newline="\n")

    out = report.model_dump(mode="json")
    out["source_path"] = str(source_path) if source_path is not None else None
    out["out_path"] = str(resolved_out) if resolved_out is not None else None
    out["filter_dir"] = str(resolved_dir) if resolved_dir is not None else None
    return _finish_filter_output(
        out,
        text=report.healed_text,
        text_key="healed_text",
        resolved_out=resolved_out,
        include_text=include_text,
    )


def execute_filter_validate(
    *,
    filter_file_or_text: str,
    sound_dir: str | Path | None = None,
) -> dict[str, Any]:
    if not filter_file_or_text or not filter_file_or_text.strip():
        raise ValueError("filter_file_or_text cannot be empty.")

    stripped = filter_file_or_text.strip()
    source_path: Path | None = None
    base_dir: Path | None = None

    if "\n" not in stripped and len(stripped) < 1024:
        cand = Path(stripped).expanduser()
        if cand.is_file():
            source_path = cand
            base_dir = cand.parent
            text = cand.read_text(encoding="utf-8")
        elif stripped.endswith(".filter") or "/" in stripped or "\\" in stripped:
            raise FileNotFoundError(f"Filter file not found: {stripped}")
        else:
            text = filter_file_or_text
    else:
        text = filter_file_or_text

    resolved_dir = base_dir
    if sound_dir is not None:
        sd = Path(sound_dir).expanduser()
        if (sd / "manifest.json").is_file() and sd.name.startswith("poe2brain_"):
            resolved_dir = sd.parent
        else:
            resolved_dir = sd

    from poe2brain.filters.validator import FilterValidator

    report = FilterValidator().validate_text(text, filter_dir=resolved_dir)
    out = report.model_dump(mode="json")
    out["source_path"] = str(source_path) if source_path is not None else None
    out["filter_dir"] = str(resolved_dir) if resolved_dir is not None else None
    return out


def _load_filter_text_arg(filter_file_or_text: str) -> tuple[str, Path | None]:
    if not filter_file_or_text or not filter_file_or_text.strip():
        raise ValueError("filter_file_or_text cannot be empty.")
    stripped = filter_file_or_text.strip()
    if "\n" not in stripped and len(stripped) < 1024:
        cand = Path(stripped).expanduser()
        if cand.is_file():
            return cand.read_text(encoding="utf-8-sig"), cand
        if stripped.endswith(".filter") or "/" in stripped or "\\" in stripped:
            raise FileNotFoundError(f"Filter file not found: {stripped}")
    return filter_file_or_text, None


def execute_filter_simulate(
    *,
    filter_file_or_text: str,
    preset: str | None = None,
    base: str | None = None,
    item_class: str | None = None,
    rarity: str | None = None,
    item_level: int | None = None,
    area_level: int | None = None,
    drop_level: int | None = None,
    quality: int = 0,
    stack_size: int = 1,
    waystone_tier: int | None = None,
    gem_level: int | None = None,
    unidentified_item_tier: int | None = None,
    sockets: int = 0,
    corrupted: bool = False,
    twice_corrupted: bool = False,
    explicit_mods: Sequence[str] | str | None = None,
    item_file: str | Path | None = None,
    item_text: str | None = None,
) -> dict[str, Any]:
    """Deterministically simulate one dropped item or a preset suite against a PoE2 `.filter`."""
    from poe2brain.filters.simulator import (
        FilterSimulator,
        drop_item_from_clipboard,
        normalize_rarity,
        simulate_preset,
    )
    from poe2brain.models.filters import SimulatedDropItem

    text, source_path = _load_filter_text_arg(filter_file_or_text)
    source_label = str(source_path) if source_path is not None else "inline"

    if preset is not None and preset.strip():
        batch = simulate_preset(
            text,
            preset=preset.strip(),
            area_level=area_level if area_level is not None else 80,
            source=source_label,
        )
        return batch.model_dump(mode="json")

    sim = FilterSimulator.from_text(text)

    if item_file is not None:
        item_path = Path(item_file).expanduser()
        if not item_path.is_file():
            raise FileNotFoundError(f"Item clipboard file not found: {item_file}")
        raw_clip = item_path.read_text(encoding="utf-8-sig")
        drop = drop_item_from_clipboard(raw_clip, area_level=area_level, index=sim.index)
        result = sim.evaluate(drop, resolve=False)
    elif item_text is not None and item_text.strip():
        drop = drop_item_from_clipboard(item_text, area_level=area_level, index=sim.index)
        result = sim.evaluate(drop, resolve=False)
    else:
        eff_base = base.strip() if (base and base.strip()) else None
        if eff_base is None:
            if waystone_tier is not None:
                eff_base = f"Waystone (Tier {waystone_tier})"
            elif gem_level is not None and item_class and "uncut" in item_class.lower():
                singular = item_class.strip().removesuffix("s")
                eff_base = f"{singular} (Level {gem_level})"
            else:
                raise ValueError(
                    "Specify a drop target with --base <BaseType>, --item-file <path>, "
                    "or --preset standard."
                )

        mods_list: list[str] = []
        if explicit_mods is not None:
            raw_mods = [explicit_mods] if isinstance(explicit_mods, str) else list(explicit_mods)
            for m in raw_mods:
                cleaned_m = str(m).strip()
                if cleaned_m:
                    mods_list.append(cleaned_m)

        eff_ilvl = item_level if item_level is not None else (gem_level if gem_level else 80)
        eff_area = area_level if area_level is not None else 80
        drop = SimulatedDropItem(
            base_type=eff_base,
            item_class=item_class,
            rarity=normalize_rarity(rarity),
            item_level=eff_ilvl,
            area_level=eff_area,
            drop_level=drop_level,
            quality=quality,
            stack_size=max(1, stack_size),
            waystone_tier=waystone_tier,
            gem_level=gem_level,
            unidentified_item_tier=unidentified_item_tier,
            sockets=sockets,
            corrupted=corrupted,
            twice_corrupted=twice_corrupted,
            explicit_mods=mods_list,
        )
        result = sim.evaluate(drop, resolve=True, explicit_item_level=item_level is not None)

    out = result.model_dump(mode="json")
    out["patch"] = POE2_PATCH
    out["source"] = source_label
    out["total_blocks"] = len(sim.parsed.blocks)
    return out


def poe2_filter_presets() -> dict[str, Any]:
    """Themes, sounds and strictness."""
    return common._safe_tool_call(execute_filter_presets)


def poe2_filter_generate(
    strictness: str | None = None,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: dict[str, str] | list[str] | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: list[str] | str | None = None,
    build_profile: dict[str, Any] | str | None = None,
    milestone_profile: dict[str, Any] | str | None = None,
    highlight_bases: list[str] | str | None = None,
    hide_classes: list[str] | str | None = None,
    min_gem_level: int | None = None,
    chancing_bases: list[str] | str | None = None,
    out_path: str | None = None,
    sound_dir: str | None = None,
    preview_html: str | None = None,
    install: bool = False,
    install_dir: str | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    include_text: bool = False,
    preset: str | None = None,
    min_currency_ex: float | None = None,
    min_unique_ex: float | None = None,
    sound_mode: str = "native",
    offline_snapshot: str | None = None,
    bypass_cache: bool = False,
) -> dict[str, Any]:
    """Generate a PoE2 filter from prices, PoB XML, `build_profile`, or `milestone_profile` diff."""
    return common._safe_tool_call(
        lambda: execute_filter_generate(
            strictness=strictness,
            preset=preset,
            min_currency_ex=min_currency_ex,
            min_unique_ex=min_unique_ex,
            sound_mode=sound_mode,
            offline_snapshot=offline_snapshot,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night_mode,
            lowpass_hz=lowpass_hz,
            custom_callouts=custom_callouts,
            pob=pob,
            slot=slot,
            slots=slots,
            build_profile=build_profile,
            milestone_profile=milestone_profile,
            highlight_bases=highlight_bases,
            hide_classes=hide_classes,
            min_gem_level=min_gem_level,
            chancing_bases=chancing_bases,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            bypass_cache=bypass_cache,
            include_text=include_text,
        )
    )


def poe2_filter_restyle(
    source: str,
    theme: str | None = None,
    look: str | None = None,
    cvd_safe: str | bool | None = None,
    sound_style: str | None = None,
    musical_key: str = "D",
    scale: str = "lydian",
    warm_night_mode: bool = False,
    lowpass_hz: float | None = None,
    custom_callouts: dict[str, str] | list[str] | None = None,
    pob: str | None = None,
    slot: str | None = None,
    slots: list[str] | str | None = None,
    build_profile: dict[str, Any] | str | None = None,
    milestone_profile: dict[str, Any] | str | None = None,
    highlight_bases: list[str] | str | None = None,
    hide_classes: list[str] | str | None = None,
    min_gem_level: int | None = None,
    chancing_bases: list[str] | str | None = None,
    out_path: str | None = None,
    sound_dir: str | None = None,
    preview_html: str | None = None,
    install: bool = False,
    install_dir: str | None = None,
    filter_name: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline: bool = False,
    base_only: bool = True,
    overwrite: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    """NeverSink tier/file. base_only=false injects live prices, build_profile, or milestone."""
    return common._safe_tool_call(
        lambda: execute_filter_restyle(
            source=source,
            base_only=base_only,
            overwrite=overwrite,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night_mode,
            lowpass_hz=lowpass_hz,
            custom_callouts=custom_callouts,
            pob=pob,
            slot=slot,
            slots=slots,
            build_profile=build_profile,
            milestone_profile=milestone_profile,
            highlight_bases=highlight_bases,
            hide_classes=hide_classes,
            min_gem_level=min_gem_level,
            chancing_bases=chancing_bases,
            out_path=out_path,
            sound_dir=sound_dir,
            preview_html=preview_html,
            install=install,
            install_dir=install_dir,
            filter_name=filter_name,
            league=league,
            offline=offline,
            include_text=include_text,
        )
    )


def poe2_filter_validate(
    filter_file_or_text: str,
    sound_dir: str | None = None,
) -> dict[str, Any]:
    """Check grammar and bases."""
    return common._safe_tool_call(
        lambda: execute_filter_validate(
            filter_file_or_text=filter_file_or_text,
            sound_dir=sound_dir,
        )
    )


def poe2_filter_heal(
    filter_file_or_text: str,
    out_path: str | None = None,
    sound_dir: str | None = None,
    include_text: bool = False,
) -> dict[str, Any]:
    """Repair obsolete filter syntax."""
    return common._safe_tool_call(
        lambda: execute_filter_heal(
            filter_file_or_text=filter_file_or_text,
            out_path=out_path,
            sound_dir=sound_dir,
            include_text=include_text,
        )
    )
