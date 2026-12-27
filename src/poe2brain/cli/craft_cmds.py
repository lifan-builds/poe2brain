# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from poe2brain.cli.common import JsonOpt, _read_item_input, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting import odds
from poe2brain.output_guard import get_output_controls

craft_app = typer.Typer(
    help="Pillar 4: Exact PoE2 mod-pool odds and expected-cost crafting planner.",
    no_args_is_help=True,
)

_LOCAL_ENGINE: Any = None
_LOCAL_PLANNER: Any = None


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def _get_engine() -> Any:
    global _LOCAL_ENGINE
    if _LOCAL_ENGINE is None:
        from poe2brain.crafting.pool import ModPoolEngine

        _LOCAL_ENGINE = ModPoolEngine()
    return _LOCAL_ENGINE


def _get_planner() -> Any:
    global _LOCAL_PLANNER
    if _LOCAL_PLANNER is None:
        from poe2brain.crafting.planner import CraftingPlanner

        _LOCAL_PLANNER = CraftingPlanner(_get_engine())
    return _LOCAL_PLANNER


def _coerce_str_list(val: list[str] | str | None) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        cleaned = val.strip()
        return [cleaned] if cleaned else []
    return [str(v).strip() for v in val if str(v).strip()]


def _exec_craft_mods(
    *,
    base: str,
    ilvl: int = 82,
    side: str | None = None,
    tag: str | None = None,
    min_tier: int | None = None,
    source_pool: str = "normal",
) -> dict[str, Any]:
    return _get_engine().list_mod_pool(
        base,
        ilvl=ilvl,
        side=side,
        tag=tag,
        min_tier=min_tier,
        source_pool=source_pool,
    )


def _exec_craft_next(
    *,
    item_text: str,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    base_cost_exalted: float | None = None,
    protect_existing: bool = True,
    max_options: int = 8,
    exploit_mode: bool = False,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
) -> dict[str, Any]:
    from poe2brain.crafting.next_step import recommend_craft_next

    planner = _get_planner()
    report = recommend_craft_next(
        planner.engine,
        planner,
        item_text=item_text,
        target_mods=_coerce_str_list(target),
        flex_exprs=_coerce_str_list(flex),
        jackpot_exprs=_coerce_str_list(jackpot),
        use_v2=v2,
        buy_price_ex=buy_exalted,
        base_cost_ex=base_cost_exalted,
        league=league,
        offline_prices=offline_prices,
        protect_existing=protect_existing,
        max_options=max_options,
        exploit_mode=exploit_mode,
    )
    return report.model_dump(mode="json")


def _exec_craft_sweetspot(
    *,
    base: str,
    target: list[str] | str,
    lever: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> dict[str, Any]:
    from poe2brain.crafting.next_step import find_craft_sweetspot

    report = find_craft_sweetspot(
        _get_engine(),
        base=base,
        target_mods=_coerce_str_list(target),
        lever_name=lever,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
    )
    return report.model_dump(mode="json")


def _exec_scan_craft_profit(
    *,
    budget: str = "all",
    max_budget_divine: float | None = None,
    live_trade: bool = True,
    offline_prices: bool = False,
    max_trade_queries: int = 8,
    sims: int = 3000,
    league: str = DEFAULT_LEAGUE,
    full: bool = False,
) -> dict[str, Any]:
    from poe2brain.crafting.profit import CraftProfitScanner, format_craft_profit_slim

    norm_budget = budget.strip().lower()
    if norm_budget not in ("all", "low", "mid", "high"):
        raise ValueError(
            f"Unsupported budget tier {budget!r} (expected 'all', 'low', 'mid', or 'high')."
        )
    tier_arg: Literal["low", "mid", "high"] | None = (
        None if norm_budget == "all" else norm_budget  # type: ignore[assignment]
    )
    scanner = CraftProfitScanner(planner=_get_planner())
    report = scanner.scan(
        league=league,
        budget_tier=tier_arg,
        max_budget_divine=max_budget_divine,
        live_economy=not offline_prices,
        live_trade=(live_trade and not offline_prices),
        max_trade_queries=max_trade_queries,
        n_sims=sims,
    )
    if full:
        return {**report.model_dump(mode="json"), "_payload_mode": "full"}
    return format_craft_profit_slim(report)


@craft_app.command("mods")
def craft_mods_cmd(
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="PoE2 base item name or class slug (e.g. 'Zealot Bow', 'Prismatic Ring').",
        ),
    ],
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    side: Annotated[
        str | None,
        typer.Option("--side", help="Optional affix side filter: 'prefix' or 'suffix'."),
    ] = None,
    tag: Annotated[
        str | None,
        typer.Option("--tag", help="Optional mod tag filter (e.g. 'physical', 'attack', 'chaos')."),
    ] = None,
    min_tier: Annotated[
        int | None,
        typer.Option("--min-tier", help="Optional minimum display tier (e.g. 2 keeps T1-T2)."),
    ] = None,
    source_pool: Annotated[
        str,
        typer.Option(
            "--source-pool",
            help="Pool source: 'normal' (default), 'desecrated', or 'all'.",
        ),
    ] = "normal",
    json_output: JsonOpt = False,
) -> None:
    """Display Craft-of-Exile style grouped prefix/suffix mod pool table with weights & shares."""

    def _compute() -> dict[str, Any]:
        return _exec_craft_mods(
            base=base,
            ilvl=ilvl,
            side=side,
            tag=tag,
            min_tier=min_tier,
            source_pool=source_pool,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Mod Pool — {data['base_type']} "
            f"({data['base_group_slug']}, ilvl {data['ilvl']}, "
            f"pool={data['source_pool']})[/bold cyan]"
        )
        console.print(
            f"  Weights: Prefix={data['total_prefix_weight']:,} | "
            f"Suffix={data['total_suffix_weight']:,} | Total={data['total_weight']:,} "
            f"({data['prefix_family_count']}P/{data['suffix_family_count']}S families, "
            f"{data['total_tier_count']} tiers)"
        )
        side_sections = (
            ("Prefixes", data.get("prefixes", [])),
            ("Suffixes", data.get("suffixes", [])),
        )
        for label, groups in side_sections:
            if not groups:
                continue
            tbl = Table(title=label)
            tbl.add_column("Family", style="bold")
            tbl.add_column("Tier", justify="right")
            tbl.add_column("Mod Name")
            tbl.add_column("Stat")
            tbl.add_column("iLvl", justify="right")
            tbl.add_column("Weight", justify="right")
            tbl.add_column("Side %", justify="right")
            tbl.add_column("Pool %", justify="right")
            tbl.add_column("Tags", style="dim")
            for fam in groups:
                for tier in fam.get("tiers", []):
                    tbl.add_row(
                        fam["family_id"],
                        f"T{tier['display_tier']}",
                        str(tier.get("mod_name") or ""),
                        str(tier["stat_text"]).splitlines()[0],
                        str(tier["min_ilvl"]),
                        f"{tier['weight']:,}",
                        f"{tier['side_share_pct']:.2f}%",
                        f"{tier['pool_share_pct']:.2f}%",
                        ",".join(tier.get("tags") or []),
                    )
            console.print(tbl)

    _run_cli(json_output, _compute, _render)


