# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from poe2brain.config import get_pob2_paths
from poe2brain.filters import (
    BUILTIN_THEME_PRESETS,
    FilterGenerator,
    FilterValidator,
    NeverSinkAdapter,
    SoundPackGenerator,
    compose_theme,
    compute_wcag_contrast,
    detect_poe2_filter_dir,
    extract_build_filter_context,
    get_filter_gamedata_index,
    install_filter_bundle,
    list_visual_themes,
    render_filter_preview_html,
    to_filter_class,
)
from poe2brain.filters.coop import extract_build_filter_context_from_xml
from poe2brain.knowledge.tree import load_passive_tree_from_sqlite
from poe2brain.models.filters import (
    BuildFilterContext,
    SoundPackStyle,
    SoundSynthesisParams,
    StrictnessTier,
)


def test_sqlite_item_class_translation_and_055_index() -> None:
    idx = get_filter_gamedata_index()
    assert to_filter_class("Body Armour", idx) == "Body Armours"
    assert to_filter_class("SoulCore", idx) == "Augment"
    assert to_filter_class("TowerAugmentation", idx) == "Tablet"
    assert to_filter_class("UtilityFlask", idx) == "Charms"
    assert to_filter_class("Map", idx) == "Waystones"
    assert to_filter_class("Warstaff", idx) == "Quarterstaves"
    assert to_filter_class("UncutReservationGemStackable", idx) == "Uncut Spirit Gems"
    assert to_filter_class("UncutSkillGemStackable", idx) == "Uncut Skill Gems"
    assert to_filter_class("Meta Skill Gem", idx) is None
    assert to_filter_class("PinnacleKey_OLD", idx) is None

    assert "Gold" in idx.basetype_to_classes
    assert "Origin Cradle" in idx.live_poe2_basetypes
    assert "Origin Core" in idx.live_poe2_basetypes

    assert "Fist of Kalguur" not in idx.basetype_to_classes
    assert "Fragments of the Past" not in idx.basetype_to_classes
    assert "Orb of Alteration" in idx.dormant_or_removed_basetypes
    assert "Omen of Homogenising Exaltation" in idx.dormant_or_removed_basetypes
    assert "Omen of Recombination" in idx.dormant_or_removed_basetypes


def test_validator_catches_all_seven_poe2_crash_traps(tmp_path: Path) -> None:
    validator = FilterValidator()

    bad_filter = """
Show
\tClass == "Body Armour"
\tBaseType == "Fist of Kalguur" "Orb of Alteration" "Omen of Homogenising Exaltation"
\tSocketGroup "RGB"
\tMapTier >= 15
\tHasExplicitMod >= 2 "Merciless"
\tItemLevel >= 82
\tItemLevel <= 70
\tSetFontSize 12
\tCustomAlertSound "/Users/abs/divine.wav" 300
\tContinue
\tSetTextColor 255 255 255 255

Show
\tBaseType == "Divine Orb"
\tSetFontSize 45

Show
\tBaseType == "Divine Orb"
\tSetFontSize 40
"""
    rep = validator.validate_text(bad_filter, filter_dir=tmp_path)
    assert not rep.valid
    codes = {d.code for d in rep.diagnostics}
    assert "internal_item_class_id" in codes
    assert "unknown_basetype" in codes
    assert "dormant_or_removed_item" in codes
    assert "poe1_legacy_condition" in codes
    assert "has_explicit_mod_space" in codes
    assert "contradictory_condition" in codes
    assert "font_size_out_of_range" in codes
    assert "absolute_sound_path" in codes
    assert "statement_after_continue" in codes
    assert "shadowed_rule" in codes

    good_filter = """
Show
\tClass == "Quarterstaves"
\tRarity Rare
\tSockets >= 2
\tUnidentifiedItemTier >= 4
\tHasExplicitMod >=2 "Merciless" "Flaring"
\tSetFontSize 42
\tSetTextColor 255 215 90 255
\tSetBorderColor 255 215 90 255
\tSetBackgroundColor 20 16 28 245
\tPlayAlertSound 2 300
\tPlayEffect Yellow Temp
\tMinimapIcon 1 Yellow Diamond
"""
    good_rep = validator.validate_text(good_filter)
    assert good_rep.valid
    assert good_rep.error_count == 0
    assert good_rep.warning_count == 0


