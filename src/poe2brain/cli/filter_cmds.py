# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE

filter_app = typer.Typer(
    help="Start with 'restyle semi_strict' for a NeverSink-based filter (base-only by default).",
    no_args_is_help=True,
)


def _render_filter_compile_summary(data: dict[str, Any], label: str) -> None:
    val = data["validation"]
    if slot := data.get("pob_slot"):
        status = {
            "saved": "saved",
            "kept_existing": "kept the existing build",
            "not_saved": f"could not save the build ({slot.get('reason')})",
        }[slot["status"]]
        console.print(f"PoB2 slot {slot['name']} · {status}", markup=False)
    if "price_summary" in data:
        prices = data["price_summary"]
        limits = prices["thresholds_ex"]
        shared = prices["multi_unique_ambiguous"]
        sound = data["sound_pack_id"] or "内置音效"
        console.print(f"中文极严过滤器 · {data['filter_name']} · {sound}", markup=False)
        if data["prices_as_of"]:
            console.print(
                f"国际服参考价 · {data['price_league']} · {data['prices_as_of']}", markup=False
            )
        else:
            console.print("缺少行情时间，未报价的通货与暗金会保留。")
        console.print(
            f"通货低于 {limits['min_currency']:g} Ex 隐藏 {prices['currency'].get('hide', 0)} 种，"
            f"单一暗金低于 {limits['min_unique']:g} Ex 隐藏 {prices['unique'].get('hide', 0)} 种。"
        )
        console.print(f"保留 {sum(shared.values())} 种共享暗金底材，拾取鉴定后再估价。")
        console.print(
            f"校验完成，共 {val['total_blocks']} 条规则，"
            f"{val['error_count']} 个错误，{val['warning_count']} 个警告。"
        )
        if data.get("filter_path"):
            console.print(f"已写入 {data['filter_path']}", markup=False)
        return
    console.print(
        f"[bold cyan]{label}[/bold cyan] — [bold]{data['filter_name']}[/bold] "
        f"(strictness={data['strictness']} | theme={data['theme_id']} | "
        f"sound={data.get('sound_pack_id') or 'builtin_poe2'})"
    )
    console.print(
        f"  Validation: valid=[bold green]{val['valid']}[/bold green] "
        f"({val['total_blocks']} blocks, {val['error_count']} errors, "
        f"{val['warning_count']} warnings)"
    )
    if data.get("game_realm") == "cn":
        source = data.get("price_source") or "国际服市场价格（国服无公开价格源）"
        console.print(f"  国服过滤器分级来源: {source}")
    if data.get("healed_basetypes"):
        console.print(f"  Healed    : {', '.join(data['healed_basetypes'])}")
    if data.get("filter_path"):
        console.print(f"  Filter    : {data['filter_path']}")
    if data.get("sound_pack"):
        console.print(f"  Soundpack : {data['sound_pack']['pack_dir']}")
    if data.get("preview_html_path"):
        console.print(f"  Preview   : {data['preview_html_path']}")
    if data.get("installed_dir"):
        console.print(f"  Installed : {data['installed_dir']}")