@craft_app.command("odds")
def craft_odds_cmd(
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="PoE2 base item name or class slug (e.g. 'Attuned Wand', 'Hexer\\'s Robe').",
        ),
    ],
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    lever: Annotated[
        str | None, typer.Option("--lever", help="Crafting orb, essence, alloy, or bone name.")
    ] = None,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target", help="Target modifier text, family, or 'T1 Spell Damage' (repeatable)."
        ),
    ] = None,
    compare_omens: Annotated[
        bool, typer.Option("--compare-omens", help="Compare cost, odds and break-even prices.")
    ] = False,
    omen: Annotated[
        list[str] | None,
        typer.Option("--omen", help="Active Ritual/Abyssal Omen modifier (repeatable)."),
    ] = None,
    block: Annotated[
        list[str] | None,
        typer.Option(
            "--block",
            help="Blocked modifier or mod group excluded from eligible pool weight (repeatable).",
        ),
    ] = None,
    side_split: Annotated[
        bool,
        typer.Option(
            "--side-split/--no-side-split",
            help="Use 50/50 prefix-vs-suffix roll selection when both sides are open.",
        ),
    ] = False,
    simulate: Annotated[
        int | None,
        typer.Option(
            "--simulate",
            help="Seeded deterministic Monte Carlo emulator for N trials (e.g. --simulate 2000).",
        ),
    ] = None,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", help="Optional starting item Ctrl+C file.")
    ] = None,
    protect_existing: Annotated[
        bool,
        typer.Option(
            "--protect-existing/--no-protect-existing",
            help="Auto-protect existing high-tier mods on --item-text against collateral bricks.",
        ),
    ] = True,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use the last downloaded market snapshot."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Compute exact PoE2 conditional mod-pool hit odds, 63/80/90% CI tries, blocking & sim."""

    def _compute() -> dict[str, Any]:
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        return odds.execute_craft_odds(
            get_planner=_get_planner,
            base=base,
            ilvl=ilvl,
            lever=lever,
            target=target,
            omen=omen,
            compare_omens=compare_omens,
            block=block,
            side_split=side_split,
            simulate=simulate,
            item_text=raw_item,
            protect_existing_targets=protect_existing,
            league=league,
            offline_prices=offline_prices,
        )

    def _render(data: dict[str, Any]) -> None:
        if compare_omens:
            table = Table("Omen", "Hit", "Expected Ex", "Break-even Ex", "Best ilvl")
            for choice in data["choices"]:
                table.add_row(
                    choice["omen"] or "None",
                    f"{choice['probability']:.3%}",
                    *(
                        f"{choice[k]:.3f}" if choice[k] is not None else "?"
                        for k in ("expected_currency_ex", "break_even_omen_ex")
                    ),
                    str(choice.get("best_ilvl") or "—"),
                )
            console.print(table)
            console.print(data["confidence"], data["cost_scope"], data["price_source"])
            return
        split_tag = " [50/50 side-split]" if data.get("side_split") else ""
        console.print(
            f"[bold cyan]Crafting Odds — {data['base_type']} "
            f"(ilvl {data['ilvl']}, {data['assumed_rarity']}){split_tag}[/bold cyan] "
            f"[dim]({data['price_source']})[/dim]"
        )
        if data.get("blocked_groups"):
            console.print(
                f"  Blocked: {', '.join(data['blocked_groups'])} "
                f"(-{data['blocked_weight']:,} weight | "
                f"{data['unblocked_hit_probability'] * 100:.4f}% -> "
                f"{data['blocked_hit_probability'] * 100:.4f}% "
                f"[{data['probability_gain_pct']:+.2f}%])"
            )
        table = Table()
        table.add_column("Action", style="bold")
        table.add_column("Hit %", justify="right")
        table.add_column("Tries (Mean/63/80/90%)", justify="right")
        table.add_column("Step (Ex)", justify="right")
        table.add_column("Cost 63/80/90% (Ex)", justify="right")
        table.add_column("Weights (Hit/Pool)", justify="right")
        table.add_column("Notes")
        for ev in data.get("evaluations", [])[:10]:
            sc = (
                f"{ev['step_cost_exalted']:,.2f}"
                if ev.get("step_cost_exalted") is not None
                else "-"
            )
            tries_str = (
                f"{ev['tries_mean']:,.1f} / {ev['tries_63']} / {ev['tries_80']} / {ev['tries_90']}"
                if ev.get("tries_mean") is not None
                else "-"
            )
            ci_cost = (
                f"{ev['cost_63_ex']:,.1f} / {ev['cost_80_ex']:,.1f} / {ev['cost_90_ex']:,.1f}"
                if ev.get("cost_63_ex") is not None
                else "-"
            )
            table.add_row(
                ev["action_label"],
                f"{ev['hit_probability'] * 100:.3f}%",
                tries_str,
                sc,
                ci_cost,
                f"{ev['target_weight']}/{ev['eligible_pool_weight']}",
                str(ev.get("notes") or ""),
            )
        console.print(table)
        if data.get("sim_trials") is not None and data.get("sim_mean_tries") is not None:
            console.print(
                f"  Monte Carlo ({data['sim_trials']} trials): "
                f"mean={data['sim_mean_tries']:,.1f} tries "
                f"(p50={data['sim_p50_tries']} | p80={data['sim_p80_tries']} | "
                f"p90={data['sim_p90_tries']}) | "
                f"mean_cost={data['sim_mean_cost_ex']:,.1f} Ex, "
                f"p80_cost={data['sim_p80_cost_ex']:,.1f} Ex"
            )

    _run_cli(json_output, _compute, _render)