def test_builtin_themes_and_agentic_composer_wcag_and_hierarchy() -> None:
    themes = list_visual_themes()
    assert len(themes) >= 8
    expected = {
        "forbidden_abyss",
        "solaris_gold",
        "vaal_blood",
        "cyberpunk_neon",
        "darkmode_obsidian",
        "cobalt_arcane",
        "zen_minimal",
        "colorblind_safe",
    }
    assert expected.issubset(set(BUILTIN_THEME_PRESETS))

    for theme in themes:
        for tier_key, st in theme.tiers.items():
            assert 18 <= st.font_size <= 45
            ratio = compute_wcag_contrast(st.text_color, st.background_color)
            assert ratio >= 4.5, f"{theme.id}.{tier_key} contrast {ratio} < 4.5"

    composed = compose_theme(
        "synthwave neon pink and cyan on pitch black, "
        "huge text on divines, subtle muted yellows on b-tier",
        overrides={
            "c": {
                "text_color": "#202026",
                "background_color": "#181820",
            },
        },
    )
    assert composed.base_preset == "cyberpunk_neon"
    assert composed.tiers["s_plus"].font_size == 45
    assert composed.tiers["b"].beam is None
    assert composed.tiers["c"].contrast_ratio >= 4.5
    fonts = [composed.tiers[k].font_size for k in ("s_plus", "s", "a", "b", "c", "d")]
    assert fonts == sorted(fonts, reverse=True)

    # Regression: "obsidian" dark swatch must set background (#0e1017), NOT displace magenta/cyan!
    cyber_obs = compose_theme(
        "cyberpunk neon magenta and cyan on deep obsidian, huge divine labels"
    )
    assert cyber_obs.base_preset == "cyberpunk_neon"
    assert cyber_obs.tiers["s_plus"].font_size == 45
    assert cyber_obs.tiers["s_plus"].border_color.to_hex() == "#ff0099"
    assert cyber_obs.tiers["s"].border_color.to_hex() == "#00f5ff"
    assert cyber_obs.tiers["s"].beam is not None and cyber_obs.tiers["s"].beam.color == "Pink"
    assert cyber_obs.tiers["a"].beam is not None and cyber_obs.tiers["a"].beam.color == "Cyan"
    s_bg = cyber_obs.tiers["s"].background_color
    assert (s_bg.r, s_bg.g, s_bg.b) == (14, 16, 23)