@filter_app.command("presets")
def filter_presets_cmd(json_output: JsonOpt = False) -> None:
    """List PoE2 visual theme presets, strictness tiers, soundpack styles, and filter dir."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_presets

        return execute_filter_presets()

    def _render(data: dict[str, Any]) -> None:
        from rich.table import Table

        console.print(
            f"[bold cyan]PoE2 {data['patch']} Filter Studio Presets[/bold cyan] "
            f"{data.get('install_hint') or data['detected_poe2_filter_dir']}"
        )
        t_table = Table(title=f"Visual Themes ({data['theme_count']})")
        t_table.add_column("ID", style="cyan")
        t_table.add_column("Name", style="bold")
        t_table.add_column("S+ Contrast", justify="right")
        t_table.add_column("Description")
        for t in data["visual_themes"]:
            t_table.add_row(
                t["id"],
                t["name"],
                f"{t['s_plus_style']['contrast_ratio']}:1",
                t["description"][:78],
            )
        console.print(t_table)

        s_table = Table(title=f"Soundpack Styles ({data['sound_style_count']})")
        s_table.add_column("Style", style="magenta")
        s_table.add_column("Description")
        for s in data["sound_styles"]:
            s_table.add_row(s["id"], s["description"])
        console.print(s_table)
        console.print("Generator presets", ", ".join(data["generator_presets"]))

    _run_cli(json_output, _compute, _render)


@filter_app.command("generate")
def filter_generate_cmd(
    strictness: Annotated[
        str | None,
        typer.Option(
            "--strictness",
            help="Strictness: soft, regular, semi_strict, strict, very_strict, uber_strict.",
        ),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="cn-very-strict (alias --strictness very-strict)."),
    ] = None,
    min_currency_ex: Annotated[
        float | None, typer.Option("--min-currency-ex", min=0, help="Minimum Ex per currency unit.")
    ] = None,
    min_unique_ex: Annotated[
        float | None,
        typer.Option("--min-unique-ex", min=0, help="Minimum Ex for single-unique bases."),
    ] = None,
    sound_mode: Annotated[
        str, typer.Option("--sound-mode", help="native | neversink-custom")
    ] = "native",
    offline_snapshot: Annotated[
        Path | None,
        typer.Option("--offline-snapshot", help="Read a league market snapshot from JSON."),
    ] = None,
    theme: Annotated[
        str | None,
        typer.Option(
            "--theme",
            help="Visual theme preset ID (defaults to forbidden_abyss unless --look is set).",
        ),
    ] = None,
    look: Annotated[
        str | None,
        typer.Option(
            "--look",
            help=(
                "Natural-language theme/audio/CVD prompt "
                "(e.g. 'obsidian gold colorblind 2am chime')."
            ),
        ),
    ] = None,
    cvd_safe: Annotated[
        str | None,
        typer.Option(
            "--cvd-safe",
            help="Colorblind-safe mode: deuteranopia, protanopia, tritanopia, or true.",
        ),
    ] = None,
    sound_style: Annotated[
        str | None,
        typer.Option(
            "--sound-style",
            help=(
                "Sound pack style: celestial_chime, ritual_gong, cyber_synth, arcade_retro, "
                "zen_minimal, voice_callout, or none."
            ),
        ),
    ] = None,
    musical_key: Annotated[
        str, typer.Option("--musical-key", help="Musical root key for synth pack (e.g. D, F#, A).")
    ] = "D",
    scale: Annotated[
        str,
        typer.Option(
            "--scale", help="Musical scale: lydian, major, minor, pentatonic, phrygian, dorian."
        ),
    ] = "lydian",
    warm_night: Annotated[
        bool,
        typer.Option(
            "--warm-night",
            help="2 AM tinnitus-safe psychoacoustic low-pass mode (<1.5% energy >2.5kHz).",
        ),
    ] = False,
    lowpass_hz: Annotated[
        float | None,
        typer.Option("--lowpass-hz", help="Custom Butterworth low-pass cutoff frequency in Hz."),
    ] = None,
    callout: Annotated[
        list[str] | None,
        typer.Option(
            "--callout",
            help="Custom spoken tier callout as tier=text (repeatable, e.g. s_plus='Divine!').",
        ),
    ] = None,
    pob: Annotated[
        str | None,
        typer.Option("--pob", help="Optional PoB2 share code, URL, or XML for build tailoring."),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Optional persisted PoB2 slot name (e.g. main) to tailor to."),
    ] = None,
    slots: Annotated[
        str | None,
        typer.Option("--slots", help="Comma-separated persisted PoB2 slots for co-op party union."),
    ] = None,
    build_profile: Annotated[
        str | None,
        typer.Option(
            "--build-profile",
            help=(
                "JSON string or .json file from `pob2 summary/items --json`, "
                "`poe2_ninja_character`, or structured build needs."
            ),
        ),
    ] = None,
    milestone_profile: Annotated[
        str | None,
        typer.Option(
            "--milestone-profile",
            help=(
                "Next Milestone diff target (higher-tier `poe.ninja` snapshot, `probe_timeline` "
                "JSON, `pob2` profile, or PoB2 code) to spotlight ONLY the upgrade gap."
            ),
        ),
    ] = None,
    highlight_base: Annotated[
        list[str] | None,
        typer.Option(
            "--highlight-base",
            help="Repeatable Base[:ilvl] to highlight (e.g. 'Zealot Bow:82', 'Prismatic Ring:82').",
        ),
    ] = None,
    hide_class: Annotated[
        list[str] | None,
        typer.Option(
            "--hide-class",
            help="Repeatable PoE2 item class to hide for non-uniques (e.g. 'One Hand Maces').",
        ),
    ] = None,
    min_gem_level: Annotated[
        int | None,
        typer.Option(
            "--min-gem-level",
            help="Show Uncut Skill/Spirit/Support Gems >= N and hide < N.",
        ),
    ] = None,
    chancing_base: Annotated[
        list[str] | None,
        typer.Option(
            "--chancing-base",
            help="Repeatable Normal rarity chancing base to highlight (e.g. 'Heavy Belt').",
        ),
    ] = None,
    out_path: Annotated[
        Path | None, typer.Option("--out", "--output", "-o", help="Output .filter file path.")
    ] = None,
    sound_dir: Annotated[
        Path | None, typer.Option("--sound-dir", help="Output root directory for custom soundpack.")
    ] = None,
    preview_html: Annotated[
        Path | None,
        typer.Option("--preview-html", help="Output path for interactive HTML drop/audio preview."),
    ] = None,
    install: Annotated[
        bool, typer.Option("--install", help="Install .filter and soundpack into PoE2 folder.")
    ] = False,
    install_dir: Annotated[
        Path | None,
        typer.Option("--install-dir", help="Override target PoE2 folder when using --install."),
    ] = None,
    filter_name: Annotated[
        str | None, typer.Option("--name", help="Optional filter display/file stem.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use offline currency/unique baselines.")
    ] = False,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline filter_text in JSON output even when --out is set.",
        ),
    ] = False,
    json_output: JsonOpt = False,
    bypass_cache: Annotated[bool, typer.Option("--no-cache")] = False,
) -> None:
    """Generate a native filter. Use --preset cn-very-strict for Chinese live-price tiers."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_generate

        return execute_filter_generate(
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
            warm_night_mode=warm_night,
            lowpass_hz=lowpass_hz,
            custom_callouts=callout,
            pob=pob,
            slot=slot,
            slots=slots,
            build_profile=build_profile,
            milestone_profile=milestone_profile,
            highlight_bases=highlight_base,
            hide_classes=hide_class,
            min_gem_level=min_gem_level,
            chancing_bases=chancing_base,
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

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_filter_compile_summary(d, "Compiled PoE2 Filter"),
        suppress_update_notice=offline_snapshot is not None,
    )


