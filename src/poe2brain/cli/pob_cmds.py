# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import (
    BuildLangOpt,
    FullOpt,
    JsonOpt,
    _display_effective_dps,
    _display_pob_selection,
    _read_item_input,
    _render_audited_spirit,
    _render_build_stats,
    _run_cli,
    console,
)
from poe2brain.cli.pob_executors import (
    ensure_pob_slot_loaded,
    execute_pob_ablate,
    execute_pob_calc_breakdown,
    execute_pob_compare,
    execute_pob_fix_gaps,
    execute_pob_hc_audit,
    execute_pob_import_character,
    execute_pob_radius_jewels,
    execute_pob_redo,
    execute_pob_spirit,
    execute_pob_supports,
    execute_pob_tree,
    execute_pob_undo,
    execute_pob_verify,
    execute_pob_what_if,
    get_build_service,
    normalize_item_text_for_pob2,
    normalize_pob_objective,
    parse_config_kv_pairs,
    save_pob_slot_snapshot,
)
from poe2brain.config import (
    DEFAULT_LEAGUE,
    get_pob_slot_snapshot_path,
    get_preferred_language,
)
from poe2brain.pob.build_state import (
    execute_pob_checkpoint,
    execute_pob_export,
    execute_pob_variant,
)
from poe2brain.pob.slot_state import delete_pob_slot_snapshot


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def _normalize_locale(lang: Any) -> Any:
    from poe2brain.i18n.resolver import _normalize_locale as _impl

    return _impl(lang)


def is_zh_language(lang: Any) -> bool:
    from poe2brain.i18n.resolver import is_zh_language as _impl

    return _impl(lang)


def format_audit_zh(data: dict[str, Any], *, locale: Any) -> str:
    from poe2brain.knowledge.zh_aliases import format_audit_zh as _impl

    return _impl(data, locale=locale)


pob_app = typer.Typer(
    help="Pillar 2: Headless Path of Building 2 builds, dewatering audits, and upgrades.",
    no_args_is_help=True,
)