def test_soundpack_generator_synth_and_voice_callout(tmp_path: Path) -> None:
    gen = SoundPackGenerator()

    synth_pack = gen.generate_pack(
        tmp_path,
        style=SoundPackStyle.CYBER_SYNTH,
        pack_id="cyber_phrygian",
        params=SoundSynthesisParams(
            musical_key="F#",
            scale="phrygian",
            brightness=1.35,
            punch=1.25,
            reverb_tail=0.9,
            export_mp3=False,
        ),
        tiers=("s_plus", "a", "b"),
    )
    assert synth_pack.pack_id == "poe2brain_cyber_phrygian"
    assert set(synth_pack.clips) == {"s_plus", "a", "b"}

    wav_file = Path(synth_pack.pack_dir) / synth_pack.clips["s_plus"].filename_wav
    assert wav_file.is_file()
    with wave.open(str(wav_file), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 44100
        frames = wf.readframes(wf.getnframes())
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    peak = max(abs(s) for s in samples)
    assert 20_000 <= peak <= 32_767

    voice_pack = gen.generate_pack(
        tmp_path,
        style=SoundPackStyle.VOICE_CALLOUT,
        pack_id="callout_test",
        params=SoundSynthesisParams(
            prefer_local_ai_tts=False,
            custom_callouts={"s_plus": "Mirror Tier!"},
        ),
        tiers=("s_plus",),
    )
    clip = voice_pack.clips["s_plus"]
    assert clip.sample_rate == 44100
    assert clip.channels == 2
    assert clip.bits == 16
    assert (Path(voice_pack.pack_dir) / clip.filename_wav).is_file()


@pytest.mark.parametrize(
    "strictness",
    [
        StrictnessTier.SOFT,
        StrictnessTier.REGULAR,
        StrictnessTier.SEMI_STRICT,
        StrictnessTier.STRICT,
        StrictnessTier.VERY_STRICT,
        StrictnessTier.UBER_STRICT,
    ],
)
def test_native_filter_generator_all_strictnesses_and_unique_safety(
    strictness: StrictnessTier,
) -> None:
    fg = FilterGenerator()
    res = fg.generate(
        filter_name=f"test_{strictness.value}",
        strictness=strictness,
        theme="solaris_gold",
        use_live_economy=False,
    )
    assert res.validation.valid
    assert res.validation.error_count == 0
    assert "Zarokh's Reliquary Key: Temporalis" in res.filter_text
    # Shared multi-unique bases ("Silk Robe" / "Stellar Amulet") stay visible on uber_strict
    assert '"Silk Robe"' in res.filter_text
    assert '"Stellar Amulet"' in res.filter_text


def test_live_class_and_ascendancy_filter_matrix() -> None:
    shields = {"Tower Shields", "Crest Shields", "Targes"}
    caster = {"Wands", "Sceptres", "Staves"}
    matrix = {
        "Warrior": (
            {"Titan", "Warbringer", "Smith of Kitava"},
            {"One Hand Maces", "Two Hand Maces"},
            shields,
        ),
        "Ranger": ({"Deadeye", "Pathfinder"}, {"Bows"}, {"Quivers"}),
        "Huntress": ({"Amazon", "Spirit Walker", "Ritualist"}, {"Spears"}, {"Bucklers"}),
        "Mercenary": ({"Tactician", "Witchhunter", "Gemling Legionnaire"}, {"Crossbows"}, set()),
        "Druid": ({"Oracle", "Shaman"}, {"Talismans", "Staves"}, set()),
        "Witch": ({"Infernalist", "Blood Mage", "Lich", "Abyssal Lich"}, caster, {"Foci"}),
        "Sorceress": (
            {"Stormweaver", "Chronomancer", "Disciple of Varashta"},
            caster,
            {"Foci"},
        ),
        "Monk": ({"Martial Artist", "Invoker", "Acolyte of Chayula"}, {"Quarterstaves"}, set()),
        "Duelist": ({"Knight", "Master at Arms"}, {"One Hand Swords", "Two Hand Swords"}, shields),
        "Shadow": ({"Assassin", "Infiltrator"}, {"Daggers", "Traps"}, set()),
    }
    tree = load_passive_tree_from_sqlite()
    assert len(tree.classes) == 10
    assert len(tree.ascendancies) == 27
    assert tree.classes.keys() == matrix.keys()
    idx = get_filter_gamedata_index()
    for name, (ascendancies, weapons, offhands) in matrix.items():
        assert {asc.name for asc in tree.classes[name].ascendancies} == ascendancies
        for asc in ascendancies:
            ctx = extract_build_filter_context_from_xml(
                f'<PathOfBuilding2><Build className="{name}" ascendClassName="{asc}" '
                'level="86"/></PathOfBuilding2>',
                index=idx,
            )
            assert (ctx.class_name, ctx.ascendancy_name) == (name, asc)
            assert set(ctx.weapon_filter_classes) == weapons, asc
            assert set(ctx.offhand_filter_classes) == offhands, asc
            assert weapons | offhands <= idx.valid_filter_classes


def test_pob2_build_aware_filter_generation(pob_daemon_socket: Path) -> None:
    fg = FilterGenerator()
    if get_pob2_paths().is_ready:
        from poe2brain.pob import BuildService, Pob2Bridge

        svc = BuildService(bridge=Pob2Bridge(socket_path=pob_daemon_socket))
        try:
            svc.create_character("Monk", "Invoker", level=85, slot="filter_test")
            svc.equip_item(
                "Rarity: RARE\nStorm Spire\nSlicing Quarterstaff\n"
                "Implicits: 0\n+120% increased Physical Damage",
                slot="filter_test",
            )
            ctx = extract_build_filter_context(svc, slot="filter_test")
        finally:
            svc.close()
    else:
        ctx = BuildFilterContext(
            class_name="Monk",
            ascendancy_name="Invoker",
            level=85,
            main_skill="Tempest Flurry",
            weapon_filter_classes=["Quarterstaves"],
            offhand_filter_classes=[],
            preferred_armour_tags=["dex_int_armour", "dex_armour"],
            uncapped_resists=["fire", "chaos"],
            equipped_bases=["Slicing Quarterstaff"],
        )

    assert "Quarterstaves" in ctx.weapon_filter_classes
    res = fg.generate(
        strictness=StrictnessTier.STRICT,
        theme="cobalt_arcane",
        build_context=ctx,
        use_live_economy=False,
    )
    assert res.validation.valid
    assert res.validation.error_count == 0
    assert res.filter_name == "poe2brain_strict"
    assert "pob_top_weapons_ilvl81" in res.filter_text
    assert '"Quarterstaves"' in res.filter_text
    assert '"Ruby Charm"' in res.filter_text


def test_neversink_healer_and_restyler_zero_errors(tmp_path: Path) -> None:
    stale_neversink_sample = """# NeverSink's Indepth Loot Filter - for Path of Exile 2
# VERSION: 0.10.4

# [[0100]] OVERRIDE AREA 1
Show # %D6 $type->gold $tier->stack3
\tStackSize >= 1000
\tBaseType == "Gold"
\tSetFontSize 40
\tSetTextColor 255 255 255 255
\tSetBorderColor 255 255 255 255
\tSetBackgroundColor 20 20 0 255

Show # %D9 $type->currency $tier->s
\tClass == "Stackable Currency"
\tBaseType == "Divine Orb" "Mirror of Kalandra" "Fist of Kalguur"
\tSetFontSize 45
\tSetTextColor 255 0 0 255
\tSetBorderColor 255 0 0 255
\tSetBackgroundColor 255 255 255 255
\tPlayAlertSound 6 300

Show # %D4 $type->fragments- $tier->b
\tBaseType == "Fragments of the Past"
\tSetFontSize 38

Show # $type->exoticmods $tier->cmranged
\tHasExplicitMod >= 1 "Merciless" "Flaring"
\tSetFontSize 40
"""
    raw_report = FilterValidator().validate_text(stale_neversink_sample)
    assert not raw_report.valid

    pack = SoundPackGenerator().generate_pack(
        tmp_path,
        style=SoundPackStyle.ZEN_MINIMAL,
        pack_id="zen_ns",
        params=SoundSynthesisParams(export_mp3=False),
        tiers=("s_plus", "s", "a", "b", "c"),
    )

    adapter = NeverSinkAdapter()
    healed = adapter.restyle_and_heal(
        stale_neversink_sample,
        theme="darkmode_obsidian",
        sound_pack=pack,
        require_custom_sounds=True,
        base_only=False,
        output_path=tmp_path / "healed_ns.filter",
    )
    assert healed.validation.valid
    assert healed.validation.error_count == 0
    assert "Fist of Kalguur" in healed.healed_basetypes
    assert "Fragments of the Past" in healed.healed_basetypes
    assert "Fist of Kalguur" not in healed.filter_text
    assert "Zarokh's Reliquary Key: Temporalis" in healed.filter_text
    assert "HasExplicitMod >=1" in healed.filter_text

    full_ns_path = Path(
        "/tmp/poe2brain-filter/neversink-poe2/NeverSink's filter 2 - 2-SEMI-STRICT.filter"
    )
    if full_ns_path.is_file():
        full_healed = adapter.restyle_and_heal(
            source_filter_path=full_ns_path,
            theme="forbidden_abyss",
            inject_055_overrides=True,
            base_only=False,
        )
        assert full_healed.validation.valid, (
            f"Full NeverSink heal errors: {full_healed.validation.diagnostics[:5]}"
        )
        assert full_healed.validation.error_count == 0
        assert "Fist of Kalguur" in full_healed.healed_basetypes

    import os

    import httpx

    from poe2brain.http import Poe2HttpClient

    seen_ns_urls: list[str] = []

    def ns_mock_handler(request: httpx.Request) -> httpx.Response:
        seen_ns_urls.append(str(request.url))
        assert "3-STRICT.filter" in str(request.url)
        return httpx.Response(200, text=stale_neversink_sample)

    mock_http = Poe2HttpClient(sync_transport=httpx.MockTransport(ns_mock_handler))
    try:
        remote_mock_adapter = NeverSinkAdapter(http_client=mock_http)
        remote_healed = remote_mock_adapter.restyle_and_heal(
            strictness=StrictnessTier.STRICT,
            style_prompt="cyberpunk neon magenta and cyan on deep obsidian",
        )
        assert len(seen_ns_urls) == 1
        assert remote_healed.validation.valid
        assert remote_healed.validation.error_count == 0
        assert "Fist of Kalguur" in remote_healed.healed_basetypes
    finally:
        mock_http.close()

    if os.environ.get("POE2_LIVE_TESTS") == "1":
        live_healed = adapter.restyle_and_heal(
            strictness=StrictnessTier.SEMI_STRICT,
            style_prompt="cyberpunk neon magenta and cyan on deep obsidian, huge divine labels",
        )
        assert live_healed.validation.valid
        assert live_healed.validation.error_count == 0
        assert {"Fist of Kalguur", "Fragments of the Past"}.issubset(
            set(live_healed.healed_basetypes)
        )


def test_preview_html_and_bundle_installer(tmp_path: Path) -> None:
    assert detect_poe2_filter_dir(
        platform_override="darwin", home_dir=Path("/Users/alice")
    ) == Path("/Users/alice/Library/Application Support/Path of Exile 2")
    assert detect_poe2_filter_dir(platform_override="win32", home_dir=Path("/Users/alice")) == Path(
        "/Users/alice/Documents/My Games/Path of Exile 2"
    )

    pack = SoundPackGenerator().generate_pack(
        tmp_path / "staging",
        style=SoundPackStyle.ARCADE_RETRO,
        pack_id="arcade_pack",
        params=SoundSynthesisParams(export_mp3=False),
        tiers=("s_plus", "s", "a"),
    )
    theme = compose_theme("vaal crimson and gold")
    res = FilterGenerator().generate(
        filter_name="poe2brain_arcade",
        theme=theme,
        sound_pack=pack,
        require_custom_sounds=True,
        use_live_economy=False,
    )

    with pytest.raises(ValueError, match="onlinefilters"):
        install_filter_bundle(res, target_dir=tmp_path / "onlinefilters", sound_pack=pack)

    poe2_dir = tmp_path / "Path of Exile 2"
    installed_filter = install_filter_bundle(res, target_dir=poe2_dir, sound_pack=pack)
    assert installed_filter.is_file()
    assert (poe2_dir / "poe2brain_arcade_pack" / "s_plus.wav").is_file()
    assert res.validation.valid

    html_out = tmp_path / "preview.html"
    html_doc = render_filter_preview_html(theme, result=res, sound_pack=pack, output_path=html_out)
    assert html_out.is_file()
    assert "data:audio/wav;base64," in html_doc
    assert "Divine Orb" in html_doc
    assert "Contrast" in html_doc


def test_chinese_vibe_filter_look_prompt_and_intent() -> None:
    from poe2brain.filters.themes import parse_look_intent

    intent = parse_look_intent("赛博霓虹 护耳 凌晨2点 电子音效")
    assert intent["warm_night_mode"] is True
    assert intent["sound_style"] == "cyber_synth"
    assert intent["cvd_safe"] is None

    cvd_intent = parse_look_intent("暗黑金色 红绿色盲 轻柔钢琴")
    assert cvd_intent["cvd_safe"] == "deuteranopia"
    assert cvd_intent["sound_style"] == "zen_minimal"

    theme = compose_theme("赛博霓虹，品红和青色，纯黑背景，神圣超大")
    assert theme.base_preset == "cyberpunk_neon"
    assert theme.id == "custom_cyberpunk_neon"
    assert theme.tiers["s_plus"].font_size == 45
    assert theme.tiers["s_plus"].border_color.to_hex() == "#ff0099"
    assert theme.tiers["s"].border_color.to_hex() == "#00f5ff"
    s_bg = theme.tiers["s"].background_color
    assert (s_bg.r, s_bg.g, s_bg.b) == (6, 7, 11)

    zh_voice = parse_look_intent("暗黑金色 中文语音播报")
    assert zh_voice["sound_style"] == "voice_callout"
    assert zh_voice["voice_language"] == "zh"


def test_endgame_filter_exceptional_bases_gems_jewellery_and_strictness_pruning(
    tmp_path: Path,
) -> None:
    fg = FilterGenerator()

    strict_res = fg.generate(
        filter_name="strict_055",
        strictness=StrictnessTier.STRICT,
        theme="darkmode_obsidian",
        use_live_economy=False,
    )
    assert strict_res.validation.valid
    assert strict_res.validation.error_count == 0
    assert "Quality >= 21" in strict_res.filter_text
    assert "Sockets >= 3" in strict_res.filter_text
    assert "ItemLevel == 19" in strict_res.filter_text
    assert "jewellery_ilvl81" in strict_res.filter_text
    assert "meta_weapons_ilvl82" in strict_res.filter_text
    assert "$type->salvage $tier->multi_sockets" in strict_res.filter_text
    assert "flasks_charms_endgame" in strict_res.filter_text
    assert "jewellery_normal_magic_endgame" in strict_res.filter_text
    assert "$type->gems $tier->uncut_low" in strict_res.filter_text

    uber_res = fg.generate(
        filter_name="uber_055",
        strictness=StrictnessTier.UBER_STRICT,
        theme="solaris_gold",
        use_live_economy=False,
    )
    assert uber_res.validation.valid
    assert uber_res.validation.error_count == 0
    assert "Quality >= 21" in uber_res.filter_text
    assert "Sockets >= 3" in uber_res.filter_text
    assert "$type->salvage $tier->multi_sockets" not in uber_res.filter_text
    assert "uncut_support_low" in uber_res.filter_text

    zh_pack = SoundPackGenerator().generate_pack(
        tmp_path,
        style=SoundPackStyle.VOICE_CALLOUT,
        pack_id="zh_callout_test",
        params=SoundSynthesisParams(
            prefer_local_ai_tts=False,
            voice_language="zh",
            export_mp3=False,
        ),
        tiers=("s_plus", "build_upgrade"),
    )
    assert zh_pack.clips["s_plus"].callout_text == "神圣石，出大货！"
    assert zh_pack.clips["build_upgrade"].callout_text == "核心装备底材！"
    assert (Path(zh_pack.pack_dir) / "s_plus.wav").is_file()


def test_restyle_safety_defaults_overwrite_guard_and_strict_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import poe2brain.filters as filters_pkg
    import poe2brain.filters.preview as preview_mod
    from poe2brain.models.filters import FilterDiagnostic, FilterValidationReport

    adapter = NeverSinkAdapter()
    monkeypatch.setattr(
        adapter.generator,
        "collect_market_prices",
        lambda **kwargs: pytest.fail("base_only default should not fetch market prices"),
    )

    valid_src = (
        'Show\n\tBaseType == "Divine Orb"\n\tSetFontSize 42\n'
        "\tSetTextColor 11 22 33 255\n\tPlayAlertSound 4 200\n"
    )
    src_file = tmp_path / "player.filter"
    src_file.write_text(valid_src, encoding="utf-8")

    branched = adapter.restyle_and_heal(
        source_filter_path=src_file,
        output_path=tmp_path / "player_copy.filter",
    )
    assert branched.validation.valid
    assert branched.injected_override_blocks == 0
    assert branched.filter_text == valid_src

    with pytest.raises(ValueError, match="overwrite"):
        adapter.restyle_and_heal(
            source_filter_path=src_file,
            theme="cyberpunk_neon",
            output_path=src_file,
        )
    assert src_file.read_text(encoding="utf-8") == valid_src

    overwritten = adapter.restyle_and_heal(
        source_filter_path=src_file,
        theme="cyberpunk_neon",
        output_path=src_file,
        overwrite=True,
    )
    assert overwritten.validation.valid
    assert "SetTextColor 11 22 33" not in src_file.read_text(encoding="utf-8")

    bad_out = tmp_path / "should_not_exist.filter"
    invalid_report = FilterValidationReport(
        valid=False,
        patch="1.0.0",
        total_blocks=1,
        error_count=1,
        warning_count=0,
        diagnostics=[
            FilterDiagnostic(
                severity="error",
                code="synthetic_error",
                line=1,
                message="Synthetic validation failure",
            )
        ],
    )
    monkeypatch.setattr(adapter.validator, "validate_text", lambda *a, **kw: invalid_report)
    with pytest.raises(RuntimeError, match="failed validation"):
        adapter.restyle_and_heal(
            source_filter_text=valid_src,
            output_path=bad_out,
        )
    assert not bad_out.exists()

    guarded = filters_pkg.detect_poe2_filter_dir()
    assert guarded == preview_mod.resolve_filter_install_dir(None)
    assert "_poe2_filter_dir_guard" in str(guarded)
    real_dir = preview_mod.detect_poe2_filter_dir(home_dir=Path.home())
    with pytest.raises(RuntimeError, match="Blocked test write to real PoE2 filter"):
        preview_mod.resolve_filter_install_dir(real_dir)


def test_filter_generator_output_parity_and_coop_sections() -> None:
    import pytest

    from poe2brain.filters import coop
    from poe2brain.filters.generator import FilterGenerator, merge_build_filter_contexts
    from poe2brain.models.filters import BuildFilterContext, StrictnessTier

    fg = FilterGenerator()

    carry = BuildFilterContext(
        class_name="Ranger",
        ascendancy_name="Deadeye",
        level=92,
        main_skill="Lightning Arrow",
        weapon_filter_classes=["Bows"],
        offhand_filter_classes=["Quivers"],
        preferred_armour_tags=["dex_armour"],
        uncapped_resists=["chaos"],
        equipped_bases=["Gemini Bow"],
    )
    support = BuildFilterContext(
        class_name="Huntress",
        ascendancy_name="Spirit Walker",
        level=90,
        main_skill="Companion Bond",
        weapon_filter_classes=["Spears"],
        offhand_filter_classes=["Bucklers"],
        preferred_armour_tags=["dex_int_armour"],
        uncapped_resists=["fire"],
        equipped_bases=[],
    )
    merged = merge_build_filter_contexts([carry, support])
    assert merged.weapon_filter_classes == ["Bows", "Spears"]
    assert merged.offhand_filter_classes == ["Quivers", "Bucklers"]
    assert merged.uncapped_resists == ["chaos", "fire"]
    assert len(merged.party_members) == 2

    res_a = fg.generate(
        filter_name="modular_parity_check",
        strictness=StrictnessTier.STRICT,
        theme="forbidden_abyss",
        use_live_economy=False,
        build_contexts=[carry, support],
    )
    res_b = fg.generate(
        filter_name="modular_parity_check",
        strictness=StrictnessTier.STRICT,
        theme="forbidden_abyss",
        use_live_economy=False,
        build_context=merged,
    )

    assert res_a.validation.valid is True
    assert res_a.filter_text == res_b.filter_text
    assert res_a.economy_tiered_items == res_b.economy_tiered_items
    assert res_a.injected_override_blocks == res_b.injected_override_blocks
    assert "# poe2brain Loot Filter" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_top_weapons_ilvl81" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_uncapped_resist_charms" in res_a.filter_text
    assert "$type->build_upgrade $tier->pob_azmeri_idols" in res_a.filter_text
    assert "$type->waystones $tier->waystone_t15_t16" in res_a.filter_text
    assert "$type->safety_fallback $tier->anyremaining" in res_a.filter_text

    ssf_res = fg.generate(
        strictness=StrictnessTier.UBER_STRICT,
        league="SSF Conquerors of Wraeclast",
        use_live_economy=False,
    )
    assert ssf_res.validation.valid is True
    assert '"Exalted Orb"' in ssf_res.filter_text
    assert "$type->hidelayer $tier->raresendgame" in ssf_res.filter_text

    with pytest.raises(ValueError, match="at least one BuildFilterContext"):
        coop.merge_build_filter_contexts([])


def test_theme_presets_static_contracts_and_tables() -> None:
    from poe2brain.filters import themes
    from poe2brain.filters.theme_presets import (
        CVD_AUDIT_TIERS,
        CVD_PROMPT_KEYWORDS,
        CVD_SAFE_COLOR_REMAP,
        LOOK_CVD_KEYWORDS,
        LOOK_SOUND_STYLE_KEYWORDS,
        LOOK_WARM_NIGHT_KEYWORDS,
        LOOK_ZH_VOICE_KEYWORDS,
        NAMED_SWATCHES,
        POE_COLOR_PALETTE,
        PROMPT_PRESET_KEYWORDS,
        THEME_PRESETS,
        TIER_ALIASES,
        TIER_HIERARCHY,
        ThemePresetSpec,
        TierPresetSpec,
        build_builtin_presets,
    )
    from poe2brain.filters.themes import BUILTIN_THEME_PRESETS

    expected_presets = {
        "forbidden_abyss",
        "solaris_gold",
        "vaal_blood",
        "cyberpunk_neon",
        "darkmode_obsidian",
        "cobalt_arcane",
        "zen_minimal",
        "colorblind_safe",
    }
    expected_tiers = {
        "s_plus",
        "s",
        "a",
        "b",
        "c",
        "d",
        "build_upgrade",
        "waystone_high",
        "waystone_prog",
        "chancing",
        "gold_high",
        "gold_low",
    }
    assert set(THEME_PRESETS) == expected_presets
    assert set(BUILTIN_THEME_PRESETS) == expected_presets

    for preset_id, spec in THEME_PRESETS.items():
        assert isinstance(spec, ThemePresetSpec)
        assert spec.id == preset_id
        assert set(spec.tiers) == expected_tiers
        for tier_spec in spec.tiers.values():
            assert isinstance(tier_spec, TierPresetSpec)

    assert len(POE_COLOR_PALETTE) == 11
    assert "gold" in NAMED_SWATCHES and "金色" in NAMED_SWATCHES
    assert "deuteranopia" in CVD_PROMPT_KEYWORDS and "色盲" in CVD_PROMPT_KEYWORDS
    assert len(PROMPT_PRESET_KEYWORDS) >= 7
    assert TIER_ALIASES["divine"] == "s_plus" and TIER_ALIASES["引路石"] == "waystone_high"
    assert len(CVD_AUDIT_TIERS) == 11
    assert CVD_SAFE_COLOR_REMAP == {"Red": "Orange", "Green": "Cyan"}
    assert len(TIER_HIERARCHY) == 6
    assert len(LOOK_CVD_KEYWORDS) == 4
    assert "2am" in LOOK_WARM_NIGHT_KEYWORDS and "护耳" in LOOK_WARM_NIGHT_KEYWORDS
    assert len(LOOK_SOUND_STYLE_KEYWORDS) == 6
    assert "中文语音" in LOOK_ZH_VOICE_KEYWORDS

    rebuilt = build_builtin_presets(themes._mk_tier)
    assert set(rebuilt) == expected_presets
    for pid in expected_presets:
        assert rebuilt[pid].model_dump() == BUILTIN_THEME_PRESETS[pid].model_dump()


def test_themes_reexports_color_math_and_look_parsing() -> None:
    from poe2brain.filters import theme_presets, themes
    from poe2brain.filters.theme_presets import THEME_PRESETS
    from poe2brain.filters.themes import (
        audit_theme_cvd,
        compose_theme,
        compute_cie_delta_e,
        compute_wcag_contrast,
        ensure_wcag_contrast,
        get_visual_theme,
        list_visual_themes,
        parse_look_intent,
        simulate_cvd_color,
    )
    from poe2brain.models.filters import ColorVisionDeficiency, RgbaColor

    assert themes.THEME_PRESETS is theme_presets.THEME_PRESETS
    assert themes.TIER_HIERARCHY is theme_presets.TIER_HIERARCHY
    assert themes.build_builtin_presets is theme_presets.build_builtin_presets
    assert len(list_visual_themes()) == len(THEME_PRESETS)

    cb = get_visual_theme("colorblind_safe")
    audit = audit_theme_cvd(cb, require_unique_shapes=True)
    assert audit.cvd_safe is True

    white = RgbaColor(r=255, g=255, b=255, a=255)
    black = RgbaColor(r=0, g=0, b=0, a=255)
    assert compute_wcag_contrast(white, black) == 21.0
    adjusted, ratio = ensure_wcag_contrast(RgbaColor(r=40, g=40, b=40, a=255), black, min_ratio=4.5)
    assert ratio >= 4.5
    assert adjusted.r > 40

    sim = simulate_cvd_color((235, 45, 55), ColorVisionDeficiency.DEUTERANOPIA)
    assert compute_cie_delta_e((235, 45, 55), sim) > 0.0

    composed = compose_theme("cyberpunk neon with hot pink and cyan, huge text on divines")
    assert composed.base_preset == "cyberpunk_neon"
    assert composed.tiers["s_plus"].font_size == 45
    assert all(st.contrast_ratio >= 4.5 for st in composed.tiers.values())

    intent_en = parse_look_intent("red-green colorblind safe, 2am warm night ritual gong")
    assert intent_en == {
        "cvd_safe": "deuteranopia",
        "warm_night_mode": True,
        "sound_style": "ritual_gong",
        "voice_language": "en",
    }
    intent_zh = parse_look_intent("护耳模式，中文语音大货播报，蓝黄色盲")
    assert intent_zh == {
        "cvd_safe": "tritanopia",
        "warm_night_mode": True,
        "sound_style": "voice_callout",
        "voice_language": "zh",
    }


def test_strict_currency_only_hides_priced_items() -> None:
    from poe2brain.filters.sections import STRICTNESS_POLICIES, bucket_fungible_economy_items

    buckets, priced = bucket_fungible_economy_items(
        get_filter_gamedata_index(),
        {"Scroll of Wisdom": 0.01},
        STRICTNESS_POLICIES[StrictnessTier.UBER_STRICT],
        league="Standard",
    )
    assert priced == 1
    assert buckets["hide"] == ["Scroll of Wisdom"]
    assert {"Mirror of Kalandra", "Divine Orb"} <= set(buckets["c"])


@pytest.mark.parametrize("operator", ["==", "!="])
def test_explicit_mod_string_comparison_round_trip(operator: str) -> None:
    from poe2brain.filters import parse_filter_text

    text = f'Show\n\tHasExplicitMod {operator} "of War"'
    assert parse_filter_text(text).render().strip() == text


def test_healing_preserves_interleaved_import() -> None:
    from poe2brain.filters import heal_filter_text

    text = 'Show\n\tBaseType == "Divine Orb"\nImport "rest.filter" Optional\nHide\n'
    healed = heal_filter_text(text).healed_text
    position = healed.index('Import "rest.filter" Optional')
    assert healed.index("Divine Orb") < position < healed.index("Hide")


def test_mercenary_crossbow_shot_defaults() -> None:
    ctx = extract_build_filter_context_from_xml(
        '<PathOfBuilding2><Build className="Mercenary"/>'
        '<Skills><Skill><Gem nameSpec="Crossbow Shot"/></Skill></Skills></PathOfBuilding2>'
    )
    assert ctx.weapon_filter_classes == ["Crossbows"]
    assert ctx.offhand_filter_classes == []


def test_lineage_spirit_and_meta_filter_classes() -> None:
    classes = get_filter_gamedata_index().basetype_to_classes
    assert classes["Oisín's Oath"] == {"Support Gems"}
    assert classes["Blasphemy"] == classes["Arctic Armour"] == {"Skill Gems"}