def _render_craft_plan(data: dict[str, Any]) -> None:
    div_s = (
        f" (~{data['expected_cost_divine']:.2f} Div)"
        if data.get("expected_cost_divine") is not None
        else ""
    )
    solver_tag = " [Hypergraph SSP v2]" if data.get("solver") == "hypergraph_ssp_v2" else ""
    console.print(
        f"[bold cyan]Crafting Plan{solver_tag} — {data['base_type']} "
        f"(ilvl {data['item_level']})[/bold cyan] "
        f"[dim]({data.get('price_source')})[/dim]"
    )
    console.print(f"  Targets       : {', '.join(data['target_descriptions'])}")
    jp_credit = data.get("expected_jackpot_credit_exalted") or 0.0
    jp_note = (
        f" (gross={data['gross_expected_cost_exalted']:,.1f} Ex, jackpot=-{jp_credit:,.1f} Ex)"
        if jp_credit > 0
        else ""
    )
    console.print(
        f"  Expected Cost : "
        f"[bold green]{data['expected_cost_exalted']:,.1f} Ex[/bold green]{div_s}{jp_note} "
        f"(p50={data['p50_cost_exalted']:,.1f} Ex | "
        f"p80={data['p80_cost_exalted']:,.1f} Ex | "
        f"p95={data['p95_cost_exalted']:,.1f} Ex)"
    )
    profiles = data.get("profiles")
    if isinstance(profiles, dict) and profiles:
        ptbl = Table(title="Risk & Ergonomics Profiles")
        ptbl.add_column("Profile", style="bold")
        ptbl.add_column("Net EV (Ex)", justify="right")
        ptbl.add_column("P50 / P80 / P95 (Ex)", justify="right")
        ptbl.add_column("Clicks", justify="right")
        ptbl.add_column("Restarts", justify="right")
        ptbl.add_column("P(succ)/base", justify="right")
        for pname in ("optimal_ev", "safe_steady", "low_click"):
            prof = profiles.get(pname)
            if not prof:
                continue
            ptbl.add_row(
                pname,
                f"{prof['expected_cost_ex']:,.1f}",
                f"{prof['p50_ex']:,.0f} / {prof['p80_ex']:,.0f} / {prof['p95_ex']:,.0f}",
                f"{prof['expected_clicks']:,.1f}",
                f"{prof['expected_restarts']:,.1f}",
                f"{prof['success_probability_per_base'] * 100:.2f}%",
            )
        console.print(ptbl)
    if preview := data.get("fracture_transfer"):
        console.print(preview["warning"])
        console.print(
            "Optional lock. Keep",
            preview["keep_mod_index"],
            "mark",
            preview["mark_mod_indices"],
            preview["marks"] or "unpriced",
        )
        console.print(preview["then"], preview["on_direct"], preview["on_mark"])
    for st in data.get("policy_steps", []):
        prob_pct = st["transition_probability"] * 100
        console.print(
            f"  Step {st['step_index']}: When [{st['when_state']}] -> "
            f"[bold]{st['recommended_action']}[/bold] "
            f"(cost={st['step_cost_exalted']:.2f} Ex, p={prob_pct:.2f}%)"
        )
        for branch in st.get("transfer_branches") or []:
            console.print(
                f"    {branch['orb_lands_on']} ({branch['probability']:.0%}) "
                f"{branch['then']} (+{branch['cleanup_cost_exalted']:.2f} Ex)"
            )
    for jp in data.get("jackpots") or []:
        console.print(
            f"  [magenta]Jackpot:[/magenta] {jp['label']} "
            f"(resale={jp['resale_ex']:,.1f} Ex [{jp['pricing_source']}], "
            f"p={jp['hit_probability_per_base'] * 100:.2f}%/base, "
            f"E[credit]={jp['expected_credit_ex']:,.1f} Ex)"
        )
    tvc = data.get("trade_vs_craft")
    if tvc:
        rec_up = tvc["recommendation"].upper()
        console.print(f"  [bold yellow]Verdict ({rec_up}):[/bold yellow] {tvc['rationale']}")