@pob_app.command("load")
def pob_load_cmd(
    source: Annotated[
        str,
        typer.Argument(
            help=(
                "PoB2 eN... code, share URL (pobb.in or pastebin.com), "
                "XML file, or GGG .build JSON file."
            )
        ),
    ],
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    level: Annotated[
        int | None,
        typer.Option("--level", help="Optional character level override for GGG .build JSON."),
    ] = None,
    skill_group: Annotated[
        int | None, typer.Option("--skill-group", help="Use this enabled main skill group.")
    ] = None,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Load a PoB2 share code, URL, XML, or GGG .build JSON into a persistent named slot."""

    def _compute() -> dict[str, Any]:
        svc = get_build_service()
        stats = svc.load_build(source, slot=slot, level=level, skill_group=skill_group)
        snap = save_pob_slot_snapshot(svc, slot, new_build=True)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        out["snapshot_path"] = str(snap)
        return out

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_build_stats(d, "Loaded PoB2 Build", lang),
        lang=lang,
    )


@pob_app.command("stats")
def pob_stats_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Extract FullDPS, TotalEHP, Life/ES/Mana, Spirit, resistances, Block, and Deflection."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_stats

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        out = svc.get_stats(slot=slot).model_dump(mode="json")
        out["slot"] = slot
        return project_pob_stats(out, full=full) if json_output else out

    _run_cli(
        json_output,
        _compute,
        lambda d: _render_build_stats(d, lang=lang),
        lang=lang,
        full_output=full,
    )


@pob_app.command("audit")
def pob_audit_cmd(
    source: Annotated[
        str | None, typer.Argument(help="Optional build code/URL/file to load before auditing.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    apply_dewater: Annotated[
        bool,
        typer.Option("--apply", help="Persistently strip inflated PoB-warrior flags on the slot."),
    ] = False,
    skill_group: Annotated[
        int | None,
        typer.Option("--skill-group", help="Audit this enabled main skill group."),
    ] = None,
    overcap: Annotated[
        int,
        typer.Option("--overcap", help="Minimum elemental resist overcap margin % to enforce."),
    ] = 30,
    full: FullOpt = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Dewatering audit: strip unsustainable config inflation vs Pinnacle Boss baseline."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_audit

        svc = get_build_service()
        if source:
            svc.load_build(source, slot=slot, skill_group=skill_group)
            save_pob_slot_snapshot(svc, slot, new_build=True)
        else:
            ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        audit = svc.audit_build(
            slot=slot,
            apply_dewater=apply_dewater,
            skill_group=skill_group,
            overcap_target=overcap,
            lang=lang,
        )
        if apply_dewater:
            save_pob_slot_snapshot(svc, slot)
        out = audit.model_dump(mode="json")
        return project_pob_audit(out, full=full) if json_output else out

    def _render(data: dict[str, Any]) -> None:
        raw_s = data["raw_stats"]
        sus_s = data["sustainable_pinnacle_stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        console.print(_display_pob_selection(sus_s, eff_lang), markup=False)
        for row in data.get("affinities", ()):
            console.print(
                f"{row['name']} — {row['tag']} {row['count']}/{row['required_count']}", markup=False
            )
        if is_zh_language(eff_lang):
            typer.echo(format_audit_zh(data, locale=_normalize_locale(eff_lang)))
            return
        console.print(
            f"[bold cyan]Dewatering Audit[/bold cyan] ({data['slot_name']}) "
            f"Enemy {data['configured_boss']} -> {data['audited_boss']} | "
            f"{_display_effective_dps(raw_s)} -> "
            f"[bold green]{_display_effective_dps(sus_s)}[/bold green] "
            f"(inflation {data['dps_inflation_pct']:+.1f}%) | "
            f"TotalEHP {raw_s['total_ehp']:,.1f} -> [bold]{sus_s['total_ehp']:,.1f}[/bold] "
            f"(inflation {data['ehp_inflation_pct']:+.1f}%)"
        )
        _render_audited_spirit(data)
        for sf in data.get("stripped_flags", []):
            value = sf["sustainable_value"]
            target = repr(value) if value is not None else "default"
            console.print(
                f"  • {sf['flag']} {sf['raw_value']!r} -> {target} "
                f"({sf['dps_inflation_pct']:+.1f}% DPS, {sf['ehp_inflation_pct']:+.1f}% EHP)",
                markup=False,
            )
        for mod in data["unparsed_modifiers"]:
            source = mod["source"] + (f" ({mod['item_name']})" if mod["item_name"] else "")
            console.print(f"  {source} — unparsed modifier “{mod['line']}”", markup=False)
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        for bn in data.get("bottlenecks", []):
            console.print(f"  [magenta]Bottleneck:[/magenta] {bn}")

    _run_cli(json_output, _compute, _render, lang=lang, full_output=full)


@pob_app.command("eval-xml")
def pob_eval_xml_cmd(
    source: Annotated[
        str | None,
        typer.Argument(help="PoB2 .xml file path or raw PoB2 share code (auto-detected)."),
    ] = None,
    code: Annotated[
        str | None, typer.Option("--code", help="Raw PoB2 share code or XML text.")
    ] = None,
    audit: Annotated[
        bool,
        typer.Option("--audit", help="Include dewatering audit synergy and blindspot findings."),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """One-shot evaluation in an ephemeral PoB2 slot; saved slots stay untouched."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.eval_xml import evaluate_build_xml, resolve_eval_source

        text, kind, path = resolve_eval_source(source, code)
        out = evaluate_build_xml(get_build_service(), text, audit=audit, lang=lang)
        return {"source_kind": kind, "source_path": path, **out}

    def _render(data: dict[str, Any]) -> None:
        dps, ehp, res, attrs = data["dps"], data["ehp"], data["resistances"], data["attributes"]
        cls = " / ".join(filter(None, (data["class_name"], data["ascendancy_name"])))
        console.print(
            f"[bold cyan]PoB2 eval-xml[/bold cyan] ({data['source_kind']}) — "
            f"Lv{data['level']} {cls} | {data['main_skill'] or '-'}"
        )
        console.print(
            f"  Effective DPS {dps['effective_dps']:,.1f} | TotalEHP {ehp['total_ehp']:,.1f} | "
            f"Life {ehp['life']:,.0f} | ES {ehp['energy_shield']:,.0f}",
            markup=False,
        )
        console.print(
            f"  Res F/C/L/Ch {res['fire']:.0f}/{res['cold']:.0f}/{res['lightning']:.0f}/"
            f"{res['chaos']:.0f} | Str/Dex/Int {attrs['str']}/{attrs['dex']}/{attrs['int']}",
            markup=False,
        )
        spirit = data["spirit"]
        console.print(
            "  Spirit "
            + (f"{spirit['unreserved']}/{spirit['total']}" if spirit else "not calculated"),
            markup=False,
        )
        aud = data.get("audit")
        for finding in data.get("pob_blindspots", ()):
            console.print(f"  {finding['skill_or_item']}: {finding['reason']}", markup=False)
        if aud:
            console.print(
                f"  Sustainable DPS {aud['sustainable_effective_dps']:,.1f} "
                f"(inflation {aud['dps_inflation_pct']:+.1f}%)"
                + (" | sheet DPS unreliable" if aud["sheet_dps_unreliable"] else ""),
                markup=False,
            )
            for w in aud["warnings"]:
                console.print(f"  [yellow]Warning:[/yellow] {w}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("compare")
def pob_compare_cmd(
    slot_a: Annotated[
        str | None, typer.Option("--slot-a", help="Baseline (early) or guide character (main).")
    ] = None,
    guide_text: Annotated[
        Path | None, typer.Option("--guide-text", help="Check this UTF-8 guide against the build.")
    ] = None,
    slot_b: Annotated[
        str, typer.Option("--slot-b", help="Target/current persisted PoB2 slot name.")
    ] = "main",
    dewater: Annotated[
        bool,
        typer.Option("--dewater", help="Compare sustainable Pinnacle Boss dewatered stats."),
    ] = False,
    attribute: Annotated[
        bool,
        typer.Option(
            "--attribute",
            help="Run 5-domain counterfactual swaps (Items, Tree, Main Skill, Supports, Config).",
        ),
    ] = False,
    target_checklist: Annotated[
        bool,
        typer.Option(
            "--target-checklist",
            help="Score guide-vs-character per-slot stat coverage, config diff, & single-slot ROI.",
        ),
    ] = False,
    peers: Annotated[
        list[str] | None,
        typer.Option("--peers", help="Repeat PoB codes/URLs or pass a local Ninja JSON filter."),
    ] = None,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Compare two persisted PoB2 slots across DPS/EHP, gear, skills, passives, and Gold respec."""

    def _compute() -> dict[str, Any]:
        if peers:
            from poe2brain.mcp.pob_tools import execute_pob_compare as compare

            if len(peers) == 1 and peers[0].lstrip().startswith("{"):
                return compare(slot_b=slot_b, peer_filter=json.loads(peers[0]))
            return compare(slot_b=slot_b, peers=peers)
        return execute_pob_compare(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=dewater,
            attribute=attribute,
            target_checklist=target_checklist,
            guide_text=guide_text.read_text(encoding="utf-8-sig") if guide_text else None,
        )

    def _render(data: dict[str, Any]) -> None:
        if peers:
            console.print(f"{data['peer_count']} peers, {data['skipped_peers']} skipped")
            console.print(data["frequencies"], data["changes"])
            return
        if guide_text is not None:
            checklist = data["target_checklist"]
            console.print(f"Guide checklist for {checklist['current_slot']}", markup=False)
            for warning in checklist["hard_warnings"]:
                console.print(warning["message"], markup=False)
            for req in checklist["requirements"]:
                status = "Met" if req["met"] else "Missing"
                console.print(
                    f"{status}  {req['kind']}  {req['name']}  ({req['confidence']:.1%})",
                    markup=False,
                )
            for line in checklist["ambiguous_lines"]:
                console.print(f"Review line {line['line']}  {line['text']}", markup=False)
            return
        safety = data["swap_safety"]
        respec = safety["refund_now"]
        console.print(
            f"[bold cyan]PoB2 Slot Comparison[/bold cyan]  {data['slot_a']} -> {data['slot_b']} "
            f"(Lv Δ={data['level_delta']:+d} | dewatered={data['dewatered']})"
        )
        console.print(
            f"  Effective DPS : {data['effective_dps_before']:,.1f} -> "
            f"[bold green]{data['effective_dps_after']:,.1f}[/bold green] "
            f"({data['effective_dps_pct']:+.1f}%)"
        )
        console.print(
            f"  Total EHP     : {data['total_ehp_before']:,.1f} -> "
            f"[bold]{data['total_ehp_after']:,.1f}[/bold] ({data['total_ehp_pct']:+.1f}%)"
        )
        changed_gear = [
            f"{change['equipment_slot']} ({change['change_type']})"
            for change in data["equipment_changes"]
            if change["change_type"] != "unchanged"
        ]
        if changed_gear:
            console.print("  Gear  " + ", ".join(changed_gear), markup=False)
        if data.get("added_uniques"):
            console.print(f"  Added Uniques : {', '.join(data['added_uniques'])}")
        if respec:
            console.print(
                f"  Refund now at Lv{respec['character_level']}  "
                f"[yellow]{respec['total_gold_cost']:,} Gold[/yellow] "
                f"({respec['refunded_passive_points']} passives, "
                f"{respec['refunded_ascendancy_points']} Ascendancy)"
            )
        console.print("  Target Spirit balance", safety["spirit_balance"])
        for action in safety["actions"]:
            console.print(f"  • {action}")
        attr = data.get("attribution")
        if isinstance(attr, dict) and attr.get("domains"):
            bn_label = attr.get("top_bottleneck_label") or "-"
            table = Table(title=f"5-Domain Counterfactual Attribution (#1: {bn_label})")
            table.add_column("Rank", justify="right")
            table.add_column("Domain", style="bold cyan")
            table.add_column("DPS Δ%", justify="right")
            table.add_column("EHP Δ%", justify="right")
            table.add_column("Summary")
            for dom in attr["domains"]:
                table.add_row(
                    str(dom["rank"]),
                    str(dom["label"]),
                    f"{dom['dps_pct']:+.2f}%",
                    f"{dom['ehp_pct']:+.2f}%",
                    str(dom.get("summary") or ""),
                )
            console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("boss-check")
def pob_boss_check_cmd(
    boss: Annotated[str, typer.Argument(help="Pinnacle or map boss name.")],
    slot: Annotated[str, typer.Option("--slot", help="Loaded PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Compare sustainable PoB2 max hits and DPS with known boss data."""
    from poe2brain.mcp.pob_tools import execute_pob_hc_audit

    def render(data: dict[str, Any]) -> None:
        console.print(f"{data['boss']} — {data['encounter']}", style="bold")
        dps = data["sustainable_pinnacle_dps"]
        dps_label = f"{dps:,.1f}" if dps else "N/A"
        console.print(
            f"Verdict {data['verdict'] or 'unknown'}   "
            f"Pinnacle DPS {dps_label}   "
            f"Life {data['boss_life'] or 'N/A'}   TTK (s) {data['time_to_kill_seconds'] or 'N/A'}"
        )
        table = Table("Damage", "Max hit taken", "Attack", "Base hit", "Survives")
        for kind, limit in data["max_hits"].items():
            attacks = [h for h in data["hits"] or [] if h["damage_type"] == kind]
            if not attacks:
                table.add_row(kind, str(limit or "N/A"), "—", "—", "—")
            for hit in attacks:
                survives = hit["survives"]
                table.add_row(
                    kind,
                    str(limit or "N/A"),
                    hit["name"],
                    str(hit["base_hit"] or "N/A"),
                    "unknown" if survives is None else str(survives),
                )
        console.print(table)
        if data["hc_trial_verdict"]:
            console.print(f"HC trial verdict {data['hc_trial_verdict']}")
        checks = list(data["hits"] or [])
        benchmark = data["hc_slam_benchmark"]
        if benchmark:
            checks.append(benchmark)
            meets = benchmark["meets_target"]
            console.print(
                f"HC physical slam target {benchmark['target']:,}   "
                f"Meets target {'unknown' if meets is None else meets}"
            )
        for check in checks:
            if fix := check["fix"]:
                console.print(
                    f"{check['damage_type']} — {fix['notable']} ({fix['points']} points) "
                    f"{fix['before']:,} → {fix['after']:,} "
                    f"({'meets target' if fix['meets_target'] else 'partial'})"
                )
        console.print(*data["notes"], sep="\n")

    _run_cli(
        json_output,
        lambda: execute_pob_hc_audit(slot=slot, boss=boss, top_nodes=0)["boss_check"],
        render,
    )


@pob_app.command("map-check")
def pob_map_check_cmd(
    tier: Annotated[int, typer.Option("--tier", help="Waystone tier.")],
    slot: Annotated[str, typer.Option("--slot", help="Loaded PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Estimate map hits to kill and incoming hit survival by rarity."""
    from poe2brain.mcp.trade_tools import execute_farming_strategy

    def render(data: dict[str, Any]) -> None:
        table = Table(
            "Rarity",
            "PoB lvl",
            "Life",
            "Avg hit",
            "Hits to kill",
            "Incoming / max hit",
            title=f"Waystone T{tier} — PoB2 reference",
        )
        for rarity, row in data["rarities"].items():
            incoming = []
            for kind, hit in (row["incoming"] or {}).items():
                survives = hit["survives"]
                label = "unknown" if survives is None else ("survives" if survives else "lethal")
                if survives and hit["survives_max_damage_roll"] is False:
                    label += " (lethal at max damage roll)"
                incoming.append(
                    f"{kind} {hit['base_hit'] or 'N/A'} / {hit['max_hit_taken'] or 'N/A'} {label}"
                )
            hits = str(row["hits_to_kill"] or "N/A")
            if bounds := row.get("hits_with_life_roll"):
                hits += f"\n{bounds[0]}–{bounds[1]} with life roll"
            average = row.get("average_hit")
            table.add_row(
                rarity,
                str(row.get("pob_enemy_level") or "N/A"),
                str(row["life"] or "N/A"),
                f"{average:,.1f}" if average else "N/A",
                hits,
                "\n".join(incoming) or "N/A",
            )
        console.print(table)
        for stat, roll in data["possible_modifiers"].items():
            if roll:
                console.print(f"{stat.removesuffix('_pct').replace('_', ' ')} {roll[0]}–{roll[1]}%")
        console.print(*data["notes"], sep="\n")

    _run_cli(json_output, lambda: execute_farming_strategy(slot=slot, map_tier=tier), render)


@pob_app.command("hc-audit")
def pob_hc_audit_cmd(
    source: Annotated[
        str | None, typer.Argument(help="Optional build code/URL/file to load before HC auditing.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    top_nodes: Annotated[
        int, typer.Option("--top-nodes", help="Top defensive EHP passive clusters to rank.")
    ] = 5,
    apply_dewater: Annotated[
        bool,
        typer.Option("--apply", help="Persistently strip inflated PoB-warrior flags on the slot."),
    ] = False,
    overcap: Annotated[
        int,
        typer.Option("--overcap", help="Minimum elemental resist overcap margin % to enforce."),
    ] = 30,
    client_log: Annotated[
        Path | None,
        typer.Option("--client-log", exists=True, dir_okay=False, help="Read Client.txt once."),
    ] = None,
    death_recap: Annotated[
        str | None, typer.Option("--death-recap", help="Pasted Death Recap for the latest death.")
    ] = None,
    character: Annotated[
        str | None,
        typer.Option("--character", help="Count '<name> has been slain.' lines as your deaths."),
    ] = None,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Audit HC Pinnacle Boss Max Hits, Bleed/Poison ES bypass, Chaos 2x ES, & Gold respecs."""

    def _compute() -> dict[str, Any]:
        return execute_pob_hc_audit(
            source=source,
            client_log=client_log.read_text(encoding="utf-8-sig", errors="replace")
            if client_log
            else None,
            death_recap=death_recap,
            character_name=character,
            slot=slot,
            top_nodes=top_nodes,
            apply_dewater=apply_dewater,
            overcap_target=overcap,
            lang=lang,
        )

    def _render(data: dict[str, Any]) -> None:
        mh = data["max_hits"]
        ready_lbl = (
            "[bold green]READY[/bold green]"
            if data["pinnacle_ready"]
            else "[bold red]AT RISK[/bold red]"
        )
        console.print(
            f"[bold cyan]HC Pinnacle Rip Audit[/bold cyan] [{data['slot_name']}]: {ready_lbl} "
            f"(Phys={mh.get('physical', 0):,.0f} | Chaos={mh.get('chaos', 0):,.0f} | "
            f"Light={mh.get('lightning', 0):,.0f})"
        )
        if session := data.get("session_summary"):
            console.print(
                f"Session {session['session_start']} – {session['session_end']} "
                f"({session['observed_duration_seconds']} s) · {session['death_count']} deaths",
                markup=False,
            )
            console.print("Recent zones — " + " → ".join(session["recent_zones"]), markup=False)
            for death in session["deaths"]:
                console.print(
                    f"  {death['timestamp']} · {death['zone'] or 'Unknown zone'}", markup=False
                )
        if recap := data.get("death_recap_analysis"):
            for fix in recap["prioritized_fixes"]:
                console.print(f"Death Recap — {fix}", markup=False)
        for r in data.get("rip_risks", []):
            col = "red" if r["severity"] in ("critical", "high") else "yellow"
            console.print(
                f"  [{col}][{r['severity'].upper()}][/{col}] {r['title']} — {r['summary']}"
            )
        for nd in data.get("top_defensive_passives", []):
            console.print(
                f"  • Respec -> [bold]{nd['name']}[/bold] ({nd['path_dist']} pts, "
                f"{nd['ehp_pct']:+.2f}% EHP, {nd['respec_gold_cost']:,} Gold)"
            )

    _run_cli(json_output, _compute, _render, lang=lang)


def _spirit_text(value: int | None, *, signed: bool = False) -> str:
    if value is None:
        return "N/A"
    return f"{value:+d}" if signed else str(value)


@pob_app.command("eval-item")
def pob_eval_item_cmd(
    equip_slot: Annotated[
        str | None,
        typer.Option(
            "--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Body Armour', 'Ring 1')."
        ),
    ] = None,
    rank_uniques: Annotated[
        str | None, typer.Option("--rank-uniques", help="Rank up to 60 live uniques for this slot.")
    ] = None,
    gear_score: Annotated[
        bool, typer.Option("--gear-score", help="Score equipped modifiers for --equip-slot or all.")
    ] = False,
    metric: Annotated[
        str, typer.Option("--metric", help="Rank by CombinedDPS, TotalEHP or a resist delta.")
    ] = "CombinedDPS",
    limit: Annotated[int, typer.Option("--limit", help="Number of ranked uniques.")] = 10,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Candidate PoB2 or Ctrl+C item text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Path to candidate item text file.")
    ] = None,
    price_exalted: Annotated[
        float | None,
        typer.Option("--price-exalted", help="Optional price in Exalted for DPS/Ex ROI."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Preview an item swap, rank live uniques or score equipped modifiers."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if gear_score:
            from poe2brain.pob.gear_score import execute_gear_score

            if any(v is not None for v in (item_text, file_path, price_exalted, rank_uniques)):
                raise ValueError("Use --gear-score separately from item swaps and --rank-uniques")
            return execute_gear_score(svc, slot=slot, equip_slot=equip_slot)
        if rank_uniques is not None:
            from poe2brain.pob.upgrades import execute_rank_uniques

            if equip_slot or file_path or item_text or price_exalted is not None:
                raise ValueError("Use --rank-uniques separately from a single item swap")
            return execute_rank_uniques(
                svc, slot=slot, rank_uniques_slot=rank_uniques, metric=metric, limit=limit
            )
        if not equip_slot:
            raise ValueError("Provide --equip-slot or --rank-uniques")
        raw_txt = _read_item_input(file_path=file_path, text=item_text)
        assert raw_txt is not None
        pob_txt = normalize_item_text_for_pob2(normalize_cn_item_text(raw_txt))
        diff = svc.diff_item(
            pob_txt,
            target_slot=equip_slot,
            slot=slot,
            price_exalted=price_exalted,
        )
        return diff.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        if gear_score:
            _render_gear_score(data)
            return
        if rank_uniques is not None:
            table = Table(title=f"{data['equipment_slot']} uniques")
            for column in ("Name", f"Δ {metric}", "Attribute shortfalls"):
                table.add_column(column)
            for row in data["ranked"]:
                gaps = ", ".join(f"{key} {n}" for key, n in row["attribute_violations"].items())
                table.add_row(row["name"], f"{row['delta'][metric]:+,.2f}", gaps)
            console.print(table)
            console.print(f"{len(data['unmodeled'])} of {data['candidate_count']} unmodeled")
            return
        console.print(
            f"[bold cyan]Item Swap ({data['equipment_slot']})[/bold cyan]: "
            f"Effective DPS {data['full_dps_before']:,.1f} -> {data['full_dps_after']:,.1f} "
            f"({data['full_dps_pct']:+.1f}%) | "
            f"TotalEHP {data['total_ehp_before']:,.1f} -> {data['total_ehp_after']:,.1f} "
            f"({data['total_ehp_pct']:+.1f}%) | "
            f"Spirit Δ={_spirit_text(data['spirit_unreserved_delta'], signed=True)}"
        )

    _run_cli(json_output, _compute, _render)


def _render_gear_score(data: dict[str, Any]) -> None:
    def changes(delta: dict[str, Any] | None) -> str:
        if delta is None:
            return "—"
        values = [
            f"{delta[k]:+,.2f}" if delta[k] is not None else "—"
            for k in ("CombinedDPS", "TotalEHP")
        ]
        for key, value in delta.items():
            if key.startswith("Missing") and value != 0:
                gap = f"{value:+g}" if value is not None else "—"
                values.append(f"{key.removeprefix('Missing').removesuffix('Resist')} {gap}")
        return " / ".join(values)

    console.print("Δ CombinedDPS / TotalEHP / resist shortfall (+ means more missing)")
    for item in data["items"]:
        table = Table(title=f"{item['equipment_slot']} · {item['name']}")
        for name in ("Modifier", "Score", "Removed Δ", "Max roll", "Max Δ", "Flag"):
            table.add_column(name)
        for line in item["lines"]:
            score = line["score"]
            flag = ""
            if line["must_not_remove"]:
                needs = [
                    k.removeprefix("Missing").removesuffix("Resist") for k in line["requirements"]
                ]
                flag = "Keep " + ", ".join(needs)
            table.add_row(
                line["text"],
                f"{score:.2f}" if score is not None else "—",
                changes(line["removal_delta"]),
                line["max_roll"] or "—",
                changes(line["max_roll_delta"]),
                "Weakest" if line["weakest"] else flag,
            )
        console.print(table)
    console.print(f"{data['evaluations']} evaluations, {data['skipped_by_limit']} over limit")


@pob_app.command("weights")
def pob_weights_cmd(
    equip_slot: Annotated[
        str, typer.Option("--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Amulet').")
    ],
    objective: Annotated[
        str, typer.Option("--objective", help="Weighting objective: balanced, dps, or ehp.")
    ] = "balanced",
    max_exalted: Annotated[
        float | None,
        typer.Option("--max-exalted", help="Optional max Exalted budget in trade2 filter."),
    ] = None,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default (pass --include-whisper to include whispers).",
        ),
    ] = True,
    league: Annotated[str, typer.Option("--league", help="Target PoE2 league.")] = DEFAULT_LEAGUE,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Compute marginal PoB2 stat weights for an equipment slot and generate a trade2 filter."""

    def _compute() -> dict[str, Any]:
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        metric = normalize_pob_objective(objective)
        weights = svc.compute_slot_trade_weights(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            securable_only=securable_only,
        )
        return weights.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=f"Marginal Stat Weights — {data['equipment_slot']} ({data['objective']})"
        )
        table.add_column("Stat ID", style="dim")
        table.add_column("Stat")
        table.add_column("Weight", justify="right")
        table.add_column("DPS/unit", justify="right")
        table.add_column("EHP/unit", justify="right")
        for w in data.get("weights", [])[:15]:
            table.add_row(
                w["stat_id"],
                w["stat_label"],
                f"{w['weight']:.3f}",
                f"{w['dps_per_unit']:.2f}",
                f"{w['ehp_per_unit']:.2f}",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@pob_app.command("nodes")
def pob_nodes_cmd(
    mode: Annotated[
        str,
        typer.Option(
            "--mode",
            help="Ranking mode: perPoint, total, anoint, megalomaniac, or search.",
        ),
    ] = "perPoint",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    top: Annotated[
        int, typer.Option("--top", help="Number of top notables/anoints/combos to return.")
    ] = 10,
    stat: Annotated[
        str, typer.Option("--stat", help="Target PoB2 stat (FullDPS or TotalEHP).")
    ] = "FullDPS",
    max_dist: Annotated[
        int, typer.Option("--max-dist", help="Max passive pathing distance for perPoint/total.")
    ] = 8,
    include_keystones: Annotated[
        bool, typer.Option("--include-keystones", help="Include Keystones in ranking.")
    ] = False,
    query: Annotated[
        str | None,
        typer.Option("--query", help="Stat or notable search query (for --mode search)."),
    ] = None,
    budget_points: Annotated[
        int,
        typer.Option("--budget-points", help="Passive point budget for multi-cluster pathing."),
    ] = 0,
    max_exalted: Annotated[
        float | None,
        typer.Option("--max-exalted", help="Optional max price in Exalted (megalomaniac mode)."),
    ] = None,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default in megalomaniac mode.",
        ),
    ] = True,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Rank reachable notables, anoints, Megalomaniac combos, or search/path the passive tree."""

    def _compute() -> dict[str, Any]:
        if mode not in ("perPoint", "total", "anoint", "megalomaniac", "search"):
            raise ValueError(
                f"Invalid --mode {mode!r}; expected perPoint, total, anoint, "
                "megalomaniac, or search."
            )
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if mode == "search" or query:
            if not query:
                raise ValueError(
                    "Pass --query (e.g. 'Chaos Resistance' or '格挡') with --mode search."
                )
            rep = svc.search_passive_tree(
                query,
                slot=slot,
                max_path_dist=max(max_dist, 30),
                top_n=top,
                budget_points=budget_points,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "search"
            return out
        if mode == "megalomaniac":
            rep = svc.find_megalomaniac_upgrades(
                slot=slot,
                stat=stat,
                top_notables=max(top, 15),
                top_combos=top,
                max_exalted=max_exalted,
                securable_only=securable_only,
                league=league,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "megalomaniac"
            return out
        from poe2brain.pob.optimizer import ranked_dps_source

        nodes = svc.rank_passive_upgrades(
            slot=slot,
            mode=mode,  # type: ignore[arg-type]
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
            include_keystones=include_keystones,
        )
        dps_source = ranked_dps_source(svc, slot)
        return {
            "slot": slot,
            "mode": mode,
            "stat": stat,
            "dps_source": dps_source,
            "count": len(nodes),
            "upgrades": [n.model_dump(mode="json") for n in nodes],
        }

    def _render(data: dict[str, Any]) -> None:
        if data.get("mode") == "search":
            table = Table(title=f"Passive Tree Search ({data.get('resolved_query')})")
            table.add_column("Notable", style="bold cyan")
            table.add_column("Dist", justify="right")
            table.add_column("DPS Δ", justify="right")
            for n in data.get("matches", []):
                dist = "-" if n["path_dist"] is None else str(n["path_dist"])
                table.add_row(n["name"], dist, f"{n['full_path_delta']:+,.1f}")
            console.print(table)
            if data.get("planned_notables"):
                console.print(
                    f"[green]Planned Path ({data['points_used']} pts)[/green]: "
                    + " -> ".join(data["planned_notables"])
                )
            return
        if data.get("mode") == "megalomaniac":
            table = Table(title=f"Top Megalomaniac 2-Notable Combos ({data['stat']})")
            table.add_column("Notables", style="bold cyan")
            table.add_column("Est Δ", justify="right")
            table.add_column("Est %", justify="right")
            for c in data.get("top_2_notable_combos", [])[:10]:
                table.add_row(
                    " + ".join(c["notables"]),
                    f"{c['combined_delta']:+,.1f}",
                    f"{c['combined_pct']:+.2f}%",
                )
            console.print(table)
            if data.get("trade_url"):
                console.print(f"[green]Trade2 URL[/green]: {data['trade_url']}")
            return
        measured = data["stat"]
        if data.get("dps_source") == "minion" and measured in ("FullDPS", "EffectiveDPS"):
            measured = "Minion DPS"
        table = Table(title=f"Top Passive Upgrades ({data['mode']} | {measured})")
        table.add_column("Notable", style="bold cyan")
        table.add_column("Dist", justify="right")
        table.add_column("Full Δ", justify="right")
        table.add_column("Per-Pt %", justify="right")
        for n in data.get("upgrades", []):
            dist = "-" if n["path_dist"] is None else str(n["path_dist"])
            table.add_row(
                n["name"], dist, f"{n['full_path_delta']:+,.1f}", f"{n['per_point_pct']:+.2f}%"
            )
        console.print(table)
        for n in data.get("upgrades", []):
            for note in n.get("condition_notes") or []:
                console.print(f"{n['name']}: {note}", markup=False)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("runes")
def pob_runes_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    objective: Annotated[
        str,
        typer.Option("--objective", help="Socket priority: balanced, dps, ehp, spirit, rarity."),
    ] = "balanced",
    max_budget: Annotated[
        float | None,
        typer.Option("--max-budget", help="Optional max Exalted budget for Runes/Soul Cores."),
    ] = None,
    equip_slot: Annotated[
        str | None,
        typer.Option(
            "--equip-slot",
            help="Optional single equipment slot filter (e.g. 'Weapon 1', 'Body Armour').",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool, typer.Option("--offline-prices", help="Skip live economy quotes.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Solve Resist Tetris & optimal Armour/Weapon Rune and Soul Core sockets in PoB2."""

    def _compute() -> dict[str, Any]:
        if objective not in ("balanced", "dps", "ehp", "spirit", "rarity"):
            raise ValueError(
                f"Invalid --objective {objective!r}; "
                "expected balanced, dps, ehp, spirit, or rarity."
            )
        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        return svc.optimize_rune_sockets(
            slot=slot,
            objective=objective,  # type: ignore[arg-type]
            max_budget_exalted=max_budget,
            league=league,
            offline_prices=offline_prices,
            equip_slot=equip_slot,
        ).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=f"Rune & Soul Core Socket Plan ({data['slot_name']} | {data['objective']})"
        )
        table.add_column("Slot", style="cyan")
        table.add_column("Augment", style="bold")
        table.add_column("Qty", justify="right")
        table.add_column("Purpose")
        table.add_column("Est Ex", justify="right")
        for r in data.get("recommendations", []):
            cost_s = (
                f"{r['total_cost_exalted']:,.1f}"
                if r.get("total_cost_exalted") is not None
                else "-"
            )
            table.add_row(
                r["equipment_slot"],
                r["augment_name"],
                str(r["sockets_allocated"]),
                r["purpose"],
                cost_s,
            )
        console.print(table)
        cost_val = data.get("estimated_total_cost_exalted")
        cost_str = f"{cost_val:,.1f} ex" if isinstance(cost_val, (int, float)) else "unavailable"
        console.print(
            f"PoB2 Verified Δ: DPS {data['pob_verified_dps_delta']:+,.1f} | "
            f"EHP {data['pob_verified_ehp_delta']:+,.1f} | "
            f"Est Cost: {cost_str}"
        )

    _run_cli(json_output, _compute, _render)


@pob_app.command("calc-breakdown")
def pob_calc_breakdown_cmd(
    query: Annotated[
        str,
        typer.Argument(
            help="PoB2 stat or alias (e.g. FullDPS, ManaCost, EnergyShield, CritChance, Spirit)."
        ),
    ] = "FullDPS",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    skill_group: Annotated[
        int | None,
        typer.Option("--skill-group", help="Optional 1-based socket group override."),
    ] = None,
    max_mods: Annotated[
        int, typer.Option("--max-mods", help="Maximum modifier provenance rows to return.")
    ] = 40,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Explain exact PoB2 calculation formulas & modifier provenance (BASE/INC/MORE/FLAG)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_calc_breakdown(
            query=query,
            slot=slot,
            skill_group=skill_group,
            max_mods=max_mods,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]PoB2 Calc Breakdown — {data['query']}[/bold cyan] "
            f"[{data['slot']} | Group #{data['skill_group']}: {data['active_skill_name']} | "
            f"mods={data['modifier_count_total']}]"
        )
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        for bn in data.get("bottlenecks", []):
            console.print(f"  [magenta]Bottleneck:[/magenta] {bn}")
        for st in data.get("matched_stats", [])[:6]:
            console.print(f"  • [bold]{st['key']}[/bold] = {st['value']}")
            for ln in st.get("lines", [])[:4]:
                console.print(f"      {ln}")
        if data.get("source_totals"):
            table = Table(title="Modifier Totals by Source")
            table.add_column("Source", style="bold cyan")
            table.add_column("Count", justify="right")
            table.add_column("BASE", justify="right")
            table.add_column("INC %", justify="right")
            table.add_column("MORE %", justify="right")
            for s in data["source_totals"]:
                table.add_row(
                    s["source_type"],
                    str(s["mod_count"]),
                    f"{s['base_total']:,.2f}",
                    f"{s['inc_total']:+.1f}%",
                    f"{s['more_pct']:+.2f}%",
                )
            console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


def _render_optimization(data: dict[str, Any]) -> None:
    stat = data["objective"]
    console.print(f"{stat} | {data['evaluations']}/{data['max_evals']} PoB evaluations")
    if data["baseline_deficits"]:
        console.print(f"Baseline deficits {data['baseline_deficits']}", markup=False)
    if "reason" in data:
        console.print(data["reason"])
        return
    for key in ("greedy", "improved"):
        if key in data:
            plan = data[key]
            console.print(
                f"{key} {plan['net_gain']:+,.2f} | refund {plan['removed']} | "
                f"add {plan['added']} | {plan['respec_gold']:,} Gold | "
                f"unmet {plan['unmet_constraints']}",
                markup=False,
            )
    if "best" in data:
        best = data["best"]
        if best:
            console.print(" + ".join(best["links"]), markup=False)
            console.print(
                f"{stat} {best['after'][stat]:,.2f} ({best['net_gain']:+,.2f}) "
                f"| Mana {best['after']['ManaCost']} | Requirement changes "
                f"{[best['delta'][k] for k in ('ReqStr', 'ReqDex', 'ReqInt')]}",
                markup=False,
            )
        else:
            console.print("No feasible links found")
    if "changes" in data:
        for step in data["changes"]:
            console.print(
                f"{step['stage']} {step['delta'][stat]:+,.2f} {step['change']}", markup=False
            )
        console.print(f"Net gain {data['net_gain']:+,.2f}")
    if data.get("unmet_constraints"):
        console.print(f"Unmet {data['unmet_constraints']}", markup=False)


@pob_app.command("respec")
def pob_respec_cmd(
    slot: str = "main",
    points: Annotated[int, typer.Option(help="Total refunds plus additions.")] = 4,
    stat: Annotated[str, typer.Option(help="CombinedDPS or TotalEHP.")] = "CombinedDPS",
    cap_resists: Annotated[
        bool, typer.Option("--cap-resists", help="Cap elemental resists.")
    ] = False,
    min_life: int | None = None,
    max_evals: int = 25,
    json_output: JsonOpt = False,
) -> None:
    """Preview connected passive changes while meeting attribute requirements."""
    from poe2brain.mcp.pob_tools import execute_pob_tree as run_tree

    _run_cli(
        json_output,
        lambda: run_tree(
            mode="respec",
            slot=slot,
            points=points,
            stat=stat,
            cap_resists=cap_resists,
            min_life=min_life,
            max_evals=max_evals,
        ),
        _render_optimization,
    )


@pob_app.command("optimize")
def pob_optimize_cmd(
    slot: str = "main",
    goal: Annotated[str, typer.Option(help="dps or ehp.")] = "dps",
    points: Annotated[int, typer.Option(help="Total refunds plus additions.")] = 4,
    max_evals: int = 64,
    json_output: JsonOpt = False,
) -> None:
    """Preview combined passives, supports, runes and gem levels under fixed config."""
    from poe2brain.mcp.pob_tools import execute_pob_what_if as run_what_if

    _run_cli(
        json_output,
        lambda: run_what_if(slot=slot, optimize_goal=goal, points=points, max_evals=max_evals),
        _render_optimization,
    )


@pob_app.command("supports")
def pob_supports_cmd(
    ctx: typer.Context,
    swaps: Annotated[
        list[str] | None,
        typer.Option("--swap", help="Clear vs Pinnacle main links. Repeat Old=New up to twice."),
    ] = None,
    optimize: Annotated[bool, typer.Option("--optimize", help="Search main skill links.")] = False,
    sockets: Annotated[int, typer.Option(help="Available support sockets for --optimize.")] = 5,
    max_evals: int = 48,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    group_index: Annotated[
        int | None,
        typer.Option("--group", help="1-based socket group index (defaults to mainSkill)."),
    ] = None,
    replace_gem_slot: Annotated[
        int | None,
        typer.Option(
            "--replace-slot",
            help="1-based support ordinal to replace instead of appending.",
        ),
    ] = None,
    replace_gem: Annotated[
        str | None,
        typer.Option("--replace-gem", help="Existing support gem name substring to swap out."),
    ] = None,
    best_swap: Annotated[
        bool,
        typer.Option(
            "--best-swap",
            help="When 5/5 supports are filled, auto-replace the weakest socketed support.",
        ),
    ] = False,
    dewater: Annotated[
        bool,
        typer.Option(
            "--dewater",
            help="Rank supports against dewatered sustainable Pinnacle config (non-destructive).",
        ),
    ] = False,
    max_tier: Annotated[
        int | None,
        typer.Option("--max-tier", help="Maximum Uncut Support Gem Tier (1-5)."),
    ] = None,
    include_lineage: Annotated[
        bool,
        typer.Option("--lineage/--no-lineage", help="Include PoE2 Lineage Support Gems."),
    ] = True,
    check_support: Annotated[
        str | None, typer.Option("--check-support", help="Check a support gem by name or ID.")
    ] = None,
    check_only: Annotated[
        bool, typer.Option("--check-only", help="Diagnose --check-support without ranking gems.")
    ] = False,
    by_support: Annotated[
        str | None,
        typer.Option(
            "--by",
            help="Offline reverse lookup: list live PoE2 skills compatible with this support gem.",
        ),
    ] = None,
    include_unobtainable: Annotated[
        bool,
        typer.Option(
            "--include-unobtainable",
            help="Include 1.0-removed / unobtainable historical gems (used with --by).",
        ),
    ] = False,
    exclude_lineage_conflicts: Annotated[
        bool,
        typer.Option(
            "--exclude-conflicts",
            help="Hide Lineage Supports already socketed in another skill group (copy=1).",
        ),
    ] = False,
    top: Annotated[
        int, typer.Option("--top", help="Number of top support gem candidates to return.")
    ] = 15,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Rank compatible PoE2 Support Gems (Tier I-III + Lineage) with Mana/Spirit checks."""
    if by_support is not None:
        if not by_support.strip():
            raise typer.BadParameter("--by requires a non-empty support gem name.")

        live_only_flags = (
            ("swaps", "--swap"),
            ("optimize", "--optimize"),
            ("sockets", "--sockets"),
            ("max_evals", "--max-evals"),
            ("slot", "--slot"),
            ("group_index", "--group"),
            ("replace_gem_slot", "--replace-slot"),
            ("replace_gem", "--replace-gem"),
            ("best_swap", "--best-swap"),
            ("dewater", "--dewater"),
            ("max_tier", "--max-tier"),
            ("include_lineage", "--lineage/--no-lineage"),
            ("check_support", "--check-support"),
            ("check_only", "--check-only"),
            ("exclude_lineage_conflicts", "--exclude-conflicts"),
            ("top", "--top"),
        )
        conflicts = [
            flag
            for param_name, flag in live_only_flags
            if getattr(ctx.get_parameter_source(param_name), "name", None) == "COMMANDLINE"
        ]
        if conflicts:
            raise typer.BadParameter(
                f"Cannot combine --by with live PoB2 flag(s): {', '.join(conflicts)}."
            )

    def _compute() -> dict[str, Any]:
        if by_support is not None:
            from poe2brain.knowledge.service import KnowledgeService

            return (
                KnowledgeService()
                .match_skills_for_support(
                    by_support.strip(),
                    include_unobtainable=include_unobtainable,
                )
                .model_dump(mode="json")
            )
        options = dict(
            slot=slot,
            group_index=group_index,
            replace_gem_slot=replace_gem_slot,
            replace_gem=replace_gem,
            best_swap=best_swap,
            dewater=dewater,
            max_tier=max_tier,
            include_lineage=include_lineage,
            exclude_lineage_conflicts=exclude_lineage_conflicts,
            check_support=check_support,
            check_only=check_only,
            top_n=top,
        )
        if optimize or swaps:
            from poe2brain.mcp.pob_tools import execute_pob_supports as run_supports

            return run_supports(
                **options, swaps=swaps, optimize=optimize, sockets=sockets, max_evals=max_evals
            )
        return execute_pob_supports(**options)

    def _render(data: dict[str, Any]) -> None:
        if by_support and by_support.strip():
            console.print(
                f"[bold cyan]{data['support_name']}[/bold cyan] — "
                f"{data.get('count', 0)}/{data.get('total_compatible', 0)} compatible skills "
                f"(PoE2 {data.get('patch')} offline RPN)"
            )
            if data.get("require_expression"):
                console.print(f"  Requires : {data['require_expression']}")
            if data.get("exclude_expression"):
                console.print(f"  Excludes : {data['exclude_expression']}")
            if data.get("warning"):
                console.print(f"  [yellow]Warning:[/yellow] {data['warning']}")
            tbl = Table(title=f"Skills compatible with {data['support_name']}")
            tbl.add_column("Skill", style="bold cyan")
            tbl.add_column("Matched Parts")
            tbl.add_column("Status")
            for row in data.get("skills") or []:
                p_lbl = ", ".join(
                    f"#{idx} {nm}"
                    for idx, nm in zip(
                        row.get("matched_parts") or [],
                        row.get("matched_part_names") or [],
                        strict=False,
                    )
                )
                tbl.add_row(
                    str(row["name"]),
                    p_lbl or "—",
                    "live" if row.get("obtainable", True) else "unobtainable",
                )
            console.print(tbl)
            return
        if swaps:
            for label in ("clear", "pinnacle"):
                table = Table(
                    "Links",
                    "Δ DPS",
                    "Δ speed",
                    "Δ mana/s",
                    "Δ flasks/min",
                    "Δ Spirit free",
                    "Shortfalls",
                    title=label,
                )
                for row in data[label]["trials"]:
                    delta = row.get("delta", {})
                    table.add_row(
                        ", ".join(row["links"]),
                        *(
                            f"{delta[k]:+.3f}" if delta.get(k) is not None else "?"
                            for k in (
                                "CombinedDPS",
                                "Speed",
                                "ManaPerSecondCost",
                                "FlaskUsesPerMinute",
                                "SpiritUnreserved",
                            )
                        ),
                        row.get("rejected") or str(row["shortfalls"] or "—"),
                    )
                console.print(table)
            console.print(data["flask_model"])
            return
        if optimize:
            return _render_optimization(data)
        for w in data.get("warnings", []):
            console.print(f"[yellow]Warning:[/yellow] {w}")
        if check := data.get("support_check"):
            console.print(f"{check['name']} — {check['status']}", markup=False)
            if not check["compatible"]:
                console.print(f"{check['failed_requirement']} {check['fix']}", markup=False)
        if check_only:
            return
        cur_supps = ", ".join(data.get("current_supports", [])) or "none"
        table = Table(
            title=(
                f"Support Gem Ranking — {data['active_skill_label']} "
                f"(Group #{data['group_index']} | current={cur_supps})"
            )
        )
        table.add_column("Support Gem", style="bold cyan")
        table.add_column("Tier", justify="right")
        table.add_column("DPS %", justify="right")
        table.add_column("Mana", justify="right")
        table.add_column("Notes")
        for c in data.get("candidates", []):
            t_lbl = "Lineage" if c["is_lineage"] else f"T{c['support_tier'] or '?'}"
            notes: list[str] = []
            if c.get("already_socketed"):
                notes.append("equipped")
            if c.get("replaces_gem"):
                notes.append(f"replaces {c['replaces_gem']}")
            if c.get("lineage_conflict_skill"):
                notes.append(f"CONFLICT:{c['lineage_conflict_skill']}")
            if not c.get("mana_sustainable_after", True):
                notes.append("mana-unsustainable")
            if c.get("spirit_overflow"):
                notes.append("spirit-overflow")
            elif c.get("spirit_already_overflowing"):
                notes.append("spirit-already-over")
            if not c.get("attributes_met_after", True):
                notes.append("attr-short")
            table.add_row(
                c["name"],
                t_lbl,
                f"{c['dps_pct']:+.2f}%",
                f"{c['mana_cost_after']:.1f}",
                ", ".join(notes) or "ok",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("radius-jewels")
def pob_radius_jewels_cmd(
    jewel_name: Annotated[
        str,
        typer.Option(
            "--jewel",
            help="Radius jewel type ('Controlled Metamorphosis' or 'Against the Darkness').",
        ),
    ] = "Controlled Metamorphosis",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    stat: Annotated[
        str, typer.Option("--stat", help="Target PoB2 stat (FullDPS or TotalEHP).")
    ] = "FullDPS",
    max_dist: Annotated[
        int,
        typer.Option(
            "--max-dist",
            help="Maximum passive pathing distance to unallocated sockets.",
        ),
    ] = 10,
    top: Annotated[
        int, typer.Option("--top", help="Number of top socket × ring combinations to return.")
    ] = 10,
    json_output: JsonOpt = False,
) -> None:
    """Rank Passive Tree Jewel Sockets & rings for Controlled Metamorphosis / Against Darkness."""

    def _compute() -> dict[str, Any]:
        return execute_pob_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
        )

    def _render(data: dict[str, Any]) -> None:
        if data["measurement"] == "passive_allocation":
            console.print(
                "Projected gain from the listed passives, before replacing the socketed jewel."
            )
        for roll in data["sample_rolls"]:
            console.print(f"Sample roll: {roll}")
        table = Table(title=f"Radius Jewel Optimizer — {data['jewel_name']} ({data['stat']})")
        table.add_column("Socket", style="bold cyan")
        table.add_column("Ring")
        table.add_column("Pts", justify="right")
        table.add_column("Gain %", justify="right")
        table.add_column("%/Pt", justify="right")
        table.add_column("Notables")
        for c in data.get("candidates", []):
            table.add_row(
                f"#{c['socket_node_id']}{' (alloc)' if c['socket_allocated'] else ''}",
                c["ring_label"],
                str(c["total_points_spent"]),
                f"{c['pct']:+.2f}%",
                f"{c['per_point_pct']:+.2f}%",
                ", ".join(c.get("ring_notables", [])[:4]),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


preset_app = typer.Typer(no_args_is_help=True)
pob_app.add_typer(preset_app, name="preset", help="Manage named PoB2 combat settings.")


@preset_app.command("list")
def preset_list_cmd(json_output: JsonOpt = False) -> None:
    from poe2brain.mcp.pob_tools import execute_pob_what_if

    _run_cli(json_output, lambda: execute_pob_what_if(preset_list=True), console.print)


@preset_app.command("save")
@preset_app.command("apply")
@preset_app.command("preview")
def preset_cmd(
    ctx: typer.Context,
    name: str,
    slot: Annotated[str, typer.Option("--slot", help="Source or target build.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    from poe2brain.mcp.pob_tools import execute_pob_what_if

    def compute() -> dict[str, Any]:
        if ctx.info_name == "save":
            return execute_pob_what_if(slot=slot, preset_save=name)
        return execute_pob_what_if(slot=slot, preset_apply=name, apply=ctx.info_name == "apply")

    def render(data: dict[str, Any]) -> None:
        if ctx.info_name == "save":
            console.print(data)
        else:
            console.print(
                f"{name} ({slot})  DPS {data['effective_dps_delta']:+,.2f}  "
                f"EHP {data['total_ehp_delta']:+,.2f}  applied={data['applied']}",
                markup=False,
            )

    _run_cli(json_output, compute, render)


@pob_app.command("what-if")
def pob_what_if_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    solve_for: Annotated[
        str | None,
        typer.Option("--solve-for", help="Modifier with # (0..2000). Use #*2 for a 1:2 roll."),
    ] = None,
    target: Annotated[
        str | None, typer.Option("--target", help="Minimum PoB stat, e.g. FireResist=75.")
    ] = None,
    equip: Annotated[
        list[str] | None,
        typer.Option(
            "--equip",
            help="Equip override as 'Slot=ItemTextOrFilePath' (repeatable across multiple slots).",
        ),
    ] = None,
    equip_slot: Annotated[
        str | None,
        typer.Option("--equip-slot", help="Equipment slot to test with --item-file/--item-text."),
    ] = None,
    item_file: Annotated[
        Path | None,
        typer.Option("--item-file", help="Path to candidate item text file for --equip-slot."),
    ] = None,
    item_text: Annotated[
        str | None,
        typer.Option("--item-text", help="Candidate item text for --equip-slot."),
    ] = None,
    edit_slot: Annotated[
        str | None,
        typer.Option("--edit-slot", help="Existing equipped slot to edit in place."),
    ] = None,
    add_mod: Annotated[
        list[str] | None,
        typer.Option(
            "--add-mod",
            help="Explicit modifier line to append to --edit-slot (repeatable).",
        ),
    ] = None,
    remove_mod: Annotated[
        list[str] | None,
        typer.Option(
            "--remove-mod",
            help="Substring of explicit mod line(s) to strip on --edit-slot.",
        ),
    ] = None,
    set_quality: Annotated[
        int | None,
        typer.Option("--set-quality", help="Override Quality % on --edit-slot."),
    ] = None,
    main_skill_group: Annotated[
        int | None, typer.Option("--main-skill-group", min=1, help="1-based main skill group.")
    ] = None,
    main_active_skill: Annotated[
        int | None, typer.Option("--main-active-skill", min=1, help="1-based active within group.")
    ] = None,
    gem_edit: Annotated[
        list[str] | None,
        typer.Option(
            "--gem-edit",
            help=(
                'Repeatable JSON, e.g. {"skill_group": 1, "gem": "Spark", "op": "set", '
                '"level": 20}. '
                "Use set (level, quality, enabled, set1/set2/set3), add_support, replace_support "
                "(new name in support), or remove. Groups are 1-based."
            ),
        ),
    ] = None,
    alloc_node: Annotated[
        list[int] | None,
        typer.Option("--alloc-node", help="Passive node ID to allocate (repeatable)."),
    ] = None,
    dealloc_node: Annotated[
        list[int] | None,
        typer.Option("--dealloc-node", help="Passive node ID to deallocate (repeatable)."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option("--config", help="Config key=value override (repeatable)."),
    ] = None,
    level: Annotated[
        int | None,
        typer.Option("--level", help="Override character level (1..100)."),
    ] = None,
    borrow_from: Annotated[
        str | None,
        typer.Option("--borrow-from", help="Reference PoB2 slot to transplant pieces from."),
    ] = None,
    borrow_slot: Annotated[
        list[str] | None,
        typer.Option(
            "--borrow-slot",
            help="Equipment slot to transplant from --borrow-from (repeatable).",
        ),
    ] = None,
    borrow_main_skill: Annotated[
        bool,
        typer.Option(
            "--borrow-main-skill",
            help="Also transplant mainSkill gem links from --borrow-from.",
        ),
    ] = False,
    candidate: Annotated[
        list[str] | None,
        typer.Option(
            "--candidate",
            help="Repeat JSON with equip_items, alloc_node_ids, dealloc_node_ids or set_config.",
        ),
    ] = None,
    scenario_matrix: Annotated[
        bool,
        typer.Option(
            "--scenario-matrix",
            help="Evaluate across configured, sustainable_pinnacle, and mapping_clear scenarios.",
        ),
    ] = False,
    apply: Annotated[
        bool,
        typer.Option("--apply", help="Persistently commit the simulated changes to --slot."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Preview or apply changes to gems, equipment, passives, level and configuration."""

    def _compute() -> dict[str, Any]:
        changes = dict(
            slot=slot,
            equip_items=equip,
            edit_slot=edit_slot,
            add_mod_lines=add_mod,
            remove_mod_substrings=remove_mod,
            set_quality=set_quality,
            main_skill_group=main_skill_group,
            main_active_skill=main_active_skill,
            gem_edits=[json.loads(edit) for edit in gem_edit] if gem_edit else None,
            alloc_node_ids=alloc_node,
            dealloc_node_ids=dealloc_node,
            set_config=config_kv,
            level=level,
            borrow_from_slot=borrow_from,
            borrow_slots=borrow_slot,
            borrow_main_skill=borrow_main_skill,
            include_scenario_matrix=scenario_matrix,
            apply=apply,
        )
        if candidate or solve_for is not None or target is not None:
            from poe2brain.mcp.pob_tools import execute_pob_what_if as execute_what_if

            if equip_slot or item_text or item_file:
                raise ValueError("Use --solve-for separately from an item swap")
            return execute_what_if(
                **changes,
                candidates=[json.loads(change) for change in candidate] if candidate else None,
                solve_for=solve_for,
                target=target,
            )
        return execute_pob_what_if(
            **changes, equip_slot=equip_slot, item_text=item_text, item_file=item_file
        )

    def _render(data: dict[str, Any]) -> None:
        if candidate:
            from rich.text import Text

            table = Table("Variant", "DPS", "EHP", "Life", "ES")
            for row in [{"label": "Baseline", "stats": data["baseline"]}, *data["results"]]:
                table.add_row(
                    Text(row["label"]),
                    *[
                        f"{row['stats'][key]:,.1f}"
                        for key in ("effective_dps", "total_ehp", "life", "energy_shield")
                    ],
                )
            console.print(table)
            for row in data["results"]:
                for warning in row["warnings"]:
                    console.print(f"{row['label']} · {warning}", markup=False)
            return
        if solve_for is not None:
            stat = data["stat"]
            before, after = data["before_stats"][stat], data["after_stats"][stat]
            needed = data["value_needed"]
            label = data["modifier"] if needed else "Already met"
            if needed is None:
                label = f"Unreachable within 0..{data['max_value']}"
            console.print(f"{label} | {stat} {before} -> {after} | {data['evaluations']} probes")
            return
        base_st = data["baseline_stats"]
        after_st = data["after_stats"]
        before = base_st["spirit_unreserved"]
        after = after_st["spirit_unreserved"]
        sp_delta = after - before if before is not None and after is not None else None
        mode_tag = "NO-OP" if data.get("no_op") else ("applied" if data["applied"] else "preview")
        console.print(
            f"[bold cyan]PoB2 What-If Simulation[/bold cyan]  {data['slot']} ({mode_tag})"
        )
        console.print(
            f"  Effective DPS  {base_st['effective_dps']:,.1f} -> "
            f"[bold green]{after_st['effective_dps']:,.1f}[/bold green] "
            f"({data['effective_dps_pct']:+.2f}%)"
        )
        console.print(
            f"  Total EHP  {base_st['total_ehp']:,.1f} -> "
            f"[bold]{after_st['total_ehp']:,.1f}[/bold] "
            f"({data['total_ehp_pct']:+.2f}%) | Spirit Δ={_spirit_text(sp_delta, signed=True)}"
        )
        for attr in data.get("piece_attributions", []):
            console.print(
                f"    • {attr['label']} alone  DPS {attr['effective_dps_pct']:+.2f}%, "
                f"EHP {attr['total_ehp_pct']:+.2f}%"
            )
        if data["interaction_effective_dps_delta"] is not None:
            console.print(
                f"  Interaction  DPS {data['interaction_effective_dps_delta']:+,.2f}, "
                f"EHP {data['interaction_total_ehp_delta']:+,.2f}"
            )
        for warning in data["warnings"]:
            console.print(warning, markup=False)
        for sc in data.get("scenario_matrix", []):
            console.print(
                f"    {sc['scenario']}  DPS={sc['effective_dps']:,.1f} | EHP={sc['total_ehp']:,.1f}"
            )

    _run_cli(json_output, _compute, _render)


@pob_app.command("import-local")
def pob_import_local_cmd(
    name_or_path: Annotated[
        str | None,
        typer.Argument(
            help="Build name substring or .xml file path (omit to load the newest PoB2 build)."
        ),
    ] = None,
    builds_dir: Annotated[
        Path | None,
        typer.Option("--dir", help="Override local Path of Building (PoE2)/Builds directory."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    reload: Annotated[
        str | None,
        typer.Option("--reload", help="Resolve a tracked save conflict: source or keep."),
    ] = None,
    list_only: Annotated[
        bool,
        typer.Option("--list", help="List detected local PoB2 .xml builds without loading."),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Discover or load saved local Path of Building (PoE2) .xml builds (zero-auth)."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.pob_tools import execute_pob_import_local

        return execute_pob_import_local(
            reload=reload,
            name_or_path=name_or_path,
            builds_dir=str(builds_dir) if builds_dir is not None else None,
            slot=slot,
            list_only=list_only,
        )

    def _render(data: dict[str, Any]) -> None:
        if list_only:
            table = Table(title="Local Path of Building (PoE2) Builds")
            table.add_column("Name", style="bold cyan")
            table.add_column("Class / Ascendancy")
            table.add_column("Lv", justify="right")
            table.add_column("Skill")
            table.add_column("Modified")
            for b in data.get("builds", []):
                asc = b.get("ascendancy_name") or b.get("class_name") or "?"
                table.add_row(
                    str(b["name"]),
                    str(asc),
                    str(b.get("level") or "-"),
                    str(b.get("main_skill") or "-"),
                    str(b["modified_at"])[:19],
                )
            console.print(table)
            return
        st = data["stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            _render_build_stats({**st, "slot": data["slot"]}, lang=eff_lang)
            return
        console.print(
            f"[bold green]Loaded local PoB2 build[/bold green] {data['build_name']} -> "
            f"[{data['slot']}] ({st.get('ascendancy_name') or st.get('class_name')} "
            f"Lv{st.get('level')}, DPS={st.get('effective_dps', 0):,.1f}, "
            f"EHP={st.get('total_ehp', 0):,.1f})"
        )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("import-character")
def pob_import_character_cmd(
    character_name: Annotated[
        str | None,
        typer.Argument(help="GGG character name, or 国服 PoE2DB character URL / PoB Code."),
    ] = None,
    realm: Annotated[str, typer.Option("--realm", help="GGG realm (default: poe2).")] = "poe2",
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    list_only: Annotated[
        bool,
        typer.Option("--list", help="List characters on your GGG OAuth account."),
    ] = False,
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Import a 国服 PoE2DB export or an international GGG account character."""

    def _compute() -> dict[str, Any]:
        return execute_pob_import_character(
            character_name=character_name,
            realm=realm,
            slot=slot,
            list_only=list_only,
        )

    def _render(data: dict[str, Any]) -> None:
        if "instructions" in data:
            typer.echo(data["instructions"])
            return
        if "characters" in data:
            table = Table(title=f"GGG Account Characters ({data['realm']})")
            table.add_column("Name", style="bold cyan")
            table.add_column("Class")
            table.add_column("Lv", justify="right")
            table.add_column("League")
            for c in data["characters"]:
                table.add_row(c["name"], c["class_name"], str(c["level"]), c["league"])
            console.print(table)
            return
        st = data["stats"]
        eff_lang = lang if lang is not None else get_preferred_language()
        if is_zh_language(eff_lang):
            _render_build_stats({**st, "slot": data["slot"]}, lang=eff_lang)
            return
        console.print(
            f"[bold green]Imported character[/bold green] ({data['realm']}) -> "
            f"[{data['slot']}] ({st.get('ascendancy_name') or st.get('class_name')} "
            f"Lv{st.get('level')}, DPS={st.get('effective_dps', 0):,.1f}, "
            f"EHP={st.get('total_ehp', 0):,.1f})"
        )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("notes")
def pob_notes_cmd(
    url: Annotated[str, typer.Argument(help="d2core.com/poe2/planner?bd=<id>[&var=N] URL.")],
    var: Annotated[
        int | None, typer.Option("--var", help="1-based planner variant (overrides &var=).")
    ] = None,
    no_comments: Annotated[
        bool, typer.Option("--no-comments", help="Skip pinned/author comments.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Read d2core guide notes and comments as Markdown without starting PoB2."""
    from poe2brain.pob.d2core import read_d2core_notes

    _run_cli(
        json_output,
        lambda: read_d2core_notes(url, variant=var, include_comments=not no_comments),
        lambda d: typer.echo(d["markdown"]),
    )


@pob_app.command("export")
def pob_export_cmd(
    fmt: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            help="code, xml, ggg_json, ggg_build_pack, leveling_order, learning_html.",
        ),
    ] = "code",
    out_file: Annotated[
        Path | None, typer.Option("--out", "-o", help="Optional output file path.")
    ] = None,
    drop_weapon_set: Annotated[
        int | None,
        typer.Option(
            "--drop-weapon-set",
            help=(
                "Strip Weapon Set 1, 2, or 3 from code/xml export without mutating the slot "
                "(e.g. 3 for PoE2DB)."
            ),
        ),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Export PoB2 code, XML, GGG .build JSON, leveling milestones or an offline HTML guide."""

    def _compute() -> dict[str, Any]:
        fmt_aliases = {"build": "ggg_json", ".build": "ggg_json", "ggg_build": "ggg_json"}
        norm_fmt = fmt_aliases.get(fmt.strip().lower(), fmt)
        if norm_fmt not in (
            "code",
            "xml",
            "ggg_json",
            "ggg_build_pack",
            "leveling_order",
            "learning_html",
        ):
            raise ValueError(
                f"Unsupported --format {fmt!r}; "
                "expected code, xml, ggg_json (alias: ggg_build/build), ggg_build_pack, "
                "leveling_order, learning_html."
            )
        res = execute_pob_export(
            get_build_service(), slot, norm_fmt, drop_weapon_set=drop_weapon_set
        )
        if out_file is not None:
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(res["exported"], encoding="utf-8")
            res["out_file"] = str(out_file)
        return res

    def _render(data: dict[str, Any]) -> None:
        for warn in data.get("warnings") or ():
            typer.echo(f"Warning: {warn}", err=True)
        if data.get("out_file"):
            console.print(f"Exported [{data['slot']}] ({data['format']}) -> {data['out_file']}")
        else:
            typer.echo(data["exported"])

    _run_cli(json_output, _compute, _render)


@pob_app.command("equip")
def pob_equip_cmd(
    equip_slot: Annotated[
        str,
        typer.Option("--equip-slot", help="PoB2 equipment slot (e.g. 'Weapon 1', 'Body Armour')."),
    ],
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="PoB2 or Ctrl+C item text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Path to item text file.")
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Persistently equip an item into a PoB2 build slot and return updated BuildStats."""

    def _compute() -> dict[str, Any]:
        from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

        svc = get_build_service()
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        raw_txt = _read_item_input(file_path=file_path, text=item_text)
        assert raw_txt is not None
        pob_txt = normalize_item_text_for_pob2(normalize_cn_item_text(raw_txt))
        stats = svc.equip_item(pob_txt, target_slot=equip_slot, slot=slot)
        save_pob_slot_snapshot(svc, slot)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        out["equipped_slot"] = equip_slot
        return out

    _run_cli(json_output, _compute, lambda d: _render_build_stats(d, f"Equipped {equip_slot}"))


slots_app = typer.Typer(invoke_without_command=True)
pob_app.add_typer(slots_app, name="slots")


@slots_app.command("sync")
def slots_sync(
    to: Annotated[
        Path | None, typer.Option("--to", help="Write to a synced folder or local repo.")
    ] = None,
    source: Annotated[
        Path | None, typer.Option("--from", help="Read from a synced folder or local repo.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Sync slots, checkpoints and guides. Keep both versions of conflicting files."""
    from poe2brain.pob.slot_sync import execute_slots_sync

    def render(result: dict[str, Any]) -> None:
        typer.echo(f"Sync {result['direction']} {result['folder']}")
        for transfer in result["copied"]:
            action = "Updated" if transfer["previous"] else "Copied"
            typer.echo(f"{action} {transfer['path']} · {transfer['sha256'][:12]}")
        for path in result["skipped"]:
            typer.echo(f"Skipped {path} · destination changed")
        for conflict in result["conflicts"]:
            typer.echo(f"Conflict in {conflict['path']} · kept the destination unchanged")
            if "incoming_copy" in conflict:
                typer.echo(f"Incoming copy · {conflict['incoming_copy']}")
            if "existing_copy" in conflict:
                typer.echo(f"Existing copy · {conflict['existing_copy']}")
        if not any(result[k] for k in ("copied", "conflicts", "skipped")):
            typer.echo("No changes.")

    _run_cli(json_output, lambda: execute_slots_sync(to=to, source=source), render)


@slots_app.callback()
def pob_slots_cmd(
    ctx: typer.Context,
    clone_from: Annotated[
        str | None, typer.Option("--clone-from", help="Source slot to clone.")
    ] = None,
    clone_to: Annotated[
        str | None, typer.Option("--clone-to", help="Target slot for clone.")
    ] = None,
    delete_slot: Annotated[
        str | None, typer.Option("--delete", help="Delete a persisted build slot.")
    ] = None,
    create_slot: Annotated[
        str | None, typer.Option("--create", help="Create/reset a build slot.")
    ] = None,
    class_name: Annotated[
        str | None, typer.Option("--class", help="Class name when creating/resetting a slot.")
    ] = None,
    ascendancy: Annotated[
        str | None,
        typer.Option("--ascendancy", help="Ascendancy name when creating/resetting a slot."),
    ] = None,
    level: Annotated[
        int, typer.Option("--level", help="Character level when creating/resetting a slot.")
    ] = 85,
    gems: Annotated[
        list[str] | None,
        typer.Option("--gems", help="Socket group gem link text to add (repeatable)."),
    ] = None,
    custom_mods: Annotated[
        str | None,
        typer.Option("--custom-mods", help="Custom modifiers string to set on configTab."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option(
            "--config",
            help="Config key=value override (e.g. useFrenzyCharges=true, overrideShock=50).",
        ),
    ] = None,
    target_slot: Annotated[
        str, typer.Option("--slot", help="Slot for --gems / --custom-mods / --config mutations.")
    ] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Manage PoB2 build slots, checkpoints, tree specs, item sets and sync."""
    if ctx.invoked_subcommand:
        ctx.default_map = {
            ctx.invoked_subcommand: {"slot": target_slot, "json_output": json_output}
        }
        return

    def _compute() -> dict[str, Any]:
        if delete_slot:
            delete_pob_slot_snapshot(None, delete_slot)
            return {"action": "deleted", "slot": delete_slot}

        if (
            not create_slot
            and not (clone_from and clone_to)
            and not gems
            and custom_mods is None
            and not config_kv
        ):
            slots_dir = get_pob_slot_snapshot_path("main").parent
            saved = sorted(p.stem for p in slots_dir.glob("*.xml")) if slots_dir.is_dir() else []
            return {"persisted_slots": saved, "slots_dir": str(slots_dir)}

        svc = get_build_service()

        if create_slot:
            stats = svc.create_character(
                class_name or "Sorceress",
                ascendancy,
                level=level,
                slot=create_slot,
            )
            save_pob_slot_snapshot(svc, create_slot, new_build=True)
            active_target = create_slot
        elif clone_from and clone_to:
            ensure_pob_slot_loaded(svc, slot=clone_from, require_existing=True)
            svc.clone_slot(clone_from, clone_to, activate=False)
            save_pob_slot_snapshot(svc, clone_to, new_build=True)
            active_target = clone_to
        else:
            active_target = target_slot

        if gems or custom_mods is not None or config_kv:
            if not create_slot and not (clone_from and clone_to):
                ensure_pob_slot_loaded(svc, slot=active_target, require_existing=True)
            for idx, gem_group in enumerate(gems or []):
                svc.set_gem_links(
                    gem_group.replace("\\n", "\n"),
                    slot=active_target,
                    include_in_full_dps=True,
                    set_main=(idx == 0),
                )
            cfg_dict = parse_config_kv_pairs(config_kv)
            if cfg_dict or custom_mods is not None:
                svc.set_config(cfg_dict or None, custom_mods=custom_mods, slot=active_target)
            save_pob_slot_snapshot(svc, active_target)
            stats = svc.get_stats(slot=active_target)
            out = stats.model_dump(mode="json")
            out["slot"] = active_target
            return out

        if create_slot or (clone_from and clone_to):
            out = svc.get_stats(slot=active_target).model_dump(mode="json")
            out["slot"] = active_target
            return out

        slots_dir = get_pob_slot_snapshot_path("main").parent
        saved = sorted(p.stem for p in slots_dir.glob("*.xml")) if slots_dir.is_dir() else []
        return {"persisted_slots": saved, "slots_dir": str(slots_dir)}

    def _render(data: dict[str, Any]) -> None:
        if "persisted_slots" in data:
            joined = ", ".join(data["persisted_slots"]) or "(none)"
            console.print(f"Persisted PoB2 slots ({data['slots_dir']}): {joined}")
        elif "action" in data:
            console.print(f"Slot {data['slot']!r}: {data['action']}")
        else:
            _render_build_stats(data, "Updated PoB2 Slot")

    _run_cli(json_output, _compute, _render)


@slots_app.command("checkpoint")
def pob_checkpoint_cmd(
    action: Annotated[
        str, typer.Argument(help="save NAME, list, diff NAME OTHER or restore NAME.")
    ],
    name: Annotated[str | None, typer.Argument(help="Checkpoint name.")] = None,
    other: Annotated[str | None, typer.Argument(help="Second checkpoint for diff.")] = None,
    slot: Annotated[str, typer.Option("--slot")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Save, list, diff or restore a slot's named XML checkpoints."""
    _run_cli(
        json_output,
        lambda: execute_pob_checkpoint(get_build_service(), slot, action, name, other),
        console.print,
    )


@slots_app.command("spec")
@slots_app.command("itemset")
def pob_variant_cmd(
    ctx: typer.Context,
    action: Annotated[
        str, typer.Argument(help="list, select TARGET or copy NAME [--from TARGET].")
    ],
    value: Annotated[
        str | None, typer.Argument(help="ID or title to select, or new copy name.")
    ] = None,
    source: Annotated[
        str | None,
        typer.Option("--from", help="Copy this ID or title instead of the active entry."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """List, select or copy a tree spec or item set. Copies start inactive."""
    _run_cli(
        json_output,
        lambda: execute_pob_variant(
            get_build_service(),
            slot,
            **{ctx.info_name: action},
            target=value if action == "select" else source,
            name=value if action == "copy" else None,
        ),
        console.print,
    )


@pob_app.command("day0-probe")
def pob_day0_probe_cmd(
    ascendancies: Annotated[
        list[str] | None,
        typer.Argument(help="Ascendancy name(s) to probe (omit to probe all live ascendancies)."),
    ] = None,
    template: Annotated[
        str,
        typer.Option(
            "--template",
            help="Geared L90 template: auto, caster_es_crit, attack_eva_crit, melee_armour_block.",
        ),
    ] = "auto",
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Run version-agnostic geared L90 headless PoB2 Day-0 probes across ascendancies."""

    def _compute() -> dict[str, Any]:
        from typing import Literal, cast

        from poe2brain.pob.day0_probe import TemplateKind, run_day0_probe_suite

        valid = {"auto", "caster_es_crit", "attack_eva_crit", "melee_armour_block"}
        if template not in valid:
            raise ValueError(
                f"Unsupported --template {template!r} (expected one of {sorted(valid)})"
            )
        tpl = cast(TemplateKind | Literal["auto"], template)
        report = run_day0_probe_suite(ascendancies or None, template_override=tpl)
        return report.model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"Day-0 Geared L90 PoB2 Probes (tree {data.get('tree_version', '')})")
        table.add_column("Ascendancy", style="cyan")
        table.add_column("Template / Skill")
        table.add_column("Best 8pt DPS", justify="right", style="green")
        table.add_column("Best 8pt EHP", justify="right", style="yellow")
        table.add_column("Unmodeled Engine Tags")
        for p in data.get("probes") or []:
            bd = p.get("best_8pt_dps") or {}
            be = p.get("best_8pt_ehp") or {}
            unmod = sorted(
                {
                    t
                    for nd in (p.get("notable_deltas") or [])
                    for t in (nd.get("unmodeled_tags") or [])
                }
            )
            table.add_row(
                str(p.get("ascendancy_name", "")),
                f"{p.get('template', '')} / {p.get('skill_name', '')}",
                f"{bd.get('dps_mult', 1.0):.3f}x ({bd.get('points_spent', 0)}p)",
                f"{be.get('ehp_mult', 1.0):.3f}x ({be.get('points_spent', 0)}p)",
                ", ".join(unmod) or "-",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@pob_app.command("fix-gaps")
def pob_fix_gaps_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    target_ele: Annotated[
        float, typer.Option("--target-ele", help="Target Fire/Cold/Lightning resistance %.")
    ] = 75.0,
    target_chaos: Annotated[
        float, typer.Option("--target-chaos", help="Target Chaos resistance % (skipped if CI).")
    ] = 60.0,
    attr_buffer: Annotated[
        int, typer.Option("--attr-buffer", help="Extra Str/Dex/Int headroom above gem/gear reqs.")
    ] = 0,
    max_points: Annotated[
        int, typer.Option("--max-points", help="Max reachable passive points for Stage 4 fallback.")
    ] = 3,
    verify: Annotated[
        bool, typer.Option("--verify/--no-verify", help="Verify rune swaps in PoB2 scratch slot.")
    ] = True,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Persistently apply solved quest/rune/catalyst/passive fixes to --slot.",
        ),
    ] = False,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Solve resistance & attribute gaps via quest rewards, runes, catalysts, and nearby nodes."""

    def _compute() -> dict[str, Any]:
        return execute_pob_fix_gaps(
            slot=slot,
            target_ele_resist=target_ele,
            target_chaos_resist=target_chaos,
            attr_buffer=attr_buffer,
            max_passive_points=max_points,
            verify_in_pob=verify,
            apply=apply,
        )

    def _render(data: dict[str, Any]) -> None:
        status = (
            "[green]RESOLVED[/green]"
            if data.get("all_gaps_resolved")
            else "[yellow]PARTIAL[/yellow]"
        )
        applied_tag = " [bold green](APPLIED)[/bold green]" if data.get("applied") else ""
        console.print(
            f"[bold cyan]PoB2 Gap Fixer ({data['slot_name']})[/bold cyan] — {status}{applied_tag}"
        )
        for idx, step in enumerate(data.get("steps") or [], start=1):
            v_tag = " [PoB2 verified]" if step.get("verified_in_pob") else ""
            console.print(
                f"  {idx}. [{step['stage']}] {step['action']} "
                f"({step['slot_or_target']}, {step['cost_summary']}){v_tag}"
            )
        for mut in data.get("applied_mutations") or []:
            console.print(f"  [green]Applied:[/green] {mut}")
        for rec in data.get("next_gear_recommendations") or []:
            console.print(f"  [yellow]Next gear fix:[/yellow] {rec}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("spirit")
def pob_spirit_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    weapon_set: Annotated[
        int | None, typer.Option("--weapon-set", help="Weapon set to optimize (1, 2, or 3).")
    ] = None,
    extra_spirit: Annotated[
        int, typer.Option("--extra-spirit", help="Hypothetical extra Spirit headroom to simulate.")
    ] = 0,
    include: Annotated[
        list[str] | None,
        typer.Option("--include", help="Skills that must remain enabled (CSV/repeatable)."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", help="Skills to exclude (CSV/repeatable)."),
    ] = None,
    candidates: Annotated[
        list[str] | None,
        typer.Option(
            "--candidates", help="Extra persistent buff/support candidates (CSV/repeatable)."
        ),
    ] = None,
    objective: Annotated[
        str, typer.Option("--objective", help="Optimization objective: balanced, dps, or ehp.")
    ] = "balanced",
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Persistently toggle equipped Spirit reservation gems in --slot (undoable).",
        ),
    ] = False,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Audit Weapon Set 1/2/3 Spirit pools and solve exact 0/1 knapsack Spirit reservations."""

    def _compute() -> dict[str, Any]:
        norm = normalize_pob_objective(objective)
        obj = "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
        return execute_pob_spirit(
            slot=slot,
            weapon_set=weapon_set,
            extra_spirit=extra_spirit,
            include_skills=include,
            exclude_skills=exclude,
            candidate_skills=candidates,
            objective=obj,
            apply=apply,
        )

    def _render(data: dict[str, Any]) -> None:
        applied_tag = " [bold green](APPLIED)[/bold green]" if data.get("applied") else ""
        console.print(
            f"[bold cyan]PoB2 Spirit Optimizer ({data['slot_name']})[/bold cyan]{applied_tag} "
            f"(WS{data['active_weapon_set']}, budget={_spirit_text(data['capacity'])}, "
            f"reserved={_spirit_text(data['reserved_after'])}, "
            f"free={_spirit_text(data['unreserved_after'])})"
        )
        for chg in data.get("applied_changes") or []:
            console.print(f"  [green]Applied:[/green] {chg}")
        for pool in data.get("weapon_set_pools") or []:
            if pool.get("spirit_calculated") is False:
                console.print(f"  WS{pool['weapon_set']}: N/A")
                continue
            ov = " [red]OVERFLOW[/red]" if pool.get("is_overflowing") else ""
            console.print(
                f"  WS{pool['weapon_set']}: {_spirit_text(pool['spirit_reserved'])}/"
                f"{_spirit_text(pool['spirit_total'])} "
                f"({_spirit_text(pool['spirit_unreserved'], signed=True)} free){ov}"
            )
        if data["capacity"] is None:
            return
        selected = ", ".join(
            f"{s['skill_name']}({s['cost']})" for s in (data.get("selected_skills") or [])
        )
        console.print(f"  [green]Selected:[/green] {selected or 'none'}")
        if data.get("dropped_skills"):
            dropped = ", ".join(f"{s['skill_name']}({s['cost']})" for s in data["dropped_skills"])
            console.print(f"  [yellow]Dropped :[/yellow] {dropped}")
        bp = data.get("next_breakpoint")
        if bp:
            console.print(
                f"  [cyan]Next breakpoint:[/cyan] +{bp['additional_spirit_needed']} Spirit "
                f"({bp['kind']}: {bp.get('target_skill') or 'resolve overflow'})"
            )

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("daemon")
def pob_daemon_cmd(
    action: Annotated[
        str, typer.Argument(help="Daemon action: status, start, or stop.")
    ] = "status",
    idle_timeout: Annotated[
        float, typer.Option("--idle-timeout", help="Idle auto-shutdown timeout in seconds.")
    ] = 300.0,
    json_output: JsonOpt = False,
) -> None:
    """Inspect, warm-start, or stop the local persistent headless PoB2 daemon."""
    from poe2brain.pob.daemon import (
        daemon_status,
        ensure_background_daemon,
        stop_background_daemon,
    )

    def _compute() -> dict[str, Any]:
        act = action.strip().lower()
        if act == "status":
            return daemon_status()
        if act == "start":
            sock = ensure_background_daemon(idle_timeout_seconds=idle_timeout)
            st = daemon_status(sock)
            st["started"] = bool(st["running"])
            return st
        if act == "stop":
            return stop_background_daemon()
        raise ValueError(f"Unsupported daemon action {action!r}; expected status, start, or stop.")

    def _render(data: dict[str, Any]) -> None:
        if "stopped" in data:
            console.print(
                f"PoB2 daemon stopped={data['stopped']} (was_running={data['was_running']}, "
                f"socket={data['socket_path']})"
            )
            return
        state = "[green]RUNNING[/green]" if data.get("running") else "[dim]STOPPED[/dim]"
        console.print(
            f"PoB2 daemon: {state} (pid={data.get('pid')}, socket={data.get('socket_path')})"
        )

    _run_cli(json_output, _compute, _render, suppress_update_notice=True)


@pob_app.command("tree")
def pob_tree_cmd(
    mode: Annotated[
        str,
        typer.Option("--mode", "-m", help="rank-wheels, prune, weapon-set, steiner, or search."),
    ] = "rank-wheels",
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    stat: Annotated[
        str, typer.Option("--stat", help="Target stat (FullDPS, TotalEHP, Life, EnergyShield).")
    ] = "FullDPS",
    max_dist: Annotated[
        int, typer.Option("--max-dist", help="Max path distance for rank-wheels mode.")
    ] = 10,
    top: Annotated[int, typer.Option("--top", help="Number of results.")] = 8,
    max_evals: Annotated[
        int, typer.Option("--max-evals", help="Max leaf evaluations in prune mode.")
    ] = 25,
    targets: Annotated[
        list[str] | None,
        typer.Option(
            "--targets",
            help="Comma-separated or repeatable target node names/IDs for --mode steiner.",
        ),
    ] = None,
    class_region: Annotated[
        str | None, typer.Option("--class-region", help="Class start for Voronoi search.")
    ] = None,
    reachable_within: Annotated[
        int | None, typer.Option("--reachable-within", help="Unallocated nodes within N steps.")
    ] = None,
    path_to: Annotated[
        str | None, typer.Option("--path-to", help="Show the path to a node ID or exact name.")
    ] = None,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Search passives, rank wheels, prune leaves, solve Steiner paths, or analyze weapon sets."""
    valid_modes = {"rank-wheels", "prune", "weapon-set", "steiner", "search"}
    clean_mode = mode.strip().lower()
    if clean_mode not in valid_modes:
        raise typer.BadParameter(f"Unsupported --mode {mode!r}. Choose from {sorted(valid_modes)}.")

    def _compute() -> dict[str, Any]:
        if clean_mode == "search" or any(
            x is not None for x in (class_region, reachable_within, path_to)
        ):
            svc = get_build_service()
            ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
            return svc._search_tree_nodes(
                slot=slot,
                class_region=class_region,
                reachable_within=reachable_within,
                path_to=path_to,
                top_n=top,
            )
        return execute_pob_tree(
            mode=clean_mode,  # type: ignore[arg-type]
            slot=slot,
            stat=stat,
            max_path_dist=max_dist,
            top_n=top,
            max_evals=max_evals,
            targets=targets,
        )

    def _render(data: dict[str, Any]) -> None:
        slot_lbl = data.get("slot") or data.get("slot_name") or slot
        if data.get("mode") == "search":
            console.print(f"Passive search ({slot_lbl}) | {data['total_matches']} matches")
            for node in data["matches"]:
                stats = ", ".join(node["stats"])
                console.print(f"  {node['name']} (id={node['node_id']})  {stats}", markup=False)
            if "path_node_ids" in data:
                path = data["path_node_ids"]
                if path is None:
                    console.print("  Unreachable")
                else:
                    route = " -> ".join(map(str, path)) or "already allocated"
                    console.print(f"  Path ({data['point_cost']} pts)  {route}")
        elif data.get("mode") == "steiner" or "added_nodes" in data:
            console.print(
                f"[bold cyan]Steiner Passive Path ({slot_lbl})[/bold cyan] "
                f"targets={', '.join(data.get('resolved_target_names') or [])} | "
                f"{data.get('total_points_needed', 0)} pts "
                f"(saved {data.get('shared_travel_points_saved', 0)} vs naive "
                f"{data.get('naive_sum_points', 0)}) | "
                f"DPS {data.get('dps_pct', 0.0):+.2f}% | EHP {data.get('ehp_pct', 0.0):+.2f}%"
            )
            for nd in data.get("added_nodes") or []:
                mark = " [TARGET]" if nd.get("is_target") else ""
                console.print(
                    f"  {nd['step']}. {nd['name']} (id={nd['node_id']}, {nd['node_type']}){mark}"
                )
            for w in data.get("warnings") or []:
                console.print(f"  [yellow]Warning:[/yellow] {w}")
        elif "wheels" in data:
            console.print(
                f"[bold cyan]Passive Wheels ({slot_lbl}, stat={data['stat']})[/bold cyan]"
            )
            for idx, w in enumerate(data.get("wheels") or [], start=1):
                console.print(
                    f"  {idx}. {', '.join(w['notable_names'])} "
                    f"({w.get('total_points_needed', w.get('points_needed', 0))} pts, "
                    f"{w.get('stat_pct_per_point', w.get('per_point_pct', 0.0)):+.2f}%/pt, "
                    f"total {w.get('stat_pct', w.get('joint_pct', 0.0)):+.2f}%)"
                )
        elif "candidates" in data:
            console.print(
                f"[bold cyan]Prune Candidates ({slot_lbl}, stat={data['stat']})[/bold cyan]"
            )
            for idx, c in enumerate(data.get("candidates") or [], start=1):
                console.print(
                    f"  {idx}. {c['name']} (id={c['node_id']}, "
                    f"DPS {c.get('dps_pct', c.get('dps_delta_pct', 0.0)):+.2f}%, "
                    f"EHP {c.get('ehp_pct', c.get('ehp_delta_pct', 0.0)):+.2f}%, "
                    f"refund={c.get('refund_gold_cost', c.get('respec_gold_cost', 0)):,}g)"
                )
        else:
            console.print(
                f"[bold cyan]Weapon Set Tree Split ({slot_lbl})[/bold cyan] "
                f"WS1={data.get('ws1_points_used', 0)} / WS2={data.get('ws2_points_used', 0)} "
                f"/ WS3={data['ws3_points_used']} (cap={data.get('max_weapon_set_points', 24)}, "
                f"unused={data.get('unused_weapon_set_capacity', 0)})"
            )
            for rec in data.get("recommendations") or []:
                ws_t = rec.get("target_weapon_set") or rec.get("weapon_set") or "Both"
                cat = rec.get("category") or rec.get("title") or ""
                console.print(f"  - [{ws_t}] {cat}: {rec['rationale']}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("ablate")
def pob_ablate_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    kind: Annotated[
        str,
        typer.Option("--kind", help="Contribution kind: all, node, gem, item, config, or affix."),
    ] = "all",
    equip_slot: Annotated[
        str | None,
        typer.Option(
            "--equip-slot",
            help="Equipment slot to ablate per-affix (required when --kind affix).",
        ),
    ] = None,
    top: Annotated[int, typer.Option("--top", help="Top N ranked contributions to return.")] = 12,
    max_per_kind: Annotated[
        int, typer.Option("--max-per-kind", help="Max candidates evaluated per kind.")
    ] = 10,
    pairs: Annotated[
        int,
        typer.Option(
            "--pairs",
            help="Run pairwise synergy ablation over top-K single-factor entries (0=off, >=2=on).",
        ),
    ] = 0,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Ablate nodes, support gems, items, config toggles, or per-item affixes non-destructively."""
    clean_kind = kind.strip().lower()
    if clean_kind not in {"all", "node", "gem", "item", "config", "affix"}:
        raise typer.BadParameter(
            f"Unsupported --kind {kind!r}; expected all, node, gem, item, config, or affix."
        )
    if clean_kind == "affix" and not (equip_slot and equip_slot.strip()):
        raise typer.BadParameter(
            "Pass --equip-slot <Slot> (e.g. 'Weapon 1', 'Body Armour') with --kind affix."
        )

    def _compute() -> dict[str, Any]:
        return execute_pob_ablate(
            slot=slot,
            kind=clean_kind,  # type: ignore[arg-type]
            top_k=top,
            max_candidates_per_kind=max_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        )

    def _render(data: dict[str, Any]) -> None:
        status_tag = "complete" if data.get("complete") else "INCOMPLETE"
        eq_tag = f", slot={data['equip_slot']}" if data.get("equip_slot") else ""
        console.print(
            f"[bold cyan]PoB2 Ablation ({data['slot']}, kind={data['kind']}{eq_tag})[/bold cyan] "
            f"[{status_tag}] — Baseline DPS {data['baseline_dps']:,.1f} | "
            f"EHP {data['baseline_ehp']:,.1f} "
            f"({data['evaluated_candidates']}/{data['total_candidates']} evaluated)"
        )
        table = Table()
        table.add_column("Kind")
        table.add_column("Target", style="bold")
        table.add_column("DPS Δ%", justify="right")
        table.add_column("EHP Δ%", justify="right")
        table.add_column("Notes")
        for row in data.get("entries") or []:
            notes = list(row.get("notes") or [])
            if row.get("blindspot_note"):
                notes.append(row["blindspot_note"])
            if row.get("path_contribution"):
                notes.insert(0, f"path (+{row.get('orphaned_nodes', 0)} orphaned)")
            table.add_row(
                str(row["kind"]),
                str(row["label"]),
                f"{row['dps_delta_pct']:+.2f}%",
                f"{row['ehp_delta_pct']:+.2f}%",
                "; ".join(notes),
            )
        console.print(table)
        pair_rows = data.get("pairwise_entries") or []
        if pair_rows:
            ptable = Table(title="Pairwise Synergy Ablation")
            ptable.add_column("Pair", style="bold")
            ptable.add_column("Combined DPS%", justify="right")
            ptable.add_column("Additive%", justify="right")
            ptable.add_column("Synergy DPS%", justify="right")
            ptable.add_column("Synergy EHP%", justify="right")
            for prow in pair_rows:
                ptable.add_row(
                    f"{prow['first_label']} + {prow['second_label']}",
                    f"{prow['combined_dps_delta_pct']:+.2f}%",
                    f"{prow['additive_expected_pct']:+.2f}%",
                    f"{prow['synergy_dps_pct']:+.2f}%",
                    f"{prow['synergy_ehp_pct']:+.2f}%",
                )
            console.print(ptable)
        for finding in data.get("pob_blindspots", ()):
            console.print(f"  {finding['skill_or_item']}: {finding['reason']}", markup=False)
        for note in data.get("summary_notes") or []:
            console.print(f"  [yellow]Note:[/yellow] {note}")

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("undo")
def pob_undo_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Undo the last mutation on a PoB2 build slot (up to 30 snapshots)."""

    def _compute() -> dict[str, Any]:
        return execute_pob_undo(slot=slot)

    def _render(data: dict[str, Any]) -> None:
        st = data["stats"]
        console.print(
            f"[bold cyan]Undone PoB2 Slot ({data['slot']})[/bold cyan] "
            f"(undo_depth={data['undo_depth']}, redo_depth={data['redo_depth']})"
        )
        _render_build_stats({**st, "slot": data["slot"]}, "Restored Build Stats", lang)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("redo")
def pob_redo_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Named PoB2 build slot.")] = "main",
    json_output: JsonOpt = False,
    lang: BuildLangOpt = None,
) -> None:
    """Redo a previously undone mutation on a PoB2 build slot."""

    def _compute() -> dict[str, Any]:
        return execute_pob_redo(slot=slot)

    def _render(data: dict[str, Any]) -> None:
        st = data["stats"]
        console.print(
            f"[bold cyan]Redone PoB2 Slot ({data['slot']})[/bold cyan] "
            f"(undo_depth={data['undo_depth']}, redo_depth={data['redo_depth']})"
        )
        _render_build_stats({**st, "slot": data["slot"]}, "Restored Build Stats", lang)

    _run_cli(json_output, _compute, _render, lang=lang)


@pob_app.command("verify")
def pob_verify_cmd(
    expect: Annotated[
        str,
        typer.Option("--expect", help="Expected direction: up, down, or flat."),
    ],
    metric: Annotated[
        str,
        typer.Option("--metric", help="Metric to verify: dps or ehp."),
    ] = "dps",
    slot: Annotated[str, typer.Option("--slot", help="Target PoB2 build slot.")] = "main",
    tolerance: Annotated[
        float,
        typer.Option("--tolerance", help="Absolute % tolerance band treated as 'flat'."),
    ] = 0.05,
    fail_on_mismatch: Annotated[
        bool,
        typer.Option(
            "--fail-on-mismatch",
            help="Exit with code 1 when actual direction does not match --expect.",
        ),
    ] = False,
    equip: Annotated[
        list[str] | None,
        typer.Option(
            "--equip",
            help="Equip override as 'Slot=ItemTextOrFilePath' (repeatable).",
        ),
    ] = None,
    equip_slot: Annotated[
        str | None,
        typer.Option("--equip-slot", help="Equipment slot to test with --item-file/--item-text."),
    ] = None,
    item_file: Annotated[
        Path | None,
        typer.Option("--item-file", help="Path to candidate item text file for --equip-slot."),
    ] = None,
    item_text: Annotated[
        str | None,
        typer.Option("--item-text", help="Candidate item text for --equip-slot."),
    ] = None,
    edit_slot: Annotated[
        str | None,
        typer.Option("--edit-slot", help="Existing equipped slot to edit in place."),
    ] = None,
    add_mod: Annotated[
        list[str] | None,
        typer.Option("--add-mod", help="Explicit modifier line to append to --edit-slot."),
    ] = None,
    remove_mod: Annotated[
        list[str] | None,
        typer.Option("--remove-mod", help="Substring of explicit mod line(s) to strip."),
    ] = None,
    set_quality: Annotated[
        int | None,
        typer.Option("--set-quality", help="Override Quality % on --edit-slot."),
    ] = None,
    alloc_node: Annotated[
        list[int] | None,
        typer.Option("--alloc-node", help="Passive node ID to allocate (repeatable)."),
    ] = None,
    dealloc_node: Annotated[
        list[int] | None,
        typer.Option("--dealloc-node", help="Passive node ID to deallocate (repeatable)."),
    ] = None,
    config_kv: Annotated[
        list[str] | None,
        typer.Option("--config", help="Config key=value override (repeatable)."),
    ] = None,
    level: Annotated[
        int | None,
        typer.Option("--level", help="Override character level (1..100)."),
    ] = None,
    lang: BuildLangOpt = None,
    json_output: JsonOpt = False,
) -> None:
    """Run a non-destructive CoW what-if and assert DPS/EHP direction (up, down, or flat)."""
    mismatch_exit = False

    def _compute() -> dict[str, Any]:
        nonlocal mismatch_exit
        data = execute_pob_verify(
            expect=expect,
            metric=metric,
            slot=slot,
            tolerance_pct=tolerance,
            equip_items=equip,
            equip_slot=equip_slot,
            item_text=item_text,
            item_file=str(item_file) if item_file is not None else None,
            edit_slot=edit_slot,
            add_mod_lines=add_mod,
            remove_mod_substrings=remove_mod,
            set_quality=set_quality,
            alloc_node_ids=alloc_node,
            dealloc_node_ids=dealloc_node,
            set_config=config_kv,
            level=level,
        )
        if fail_on_mismatch and not data.get("passed", False):
            mismatch_exit = True
        return data

    def _render(data: dict[str, Any]) -> None:
        badge = "[bold green]PASS[/bold green]" if data["passed"] else "[bold red]FAIL[/bold red]"
        console.print(
            f"[bold cyan]PoB2 Verify ({data['slot']} | {data['metric'].upper()})[/bold cyan] "
            f"{badge} — expected={data['expected']} actual={data['actual_direction']} "
            f"({data['delta_pct']:+.2f}%, {data['before']:,.2f} -> {data['after']:,.2f}) "
            f"[rolled_back={data['rolled_back']}]"
        )
        for warning in data.get("warnings") or []:
            console.print(f"  [yellow]Warning:[/yellow] {warning}", markup=False)

    _run_cli(json_output, _compute, _render, lang=lang)
    if mismatch_exit:
        raise typer.Exit(code=1)


@pob_app.command("sync-verify")
def pob_sync_verify_cmd(
    target: str,
    builds_dir: Annotated[Path | None, typer.Option("--dir")] = None,
    sha256: Annotated[str | None, typer.Option("--sha256", help="Expected file digest.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Verify an exact desktop build name or XML path under Builds."""
    from poe2brain.pob.local_sync import verify_desktop_build

    def render(row: dict) -> None:
        console.print(f"{row['path']}  ({row['size_bytes']} bytes, valid XML)", markup=False)
        console.print(
            f"{row['character_name'] or row['name']} · level {row['level']} {row['class_name']}",
            markup=False,
        )
        console.print(f"SHA-256  {row['sha256']}", soft_wrap=True)

    _run_cli(
        json_output,
        lambda: verify_desktop_build(target, builds_dir=builds_dir, sha256=sha256),
        render,
    )


@pob_app.command("diff")
def pob_diff_cmd(
    build_a: str,
    build_b: str,
    builds_dir: Annotated[Path | None, typer.Option("--dir", help="Desktop Builds folder.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Compare XML files, saved builds or PoB2 share codes."""
    from rich.text import Text

    from poe2brain.pob.diff import diff_builds
    from poe2brain.pob.service import get_default_build_service

    def render(data: dict) -> None:
        table = Table("Metric", "A", "B", "B − A")
        for metric, row in data["stats"].items():
            table.add_row(metric, f"{row['a']:,.2f}", f"{row['b']:,.2f}", f"{row['delta']:+,.2f}")
        console.print(table)

        def display(value: Any) -> str:
            if isinstance(value, list):
                return "\n".join(map(display, value)) or "—"
            if isinstance(value, dict):
                return "\n".join(f"{k}  {display(v)}" for k, v in value.items()) or "—"
            if isinstance(value, bool):
                return "on" if value else "off"
            return "—" if value is None else str(value)

        changes = Table("Changes", "A", "B", show_lines=True)
        for key in ("passives", "keystones"):
            row = data[key]
            if row["removed"] or row["added"]:
                changes.add_row(
                    key,
                    Text(", ".join(map(str, row["removed"])) or "—"),
                    Text(", ".join(map(str, row["added"])) or "—"),
                )
        for key in ("gear", "skills", "profile"):
            for name, pair in data[key].items():
                changes.add_row(
                    Text(f"{key} · {name}"),
                    *(Text(display(pair[side])) for side in ("a", "b")),
                )
        changes.add_row(
            "Conditions", *(Text(display(data["conditions"][side])) for side in ("a", "b"))
        )
        console.print(changes)

    _run_cli(
        json_output,
        lambda: diff_builds(get_default_build_service(), build_a, build_b, builds_dir=builds_dir),
        render,
    )
