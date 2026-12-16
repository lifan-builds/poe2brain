# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _read_item_input, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.knowledge import (
    POE2_STASH_REGEX_MAX_CHARS,
    RegexDomain,
    RelicToolMode,
    TabletBudget,
    TabletToolMode,
)

_LOCAL_KNOWLEDGE_SVC: Any = None


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def get_knowledge_service() -> Any:
    global _LOCAL_KNOWLEDGE_SVC
    if _LOCAL_KNOWLEDGE_SVC is None:
        from poe2brain.knowledge.service import KnowledgeService

        _LOCAL_KNOWLEDGE_SVC = KnowledgeService()
    return _LOCAL_KNOWLEDGE_SVC


def execute_explain_mechanic(
    topic: str = "",
    *,
    limit: int = 4,
    compact: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    svc = get_knowledge_service()
    clean_topic = topic.strip() if topic else ""
    if verify:
        report = svc.verify_mechanics(
            topic=clean_topic or None,
            limit=limit if clean_topic else 0,
        ).model_dump(mode="json")
        if clean_topic:
            expl = svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(
                mode="json"
            )
            report["facts"] = expl["facts"]
            report["keywords"] = expl["keywords"]
            report["trap_warnings"] = expl["trap_warnings"]
        return report
    return svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(mode="json")


def execute_inspect_companion(**kwargs: Any) -> dict[str, Any]:
    return get_knowledge_service().inspect_companion(**kwargs).model_dump(mode="json")


def execute_inspect_ascendancy(*args: Any, **kwargs: Any) -> dict[str, Any]:
    import sys

    if "poe2brain.mcp" in sys.modules or kwargs.get("blind") or kwargs.get("diff_from"):
        from poe2brain.mcp import knowledge_tools

        return dict(knowledge_tools.execute_inspect_ascendancy(*args, **kwargs))
    name_or_class = kwargs.get("name_or_class")
    if name_or_class:
        return dict(
            get_knowledge_service().inspect_ascendancy(name_or_class).model_dump(mode="json")
        )
    from poe2brain.config import POE2_PATCH

    class_filter = kwargs.get("class_filter")
    svc = get_knowledge_service()
    classes = svc.list_classes()
    ascendancies = svc.list_ascendancies(class_name=class_filter)
    return {
        "patch": POE2_PATCH,
        "class_filter": class_filter,
        "class_count": len(classes),
        "ascendancy_count": len(ascendancies),
        "classes": [c.model_dump(mode="json") for c in classes],
        "ascendancies": [a.model_dump(mode="json") for a in ascendancies],
    }


def execute_meta_ladder(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import knowledge_tools

    return dict(knowledge_tools.execute_meta_ladder(*args, **kwargs))


def execute_regex(*args: Any, **kwargs: Any) -> dict[str, Any]:
    import sys

    if "poe2brain.mcp" in sys.modules or kwargs.get("slot") or kwargs.get("from_build"):
        from poe2brain.mcp import knowledge_tools

        return dict(knowledge_tools.execute_regex(*args, **kwargs))
    from poe2brain.knowledge.regex.builder import build_poe2_regex
    from poe2brain.models.common import coerce_str_list

    kw = dict(kwargs)
    for csv_key in (
        "must_match",
        "any_match",
        "exclude",
        "item_class",
        "base_name",
        "rarity",
        "archetypes",
    ):
        if csv_key in kw:
            kw[csv_key] = coerce_str_list(kw[csv_key], split_delimiters=True, dedupe=True) or None
    test_items = kw.pop("test_items", None)
    if isinstance(test_items, str):
        kw["test_items"] = [test_items.strip()] if test_items.strip() else None
    elif test_items:
        kw["test_items"] = [str(x).strip() for x in test_items if str(x).strip()] or None
    kw.pop("slot", None)
    kw.pop("from_build", None)
    kw.pop("equip_slot", None)
    kw["db"] = get_knowledge_service().db
    return dict(build_poe2_regex(**kw).model_dump(mode="json", exclude_none=True))


def execute_relic_plan(*args: Any, **kwargs: Any) -> dict[str, Any]:
    import sys

    if "poe2brain.mcp" in sys.modules:
        from poe2brain.mcp import knowledge_tools

        return dict(knowledge_tools.execute_relic_plan(*args, **kwargs))
    from poe2brain.knowledge.relic import run_relic_tool

    return dict(
        run_relic_tool(**kwargs, db_path=get_knowledge_service().db.db_path).model_dump(mode="json")
    )


def execute_tablet_plan(*args: Any, **kwargs: Any) -> dict[str, Any]:
    import sys

    if "poe2brain.mcp" in sys.modules:
        from poe2brain.mcp import knowledge_tools

        return dict(knowledge_tools.execute_tablet_plan(*args, **kwargs))
    from poe2brain.knowledge.tablet import run_tablet_tool

    return dict(
        run_tablet_tool(**kwargs, db_path=get_knowledge_service().db.db_path).model_dump(
            mode="json"
        )
    )


def execute_scan_sleepers(
    *,
    category: str = "all",
    limit: int = 10,
) -> dict[str, Any]:
    return dict(
        get_knowledge_service()
        .scan_sleepers(category=category, limit=limit)
        .model_dump(mode="json")
    )


wiki_app = typer.Typer(
    help="Pillar 1: PoE2 game knowledge, mechanics, gems, bases, uniques, augments.",
    no_args_is_help=True,
)


@wiki_app.command("community")
def wiki_community_cmd(query: str, json_output: JsonOpt = False) -> None:
    """Look up a community PoE2 Wiki page by title or search query."""
    from poe2brain.knowledge.community import execute_community_wiki

    def _render(data: dict[str, Any]) -> None:
        console.print(data["source_label"])
        if data["title"] is None:
            console.print("No matching page.")
            return
        console.print(data["title"], data["url"], markup=False)
        console.print("Revision", data["revision_timestamp"] or "N/A")
        console.print(data["extract"] or "No extract available.", markup=False)

    _run_cli(json_output, lambda: execute_community_wiki(query), _render)


@wiki_app.command("search")
def wiki_search_cmd(
    query: Annotated[str, typer.Argument(help="Search query across PoE2 gamedata.")],
    category: Annotated[
        str | None,
        typer.Option(
            "--category",
            "-c",
            help="Filter category (mechanic, keyword, gem, unique, base, augment, lever).",
        ),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max results to return.")] = 12,
    include_unobtainable: Annotated[
        bool,
        typer.Option(
            "--include-unobtainable",
            help="Include 1.0-removed / unobtainable historical gems in search results.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """FTS5 + exact search across PoE2 mechanics, keywords, gems, uniques, bases, and levers."""

    def _compute() -> dict[str, Any]:
        svc = get_knowledge_service()
        records = svc.search(
            query,
            category=category,
            limit=limit,
            include_unobtainable=include_unobtainable,
        )
        payload: dict[str, Any] = {
            "query": query,
            "category": category,
            "count": len(records),
            "results": [r.model_dump(mode="json") for r in records],
        }
        if not include_unobtainable:
            filtered = svc.find_filtered_unobtainable_gems(query, category=category)
            if filtered:
                names = ", ".join(item["name"] for item in filtered[:5])
                payload["filtered_unobtainable"] = filtered
                payload["warning"] = (
                    f"[1.0已移除/不可获取] Filtered {len(filtered)} unobtainable gem(s): "
                    f"{names} (pass --include-unobtainable to include historical entries)."
                )
        return payload

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"PoE2 Knowledge Search: {query!r} ({data['count']} hits)")
        table.add_column("Kind", style="cyan")
        table.add_column("Title", style="bold")
        table.add_column("Summary")
        for row in data["results"]:
            table.add_row(str(row["kind"]), str(row["title"]), str(row["summary"])[:120])
        console.print(table)
        if data.get("warning"):
            console.print(f"[yellow]{data['warning']}[/yellow]")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("tree")
def wiki_tree_cmd(
    query: Annotated[
        str,
        typer.Argument(
            help="Passive node name, stat text, or numeric node ID across all 5,073 nodes."
        ),
    ],
    node_type: Annotated[
        str | None,
        typer.Option(
            "--type",
            "-t",
            help="Optional node type filter (keystone, notable, small/passive, ascendancy, jewel).",
        ),
    ] = None,
    ascendancy: Annotated[
        str | None,
        typer.Option(
            "--ascendancy",
            "-a",
            help="Optional ascendancy or unlock filter (e.g. Oracle, Blood Mage, Assassin).",
        ),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max matching nodes to return.")] = 20,
    json_output: JsonOpt = False,
) -> None:
    """Search all offline PoE2 1.0 passive tree nodes (including small and Oracle unlock nodes)."""

    def _compute() -> dict[str, Any]:
        return (
            get_knowledge_service()
            .search_passive_tree(
                query,
                node_type=node_type,
                ascendancy=ascendancy,
                limit=limit,
            )
            .model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]PoE2 {data.get('patch')} Passive Tree Search:[/bold cyan] "
            f"{data.get('query')!r} ({data.get('count', 0)}/{data.get('matched_count', 0)} matched "
            f"across {data.get('total_nodes_scanned', 0):,} nodes)"
        )
        if not data.get("hits"):
            console.print("  No matching passive tree nodes.")
            return
        for hit in data["hits"]:
            console.print(
                f"\n[bold]{hit['badge']}[/bold] {hit['name']} [dim](#{hit['node_id']})[/dim]"
            )
            for stat in hit.get("stats") or []:
                console.print(f"  • {stat}")
            if hit.get("unlock_constraint"):
                console.print(f"  [yellow]Unlock:[/yellow] {hit['unlock_constraint']}")
            if hit.get("recipe"):
                console.print(f"  [dim]Anoint: {', '.join(hit['recipe'])}[/dim]")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("patches")
def wiki_patches_cmd(
    query: Annotated[str, typer.Argument(help="Entity name or patch version.")] = "",
    since: Annotated[str | None, typer.Option("--since", help="From YYYY-MM-DD inclusive.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """List official GGG patches and hotfixes or search for an entity's changes."""
    from poe2brain.knowledge.patch_feed import execute_patch_feed

    def _render(data: dict[str, Any]) -> None:
        if not data["results"]:
            typer.echo("No matching patch notes.")
        for row in data["results"]:
            typer.echo(f"{row['date'] or '—'}  {row['title']}  {row['url']}")
            for line in row["changes"]:
                typer.echo(f"  • {line}")

    _run_cli(json_output, lambda: execute_patch_feed(query, since=since), _render)


@wiki_app.command("mechanic")
def wiki_mechanic_cmd(
    topic: Annotated[
        str | None,
        typer.Argument(
            help="Mechanic topic or abbreviation (omit when using --verify to check all cards)."
        ),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max facts/keywords to return.")] = 4,
    compact: Annotated[
        bool,
        typer.Option("--compact", help="Omit verbose keyword popups and duplicate trap warnings."),
    ] = False,
    verify: Annotated[
        bool,
        typer.Option(
            "--verify",
            help="Verify PoE2 mechanics cards against live SQLite gamedata & PoB2 tables.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Explain a PoE2 mechanic or --verify cards against live SQLite & PoB2 engine tables."""
    if not verify and (topic is None or not topic.strip()):
        raise typer.BadParameter("Provide a mechanic topic or pass --verify.")

    def _compute() -> dict[str, Any]:
        return execute_explain_mechanic(
            topic or "",
            limit=limit,
            compact=compact,
            verify=verify,
        )

    def _render(data: dict[str, Any]) -> None:
        if verify:
            pob_str = "SQLite + PoB2 Lua" if data.get("pob2_available") else "SQLite only"
            console.print(
                f"[bold cyan]PoE2 {data.get('patch')} Mechanics Verification[/bold cyan] "
                f"({pob_str} | {data.get('elapsed_ms', 0):.1f} ms)"
            )
            console.print(
                f"  Checked: [bold]{data.get('checked_cards', 0)}[/bold] | "
                f"[green]Verified: {data.get('verified_count', 0)}[/green] | "
                f"[dim]Static-only: {data.get('static_only_count', 0)}[/dim] | "
                f"[red]Conflicts: {data.get('conflict_count', 0)}[/red]"
            )
            for c in data.get("conflicts") or []:
                details = "; ".join(c["conflict_details"])
                console.print(f"  [red]CONFLICT[/red] {c['slug']}: {details}")
            for f in data.get("facts") or []:
                console.print(f"\n[bold]{f['title']}[/bold] ({f['slug']})")
                console.print(f"  [green]PoE2 Rule     :[/green] {f['poe2_live_rule']}")
            return
        entity = data.get("entity")
        label = entity["name"] if "names_locale" in data and entity else topic
        console.print(f"[bold cyan]PoE2 Mechanic:[/bold cyan] {label}")
        for f in data.get("facts", []):
            console.print(f"\n[bold]{f['title']}[/bold] ({f['slug']})")
            console.print(f"  [red]PoE1/0.1 Trap :[/red] {f['poe1_trap']}")
            console.print(f"  [green]PoE2 Rule     :[/green] {f['poe2_live_rule']}")
            if f.get("formula_expr"):
                console.print(f"  [cyan]Formula       :[/cyan] {f['formula_expr']}")
        for kw in data.get("keywords", [])[:3]:
            console.print(f"\n[dim][Keyword] {kw['term']}: {kw['definition']}[/dim]")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("companion")
def wiki_companion_cmd(
    query: Annotated[
        str | None,
        typer.Argument(help="Optional companion/spectre name, spawn area, tag, or skill filter."),
    ] = None,
    tameable: Annotated[
        bool,
        typer.Option(
            "--tameable",
            help="Filter strictly to Tame Beast eligible Beast-category companions.",
        ),
    ] = False,
    category: Annotated[
        str | None,
        typer.Option(
            "--category",
            "-c",
            help="Optional monster category filter (Beast, Humanoid, Undead, Demon, Construct).",
        ),
    ] = None,
    max_spirit: Annotated[
        int | None,
        typer.Option("--max-spirit", help="Max flat Bind Spectre Spirit reservation."),
    ] = None,
    max_spirit_pct: Annotated[
        float | None,
        typer.Option("--max-spirit-pct", help="Max Tame Beast % Spirit reservation."),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max companions to return.")] = 15,
    json_output: JsonOpt = False,
) -> None:
    """Search PoE2 Bind Spectre & Tame Beast companions with Spirit costs and spawn zones."""

    def _compute() -> dict[str, Any]:
        return execute_inspect_companion(
            query=query,
            tameable=tameable,
            category=category,
            max_spirit=max_spirit,
            max_spirit_pct=max_spirit_pct,
            limit=limit,
        )

    def _render(data: dict[str, Any]) -> None:
        scope = "Tameable Beasts" if data.get("tameable_only") else "Spectres & Companions"
        table = Table(
            title=(
                f"PoE2 {data.get('patch')} {scope} "
                f"({data.get('count', 0)}/{data.get('matched_count', 0)} matched, "
                f"catalog={data.get('total_catalog', 0)}, "
                f"beasts={data.get('total_tameable_beasts', 0)})"
            )
        )
        table.add_column("Name", style="bold cyan")
        table.add_column("Category")
        table.add_column("Tameable", justify="center")
        table.add_column("Spec Sp", justify="right")
        table.add_column("Comp %", justify="right")
        table.add_column("Life/Dmg", justify="right")
        table.add_column("Spawns")
        for c in data.get("companions") or []:
            spawns = ", ".join((c.get("spawn_locations") or [])[:2]) or "—"
            table.add_row(
                str(c["name"]),
                str(c["monster_category"]),
                "Yes" if c.get("is_tameable_beast") else "No",
                str(c["spectre_spirit"]) if c.get("spectre_spirit") is not None else "—",
                f"{c['companion_spirit_pct']:.1f}%"
                if c.get("companion_spirit_pct") is not None
                else "—",
                f"{c['life_mult']:.2f}x / {c['damage_mult']:.2f}x",
                spawns[:48],
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("gem")
def wiki_gem_cmd(
    name: Annotated[
        str, typer.Argument(help="Active, Spirit, Meta, Support, or Lineage Support gem name.")
    ],
    level: Annotated[
        str | None,
        typer.Option(
            "--level",
            "-l",
            help=(
                "Optional comma-separated gem levels to inspect (default: 1,10,18,20,21 + unlock)."
            ),
        ),
    ] = None,
    quality: Annotated[
        int,
        typer.Option(
            "--quality",
            "-q",
            help="Gem quality % for computed quality bonus (default 20).",
        ),
    ] = 20,
    include_unobtainable: Annotated[
        bool,
        typer.Option(
            "--include-unobtainable",
            help="Return full historical details for 1.0-removed / unobtainable gems.",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 gem, unlock reqs, per-level scaling, quality, and support variants."""

    def _compute() -> dict[str, Any]:
        parsed_levels: list[int] | None = None
        if level and level.strip():
            parsed_levels = []
            for tok in level.replace(" ", ",").split(","):
                tok = tok.strip()
                if not tok:
                    continue
                try:
                    parsed_levels.append(int(tok))
                except ValueError as exc:
                    raise typer.BadParameter(
                        f"Invalid --level entry {tok!r}; expected integers like '18,20,21'."
                    ) from exc
        return (
            get_knowledge_service()
            .inspect_gem(
                name,
                levels=parsed_levels,
                quality=quality,
                include_unobtainable=include_unobtainable,
            )
            .model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        limit_str = (
            f"max {data['max_copies_per_char']}/char"
            if data.get("max_copies_per_char")
            else "unlimited across skills"
        )
        tier_str = (
            f"Support Tier {data['support_tier']}"
            if data.get("support_tier")
            else (f"Uncut Tier {data['uncut_gem_tier']}" if data.get("uncut_gem_tier") else "—")
        )
        console.print(
            f"[bold cyan]{data['name']}[/bold cyan] [{data['gem_kind']}] ({tier_str}, {limit_str})"
        )
        req_bits: list[str] = []
        if data.get("required_level"):
            req_bits.append(f"Lv {data['required_level']}")
        for attr_k, lbl in (("req_str", "Str"), ("req_dex", "Dex"), ("req_int", "Int")):
            if data.get(attr_k):
                req_bits.append(f"{data[attr_k]} {lbl}")
        if req_bits:
            console.print(f"  Requires   : {', '.join(req_bits)}")
        if data.get("spirit_cost"):
            console.print(f"  Spirit Cost: {data['spirit_cost']}")
        if data.get("tags"):
            console.print(f"  Tags       : {', '.join(data['tags'])}")
        for q20 in data.get("quality_20_effects", []):
            console.print(f"  [green]+{quality}% Quality[/green]: {q20}")
        scaling = data.get("level_scaling") or []
        if scaling:
            tbl = Table(title=f"{data['name']} Per-Level Scaling")
            tbl.add_column("Gem Lv", justify="right", style="cyan")
            tbl.add_column("Req Lv", justify="right")
            tbl.add_column("S/D/I", justify="right")
            tbl.add_column("Mana", justify="right")
            tbl.add_column("Scaling / Damage")
            for snap in scaling:
                sdi = f"{snap.get('req_str', 0)}/{snap.get('req_dex', 0)}/{snap.get('req_int', 0)}"
                parts: list[str] = []
                if snap.get("damage_min") is not None and snap.get("damage_max") is not None:
                    dtype = snap.get("damage_type") or ""
                    parts.append(f"{snap['damage_min']}-{snap['damage_max']} {dtype}".strip())
                if snap.get("attack_damage_pct") is not None:
                    parts.append(f"{snap['attack_damage_pct']:.1f}% Attack Dmg")
                if snap.get("crit_chance") is not None:
                    parts.append(f"{snap['crit_chance']}% Crit")
                tbl.add_row(
                    str(snap["gem_level"]),
                    str(snap["required_level"]) if snap.get("required_level") else "—",
                    sdi,
                    str(snap["mana_cost"]) if snap.get("mana_cost") is not None else "—",
                    " · ".join(parts) or "—",
                )
            console.print(tbl)
        for ln in data.get("stat_lines", [])[:6]:
            console.print(f"  • {ln}")
        if data.get("warning"):
            console.print(f"  [yellow]Warning:[/yellow] {data['warning']}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("supports")
def wiki_supports_cmd(
    ctx: typer.Context,
    skill: Annotated[
        str | None,
        typer.Argument(
            help="Active/Spirit/Meta skill name (EN or ZH alias) to match supports offline.",
        ),
    ] = None,
    by_support: Annotated[
        str | None,
        typer.Option(
            "--by",
            "-b",
            help="Reverse lookup: list all PoE2 skills & sub-skills compatible with this support.",
        ),
    ] = None,
    part: Annotated[
        int | None,
        typer.Option("--part", help="1-based skill/sub-skill part index that must be supported."),
    ] = None,
    only_part: Annotated[
        int | None,
        typer.Option(
            "--only-part",
            help="1-based part index that must be the ONLY matched part on multi-part skills.",
        ),
    ] = None,
    exclude_part: Annotated[
        int | None,
        typer.Option("--exclude-part", help="1-based part index that must NOT be matched."),
    ] = None,
    with_support: Annotated[
        list[str] | None,
        typer.Option(
            "--with-support",
            help="Already-linked support(s) whose addSkillTypes expand effective skill types.",
        ),
    ] = None,
    tier: Annotated[
        int | None,
        typer.Option("--tier", help="Exact Uncut Support Gem Tier (1-5)."),
    ] = None,
    max_tier: Annotated[
        int | None,
        typer.Option("--max-tier", help="Maximum Uncut Support Gem Tier (1-5)."),
    ] = None,
    include_lineage: Annotated[
        bool,
        typer.Option("--lineage/--no-lineage", help="Include PoE2 Lineage Support Gems."),
    ] = True,
    include_unobtainable: Annotated[
        bool,
        typer.Option(
            "--include-unobtainable",
            help="Include 1.0-removed / unobtainable historical gems.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option("--limit", "-n", help="Optional max matching rows to return."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Offline PoE2 RPN sub-skill exact support compatibility matcher and --by reverse lookup."""
    if by_support is not None and not by_support.strip():
        raise typer.BadParameter("--by requires a non-empty support gem name.")
    if skill is not None and not skill.strip():
        raise typer.BadParameter("SKILL cannot be blank.")
    has_skill = bool(skill and skill.strip())
    has_by = bool(by_support and by_support.strip())
    if has_skill and has_by:
        raise typer.BadParameter("Pass either a SKILL argument or --by SUPPORT, not both.")
    if not has_skill and not has_by:
        raise typer.BadParameter("Provide a SKILL name or --by <support> for reverse lookup.")
    if has_by:
        forward_only_flags = (
            ("part", "--part"),
            ("only_part", "--only-part"),
            ("exclude_part", "--exclude-part"),
            ("with_support", "--with-support"),
            ("tier", "--tier"),
            ("max_tier", "--max-tier"),
            ("include_lineage", "--lineage/--no-lineage"),
        )
        conflicts = [
            flag
            for param_name, flag in forward_only_flags
            if getattr(ctx.get_parameter_source(param_name), "name", None) == "COMMANDLINE"
        ]
        if conflicts:
            raise typer.BadParameter(
                f"Cannot combine --by reverse mode with forward-only flag(s): "
                f"{', '.join(conflicts)}."
            )

    def _compute() -> dict[str, Any]:
        svc = get_knowledge_service()
        if has_by:
            return (
                svc.match_skills_for_support(
                    by_support or "",
                    include_unobtainable=include_unobtainable,
                    limit=limit,
                ).model_dump(mode="json")
            )
        parsed_with: list[str] = []
        for item in with_support or ():
            for tok in item.split(","):
                if tok.strip():
                    parsed_with.append(tok.strip())
        return (
            svc.match_supports_for_skill(
                skill or "",
                part=part,
                only_part=only_part,
                exclude_part=exclude_part,
                with_supports=parsed_with or None,
                tier=tier,
                max_tier=max_tier,
                include_lineage=include_lineage,
                include_unobtainable=include_unobtainable,
                limit=limit,
            ).model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        if has_by:
            tier_lbl = (
                "Lineage"
                if data.get("is_lineage")
                else (
                    "Kalguuran"
                    if data.get("is_kalguuran")
                    else (
                        f"Tier {data['support_tier']}"
                        if data.get("support_tier")
                        else "Support"
                    )
                )
            )
            console.print(
                f"[bold cyan]{data['support_name']}[/bold cyan] [{tier_lbl}] — "
                f"{data.get('count', 0)}/{data.get('total_compatible', 0)} compatible skills "
                f"(PoE2 {data.get('patch')} offline RPN)"
            )
            if data.get("require_expression"):
                console.print(f"  Requires : {data['require_expression']}")
            if data.get("exclude_expression"):
                console.print(f"  Excludes : {data['exclude_expression']}")
            if data.get("add_skill_types"):
                console.print(f"  Adds     : {', '.join(data['add_skill_types'])}")
            if data.get("warning"):
                console.print(f"  [yellow]Warning:[/yellow] {data['warning']}")
            skills = data.get("skills") or []
            if not skills:
                console.print("  No compatible skills found.")
                return
            tbl = Table(title=f"Skills compatible with {data['support_name']}")
            tbl.add_column("Skill", style="bold cyan")
            tbl.add_column("Matched Parts")
            tbl.add_column("Status")
            for row in skills:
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

        console.print(
            f"[bold cyan]{data['skill_name']}[/bold cyan] — "
            f"{data.get('count', 0)}/{data.get('total_compatible', 0)} compatible supports "
            f"(PoE2 {data.get('patch')} offline RPN)"
        )
        for p in data.get("parts") or []:
            types_str = ", ".join(p.get("skill_types") or []) or "none"
            console.print(f"  Part #{p['part_index']} [bold]{p['name']}[/bold]: {types_str}")
        if data.get("warning"):
            console.print(f"  [yellow]Warning:[/yellow] {data['warning']}")
        supports = data.get("supports") or []
        show_status = bool(data.get("include_unobtainable")) or any(
            not row.get("obtainable", True) for row in supports
        )
        tbl = Table(title=f"Compatible Supports for {data['skill_name']}")
        tbl.add_column("Support Gem", style="bold cyan")
        tbl.add_column("Tier", justify="right")
        tbl.add_column("Parts")
        tbl.add_column("Family")
        if show_status:
            tbl.add_column("Status")
        for row in supports:
            t_lbl = (
                "Lineage"
                if row.get("is_lineage")
                else (
                    "Kalguur"
                    if row.get("is_kalguuran")
                    else (f"T{row['support_tier']}" if row.get("support_tier") else "—")
                )
            )
            p_lbl = ", ".join(f"#{i}" for i in (row.get("matched_parts") or []))
            fam_lbl = ", ".join(row.get("gem_families") or []) or "—"
            if show_status:
                status_lbl = "live" if row.get("obtainable", True) else "unobtainable"
                tbl.add_row(str(row["name"]), t_lbl, p_lbl, fam_lbl, status_lbl)
            else:
                tbl.add_row(str(row["name"]), t_lbl, p_lbl, fam_lbl)
        console.print(tbl)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("base")
def wiki_base_cmd(
    name: Annotated[str, typer.Argument(help="PoE2 base item name or class slug.")],
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level for T1 affix pool check.")] = 82,
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 base item, implicits, T1 affixes at ilvl, and PoE1/'Expert' trap warnings."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_base_item(name, ilvl=ilvl).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        status = "LIVE PoE2" if data.get("is_live_poe2") else "TRAP / INACTIVE"
        slug_val = data.get("poe2db_slug")
        console.print(
            f"[bold cyan]{data['name']}[/bold cyan] "
            f"({data['item_class']} | slug={slug_val} | {status})"
        )
        if data.get("warning"):
            console.print(f"  [yellow]Trap Warning:[/yellow] {data['warning']}")
        if data.get("suggested_bases"):
            console.print(
                f"  [green]Suggested PoE2 Bases:[/green] {', '.join(data['suggested_bases'][:6])}"
            )
        for imp in data.get("implicits", []):
            console.print(f"  Implicit: {imp}")
        for side_key, label in (
            ("top_prefixes", "Top T1 Prefixes"),
            ("top_suffixes", "Top T1 Suffixes"),
        ):
            entries = data.get(side_key) or []
            if entries:
                console.print(f"  [bold]{label} @ ilvl {ilvl}:[/bold]")
                for m in entries[:5]:
                    console.print(
                        f"    [T{m['display_tier']}] (ilvl {m['required_level']}, "
                        f"w={m['weight']}) {m['stat_text']}"
                    )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("unique")
def wiki_unique_cmd(
    name: Annotated[str, typer.Argument(help="PoE2 Unique item name.")],
    json_output: JsonOpt = False,
) -> None:
    """Inspect a PoE2 Unique item's base type, drop source, chanceability, and modifiers."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_unique(name).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold magenta]{data['name']}[/bold magenta] — {data['base_type']} "
            f"(chanceable={data.get('is_chanceable')})"
        )
        if data.get("drop_source"):
            console.print(f"  [cyan]Source:[/cyan] {data['drop_source']}")
        for imp in data.get("implicits", []):
            console.print(f"  [dim]{imp}[/dim]")
        for exp in data.get("explicits", []):
            console.print(f"  • {exp}")
        for row in data.get("affinities", ()):
            console.print(f"  {row['name_en']} ({row['required_count']} × {row['tag']})")
            console.print(row["effect_text"], markup=False)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("boss")
def wiki_boss_cmd(
    name: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional pinnacle boss name/mechanic (Arbiter of Ash, Xesht, King in the Mists, "
                "Olroth, Zarokh, Trialmaster, Kosis, Atziri). Omit to list all."
            )
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Show complete PoE2 pinnacle boss unique drop tables, encounters, and entry keys."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_boss(name).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        for boss in data.get("bosses", []):
            table = Table(
                title=(
                    f"{boss['name']} — {boss['encounter']} "
                    f"({boss['mechanic']} · {boss['drop_count']} drops)"
                )
            )
            table.add_column("Unique", style="bold magenta")
            table.add_column("Base Type", style="cyan")
            table.add_column("Slot")
            table.add_column("Notes / Key Mod")
            for item in boss.get("drops", []):
                note = item.get("special_condition") or (
                    item["key_mods"][0] if item.get("key_mods") else ""
                )
                table.add_row(
                    str(item["name"]),
                    str(item["base_type"]),
                    str(item["slot_category"]),
                    str(note)[:72],
                )
            console.print(table)
            console.print(f"  [dim]Entry: {boss['entry_item']}[/dim]")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("anoint")
def wiki_anoint_cmd(
    query: Annotated[
        str | None,
        typer.Argument(
            help="Passive Notable name (forward) OR 3 comma-separated emotions (reverse)."
        ),
    ] = None,
    emotions: Annotated[
        str | None,
        typer.Option(
            "--emotions",
            "-e",
            help=(
                "Order-sensitive reverse lookup: 3 Liquid/Distilled Emotions "
                "(e.g. 'Paranoia,Paranoia,Envy')."
            ),
        ),
    ] = None,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Skip live market price fetch for Liquid Emotions."),
    ] = False,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name for pricing.")] = (
        DEFAULT_LEAGUE
    ),
    json_output: JsonOpt = False,
) -> None:
    """Forward (Notable -> 3 Liquid Emotions + cost) & order-sensitive Reverse Instill lookup."""
    if not query and not emotions:
        raise typer.BadParameter("Provide a Notable name or --emotions 'E1,E2,E3'.")

    def _compute() -> dict[str, Any]:
        return (
            get_knowledge_service()
            .inspect_anoint(
                query,
                emotions=emotions,
                offline_prices=offline_prices,
                league=league,
            )
            .model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(f"[bold cyan]PoE2 Instill (Anoint) — {data['mode'].title()}[/bold cyan]")
        for m in data.get("matches", []):
            cost_s = (
                f" (~{m['total_cost_exalted']:.1f} Ex)"
                if m.get("total_cost_exalted") is not None
                else ""
            )
            console.print(
                f"  [bold green]{m['notable_name']}[/bold green]{cost_s}: "
                f"{' + '.join(m.get('emotions_liquid', []))}"
            )
            for st in m.get("stats", []):
                console.print(f"    • {st}")
        if data.get("other_permutations"):
            console.print("  [dim]Other order-sensitive permutations of these 3 emotions:[/dim]")
            for alt in data["other_permutations"]:
                console.print(
                    f"    • {' + '.join(alt.get('emotions_short', []))} -> "
                    f"[bold]{alt['notable_name']}[/bold]"
                )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("catalysts")
def wiki_catalysts_cmd(
    query: Annotated[
        str | None,
        typer.Argument(help="Optional catalyst name, mod tag (chaos, life, attack), or slot."),
    ] = None,
    target: Annotated[
        str,
        typer.Option("--target", "-t", help="Filter target slot: all, jewellery, or jewel."),
    ] = "all",
    json_output: JsonOpt = False,
) -> None:
    """List all PoE2 Breach Catalysts with boosted mod tags, 20% quality cap, and usage rules."""

    def _compute() -> dict[str, Any]:
        return (
            get_knowledge_service().inspect_catalysts(query, target=target).model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=(
                f"PoE2 {data['patch']} Breach Catalysts "
                f"({data['count']}/{data['total_catalysts']}, cap={data['quality_cap_pct']}%)"
            )
        )
        table.add_column("Catalyst", style="bold cyan")
        table.add_column("Target")
        table.add_column("Mod Tags Boosted", style="green")
        for c in data.get("catalysts", []):
            table.add_row(
                str(c["name"]),
                str(c["target_slot"]),
                ", ".join(c.get("mod_tags") or []),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("quests")
def wiki_quests_cmd(
    act: Annotated[
        int | None,
        typer.Option("--act", "-a", help="Optional Act filter (1-6)."),
    ] = None,
    kind: Annotated[
        str,
        typer.Option("--kind", "-k", help="Filter kind: all, spirit, resist, skill, or choice."),
    ] = "all",
    lang: Annotated[str | None, typer.Option("--lang", help="en, zh-CN or zh-TW")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Show the complete PoE2 permanent campaign quest reward checklist."""

    def _compute() -> dict[str, Any]:
        return (
            get_knowledge_service()
            .inspect_quests(act=act, kind=kind, lang=lang)
            .model_dump(mode="json")
        )

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=(
                f"PoE2 {data['patch']} Permanent Campaign Rewards "
                f"({data['count']}/{data['total_catalog_quests']} · "
                f"+{data['total_spirit_bonus']} Spirit · "
                f"+{data['total_weapon_set_skill_points']} Passive Pts)"
            )
        )
        table.add_column("Act", style="cyan")
        table.add_column("Area (Lv)")
        table.add_column("Source", style="bold")
        table.add_column("Kind")
        table.add_column("Reward")
        for q in data.get("quests", []):
            table.add_row(
                str(q["act_label"]),
                f"{q['area']} ({q['area_level']})",
                str(q["source"]),
                str(q["reward_kind"]),
                str(q["stat_text"])[:76],
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("milestones")
def wiki_milestones_cmd(
    stage: Annotated[
        str,
        typer.Option(
            "--stage",
            "-s",
            help="Progression stage: all, campaign, early-maps, t15, or pinnacle.",
        ),
    ] = "all",
    json_output: JsonOpt = False,
) -> None:
    """Show deterministic PoE2 Campaign -> Early Maps (T1-T5) -> T15 -> Pinnacle checkpoints."""

    def _compute() -> dict[str, Any]:
        return get_knowledge_service().inspect_milestones(stage=stage).model_dump(mode="json")

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"PoE2 {data['patch']} Progression Milestones ({data['stage_filter']})")
        table.add_column("Stage", style="bold cyan")
        table.add_column("Ele / Chaos Res")
        table.add_column("Life / ES")
        table.add_column("Phys / Ele Max Hit")
        table.add_column("Spirit / DPS")
        for cp in data.get("checkpoints", []):
            table.add_row(
                str(cp["sub_stage"]),
                f"{cp['elemental_res_target']}\nChaos: {cp['chaos_res_target']}",
                f"{cp['life_target']}\n{cp['es_target']}",
                f"Phys: {cp['phys_max_hit_target']}\nEle: {cp['ele_max_hit_target']}",
                f"Sp: {cp['spirit_target']}\nDPS: {cp['single_target_dps_target']}",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("augment")
def wiki_augment_cmd(
    query: Annotated[
        str, typer.Argument(help="Rune, Soul Core, Azmeri Idol, or Shaman Bonded query.")
    ],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max results to return.")] = 8,
    json_output: JsonOpt = False,
) -> None:
    """Inspect Runes, Soul Cores, Idols, Shaman Bonded effects, and Verisium/Remnant recipes."""

    def _compute() -> dict[str, Any]:
        svc = get_knowledge_service()
        augments = svc.inspect_augment(query, limit=limit)
        recipes = svc.search_runeforge(query, limit=limit)
        return {
            "query": query,
            "augments": [a.model_dump(mode="json") for a in augments],
            "runeforge_recipes": [r.model_dump(mode="json") for r in recipes],
        }

    def _render(data: dict[str, Any]) -> None:
        for aug in data.get("augments", []):
            overw = aug.get("can_overwrite_in_socket")
            console.print(f"[bold cyan]{aug['name']}[/bold cyan] (overwritable={overw})")
            for k, v in (aug.get("slot_effects") or {}).items():
                console.print(f"  [{k}] {', '.join(v) if isinstance(v, list) else v}")
            for k, v in (aug.get("shaman_bonded_effects") or {}).items():
                console.print(f"  [Bonded {k}] {', '.join(v) if isinstance(v, list) else v}")
        for rec in data.get("runeforge_recipes", [])[:5]:
            console.print(f"[green][Runeforge][/green] {rec['output_item']} ({rec['category']})")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("runeforge")
def wiki_runeforge_cmd(
    query: Annotated[str, typer.Argument(help="Verisium Anvil or Kalguuran Remnant recipe query.")],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max recipes to return.")] = 12,
    json_output: JsonOpt = False,
) -> None:
    """Search PoE2 Verisium Anvil base transforms and Kalguuran Remnant rune recipes."""

    def _compute() -> dict[str, Any]:
        recipes = get_knowledge_service().search_runeforge(query, limit=limit)
        return {
            "query": query,
            "count": len(recipes),
            "recipes": [r.model_dump(mode="json") for r in recipes],
        }

    def _render(data: dict[str, Any]) -> None:
        for rec in data.get("recipes", []):
            console.print(
                f"[bold cyan]{rec['output_item']}[/bold cyan] "
                f"({rec['category']}): {rec.get('inputs')}"
            )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("ascendancy")
def wiki_ascendancy_cmd(
    name_or_class: Annotated[
        str | None,
        typer.Argument(
            help="Ascendancy or base class name (omit to list all playable PoE2 Ascendancies)."
        ),
    ] = None,
    class_filter: Annotated[
        str | None,
        typer.Option("--class", "-c", help="Optional base class filter when listing Ascendancies."),
    ] = None,
    blind: Annotated[
        bool,
        typer.Option(
            "--blind",
            help="Day-0 blinded mode: strip curated post-launch summaries and meta archetypes.",
        ),
    ] = False,
    diff_from: Annotated[
        str | None,
        typer.Option(
            "--diff-from",
            help="Previous TreeData version (e.g. '0_5') for exact notable patch diffs.",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """List playable PoE2 Ascendancies or inspect notables, prereqs, choices, and diffs."""

    def _compute() -> dict[str, Any]:
        return execute_inspect_ascendancy(
            name_or_class=name_or_class,
            class_filter=class_filter,
            blind=blind,
            diff_from=diff_from,
        )

    def _render(data: dict[str, Any]) -> None:
        if data.get("mode") == "list":
            table = Table(title=f"PoE2 {data.get('patch')} Ascendancies ({data['count']})")
            table.add_column("Class", style="cyan")
            table.add_column("Ascendancy", style="bold")
            table.add_column("Summary")
            for asc in data.get("ascendancies", []):
                summary_txt = str(asc.get("archetype_summary") or asc.get("summary") or "")
                table.add_row(
                    str(asc.get("class_name")),
                    str(asc.get("name")),
                    summary_txt[:96],
                )
            console.print(table)
            return

        for asc in data.get("ascendancies", []):
            console.print(
                f"[bold cyan]{asc['name']}[/bold cyan] ({asc['class_name']}) — "
                f"{len(asc.get('notables', []))} notables"
            )
            summary_txt = asc.get("archetype_summary") or asc.get("summary")
            if summary_txt:
                console.print(f"  [dim]{summary_txt}[/dim]")
            for nt in asc.get("notables", []):
                stats_str = "; ".join(nt.get("stats") or [])
                console.print(f"  • [bold]{nt['name']}[/bold]: {stats_str}")
                for opt in nt.get("choice_options") or []:
                    opt_stats = "; ".join(opt.get("stats") or [])
                    console.print(f"      ↳ [cyan]{opt['name']}[/cyan]: {opt_stats}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("meta")
def wiki_meta_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    top_n: Annotated[
        int, typer.Option("--top-n", help="Top ladder characters to inspect when available.")
    ] = 200,
    no_economy: Annotated[
        bool, typer.Option("--no-economy", help="Skip live chase item demand signal enrichment.")
    ] = False,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Bypass 30-minute ladder telemetry cache.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Show live PoE2 SC/HC/SSF/HCSSF ladder shares, Ascendancy tier rankings, and chase demand."""

    def _compute() -> dict[str, Any]:
        return execute_meta_ladder(
            league=league,
            top_n=top_n,
            include_economy_signals=not no_economy,
            force_refresh=refresh,
        )

    def _render(data: dict[str, Any]) -> None:
        div_s = f" | 1 Div = {data['divine_exalted']:.1f} Ex" if data.get("divine_exalted") else ""
        table = Table(title=f"PoE2 {data['patch']} Ladder Meta — {data['league']}{div_s}")
        table.add_column("#", justify="right", style="dim")
        table.add_column("Tier", style="bold yellow")
        table.add_column("Ascendancy", style="bold cyan")
        table.add_column("Class")
        table.add_column("SC %", justify="right")
        table.add_column("HC %", justify="right")
        table.add_column("SSF %", justify="right")
        table.add_column("Score", justify="right")
        for row in data.get("ascendancy_rankings", [])[:15]:
            table.add_row(
                str(row["rank"]),
                str(row["tier"]),
                str(row["ascendancy_name"]),
                str(row["class_name"]),
                f"{row['sc_share_pct']:.2f}%",
                f"{row['hc_share_pct']:.2f}%",
                f"{row['ssf_share_pct']:.2f}%",
                f"{row['composite_score']:.1f}",
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@wiki_app.command("regex")
def wiki_regex_cmd(
    domain: Annotated[
        RegexDomain,
        typer.Option(
            "--domain",
            "-d",
            help=(
                "Target domain: auto, item, vendor, waystone, tablet, relic, expedition, "
                "jewel, flask, charm, gem, or stash."
            ),
        ),
    ] = "auto",
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            "-p",
            help=(
                "Curated preset across any domain (e.g. boots_ms_30, exceptional_quality, "
                "campaign_caster, salvage_sockets, t15_juiced, expedition_verisium, "
                "sekhema_starter, jewel_crit, gem_20_20). Use --list-presets to inspect all."
            ),
        ),
    ] = None,
    list_presets: Annotated[
        bool,
        typer.Option("--list-presets", help="List available curated regex presets and exit."),
    ] = False,
    must: Annotated[
        list[str] | None,
        typer.Option(
            "--must",
            help=(
                "AND clauses (CSV/repeatable). Supports mod names, EN/ZH shorthands, "
                "numeric thresholds ('movement speed >= 30', '+4 spell skills'), "
                "mod tiers ('t1-t2 chaos resistance'), header checks, or raw 're:...'."
            ),
        ),
    ] = None,
    any_match: Annotated[
        list[str] | None,
        typer.Option(
            "--any",
            help="OR clauses (CSV/repeatable — at least one must match).",
        ),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            help='NOT clauses (CSV/repeatable — compiled into PoE2 `!"..."` exclusion).',
        ),
    ] = None,
    item_class: Annotated[
        list[str] | None,
        typer.Option("--item-class", help="Filter Item Class (e.g. Boots, Rings, Wands, Jewels)."),
    ] = None,
    base_name: Annotated[
        list[str] | None,
        typer.Option("--base", help="Filter base item / tablet / relic / jewel name."),
    ] = None,
    rarity: Annotated[
        list[str] | None,
        typer.Option("--rarity", help="Filter Rarity (normal, magic, rare, unique)."),
    ] = None,
    min_ilvl: Annotated[int | None, typer.Option("--min-ilvl", help="Minimum Item Level.")] = None,
    max_ilvl: Annotated[int | None, typer.Option("--max-ilvl", help="Maximum Item Level.")] = None,
    min_req_level: Annotated[
        int | None, typer.Option("--min-req-level", help="Minimum required character level.")
    ] = None,
    max_req_level: Annotated[
        int | None, typer.Option("--max-req-level", help="Maximum required character level.")
    ] = None,
    min_quality: Annotated[
        int | None, typer.Option("--min-quality", help="Minimum Quality % (e.g. 20 or 21).")
    ] = None,
    max_quality: Annotated[
        int | None, typer.Option("--max-quality", help="Maximum Quality %.")
    ] = None,
    min_sockets: Annotated[
        int | None, typer.Option("--min-sockets", help="Minimum Rune/Gem sockets (e.g. 2 or 5).")
    ] = None,
    corrupted: Annotated[
        bool | None, typer.Option("--corrupted/--no-corrupted", help="Filter Corrupted state.")
    ] = None,
    unidentified: Annotated[
        bool | None,
        typer.Option("--unidentified/--no-unidentified", help="Filter Unidentified state."),
    ] = None,
    fractured: Annotated[
        bool | None, typer.Option("--fractured/--no-fractured", help="Filter Fractured state.")
    ] = None,
    desecrated: Annotated[
        bool | None, typer.Option("--desecrated/--no-desecrated", help="Filter Desecrated state.")
    ] = None,
    delirious: Annotated[
        bool | None, typer.Option("--delirious/--no-delirious", help="Filter Delirious Waystones.")
    ] = None,
    exceptional: Annotated[
        bool | None, typer.Option("--exceptional", help="Highlight Exceptional bases.")
    ] = None,
    min_tier: Annotated[
        int | None, typer.Option("--min-tier", help="Minimum Waystone Tier (1-16).")
    ] = None,
    max_tier: Annotated[
        int | None, typer.Option("--max-tier", help="Maximum Waystone Tier (1-16).")
    ] = None,
    min_revives: Annotated[
        int | None, typer.Option("--min-revives", help="Minimum Waystone Revives Available.")
    ] = None,
    max_revives: Annotated[
        int | None,
        typer.Option("--max-revives", help="Maximum Waystone Revives Available (0=6mod)."),
    ] = None,
    min_waystone_drop: Annotated[
        int | None, typer.Option("--min-waystone-drop", help="Minimum +Waystone Drop Chance %.")
    ] = None,
    min_pack_size: Annotated[
        int | None, typer.Option("--min-pack-size", help="Minimum +Pack Size %.")
    ] = None,
    min_item_rarity: Annotated[
        int | None, typer.Option("--min-item-rarity", help="Minimum +Item Rarity % on Waystones.")
    ] = None,
    min_monster_rarity: Annotated[
        int | None, typer.Option("--min-monster-rarity", help="Minimum +Monster Rarity %.")
    ] = None,
    min_monster_effectiveness: Annotated[
        int | None,
        typer.Option("--min-monster-effectiveness", help="Minimum +Monster Effectiveness %."),
    ] = None,
    min_delirious: Annotated[
        int | None, typer.Option("--min-delirious", help="Minimum % Delirious on Waystones.")
    ] = None,
    min_uses: Annotated[
        int | None, typer.Option("--min-uses", help="Minimum Precursor Tablet uses remaining.")
    ] = None,
    max_uses: Annotated[
        int | None, typer.Option("--max-uses", help="Maximum Precursor Tablet uses remaining.")
    ] = None,
    min_gem_level: Annotated[
        int | None, typer.Option("--min-gem-level", help="Minimum Skill/Uncut Gem Level.")
    ] = None,
    max_gem_level: Annotated[
        int | None, typer.Option("--max-gem-level", help="Maximum Skill/Uncut Gem Level.")
    ] = None,
    avoid_hazards: Annotated[
        bool,
        typer.Option(
            "--avoid-hazards",
            help="Opt-in: append Waystone brick hazard exclusions for build/archetypes.",
        ),
    ] = False,
    archetype: Annotated[
        list[str] | None,
        typer.Option(
            "--archetype",
            help="Opt-in Waystone hazard archetypes (es_ci, mana_heavy, leech, crit, evasion).",
        ),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option("--slot", help="Loaded PoB2 slot for vendor needs or Waystone hazards."),
    ] = None,
    from_build: Annotated[
        bool, typer.Option("--from-build", help="Rank vendor mods for the loaded build (50 chars).")
    ] = False,
    equip_slot: Annotated[
        str | None, typer.Option("--equip-slot", help="Limit build shopping to e.g. Boots.")
    ] = None,
    include_dangerous: Annotated[
        bool,
        typer.Option(
            "--include-dangerous", help="Opt-in: include dangerous non-brick map hazards."
        ),
    ] = False,
    test_item: Annotated[
        list[str] | None,
        typer.Option(
            "--test-item", help="Ctrl+C item tooltip(s) to verify against compiled regex."
        ),
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", help="Path to Ctrl+C item tooltip file to verify against regex."),
    ] = None,
    max_chars: Annotated[
        int,
        typer.Option(
            "--max-chars",
            help=(
                f"Maximum PoE2 search-bar length (default {POE2_STASH_REGEX_MAX_CHARS}; "
                "pass 50 for compact)."
            ),
        ),
    ] = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: Annotated[
        bool,
        typer.Option("--round-down-10", help="Round numeric lower bounds down to nearest 10."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Build verified PoE2 stash/vendor/item/map/tablet/relic/jewel/gem search regexes."""

    def _compute() -> dict[str, Any]:
        tests: list[str] = [t for t in (test_item or ()) if t.strip()]
        if file_path is not None:
            raw_file = _read_item_input(file_path=file_path, text=None, allow_empty=True)
            if raw_file:
                tests.append(raw_file)
        return execute_regex(
            domain=domain,
            preset=preset,
            must_match=must,
            any_match=any_match,
            exclude=exclude,
            item_class=item_class,
            base_name=base_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_req_level=min_req_level,
            max_req_level=max_req_level,
            min_quality=min_quality,
            max_quality=max_quality,
            min_sockets=min_sockets,
            corrupted=corrupted,
            unidentified=unidentified,
            fractured=fractured,
            desecrated=desecrated,
            delirious=delirious,
            exceptional=exceptional,
            min_tier=min_tier,
            max_tier=max_tier,
            min_revives=min_revives,
            max_revives=max_revives,
            min_waystone_drop=min_waystone_drop,
            min_pack_size=min_pack_size,
            min_item_rarity=min_item_rarity,
            min_monster_rarity=min_monster_rarity,
            min_monster_effectiveness=min_monster_effectiveness,
            min_delirious=min_delirious,
            min_uses=min_uses,
            max_uses=max_uses,
            min_gem_level=min_gem_level,
            max_gem_level=max_gem_level,
            avoid_hazards=avoid_hazards,
            archetypes=archetype,
            slot=slot,
            include_dangerous=include_dangerous,
            from_build=from_build,
            equip_slot=equip_slot,
            max_chars=max_chars,
            round_down_10=round_down_10,
            test_items=tests or None,
            list_presets=list_presets,
        )

    def _render(data: dict[str, Any]) -> None:
        if data.get("available_presets") and not data.get("regex"):
            tbl = Table(title="PoE2 Regex Presets")
            tbl.add_column("Preset", style="cyan")
            tbl.add_column("Domain", style="magenta")
            tbl.add_column("Description")
            for p in data["available_presets"]:
                tbl.add_row(p["name"], p["domain"], p["description"])
            console.print(tbl)
            return

        preset_tag = f" · preset={data['preset']}" if data.get("preset") else ""
        console.print(
            f"[bold cyan]PoE2 Search Regex[/bold cyan] "
            f"(domain={data['domain']}{preset_tag} · "
            f"{data['char_length']}/{data['max_chars']} chars)"
        )
        console.print(f"  [bold green]{data['regex']}[/bold green]")
        for status in ("included", "excluded"):
            for entry in data.get(status, []):
                console.print(f"  {status} {entry['label']} — {entry['reason']}", markup=False)
        for cl in data.get("clauses") or []:
            rng = f" [{cl['resolved_range']}]" if cl.get("resolved_range") else ""
            console.print(f"  • [{cl['kind']}] {cl['label']}{rng} -> [dim]{cl['formatted']}[/dim]")
        for tr in data.get("test_results") or []:
            verdict = "[green]MATCH[/green]" if tr["matched"] else "[red]NO MATCH[/red]"
            console.print(f"  Test #{tr['index'] + 1} ({tr['label']}): {verdict}")
        for w in data.get("warnings") or []:
            console.print(f"  [yellow]Warning:[/yellow] {w}")

    _run_cli(json_output, _compute, _render)


@wiki_app.command("tablet")
def wiki_tablet_cmd(
    mode: Annotated[
        TabletToolMode,
        typer.Option("--mode", "-m", help="Mode: plan, inspect, or regex."),
    ] = "plan",
    goal: Annotated[
        str,
        typer.Option(
            "--goal",
            "-g",
            help=(
                "Farming goal for plan mode (currency, breach, delirium, expedition, "
                "ritual, boss_rush, abyss, temple, xp, ssf)."
            ),
        ),
    ] = "currency",
    slots: Annotated[int, typer.Option("--slots", help="Map Device tablet slots (1-3).")] = 3,
    budget: Annotated[
        TabletBudget, typer.Option("--budget", help="Budget tier: starter, mid, or juice.")
    ] = "mid",
    avoid_mechanics: Annotated[
        list[str] | None,
        typer.Option("--avoid-mechanic", help="Mechanics to exclude from plan (CSV/repeatable)."),
    ] = None,
    tablet: Annotated[
        str | None,
        typer.Option(
            "--tablet", "-t", help="Tablet base/alias for inspect mode (e.g. breach, 裂隙)."
        ),
    ] = None,
    tablets: Annotated[
        list[str] | None,
        typer.Option("--tablets", help="Tablet bases for regex mode (CSV/repeatable)."),
    ] = None,
    want: Annotated[
        list[str] | None,
        typer.Option("--want", help="Desired tablet mod keywords for regex mode (CSV/repeatable)."),
    ] = None,
    avoid: Annotated[
        list[str] | None,
        typer.Option(
            "--avoid", help="Unwanted tablet mod keywords for regex mode (CSV/repeatable)."
        ),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset", help="Named tablet regex preset (e.g. breach_juice, ritual_nameless)."
        ),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional Tablet Ctrl+C text for inspect.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Optional Tablet Ctrl+C file for inspect.")
    ] = None,
    max_chars: Annotated[
        int, typer.Option("--max-chars", help="Maximum PoE2 Stash Search regex length.")
    ] = 50,
    json_output: JsonOpt = False,
) -> None:
    """Plan, inspect, or compile stash regexes for PoE2 Precursor Tablets."""

    def _compute() -> dict[str, Any]:
        raw_tab = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_tablet_plan(
            mode=mode,
            goal=goal,
            slots=slots,
            budget=budget,
            avoid_mechanics=avoid_mechanics,
            tablet=tablet,
            item_text=raw_tab,
            tablets=tablets,
            want=want,
            avoid=avoid,
            preset=preset,
            max_chars=max_chars,
        )

    def _render(data: dict[str, Any]) -> None:
        if "slots" in data:
            console.print(
                f"[bold cyan]PoE2 Tablet Plan[/bold cyan] "
                f"(goal={data['goal']}, slots={data['effective_slots']}, budget={data['budget']})"
            )
            for slot_row in data["slots"]:
                console.print(
                    f"  Slot {slot_row['slot']}: [bold]{slot_row['tablet_base']}[/bold] "
                    f"— {slot_row['role']} "
                    f"(1P+1S hit={slot_row['combined_1p1s_probability_pct']:.1f}%)"
                )
            rx = data.get("stash_regex")
            if rx:
                console.print(
                    f"  [bold]Stash Regex[/bold]: [green]{rx['regex']}[/green] "
                    f"({rx['char_length']}/{rx['max_chars']} chars)"
                )
        elif "want_regex" in data:
            rx = data["want_regex"]
            console.print(
                f"[bold cyan]Tablet Stash Regex[/bold cyan]: [green]{rx['regex']}[/green] "
                f"({rx['char_length']}/{rx['max_chars']} chars)"
            )
            if data.get("avoid_regex"):
                av = data["avoid_regex"]
                console.print(
                    f"  [bold]Avoid Regex[/bold]: [yellow]{av['regex']}[/yellow] "
                    f"({av['char_length']}/{av['max_chars']} chars)"
                )
        else:
            p_cnt = len(data.get("prefixes", []))
            s_cnt = len(data.get("suffixes", []))
            console.print(
                f"[bold cyan]{data.get('tablet_base', 'Tablet')}[/bold cyan] "
                f"({p_cnt} prefixes, {s_cnt} suffixes)"
            )
            ev = data.get("item_evaluation")
            if ev:
                console.print(
                    f"  Verdict: [bold]{ev['verdict']}[/bold] "
                    f"(matched={len(ev.get('matched_mods', []))})"
                )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("relic")
def wiki_relic_cmd(
    mode: Annotated[
        RelicToolMode, typer.Option("--mode", "-m", help="Mode: plan, pack, or inspect.")
    ] = "plan",
    goal: Annotated[
        str,
        typer.Option(
            "--goal",
            "-g",
            help="Sekhema goal: honour_cap, boss_carry, quant_farm, speed_run, balanced.",
        ),
    ] = "honour_cap",
    altar: Annotated[
        str,
        typer.Option(
            "--altar",
            help="Altar preset: full (18-slot 5x4), floor2 (4x4), starter (4x3).",
        ),
    ] = "full",
    cols: Annotated[int | None, typer.Option("--cols", help="Custom altar columns.")] = None,
    rows: Annotated[int | None, typer.Option("--rows", help="Custom altar rows.")] = None,
    blocked_cells: Annotated[
        str | None,
        typer.Option(
            "--blocked-cells",
            help="Optional blocked altar cells as 'x,y;x,y' (e.g. '0,0;4,0').",
        ),
    ] = None,
    honour_res_cap: Annotated[
        float, typer.Option("--honour-res-cap", help="Honour Resistance cap % (default 75).")
    ] = 75.0,
    relic: Annotated[
        str | None,
        typer.Option("--relic", "-r", help="Relic base/alias for inspect mode (e.g. urn, 古瓮)."),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Multi-relic Ctrl+C text for pack mode.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Multi-relic Ctrl+C file for pack mode.")
    ] = None,
    max_chars: Annotated[
        int, typer.Option("--max-chars", help="Max PoE2 Stash Search regex length.")
    ] = 50,
    json_output: JsonOpt = False,
) -> None:
    """Plan, exact-pack (2D altar grid), or inspect Sekhema Relics and compile a stash regex."""

    def _compute() -> dict[str, Any]:
        raw_txt = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return execute_relic_plan(
            mode=mode,
            goal=goal,
            altar=altar,
            cols=cols,
            rows=rows,
            blocked_cells=blocked_cells,
            honour_res_cap=honour_res_cap,
            item_text=raw_txt,
            relic=relic,
            max_chars=max_chars,
        )

    def _render(data: dict[str, Any]) -> None:
        pack = data.get("pack") if "pack" in data else (data if "placed" in data else None)
        if pack:
            tot = pack.get("totals") or {}
            console.print(
                f"[bold cyan]Sekhema Relic Altar ({pack['cols']}x{pack['rows']})[/bold cyan] "
                f"placed={len(pack.get('placed', []))} "
                f"cells={pack['cells_used']}/{pack['cells_total']} "
                f"HR={tot.get('honour_resistance_capped', 0):.0f}% "
                f"MS=+{tot.get('movement_speed_pct', 0):.0f}% "
                f"Quant=+{tot.get('relic_quantity_pct', 0):.0f}%"
            )
            for row_s in pack.get("grid_preview") or []:
                console.print(f"  {row_s}")
            rx = data.get("stash_regex")
            if rx:
                console.print(
                    f"  [bold]Stash Regex[/bold]: [green]{rx['regex']}[/green] "
                    f"({rx['char_length']}/{rx['max_chars']} chars)"
                )
        else:
            console.print(
                f"[bold cyan]{data.get('name', 'Relic')}[/bold cyan] "
                f"({data.get('width')}x{data.get('height')}, "
                f"{len(data.get('prefixes', []))}P / {len(data.get('suffixes', []))}S)"
            )

    _run_cli(json_output, _compute, _render)


@wiki_app.command("atlas")
def atlas_cmd(
    subtree: Annotated[str | None, typer.Option(help="Restrict to one Atlas subtree.")] = None,
    mechanic: Annotated[
        list[str] | None, typer.Option("--mechanic", help="Mechanic or biome keyword. Repeatable.")
    ] = None,
    target: Annotated[
        list[str] | None, typer.Option("--target", help="Node ID or exact name. Repeatable.")
    ] = None,
    points: Annotated[int | None, typer.Option(min=0, help="Total points across subtrees.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Browse Atlas passives, route to targets or budget for mechanics and biomes."""
    from poe2brain.knowledge.atlas import execute_atlas, load_atlas_nodes

    def render(data: dict[str, Any]) -> None:
        console.print(" · ".join(f"{s['name']} ({s['node_count']})" for s in data["subtrees"]))
        for path in data.get("paths", []):
            route = " → ".join(map(str, path["path_node_ids"]))
            console.print(f"{route} ({path['point_cost']} points)")
        if "point_cost" in data:
            console.print(f"Total: {data['point_cost']} points (starts free)")
        table = Table("Tree", "ID", "Type", "Name", "Stats")
        for n in data["nodes"]:
            kind = "Keystone" if n["is_keystone"] else "Notable" if n["is_notable"] else ""
            table.add_row(n["subtree"], str(n["node_id"]), kind, n["name"], "\n".join(n["stats"]))
        console.print(table)

    _run_cli(
        json_output,
        lambda: execute_atlas(
            load_atlas_nodes(get_knowledge_service().db),
            subtree=subtree,
            mechanics=mechanic or (),
            targets=target or (),
            points=points,
        ),
        render,
    )


@wiki_app.command("sleepers")
def wiki_sleepers_cmd(
    category: Annotated[
        str,
        typer.Option(
            "--category",
            "-c",
            help="Filter sleeper scan: all, skills, combos, or uniques.",
        ),
    ] = "all",
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="Max sleeper candidates per section (1-50)."),
    ] = 10,
    json_output: JsonOpt = False,
) -> None:
    """Scan patch deltas and static gamedata for Softcore Trade mechanical leverage sleepers."""

    def _compute() -> dict[str, Any]:
        return execute_scan_sleepers(category=category, limit=limit)

    def _render(data: dict[str, Any]) -> None:
        if data.get("top_skills"):
            tbl_sk = Table(title=f"PoE2 {data['patch']} Mechanical Skill Sleepers (SC Trade)")
            tbl_sk.add_column("#", justify="right", style="cyan")
            tbl_sk.add_column("Skill", style="bold")
            tbl_sk.add_column("Score", justify="right", style="green")
            tbl_sk.add_column("Unmodeled?", justify="center")
            tbl_sk.add_column("Alt-Q Ascendancy")
            tbl_sk.add_column("Partners & Signals")
            for row in data["top_skills"]:
                partners = ", ".join(row.get("synergy_partners") or [])
                sigs = ", ".join((row.get("leverage_signals") or [])[:4])
                combo_note = f"Partners: {partners} | {sigs}" if partners else sigs
                tbl_sk.add_row(
                    str(row["rank"]),
                    str(row["name"]),
                    f"{row['leverage_score']:.2f}",
                    "Yes" if row.get("sheet_dps_unreliable") else "No",
                    ", ".join(row.get("alt_quality_ascendancies") or []) or "—",
                    combo_note[:88],
                )
            console.print(tbl_sk)

        if data.get("top_combos"):
            tbl_cb = Table(title=f"PoE2 {data['patch']} Multi-Skill Combo Sleepers (SC Trade)")
            tbl_cb.add_column("#", justify="right", style="cyan")
            tbl_cb.add_column("Combo", style="bold")
            tbl_cb.add_column("Score", justify="right", style="green")
            tbl_cb.add_column("Ascendancy")
            tbl_cb.add_column("Mechanism")
            for row in data["top_combos"]:
                tbl_cb.add_row(
                    str(row["rank"]),
                    " + ".join(row.get("skills") or []),
                    f"{row['combo_score']:.2f}",
                    ", ".join(row.get("recommended_ascendancies") or []) or "Any",
                    str(row.get("synergy_mechanism") or "")[:88],
                )
            console.print(tbl_cb)

        if data.get("top_uniques"):
            tbl_uq = Table(title=f"PoE2 {data['patch']} Unique Enabler Sleepers (SC Trade)")
            tbl_uq.add_column("#", justify="right", style="cyan")
            tbl_uq.add_column("Unique", style="bold magenta")
            tbl_uq.add_column("Base / Slot")
            tbl_uq.add_column("Score", justify="right", style="green")
            tbl_uq.add_column("Signals & Key Mods")
            for row in data["top_uniques"]:
                mods = "; ".join((row.get("matched_mods") or [])[:2])
                tbl_uq.add_row(
                    str(row["rank"]),
                    str(row["name"]),
                    f"{row['base_type']} ({row['slot_category']})",
                    f"{row['leverage_score']:.2f}",
                    mods[:88],
                )
            console.print(tbl_uq)

    _run_cli(json_output, _compute, _render)