@craft_app.command("plan")
def craft_plan_cmd(
    compare_routes: Annotated[
        Path | None,
        typer.Option(
            "--compare-routes",
            help=(
                "Compare finished, semi-finished and white or blue bases. JSON with finished_ex "
                "or weighted finished_search, semi_finished and from_zero. Each route needs "
                "base_ex, attempt_ex, success (joint probability), optional continue_chance, "
                "continue_ex and finish_ex. Replace probabilities with rolls (base and ilvl or "
                "item_text, targets and currencies) for one or two draws."
            ),
        ),
    ] = None,
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            help="PoE2 base item name or class slug (optional w/ --auto-target-slot).",
        ),
    ] = None,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "--want",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    block: Annotated[
        list[str] | None,
        typer.Option(
            "--block",
            help="Blocked modifier or mod group excluded from eligible pool weight (repeatable).",
        ),
    ] = None,
    v2: Annotated[
        bool,
        typer.Option(
            "--v2",
            help="Use Hypergraph SSP v2 solver with optimal_ev / safe_steady / low_click profiles.",
        ),
    ] = False,
    auto_target_slot: Annotated[
        str | None,
        typer.Option(
            "--auto-target-slot",
            help="Derive crafting targets & base automatically from loaded PoB2 slot stat weights.",
        ),
    ] = None,
    pob_slot: Annotated[
        str, typer.Option("--pob-slot", help="Loaded PoB2 build slot for --auto-target-slot.")
    ] = "main",
    max_targets: Annotated[
        int, typer.Option("--max-targets", help="Max auto-derived targets (1..3).")
    ] = 2,
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    buy_exalted: Annotated[
        str | None,
        typer.Option(
            "--buy-exalted",
            help="Enter a price in Ex or 'live' for Trade2 base and finished prices.",
        ),
    ] = None,
    base_cost_exalted: Annotated[
        float,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Cost of each clean/fractured starting base in Exalted.",
        ),
    ] = 0.0,
    sims: Annotated[
        int,
        typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 cost percentiles."),
    ] = 3000,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Optional starting item Ctrl+C file."),
    ] = None,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use the last downloaded market snapshot."),
    ] = False,
    exploit_mode: Annotated[
        bool,
        typer.Option(
            "--exploit-mode", help="Include BV16hCDzKET9 transfer (未修复前可用, hotfix risk)."
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Solve PoE2 crafting policy (v1 MDP or Hypergraph SSP v2 with --flex/--jackpot)."""

    def _compute() -> dict[str, Any]:
        if compare_routes is not None:
            import json

            from poe2brain.mcp.crafting_tools import compare_craft_routes

            return compare_craft_routes(
                league=league,
                offline_prices=offline_prices,
                **json.loads(compare_routes.read_text(encoding="utf-8")),
            )
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        from poe2brain.mcp.crafting_tools import execute_craft_plan

        return execute_craft_plan(
            exploit_mode=exploit_mode,
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            block=block,
            v2=v2,
            buy_exalted=float(buy_exalted)
            if buy_exalted and buy_exalted != "live"
            else buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=raw_item,
            league=league,
            offline_prices=offline_prices,
            auto_target_slot=auto_target_slot,
            pob_slot=pob_slot,
            max_targets=max_targets,
        )

    _run_cli(json_output, _compute, _render_route_costs if compare_routes else _render_craft_plan)


def _render_route_costs(data: dict[str, Any]) -> None:
    def cost(value: float | None) -> str:
        return f"{value:.4g} Ex" if value is not None else "unknown"

    console.print(f"Finished {cost(data['finished_ex'])}, best EV {data['winner'] or 'unknown'}")
    for key in ("semi_finished", "from_zero"):
        if row := data[key]:
            console.print(
                f"{key} EV {cost(row['ev_ex'])}, P90 {cost(row['p90_ex'])}, "
                f"break-even base {cost(row['base_breakeven_ex'])}"
            )
    console.print(f"Break-even finished {cost(data['finished_breakeven_ex'])}")
    console.print(data["assumptions"])


@craft_app.command("plan-v2")
def craft_plan_v2_cmd(
    base: Annotated[
        str,
        typer.Option("--base", help="PoE2 base item name or class slug."),
    ],
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--want",
            "--target",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    block: Annotated[
        list[str] | None,
        typer.Option(
            "--block",
            help="Blocked modifier or mod group excluded from eligible pool weight (repeatable).",
        ),
    ] = None,
    ilvl: Annotated[int, typer.Option("--ilvl", help="Item level.")] = 82,
    buy_exalted: Annotated[
        float | None,
        typer.Option(
            "--buy-exalted", help="Market buy price in Exalted for buy-vs-craft comparison."
        ),
    ] = None,
    base_cost_exalted: Annotated[
        float,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Cost of each clean starting base in Exalted.",
        ),
    ] = 0.0,
    sims: Annotated[
        int,
        typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 cost percentiles."),
    ] = 3000,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Optional starting item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Optional starting item Ctrl+C file."),
    ] = None,
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use the last downloaded market snapshot."),
    ] = False,
    exploit_mode: Annotated[
        bool,
        typer.Option(
            "--exploit-mode", help="Include BV16hCDzKET9 transfer (未修复前可用, hotfix risk)."
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Hypergraph SSP v2 crafting planner: --want, --flex M-of-N, --jackpot, and 3 risk profiles."""

    def _compute() -> dict[str, Any]:
        raw_item = _read_item_input(file_path=file_path, text=item_text, allow_empty=True)
        from poe2brain.mcp.crafting_tools import execute_craft_plan

        return execute_craft_plan(
            exploit_mode=exploit_mode,
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            block=block,
            v2=True,
            buy_exalted=buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=raw_item,
            league=league,
            offline_prices=offline_prices,
        )

    _run_cli(json_output, _compute, _render_craft_plan)


@craft_app.command("profit")
def craft_profit_cmd(
    budget: Annotated[
        str,
        typer.Option("--budget", help="Budget tier filter: all, low (<5d), mid (5-40d), or high."),
    ] = "all",
    max_divine: Annotated[
        float | None,
        typer.Option("--max-divine", help="Optional maximum expected craft cost in Divines."),
    ] = None,
    live_trade: Annotated[
        bool,
        typer.Option(
            "--live-trade/--no-live-trade",
            help="Query live trade2 Instant Buyout (securable) exit & base quotes.",
        ),
    ] = True,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use the last downloaded market snapshot."),
    ] = False,
    max_trade_queries: Annotated[
        int, typer.Option("--max-trade-queries", help="Max paced live trade2 queries per scan.")
    ] = 8,
    sims: Annotated[
        int, typer.Option("--sims", help="Monte Carlo trial count for p50/p80/p95 drawdowns.")
    ] = 3000,
    full: Annotated[
        bool,
        typer.Option(
            "--full",
            help="Include per-step execution playbooks, market quotes, and trade URLs.",
        ),
    ] = False,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Scan & rank profitable PoE2 crafts (slim default; pass --full for playbooks)."""

    def _compute() -> dict[str, Any]:
        effective_full = bool(full or get_output_controls().full)
        return _exec_scan_craft_profit(
            budget=budget,
            max_budget_divine=max_divine,
            live_trade=live_trade,
            offline_prices=offline_prices,
            max_trade_queries=max_trade_queries,
            sims=sims,
            league=league,
            full=effective_full,
        )

    def _render(data: dict[str, Any]) -> None:
        table = Table(
            title=(
                f"Profitable Crafts — {data['league']} "
                f"(1 Div = {data['divine_rate_ex']:.1f} Ex | "
                f"profitable={data['profitable_count']}/{data['total_recipes_evaluated']})"
            )
        )
        table.add_column("#", justify="right", style="dim")
        table.add_column("Tier", style="cyan")
        table.add_column("Craft", style="bold")
        table.add_column("Cost (Div)", justify="right")
        table.add_column("Exit (Div)", justify="right")
        table.add_column("Net (Div)", justify="right", style="green")
        table.add_column("ROI %", justify="right")
        table.add_column("Comp")
        for ev in data.get("evaluations", []):
            table.add_row(
                str(ev["rank"]),
                str(ev["budget_tier"]),
                str(ev["name"])[:54],
                f"{ev['expected_cost_divine']:.2f}",
                f"{ev['exit_price_divine']:.2f}",
                f"{ev['profit_divine']:+.2f}",
                f"{ev['expected_roi_pct']:+.1f}%",
                str(ev.get("competition_level") or "-"),
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@craft_app.command("next")
def craft_next_cmd(
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "--want",
            help="Conjunctive target modifier text, family, or 'T1 ...' (repeatable).",
        ),
    ] = None,
    flex: Annotated[
        list[str] | None,
        typer.Option(
            "--flex",
            help=(
                "Disjunctive M-of-N flex target, e.g. "
                "'2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance' (repeatable)."
            ),
        ),
    ] = None,
    jackpot: Annotated[
        list[str] | None,
        typer.Option(
            "--jackpot",
            help=(
                "Alternative jackpot hit with optional resale Ex, "
                "e.g. 'T1 Chaos Resistance:150' (repeatable)."
            ),
        ),
    ] = None,
    v2: Annotated[
        bool,
        typer.Option("--v2", help="Force Hypergraph SSP v2 solver for continue-vs-restart EV."),
    ] = False,
    item_text: Annotated[
        str | None, typer.Option("--item-text", help="Half-crafted item Ctrl+C text.")
    ] = None,
    file_path: Annotated[
        Path | None,
        typer.Option("--file", "--item-file", help="Path to half-crafted item Ctrl+C file."),
    ] = None,
    buy_exalted: Annotated[
        float | None,
        typer.Option("--buy-exalted", help="Market buy price in Exalted for stop-loss comparison."),
    ] = None,
    base_cost_exalted: Annotated[
        float | None,
        typer.Option(
            "--base-cost-exalted",
            "--base-cost",
            help="Replacement base cost in Exalted.",
        ),
    ] = None,
    protect_existing: Annotated[
        bool,
        typer.Option(
            "--protect-existing/--no-protect-existing",
            help="Penalize actions that risk removing already-hit target mods.",
        ),
    ] = True,
    max_options: Annotated[
        int, typer.Option("--max-options", help="Maximum candidate actions to return.")
    ] = 8,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option("--offline-prices", help="Use the last downloaded market snapshot."),
    ] = False,
    exploit_mode: Annotated[
        bool, typer.Option("--exploit-mode", help="Include mark transfer (未修复前可用).")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Recommend optimal next orb/omen and exact continue-vs-restart stop-loss EV."""

    def _compute() -> dict[str, Any]:
        raw = _read_item_input(file_path=file_path, text=item_text)
        assert raw is not None
        return _exec_craft_next(
            item_text=raw,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            base_cost_exalted=base_cost_exalted,
            protect_existing=protect_existing,
            max_options=max_options,
            exploit_mode=exploit_mode,
            league=league,
            offline_prices=offline_prices,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Craft Next — {data['base_type']} "
            f"(ilvl {data['item_level']}, {data['rarity']})[/bold cyan] "
            f"verdict=[bold yellow]{data['stop_loss_verdict']}[/bold yellow]"
        )
        console.print(
            f"  Slots: {data['prefix_count']}/{data['max_prefixes']}P "
            f"{data['suffix_count']}/{data['max_suffixes']}S | "
            f"Hit={len(data['matched_targets'])} Missing={len(data['missing_targets'])}"
        )
        cont_ev = data.get("continue_ev_ex")
        rest_ev = data.get("restart_ev_ex")
        if cont_ev is not None and rest_ev is not None:
            console.print(
                f"  Stop-Loss EV: continue=[bold]{cont_ev:,.1f} Ex[/bold] vs "
                f"restart=[bold]{rest_ev:,.1f} Ex[/bold] "
                f"(savings={rest_ev - cont_ev:+.1f} Ex)"
            )
        if data.get("sell_jackpot_ev_ex") is not None:
            console.print(
                f"  [magenta]Sell-Jackpot EV:[/magenta] {data['sell_jackpot_ev_ex']:,.1f} Ex "
                f"(recommended={data.get('sell_jackpot_recommended')})"
            )
        rec = data.get("recommended_option")
        if rec:
            console.print(
                f"  [green]Best next:[/green] {rec['action_label']} "
                f"(cost={rec['action_cost_ex']:.2f} Ex, p={rec['hit_probability'] * 100:.2f}%, "
                f"brick={rec['collateral_brick_prob'] * 100:.1f}%)"
            )
            for branch in rec.get("transfer_branches") or []:
                console.print(branch["orb_lands_on"], branch["then"])
        if data.get("stop_loss_rationale"):
            console.print(f"  Rationale: {data['stop_loss_rationale']}")

    _run_cli(json_output, _compute, _render)


@craft_app.command("sweetspot")
def craft_sweetspot_cmd(
    base: Annotated[str, typer.Option("--base", help="PoE2 base item name or class slug.")],
    target: Annotated[
        list[str],
        typer.Option("--target", help="Target modifier text, family, or 'T1 ...' (repeatable)."),
    ],
    lever: Annotated[
        str,
        typer.Option(
            "--lever", help="Orb/lever to evaluate (e.g. 'Exalted Orb', 'Perfect Exalted Orb')."
        ),
    ] = "Exalted Orb",
    min_ilvl: Annotated[int, typer.Option("--min-ilvl", help="Minimum ilvl to consider.")] = 1,
    max_ilvl: Annotated[int, typer.Option("--max-ilvl", help="Maximum ilvl to consider.")] = 84,
    json_output: JsonOpt = False,
) -> None:
    """Find the optimal item level (ilvl) unlocking target mods with minimal pool dilution."""

    def _compute() -> dict[str, Any]:
        return _exec_craft_sweetspot(
            base=base,
            target=target,
            lever=lever,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]Craft Sweetspot — {data['base_type']}[/bold cyan] ({data['lever_name']})"
        )
        console.print(
            f"  Optimal ilvl : [bold green]{data['optimal_ilvl']}[/bold green] "
            f"(unlock={data['unlock_ilvl']}, p={data['optimal_hit_probability_pct']:.2f}%, "
            f"~{data['optimal_expected_attempts']:.1f} tries)"
        )
        console.print(
            f"  vs ilvl 82   : {data['improvement_vs_ilvl82_pct']:+.1f}% | "
            f"vs ilvl 84: {data['improvement_vs_ilvl84_pct']:+.1f}%"
        )
        for trap in (data.get("dilution_traps_avoided") or [])[:5]:
            console.print(
                f"  Avoids ilvl {trap['unlock_ilvl']}+ dilution: {trap['family_id']} "
                f"(w={trap['avoided_weight']})"
            )

    _run_cli(json_output, _compute, _render)


@craft_app.command("semi-recipes")
def craft_semi_recipes_cmd(
    slot: Annotated[str, typer.Option("--slot", help="Equipment slot or exact base name.")],
    ilvl: Annotated[int, typer.Option("--ilvl", min=1)] = 82,
    json_output: JsonOpt = False,
) -> None:
    """List active Magic and Rare finishing recipes for this base."""
    from poe2brain.trade.finishing import semi_recipes

    def render(data: dict[str, Any]) -> None:
        for row in data["recipes"]:
            console.print(
                row["base_group"], row["rarity"], row["lever"], row["grant"] or row["kind"]
            )
            for omen in (*row["side_omens"].values(), *row["boss_omens"].values()):
                console.print(f"  {omen}")

    _run_cli(json_output, lambda: semi_recipes(_get_engine(), slot, ilvl), render)


@craft_app.command("omens")
def craft_omens_cmd(
    league: Annotated[
        str, typer.Option("--league", help="PoE2 league for live currency quotes.")
    ] = DEFAULT_LEAGUE,
    offline_prices: Annotated[
        bool,
        typer.Option(
            "--offline-prices/--live-prices",
            help="Use the last downloaded market snapshot, or fetch live quotes (default).",
        ),
    ] = False,
    include_legacy: Annotated[
        bool,
        typer.Option("--include-legacy/--active-only", help="Include legacy/removed omens."),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """List every PoE2 crafting Omen with modeled/unmodeled status, reason, and price."""

    def _compute() -> dict[str, Any]:
        return odds.execute_craft_omens(
            league=league,
            offline_prices=offline_prices,
            include_legacy=include_legacy,
        )

    def _render(data: dict[str, Any]) -> None:
        console.print(
            f"[bold cyan]PoE2 {data['patch']} Crafting Omens[/bold cyan] "
            f"({data['modeled_count']} modeled / {data['unmodeled_count']} unmodeled, "
            f"{data['price_source']})"
        )
        table = Table()
        table.add_column("Omen", style="bold")
        table.add_column("Modeled")
        table.add_column("Price (Ex)", justify="right")
        table.add_column("Reason / Operators")
        for row in data.get("omens") or []:
            px = f"{row['price_exalted']:,.2f}" if row.get("price_exalted") is not None else "-"
            status = "[green]yes[/green]" if row["modeled"] else "[dim]no[/dim]"
            table.add_row(row["name"], status, px, str(row.get("reason") or ""))
        console.print(table)

    _run_cli(json_output, _compute, _render)


@craft_app.command("orb-value")
def craft_orb_value_cmd(
    equip_slot: Annotated[str, typer.Option("--equip-slot")],
    orb: Annotated[str, typer.Option("--orb", help="Currency or Essence name.")],
    item_text: Annotated[str | None, typer.Option("--item-text", "--text")] = None,
    file_path: Annotated[Path | None, typer.Option("--file")] = None,
    omen: Annotated[list[str] | None, typer.Option("--omen")] = None,
    slot: str = "main",
    json_output: JsonOpt = False,
) -> None:
    """Evaluate weighted orb outcomes against pasted gear in a loaded PoB build."""
    from poe2brain.crafting.orb_value import execute_orb_value
    from poe2brain.mcp.common import ensure_pob_slot_loaded, get_build_service

    def compute() -> dict[str, Any]:
        text = _read_item_input(file_path=file_path, text=item_text)
        service = get_build_service()
        ensure_pob_slot_loaded(service, slot=slot, require_existing=True)
        return execute_orb_value(
            service,
            slot=slot,
            equip_slot=equip_slot,
            item_text=text,
            orb=orb,
            omens=omen,
        )

    def render(report: dict[str, Any]) -> None:
        console.print(report["method"])
        table = Table("Delta", "Expected", "P10", "P50", "P90", "Improvement")
        for metric in ("dps", "ehp"):
            summary = report["delta_" + metric]
            if summary:
                table.add_row(
                    metric.upper(),
                    *(f"{summary[k]:+,.2f}" for k in ("expected", "p10", "p50", "p90")),
                    f"{summary['chance_improved']:.2%}",
                )
            else:
                table.add_row(metric.upper(), "N/A")
        console.print(table)
        brick = report["chance_brick"]
        console.print(
            "Brick chance",
            f"{brick:.2%}" if brick is not None else "N/A",
            f"Unmodeled {report['unmodeled_mass']:.2%}",
        )

    _run_cli(json_output, compute, render)


practice_app = typer.Typer(help="Practice a seeded craft locally.", no_args_is_help=True)
craft_app.add_typer(practice_app, name="practice")


def _render_practice(report: dict[str, Any]) -> None:
    console.print(
        report["session"],
        report["rarity"],
        report["base"],
        "ilvl",
        report["ilvl"],
        "seed",
        report["seed"],
    )
    slots = report["occupancy"]
    console.print(
        f"{slots['explicit']} affixes, {slots['open_prefixes']} open prefixes, "
        f"{slots['open_suffixes']} open suffixes, {slots['fractured']} fractured, "
        f"{slots['desecrated']} desecrated, "
        f"{slots['open_sockets']}/{slots['rune_sockets']} open sockets"
    )
    for i, step in enumerate(report["history"]):
        console.print(i, step["action"], *step["omens"])
    for warning in report["warnings"]:
        console.print(warning)
    for i, mod in enumerate(report["mods"], 1):
        console.print(
            i,
            mod["side"],
            "pending" if mod["pending_mark"] else f"T{mod['tier']}" if mod["tier"] else "?",
            mod["text"],
            "locked" if mod["fractured"] else "",
        )
    table = Table("Side", f"Possible mods ({report['pool_rarity']})", "Weight")
    for group in report["pool"]:
        table.add_row(group["side"], group["family"], str(group["weight"]))
    console.print(table)


@practice_app.command("start")
def practice_start_cmd(
    session: str,
    base: Annotated[str, typer.Option("--base")],
    ilvl: Annotated[int, typer.Option("--ilvl")],
    mods: Annotated[list[str] | None, typer.Option("--mod", help="Existing rolled line.")] = None,
    rarity: Annotated[
        Literal["normal", "magic", "rare"] | None,
        typer.Option(help="Defaults to rare with mods, normal otherwise."),
    ] = None,
    seed: int | None = None,
    json_output: JsonOpt = False,
) -> None:
    """Start or reset a named practice session."""
    from poe2brain.crafting.practice import execute_practice

    _run_cli(
        json_output,
        lambda: execute_practice(
            _get_engine(),
            session=session,
            base=base,
            ilvl=ilvl,
            mods=mods,
            rarity=rarity,
            seed=seed,
        ),
        _render_practice,
    )


@practice_app.command("apply")
def practice_apply_cmd(
    session: str,
    currency: str,
    omen: Annotated[list[str] | None, typer.Option("--omen")] = None,
    mod_index: Annotated[
        int | None,
        typer.Option(
            "--mod-index", min=1, help="Mark this modifier (1-based). Use reforge to reveal."
        ),
    ] = None,
    exploit_mode: Annotated[
        bool, typer.Option("--exploit-mode", help="Allow locked mark transfer (未修复前可用).")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Roll one currency and save the result."""
    from poe2brain.crafting.practice import execute_practice

    _run_cli(
        json_output,
        lambda: execute_practice(
            _get_engine(),
            session=session,
            apply=currency,
            mod_index=mod_index,
            exploit_mode=exploit_mode,
            omens=omen,
        ),
        _render_practice,
    )


@practice_app.command("undo")
def practice_undo_cmd(session: str, json_output: JsonOpt = False) -> None:
    """Restore the previous item and roll position."""
    from poe2brain.crafting.practice import execute_practice

    _run_cli(
        json_output,
        lambda: execute_practice(
            _get_engine(),
            session=session,
            undo=True,
        ),
        _render_practice,
    )


@practice_app.command("show")
def practice_show_cmd(session: str, json_output: JsonOpt = False) -> None:
    """Show current modifiers, history and the available normal modifier pool."""
    from poe2brain.crafting.practice import execute_practice

    _run_cli(
        json_output,
        lambda: execute_practice(
            _get_engine(),
            session=session,
        ),
        _render_practice,
    )
