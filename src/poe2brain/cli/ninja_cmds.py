# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import (
    BuildLangOpt,
    FullOpt,
    JsonOpt,
    _render_audited_spirit,
    _render_build_stats,
    _run_cli,
    console,
)
from poe2brain.config import DEFAULT_LEAGUE, get_preferred_language

ninja_app = typer.Typer(
    help="Pillar 5: PoE Ninja PoE2 builds search, snapshots, and live PoB2 character import.",
    no_args_is_help=True,
)


def _rich_table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table

    return Table(*args, **kwargs)


@ninja_app.command("sync")
def ninja_sync_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force: Annotated[
        bool,
        typer.Option("--force/--no-force", help="Force re-check remote manifest ignoring TTL."),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """Sync the local runtime SQLite BuildStore from the rolling build-index release."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp import ninja_tools

        return dict(ninja_tools.execute_ninja_sync(league=league, force_refresh=force))

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]BuildStore Sync[/bold cyan] ({data['status']}) — "
            f"synced={data['synced_builds']}, total={data['total_store_builds']}"
        )
        console.print(f"  Store      : {data['store_path']}")
        console.print(f"  Manifest   : {data.get('manifest_url') or '-'}")
        console.print(f"  Updated At : {data.get('index_updated_at') or '-'}")
        for note in data.get("notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render)


@ninja_app.command("snapshots")
def ninja_snapshots_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass snapshot telemetry cache.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Show live poe.ninja PoE2 build-index-state & snapshot-versions across SC/HC/SSF/HCSSF."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp import ninja_tools

        return dict(ninja_tools.execute_ninja_snapshots(league=league, force_refresh=refresh))

    def _render(data: dict[str, Any]) -> None:
        table = _rich_table(
            title=f"poe.ninja PoE2 {data['patch']} Build Snapshots ({data['requested_league']})"
        )
        table.add_column("Mode", style="cyan")
        table.add_column("League", style="bold")
        table.add_column("Indexed", justify="right", style="green")
        table.add_column("Overview Slug")
        table.add_column("Tree")
        table.add_column("Time Machine")
        for mode_key, snap in (data.get("modes") or {}).items():
            tms = snap.get("time_machine_labels") or []
            tm_summary = f"{len(tms)} ({tms[0]}..{tms[-1]})" if len(tms) >= 2 else ", ".join(tms)
            table.add_row(
                mode_key,
                str(snap.get("league_name")),
                f"{snap.get('total_characters', 0):,}",
                str(snap.get("snapshot_name") or "-"),
                str(snap.get("passive_tree") or "-"),
                tm_summary or "-",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@ninja_app.command("search")
def ninja_search_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            help="Intent preset: sleeper, zoom_mapper, league_start, boss_killer, or hc_tank.",
        ),
    ] = None,
    class_name: Annotated[
        str | None,
        typer.Option("--class", help="Base class or Ascendancy filter (supports !Negation)."),
    ] = None,
    ascendancy: Annotated[
        str | None,
        typer.Option("--ascendancy", help="Ascendancy filter (CSV, supports !Negation)."),
    ] = None,
    skill: Annotated[
        str | None,
        typer.Option("--skill", help="Main or active skill gem filter (supports !Negation)."),
    ] = None,
    support: Annotated[
        str | None,
        typer.Option("--support", help="Support or Lineage gem filter (supports !Negation)."),
    ] = None,
    unique: Annotated[
        str | None,
        typer.Option("--unique", help="Equipped Unique filter (CSV, supports !Negation)."),
    ] = None,
    exclude_unique: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-unique",
            help="Exclude builds equipping these Uniques (CSV/repeatable, e.g. Temporalis).",
        ),
    ] = None,
    max_uniques: Annotated[
        int | None,
        typer.Option("--max-uniques", help="Maximum total equipped Uniques per build."),
    ] = None,
    keystone: Annotated[
        str | None,
        typer.Option("--keystone", help="Allocated Keystone or notable (supports !Negation)."),
    ] = None,
    weapon: Annotated[
        str | None,
        typer.Option("--weapon", help="Weapon/offhand filter (e.g. Quarterstaff, !Bow)."),
    ] = None,
    min_dps: Annotated[
        float | None, typer.Option("--min-dps", help="Minimum Effective DPS floor.")
    ] = None,
    min_ehp: Annotated[
        float | None, typer.Option("--min-ehp", help="Minimum Total EHP floor.")
    ] = None,
    sort_by: Annotated[
        str | None,
        typer.Option(
            "--sort",
            help="Sort metric: dps, ehp, level, es, life, sleeper, or mobility.",
        ),
    ] = None,
    ssf_viable: Annotated[
        bool,
        typer.Option("--ssf-viable", help="Prioritize SSF-achievable low-unique builds first."),
    ] = False,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max build rows to return.")] = 15,
    refresh_live: Annotated[
        int,
        typer.Option(
            "--refresh-live",
            help="Live-refresh top N matched characters via poe.ninja PoB endpoint.",
        ),
    ] = 0,
    include_pob_code: Annotated[
        bool, typer.Option("--include-pob-code", help="Include full eN... PoB2 code per build row.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Search PoE2 Conquerors of Wraeclast poe.ninja builds with presets, !negation, and metrics."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp import ninja_tools

        return dict(
            ninja_tools.execute_ninja_search(
                league=league,
                preset=preset,
                class_name=class_name,
                ascendancy=ascendancy,
                skill=skill,
                support_gem=support,
                unique_item=unique,
                exclude_uniques=exclude_unique,
                max_uniques=max_uniques,
                keystone=keystone,
                weapon_type=weapon,
                min_dps=min_dps,
                min_ehp=min_ehp,
                sort_by=sort_by,
                ssf_viable_first=ssf_viable,
                limit=limit,
                refresh_live_top=refresh_live,
                include_pob_code=include_pob_code,
            )
        )

    def _render(data: dict[str, Any]) -> None:
        preset_tag = f" | preset={data['preset']}" if data.get("preset") else ""
        live_tot = int(data.get("live_ladder_total") or 0)
        live_tag = f" | live={live_tot:,}" if live_tot else ""
        sample_cnt = data.get("sample_size", data["matched_builds"])
        xml_cnt = data.get("xml_sample_size", sample_cnt)
        table = _rich_table(
            title=(
                f"poe.ninja Builds — {data['league']} "
                f"(xml_sample={xml_cnt}/{data['corpus_total_builds']}"
                f"{live_tag}{preset_tag} | sort={data['sort_by']})"
            )
        )
        table.add_column("Character", style="bold cyan")
        table.add_column("Ascendancy")
        table.add_column("Lv", justify="right")
        table.add_column("Main Skill")
        table.add_column("DPS", justify="right", style="green")
        table.add_column("EHP", justify="right")
        table.add_column("Move", justify="right")
        for b in data.get("builds", []):
            dps_v = b.get("dewatered_dps") or b["effective_dps"]
            ehp_v = b.get("dewatered_ehp") or b["total_ehp"]
            ms_v = f"{b['movement_speed_mod']:.2f}x" if b.get("movement_speed_mod") else "-"
            table.add_row(
                f"{b['character']} ({b['account']})",
                str(b.get("ascendancy_name") or b["class_name"]),
                str(b["level"]),
                str(b.get("main_skill") or "-"),
                f"{dps_v:,.0f}",
                f"{ehp_v:,.0f}",
                ms_v,
            )
        console.print(table)
        if data.get("mode_ascendancy_share"):
            mode_str = ", ".join(
                f"{f['name']} ({f['share_pct']:.1f}%)" for f in data["mode_ascendancy_share"][:6]
            )
            console.print(f"  [blue]Mode Ladder Share ({data['league']}):[/blue] {mode_str}")
        if data.get("top_supports"):
            sup_str = ", ".join(
                f"{f['name']} ({f['share_pct']:.0f}%)" for f in data["top_supports"][:6]
            )
            scope_lbl = data.get("supports_scope") or "main_skill"
            console.print(f"  [cyan]Supports ({scope_lbl}):[/cyan] {sup_str}")
        if data.get("top_anoints"):
            an_str = ", ".join(
                f"{f['name']} ({f['share_pct']:.0f}%)" for f in data["top_anoints"][:5]
            )
            console.print(f"  [magenta]Anoints:[/magenta] {an_str}")
        if data.get("top_passive_nodes"):
            pn_str = ", ".join(
                f"{f['name']} ({f['share_pct']:.0f}%)" for f in data["top_passive_nodes"][:6]
            )
            console.print(f"  [green]Passive Heatmap:[/green] {pn_str}")
        if data.get("ninja_search_url"):
            console.print(f"  [bold]Browse Live:[/bold] {data['ninja_search_url']}")
        for note in data.get("notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render)


@ninja_app.command("character")
def ninja_character_cmd(
    account_or_url: Annotated[
        str,
        typer.Argument(
            help=(
                "poe.ninja character URL, PoB/guide URL "
                "(ninja, poe2db, maxroll, mobalytics, pobb.in, pastebin.com), or account."
            )
        ),
    ],
    name: Annotated[
        str | None,
        typer.Option("--name", "--character", help="Character name when passing account tag."),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    timemachine: Annotated[
        str | None,
        typer.Option("--timemachine", help="Optional time-machine label (e.g. week-3, day-5)."),
    ] = None,
    probe_timeline: Annotated[
        bool,
        typer.Option(
            "--probe-timeline",
            help="Binary-search available weekly time-machine snapshots for this character.",
        ),
    ] = False,
    load_pob: Annotated[
        bool,
        typer.Option("--load-pob", help="Load imported character into persistent PoB2 --slot."),
    ] = False,
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot name.")] = "main",
    audit: Annotated[
        bool,
        typer.Option("--audit", help="Run headless PoB2 dewatering audit on the character."),
    ] = False,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass 30-minute character PoB cache.")
    ] = False,
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Import a live poe.ninja character, probe time-machine timeline, or load/audit in PoB2."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp import ninja_tools

        return dict(
            ninja_tools.execute_ninja_character(
                account_or_url=account_or_url,
                character=name,
                league=league,
                timemachine=timemachine,
                probe_timeline=probe_timeline,
                load_into_pob=load_pob,
                slot=slot,
                audit=audit,
                force_refresh=refresh,
                full=full or not json_output,
            )
        )

    def _render(data: dict[str, Any]) -> None:
        if "probed_points" in data:
            console.print(
                f"[bold cyan]poe.ninja Character Timeline[/bold cyan] — "
                f"{data['character']} ({data['account']}) | "
                f"earliest={data.get('earliest_available_label')} | "
                f"latest={data.get('latest_available_label')}"
            )
            for pt in data.get("probed_points", []):
                asc_or_cls = pt.get("ascendancy_name") or pt.get("class_name")
                status_s = (
                    f"[green]Lv{pt.get('level')} {asc_or_cls}[/green]"
                    if pt["available"]
                    else f"[dim]absent ({pt.get('http_status')})[/dim]"
                )
                console.print(f"  • {pt['label']:<10}: {status_s}")
            if data.get("stepping_stone_note"):
                console.print(f"  [yellow]Stepping Stone:[/yellow] {data['stepping_stone_note']}")
            return
        cls_lbl = f"{data['class_name']}/{data.get('ascendancy_name') or 'None'}"
        ident = (
            f"{data['character']} ({data['account']})"
            if data.get("character")
            else data["requested_source"]
        )
        from poe2brain.i18n.resolver import _normalize_locale, is_zh_language

        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            from poe2brain.knowledge.zh_aliases import format_audit_zh

            typer.echo(ident)
            if data.get("pob_stats"):
                _render_build_stats({**data["pob_stats"], "slot": slot}, lang=eff_lang)
            else:
                cls = " / ".join(filter(None, (data["class_name"], data["ascendancy_name"])))
                typer.echo(f"{data['level']} 级 {cls}，存档技能 {data['main_skill'] or '未知'}")
                for key, label in (
                    ("active_skills", "主动技能"), ("keystones", "核心天赋"),
                    ("ascendancy_notables", "升华天赋"),
                ):
                    if data[key]:
                        typer.echo(f"{label}　" + "、".join(data[key]))
            if data.get("class_notables"):
                typer.echo("职业天赋　" + "、".join(data["class_notables"]))
            if data.get("unique_items"):
                typer.echo("传奇装备　" + "、".join(data["unique_items"]))
            if data.get("dewatered_audit"):
                typer.echo(
                    format_audit_zh(data["dewatered_audit"], locale=_normalize_locale(eff_lang))
                )
            return
        console.print(
            f"[bold cyan]{ident}[/bold cyan] — Lv{data['level']} {cls_lbl} "
            f"(Saved skill: {data.get('main_skill') or 'None'} | src: {data['source_kind']})"
        )
        if data.get("unique_items"):
            console.print(f"  Uniques  : {', '.join(data['unique_items'][:8])}")
        if data.get("keystones"):
            console.print(f"  Keystones: {', '.join(data['keystones'][:8])}")
        if data.get("pob_stats"):
            _render_build_stats(
                {**data["pob_stats"], "slot": data.get("pob_slot") or slot},
                "Headless PoB2 Stats",
                lang,
            )
        if data.get("dewatered_audit"):
            aud = data["dewatered_audit"]
            _render_audited_spirit(aud)
            console.print(
                f"  Audit    : DPS inflation +{aud['dps_inflation_pct']:.1f}% | "
                f"EHP inflation +{aud['ehp_inflation_pct']:.1f}%"
            )

    _run_cli(json_output, _compute, _render, lang=lang, full_output=full)


@ninja_app.command("heatmap")
def ninja_heatmap_cmd(
    xml_dir: Annotated[
        Path | None,
        typer.Option(
            "--xml-dir",
            help="Offline directory of PoB2 XML / share-code files to aggregate.",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    mode: Annotated[
        str,
        typer.Option("--mode", help="BuildStore mode: sc_trade, hc_trade, ssf, hc_ssf."),
    ] = "sc_trade",
    ascendancy: Annotated[
        str | None,
        typer.Option("--ascendancy", help="Filter BuildStore builds by Ascendancy or Class."),
    ] = None,
    skill: Annotated[
        str | None,
        typer.Option("--skill", help="Filter BuildStore builds by main or active skill gem."),
    ] = None,
    min_level: Annotated[
        int,
        typer.Option("--min-level", help="Minimum character level when querying BuildStore."),
    ] = 1,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="Max PoB2 builds to include in heatmap corpus."),
    ] = 100,
    compare: Annotated[
        Path | None,
        typer.Option(
            "--compare",
            help="Optional PoB2 XML / share-code file to diff against ladder consensus.",
        ),
    ] = None,
    min_pct: Annotated[
        float,
        typer.Option("--min-pct", help="Minimum adoption % for missing consensus nodes/skills."),
    ] = 40.0,
    max_bloat_pct: Annotated[
        float,
        typer.Option("--max-bloat-pct", help="Maximum adoption % for low-adoption bloat alerts."),
    ] = 15.0,
    top_k: Annotated[
        int,
        typer.Option("--top-k", help="Top N entries to render in tables / coverage."),
    ] = 20,
    include_removed_1_0: Annotated[
        bool,
        typer.Option(
            "--include-removed-1-0",
            help="Include 1.0-removed support gems instead of excluding them.",
        ),
    ] = False,
    verify_pob: Annotated[
        bool,
        typer.Option(
            "--verify-pob",
            help="Run PoB2 headless A/B trap detection on high-adoption passives/supports.",
        ),
    ] = False,
    verify_limit: Annotated[
        int,
        typer.Option(
            "--verify-limit",
            min=0,
            help="Max consensus passives to A/B test with PoB2 (0 skips passive checks).",
        ),
    ] = 12,
    markdown: Annotated[
        bool,
        typer.Option("--markdown", help="Print Markdown report instead of Rich tables."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Aggregate passive heatmap, skill/support population, compare diff, and PoB2 trap audit."""

    def _compute() -> dict[str, Any]:
        from poe2brain.config import get_build_store_path
        from poe2brain.ninja.heatmap import (
            audit_heatmap_traps,
            build_passive_heatmap,
            build_skill_population,
            load_pob2_xml_corpus,
            render_heatmap_markdown,
        )
        from poe2brain.ninja.store import BuildStore

        if verify_pob and compare is None:
            raise ValueError("--verify-pob requires --compare <my_build.xml>.")

        store = None if xml_dir is not None else BuildStore(get_build_store_path())
        diagnostics: list[Any] = []
        corpus = load_pob2_xml_corpus(
            xml_dir=xml_dir,
            build_store=store,
            league=league,
            mode=mode,
            ascendancy=ascendancy,
            skill=skill,
            min_level=min_level,
            limit=limit,
            diagnostics=diagnostics,
        )
        passive_report = build_passive_heatmap(
            corpus,
            compare_xml=compare,
            min_pct=min_pct,
            max_bloat_pct=max_bloat_pct,
            top_n=top_k,
        )
        skill_report = build_skill_population(
            corpus,
            compare_xml=compare,
            min_skill_pct=min_pct,
            max_bloat_pct=max_bloat_pct,
            exclude_removed_1_0=not include_removed_1_0,
        )
        from poe2brain.mcp.common import get_build_service

        trap_report = None
        if verify_pob and compare is not None and passive_report.sample_size > 0:
            trap_report = audit_heatmap_traps(
                compare,
                passive_report,
                skill_population=skill_report,
                max_passives=verify_limit,
                service=get_build_service(),
            )
        payload: dict[str, Any] = {
            "sample_size": passive_report.sample_size,
            "source": str(xml_dir) if xml_dir is not None else "build_store",
            "passive_heatmap": passive_report.model_dump(mode="json"),
            "skill_population": skill_report.model_dump(mode="json"),
            "diagnostics": [
                d.model_dump(mode="json")
                for d in (*diagnostics, *passive_report.diagnostics, *skill_report.diagnostics)
            ],
        }
        if trap_report is not None:
            payload["trap_audit"] = trap_report.model_dump(mode="json")
        if markdown and not json_output:
            payload["_markdown"] = render_heatmap_markdown(
                passive_report,
                skill_report,
                trap_report,
                top_k=top_k,
            ) + "".join(
                f"\n> **{d['code']}**: {d['message']}\n" for d in payload["diagnostics"]
            )
        return payload

    def _render(data: dict[str, Any]) -> None:
        if markdown and data.get("_markdown"):
            typer.echo(data["_markdown"], nl=False)
            return
        ph = data["passive_heatmap"]
        sp = data["skill_population"]
        n = ph["sample_size"]
        skill_n = sp["sample_size"]
        for diag in data.get("diagnostics") or []:
            console.print(f"[yellow]{diag['code']}:[/yellow] {diag['message']}")
        if n == 0 and skill_n == 0:
            console.print("[yellow]No PoB2 XML builds matched the heatmap filter.[/yellow]")
            return

        if n:
            console.print(
                f"[bold cyan]poe.ninja Heatmap[/bold cyan] (n={n} | src={data['source']}) — "
                f"Avg pts={ph['points_avg']} (Shared={ph['shared_points_avg']}, "
                f"WS1={ph['ws1_points_avg']}, WS2={ph['ws2_points_avg']})"
            )
        if ph.get("coverage"):
            cov = ph["coverage"]
            console.print(
                f"  [green]Top-{cov['top_n']} Coverage:[/green] "
                f"{cov['matched_count']}/{cov['total_considered']} "
                f"({cov['coverage_pct']:.1f}% unweighted, "
                f"{cov['weighted_coverage_pct']:.1f}% weighted)"
            )

        notables = ph.get("top_notables") or []
        if notables:
            tbl = _rich_table(title=f"Top Notables (n={n})")
            tbl.add_column("ID", justify="right", style="dim")
            tbl.add_column("Notable", style="bold")
            tbl.add_column("Adoption", justify="right", style="green")
            tbl.add_column("Shared", justify="right")
            tbl.add_column("WS1", justify="right")
            tbl.add_column("WS2", justify="right")
            tbl.add_column("Role")
            for nd in notables[:top_k]:
                tbl.add_row(
                    str(nd["node_id"]),
                    str(nd["name"]),
                    f"{nd['pct']:.1f}% ({nd['count']})",
                    f"{nd['shared_pct']:.1f}%",
                    f"{nd['ws1_pct']:.1f}%",
                    f"{nd['ws2_pct']:.1f}%",
                    str(nd["dominant_role"]),
                )
            console.print(tbl)

        skills = sp.get("skills") or []
        if skills:
            stbl = _rich_table(title=f"Skill & Support Population (n={skill_n})")
            stbl.add_column("Skill", style="bold cyan")
            stbl.add_column("Kind")
            stbl.add_column("Adoption", justify="right", style="green")
            stbl.add_column("Avg Links", justify="right")
            stbl.add_column("Top Supports")
            for sk in skills[:top_k]:
                sup_s = ", ".join(
                    f"{s['name']} ({s['pct']:.0f}%)" for s in (sk.get("supports") or [])[:4]
                )
                stbl.add_row(
                    str(sk["skill_name"]),
                    str(sk["gem_kind"]),
                    f"{sk['pct']:.1f}% ({sk['count']})",
                    f"{sk['avg_links']:.1f}",
                    sup_s or "-",
                )
            console.print(stbl)

        if ph.get("missing_high_consensus"):
            miss_s = ", ".join(
                f"{m['name']} ({m['pct']:.0f}%)" for m in ph["missing_high_consensus"][:8]
            )
            console.print(f"  [yellow]Missing Consensus:[/yellow] {miss_s}")
        if ph.get("low_adoption_bloat"):
            bloat_s = ", ".join(
                f"{b['name']} ({b['pct']:.0f}%)" for b in ph["low_adoption_bloat"][:8]
            )
            console.print(f"  [magenta]Low-Adoption Bloat:[/magenta] {bloat_s}")
        if sp.get("skill_slot_check") and sp["skill_slot_check"].get("warning"):
            console.print(f"  [red]Slot Warning:[/red] {sp['skill_slot_check']['warning']}")

        trap = data.get("trap_audit")
        if trap:
            trap_items = trap.get("items") or []
            trap_notes = trap.get("notes") or []
            if trap_items:
                ttbl = _rich_table(title="PoB2 A/B Consensus Trap Audit")
                ttbl.add_column("Kind")
                ttbl.add_column("Candidate", style="bold", overflow="fold")
                ttbl.add_column("Adoption", justify="right")
                ttbl.add_column("DPS Δ", justify="right")
                ttbl.add_column("EHP Δ", justify="right")
                ttbl.add_column("Verdict", overflow="fold")
                ttbl.add_column("Scope", overflow="fold")
                for it in trap_items:
                    dps_s = (
                        f"{it['dps_delta_pct']:+.1f}%"
                        if it.get("dps_delta_pct") is not None
                        else "-"
                    )
                    ehp_s = (
                        f"{it['ehp_delta_pct']:+.1f}%"
                        if it.get("ehp_delta_pct") is not None
                        else "-"
                    )
                    cand_label = (
                        f"{it['name']} ({it['skill_name']})"
                        if it.get("skill_name")
                        else str(it["name"])
                    )
                    raw_reason = str(it.get("reason") or "")
                    if "[measured on " in raw_reason and raw_reason.endswith("]"):
                        scope_s = raw_reason.rsplit("[measured on ", 1)[1][:-1]
                    elif it.get("kind") == "passive":
                        scope_s = "build EffectiveDPS"
                    else:
                        scope_s = raw_reason or "-"
                    ttbl.add_row(
                        str(it["kind"]),
                        cand_label,
                        f"{it['adoption_pct']:.1f}%",
                        dps_s,
                        ehp_s,
                        str(it["verdict"]),
                        scope_s,
                    )
                console.print(ttbl)
            elif trap_notes:
                console.print(
                    "[yellow]PoB2 A/B Consensus Trap Audit: 0 candidates succeeded.[/yellow]"
                )
            else:
                console.print(
                    "[dim]PoB2 A/B Consensus Trap Audit: No eligible candidates.[/dim]"
                )
            for note in trap_notes:
                console.print(f"  [yellow]Verification Note:[/yellow] {note}")

    _run_cli(
        json_output,
        _compute,
        _render,
        suppress_update_notice=(xml_dir is not None),
        prompt_realm=(xml_dir is None),
    )


@ninja_app.command("anomalies")
def ninja_anomalies_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    ascendancy: Annotated[
        str | None, typer.Option("--ascendancy", help="Only characters of this ascendancy.")
    ] = None,
    min_level: Annotated[int, typer.Option("--min-level", help="Minimum character level.")] = 88,
    max_share: Annotated[
        float, typer.Option("--max-share", help="Maximum pair share of the sample, percent.")
    ] = 0.5,
    min_count: Annotated[
        int, typer.Option("--min-count", help="Minimum characters using both entities.")
    ] = 15,
    min_lift: Annotated[
        float, typer.Option("--min-lift", help="Minimum lift P(A,B) / (P(A) * P(B)).")
    ] = 12.0,
    limit: Annotated[int, typer.Option("--limit", help="Maximum pairs returned.")] = 25,
    compare_snapshot: Annotated[
        str | None,
        typer.Option(
            "--compare-snapshot",
            help="Time Machine label (day-1 gives velocity_24h) or prior records file "
            "(share_change_pct over characters matched by account and name).",
        ),
    ] = None,
    input_path: Annotated[
        Path | None,
        typer.Option(
            "--input",
            help="Records file (JSON/NDJSON, or saved poe.ninja SearchResult protobuf) "
            "instead of the local BuildStore.",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Rank rare, tightly coupled unique/skill/support/keystone pairs by PMI and lift."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.common import get_ninja_service
        from poe2brain.ninja.cooccurrence import run_anomaly_radar

        return run_anomaly_radar(
            None if input_path is not None else get_ninja_service(),
            league=league,
            ascendancy=ascendancy,
            min_level=min_level,
            max_share=max_share,
            min_count=min_count,
            min_lift=min_lift,
            limit=limit,
            compare_snapshot=compare_snapshot,
            input_path=input_path,
        )

    def _render(data: dict[str, Any]) -> None:
        total = data.get("ladder_total_characters")
        console.print(
            f"[bold cyan]Co-occurrence Anomalies[/bold cyan] — {data['league']} | "
            f"sample={data['sample_size']} (Lv{data['filters']['min_level']}+)"
            + (f" of {total:,} ladder characters" if total else "")
            + f" | source={data['source']}"
        )
        if data["anomalies"]:
            hours = data.get("compare_interval_hours")
            change_col = (
                "Vel 24h" if hours == 24.0 else f"Δ share ({hours:g}h)" if hours else "Δ share"
            )
            table = _rich_table(
                "Entity A", "Entity B", "Count", "Share%", "Med Lv", "Lift", "PMI", change_col
            )
            for r in data["anomalies"]:
                vel = r["share_change_pct"]
                table.add_row(
                    f"{r['entity_a']} [dim]({r['kind_a']})[/dim]",
                    f"{r['entity_b']} [dim]({r['kind_b']})[/dim]",
                    str(r["count"]),
                    f"{r['share_pct']:.3f}",
                    f"{r['median_level']:g}",
                    f"{r['lift']:.1f}",
                    f"{r['pmi']:.2f}",
                    "-" if vel is None else f"{vel:+.1f}%",
                )
            console.print(table)
        else:
            console.print("  No pairs passed the filters.")
        for note in data.get("notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render)