@filter_app.command("restyle")
def filter_restyle_cmd(
    source: Annotated[
        str,
        typer.Argument(
            help="Local .filter file path or NeverSink strictness (e.g. semi_strict, strict)."
        ),
    ],
    theme: Annotated[
        str | None,
        typer.Option(
            "--theme",
            help="Visual theme preset. --base-only keeps the original look by default.",
        ),
    ] = None,
    look: Annotated[
        str | None,
        typer.Option(
            "--look",
            help=(
                "Natural-language theme/audio/CVD prompt "
                "(e.g. 'obsidian gold colorblind 2am chime')."
            ),
        ),
    ] = None,
    cvd_safe: Annotated[
        str | None,
        typer.Option(
            "--cvd-safe",
            help="Colorblind-safe mode: deuteranopia, protanopia, tritanopia, or true.",
        ),
    ] = None,
    sound_style: Annotated[
        str | None,
        typer.Option("--sound-style", help="Sound pack style (or 'none')."),
    ] = None,
    musical_key: Annotated[
        str, typer.Option("--musical-key", help="Musical root key for synth pack.")
    ] = "D",
    scale: Annotated[str, typer.Option("--scale", help="Musical scale for synth pack.")] = "lydian",
    warm_night: Annotated[
        bool,
        typer.Option(
            "--warm-night",
            help="2 AM tinnitus-safe psychoacoustic low-pass mode (<1.5% energy >2.5kHz).",
        ),
    ] = False,
    lowpass_hz: Annotated[
        float | None,
        typer.Option("--lowpass-hz", help="Custom Butterworth low-pass cutoff frequency in Hz."),
    ] = None,
    callout: Annotated[
        list[str] | None,
        typer.Option(
            "--callout",
            help="Custom spoken tier callout as tier=text (repeatable, e.g. s_plus='Divine!').",
        ),
    ] = None,
    pob: Annotated[
        str | None,
        typer.Option(
            "--pob",
            help="PoB2 code, URL, file or archetype:poison_pathfinder.",
        ),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Optional persisted PoB2 slot for build override injection."),
    ] = None,
    slots: Annotated[
        str | None,
        typer.Option("--slots", help="Comma-separated persisted PoB2 slots for co-op party union."),
    ] = None,
    build_profile: Annotated[
        str | None,
        typer.Option(
            "--build-profile",
            help=(
                "JSON string or .json file from `pob2 summary/items --json`, "
                "`poe2_ninja_character`, or structured build needs."
            ),
        ),
    ] = None,
    milestone_profile: Annotated[
        str | None,
        typer.Option(
            "--milestone-profile",
            help=(
                "Next Milestone diff target (higher-tier `poe.ninja` snapshot, `probe_timeline` "
                "JSON, `pob2` profile, or PoB2 code) to spotlight ONLY the upgrade gap."
            ),
        ),
    ] = None,
    highlight_base: Annotated[
        list[str] | None,
        typer.Option(
            "--highlight-base",
            help="Repeatable Base[:ilvl] to highlight (e.g. 'Zealot Bow:82', 'Prismatic Ring:82').",
        ),
    ] = None,
    hide_class: Annotated[
        list[str] | None,
        typer.Option(
            "--hide-class",
            help="Repeatable PoE2 item class to hide for non-uniques (e.g. 'One Hand Maces').",
        ),
    ] = None,
    min_gem_level: Annotated[
        int | None,
        typer.Option(
            "--min-gem-level",
            help="Show Uncut Skill/Spirit/Support Gems >= N and hide < N.",
        ),
    ] = None,
    chancing_base: Annotated[
        list[str] | None,
        typer.Option(
            "--chancing-base",
            help="Repeatable Normal rarity chancing base to highlight (e.g. 'Heavy Belt').",
        ),
    ] = None,
    out_path: Annotated[
        Path | None, typer.Option("--out", "-o", help="Output .filter file path.")
    ] = None,
    sound_dir: Annotated[
        Path | None, typer.Option("--sound-dir", help="Output root directory for custom soundpack.")
    ] = None,
    preview_html: Annotated[
        Path | None,
        typer.Option("--preview-html", help="Output path for interactive HTML preview."),
    ] = None,
    install: Annotated[
        bool, typer.Option("--install", help="Install healed/restyled bundle into PoE2 folder.")
    ] = False,
    install_dir: Annotated[
        Path | None,
        typer.Option("--install-dir", help="Override target PoE2 folder when using --install."),
    ] = None,
    filter_name: Annotated[
        str | None, typer.Option("--name", help="Optional filter display/file stem.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use offline economy baselines.")
    ] = False,
    json_output: JsonOpt = False,
    base_only: Annotated[
        bool,
        typer.Option(
            "--base-only/--no-base-only",
            help=(
                "Keep the base's priorities and appearance (default). "
                "Use --no-base-only to inject economy/override blocks."
            ),
        ),
    ] = True,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Allow overwriting the source .filter file in place (refused by default).",
        ),
    ] = False,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline filter_text in JSON output even when --out is set.",
        ),
    ] = False,
) -> None:
    """Branch from NeverSink or a local .filter (base-only by default; safe non-overwrite)."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_restyle

        return execute_filter_restyle(
            source=source,
            base_only=base_only,
            overwrite=overwrite,
            theme=theme,
            look=look,
            cvd_safe=cvd_safe,
            sound_style=sound_style,
            musical_key=musical_key,
            scale=scale,
            warm_night_mode=warm_night,
            lowpass_hz=lowpass_hz,
            custom_callouts=callout,
            pob=pob,
            slot=slot,
            slots=slots,
            build_profile=build_profile,
            milestone_profile=milestone_profile,
            highlight_bases=highlight_base,
            hide_classes=hide_class,
            min_gem_level=min_gem_level,
            chancing_bases=chancing_base,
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

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_filter_compile_summary(d, "Healed & Restyled PoE2 Filter"),
    )


@filter_app.command("validate")
def filter_validate_cmd(
    filter_file_or_text: Annotated[
        str, typer.Argument(help="Path to .filter file or inline .filter text.")
    ],
    sound_dir: Annotated[
        Path | None,
        typer.Option("--sound-dir", help="Optional directory to verify CustomAlertSound files."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Validate a PoE2 .filter file or text against live BaseTypes, Classes, and grammar."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_validate

        return execute_filter_validate(
            filter_file_or_text=filter_file_or_text,
            sound_dir=sound_dir,
        )

    def _render(data: dict[str, Any]) -> None:
        badge = (
            "[bold green]VALID[/bold green]" if data["valid"] else "[bold red]INVALID[/bold red]"
        )
        console.print(
            f"PoE2 {data['patch']} Filter Validation: {badge} "
            f"({data['total_blocks']} blocks | {data['error_count']} errors | "
            f"{data['warning_count']} warnings)"
        )
        for diag in data.get("diagnostics", [])[:15]:
            col = "red" if diag["severity"] == "error" else "yellow"
            console.print(
                f"  [{col}][{diag['severity'].upper()} L{diag['line']} {diag['code']}][/{col}] "
                f"{diag['message']}"
            )

    _run_cli(json_output, _compute, _render)


@filter_app.command("heal")
def filter_heal_cmd(
    filter_file_or_text: Annotated[
        str, typer.Argument(help="Path to broken PoE1/0.1 .filter file or inline .filter text.")
    ],
    out_path: Annotated[
        Path | None, typer.Option("--out", "-o", help="Optional output path for healed .filter.")
    ] = None,
    sound_dir: Annotated[
        Path | None,
        typer.Option("--sound-dir", help="Optional directory to verify CustomAlertSound files."),
    ] = None,
    include_text: Annotated[
        bool,
        typer.Option(
            "--include-text",
            help="Include inline healed_text in JSON output even when --out is set.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Filter Doctor: auto-heal broken PoE1/0.1 .filter syntax, classes, & BaseTypes."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_heal

        return execute_filter_heal(
            filter_file_or_text=filter_file_or_text,
            out_path=out_path,
            sound_dir=sound_dir,
            include_text=include_text,
        )

    def _render(data: dict[str, Any]) -> None:
        val = data["validation"]
        badge = (
            "[bold green]HEALED (0 ERRORS)[/bold green]"
            if data["valid"]
            else "[bold red]NEEDS REVIEW[/bold red]"
        )
        console.print(
            f"PoE2 {data['patch']} Filter Doctor: {badge} "
            f"(errors {data['original_error_count']} -> {val['error_count']} | "
            f"fixes={len(data.get('fixes_applied') or [])} | pruned={data['pruned_blocks']})"
        )
        for fx in (data.get("fixes_applied") or [])[:12]:
            console.print(f"  • {fx}")
        if data.get("out_path"):
            console.print(f"  Wrote healed filter -> {data['out_path']}")

    _run_cli(json_output, _compute, _render)


def _format_sim_style_summary(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    if entry.get("font_size") is not None:
        parts.append(f"font={entry['font_size']}")
    beam = entry.get("beam")
    if isinstance(beam, dict):
        parts.append(f"beam={beam['color']}{'(Temp)' if beam.get('temp') else ''}")
    icon = entry.get("minimap_icon")
    if isinstance(icon, dict):
        parts.append(f"icon={icon['size']}:{icon['color']}:{icon['shape']}")
    snd = entry.get("sound")
    if isinstance(snd, dict):
        parts.append(f"sound={snd['sound']}({snd['volume']})")
    if entry.get("disable_drop_sound"):
        parts.append("muted")
    return ", ".join(parts) if parts else "default"


@filter_app.command("simulate")
def filter_simulate_cmd(
    filter_file_or_text: Annotated[
        str, typer.Argument(help="Path to .filter file or inline .filter text.")
    ],
    base: Annotated[
        str | None,
        typer.Option("--base", help="Item BaseType (e.g. 'Divine Orb', 'Zealot Bow')."),
    ] = None,
    item_class: Annotated[
        str | None,
        typer.Option("--class", help="PoE2 filter Class (auto-inferred from --base if omitted)."),
    ] = None,
    rarity: Annotated[
        str | None,
        typer.Option("--rarity", help="Item rarity: Normal, Magic, Rare, or Unique."),
    ] = None,
    ilvl: Annotated[
        int | None,
        typer.Option("--ilvl", help="ItemLevel (default 80, or GemLevel for uncut gems)."),
    ] = None,
    area_level: Annotated[
        int | None,
        typer.Option("--area-level", help="Zone AreaLevel (default 80)."),
    ] = None,
    drop_level: Annotated[
        int | None,
        typer.Option("--drop-level", help="Override DropLevel (auto-inferred if omitted)."),
    ] = None,
    quality: Annotated[
        int, typer.Option("--quality", help="Item quality percentage (0..100).")
    ] = 0,
    stack: Annotated[int, typer.Option("--stack", help="Currency/item StackSize (default 1).")] = 1,
    waystone_tier: Annotated[
        int | None,
        typer.Option("--waystone-tier", help="WaystoneTier (1..16)."),
    ] = None,
    gem_level: Annotated[
        int | None,
        typer.Option("--gem-level", help="GemLevel (1..21)."),
    ] = None,
    sockets: Annotated[
        int, typer.Option("--sockets", help="Number of Rune/Augment sockets (0..6).")
    ] = 0,
    corrupted: Annotated[
        bool, typer.Option("--corrupted", help="Simulate a corrupted drop.")
    ] = False,
    mod: Annotated[
        list[str] | None,
        typer.Option("--mod", help="Explicit mod name/text (repeatable for HasExplicitMod)."),
    ] = None,
    item_file: Annotated[
        Path | None,
        typer.Option("--item-file", help="Path to PoE2 Ctrl+C clipboard item text file."),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            help="Run a named multi-item drop suite (e.g. 'standard' — 8 realistic endgame drops).",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """FilterBlade-style loot drop simulator: evaluate items against a PoE2 .filter."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.filter_tools import execute_filter_simulate

        return execute_filter_simulate(
            filter_file_or_text=filter_file_or_text,
            preset=preset,
            base=base,
            item_class=item_class,
            rarity=rarity,
            item_level=ilvl,
            area_level=area_level,
            drop_level=drop_level,
            quality=quality,
            stack_size=stack,
            waystone_tier=waystone_tier,
            gem_level=gem_level,
            sockets=sockets,
            corrupted=corrupted,
            explicit_mods=mod,
            item_file=item_file,
        )

    def _render(data: dict[str, Any]) -> None:
        from rich.table import Table

        if "results" in data:
            tbl = Table(
                title=(
                    f"PoE2 {data['patch']} Filter Simulation — "
                    f"preset={data.get('preset')} ({data['total_blocks']} blocks)"
                )
            )
            tbl.add_column("Drop", style="bold")
            tbl.add_column("Action")
            tbl.add_column("Line", justify="right")
            tbl.add_column("Section / Rule")
            tbl.add_column("Style / Audio")
            for res in data["results"]:
                it = res["item"]
                act = res["action"]
                col = "green" if act == "Show" else ("red" if act == "Hide" else "yellow")
                label = it.get("label") or it["base_type"]
                sec = res.get("section") or res.get("rule_comment") or "-"
                tbl.add_row(
                    label,
                    f"[{col}]{act}[/{col}]",
                    f"L{res['rule_line']}" if res.get("rule_line") else "-",
                    str(sec)[:44],
                    _format_sim_style_summary(res),
                )
            console.print(tbl)
            return

        act = data["action"]
        col = "green" if act == "Show" else ("red" if act == "Hide" else "yellow")
        it = data["item"]
        console.print(
            f"[bold cyan]Filter Simulate[/bold cyan] — [bold]{it['base_type']}[/bold] "
            f"({it.get('item_class') or '?'}, {it['rarity']}, ilvl {it['item_level']}) -> "
            f"[bold {col}]{act}[/bold {col}]"
            + (f" at L{data['rule_line']}" if data.get("rule_line") else " (unmatched fallback)")
        )
        if data.get("section"):
            console.print(f"  Section : {data['section']}")
        if data.get("rule_comment"):
            console.print(f"  Comment : {data['rule_comment']}")
        if data.get("matched_conditions"):
            console.print(f"  Matched : {', '.join(data['matched_conditions'])}")
        console.print(f"  Style   : {_format_sim_style_summary(data)}")
        if len(data.get("cascade_trace") or []) > 1:
            console.print(f"  Cascade : {len(data['cascade_trace'])} blocks hit via Continue")

    _run_cli(json_output, _compute, _render)
