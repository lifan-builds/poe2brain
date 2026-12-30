# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def _price_text(val: float | None) -> str:
    return "N/A" if val is None else f"{val:,.2f}"


def require_text_for_socket_query(*args: Any, **kwargs: Any) -> Any:
    from poe2brain.knowledge.zh_aliases import require_text_for_socket_query as _impl

    return _impl(*args, **kwargs)


def execute_scan_arbitrage(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import trade_tools

    return dict(trade_tools.execute_scan_arbitrage(*args, **kwargs))


def get_economy_service() -> Any:
    from poe2brain.mcp import common

    return common.get_economy_service()


econ_app = typer.Typer(
    help="Live PoE2 currency & unique economy, arbitrage, boss EV, and farming (Exalted = 1.0).",
    no_args_is_help=True,
)


@econ_app.command("price")
def econ_price_cmd(
    query: Annotated[
        str, typer.Argument(help="Currency, Omen, Essence, Bone, Rune, Gem, or Unique name/slug.")
    ],
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    category: Annotated[
        str | None,
        typer.Option("--category", help="Use base for clean ilvl 80+, unique for named gear."),
    ] = None,
    json_output: JsonOpt = False,
    bypass_cache: Annotated[bool, typer.Option("--no-cache")] = False,
) -> None:
    """Look up live PoE2 CurrencyQuote normalized to {exalted, chaos, divine} (Exalted = 1.0)."""

    def _compute() -> dict[str, Any]:
        require_text_for_socket_query(query)
        econ = get_economy_service()
        snap = econ._ensure_snapshot(league, force_refresh=bypass_cache)
        rates = snap.rates
        quote = econ.get_price(query, league=league, category=category, snap=snap)
        if quote is None:
            raise KeyError(f"No market quote found for {query!r} in {league!r}.")
        out = quote.model_dump(mode="json")
        out.update(econ.get_snapshot_freshness(league, snap=snap))
        out["reference_rates"] = {
            "exalted": 1.0,
            "chaos_exalted": rates.chaos_exalted,
            "divine_exalted": rates.divine_exalted,
        }
        return out

    def _render(data: dict[str, Any]) -> None:
        if dist := data.get("distribution"):
            console.print(
                f"{dist['count_securable']} sellers | floor {dist['securable_min_exalted']} Ex"
            )
        div_str = f"{data['divine']:.4f} Div" if data.get("divine") is not None else "-"
        chg_str = f"{data['change_7d_pct']:+.1f}%" if data.get("change_7d_pct") is not None else "-"
        console.print(
            f"[bold cyan]{data['name']}[/bold cyan] ({data['league']} | {data['category']}): "
            f"[bold green]{data['exalted']:,.2f} Ex[/bold green] "
            f"({div_str} | 7d: {chg_str} | src: {data['source']})"
        )

    _run_cli(json_output, _compute, _render)


@econ_app.command("evaluate")
def econ_evaluate_cmd(
    spec: Annotated[
        str,
        typer.Argument(
            help=(
                "JSON string, .json file, or '-' (stdin) accepting `pob2 trade shopping-list "
                "--json`, `pob2 craft plan --json`, or `poe2brain` `candidates`/`craft_plan`."
            )
        ),
    ],
    budget: Annotated[
        str | None,
        typer.Option("--budget", help="Optional budget cap (e.g. '10d' or '500ex')."),
    ] = None,
    sort_by: Annotated[
        str,
        typer.Option(
            "--sort-by",
            help="Ranking metric: composite | dps_per_divine | ehp_per_divine | cost.",
        ),
    ] = "composite",
    stage: Annotated[
        str,
        typer.Option(
            "--stage",
            help="Farming stage for hours_to_fund benchmark: day1 | early | mid | endgame.",
        ),
    ] = "mid",
    div_per_hour: Annotated[
        float | None,
        typer.Option(
            "--div-per-hour",
            help="Override farming Div/hr rate for hours_to_fund (defaults to top strategy).",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force_refresh: Annotated[
        bool, typer.Option("--refresh", "--no-cache", help="Force live economy refresh.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Rank upgrades, ingest `pob2` shopping-list/craft plan JSON, and estimate farming hours."""
    import sys

    from poe2brain.mcp.trade_tools import execute_evaluate_upgrades
    from poe2brain.trade.upgrade_ev import is_pob2_craft_plan, is_pob2_shopping_list

    def _compute() -> dict[str, Any]:
        raw = spec.strip()
        if raw == "-":
            payload = json.loads(sys.stdin.read())
        elif raw.startswith(("{", "[")):
            payload = json.loads(raw)
        else:
            p = Path(raw).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Evaluation spec file not found: {spec}")
            payload = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            payload = {"candidates": payload}
        if not isinstance(payload, dict):
            raise ValueError("Evaluation spec must be a JSON object or candidate list.")

        candidates = payload.get("candidates")
        craft_plan = payload.get("craft_plan")
        shopping_list = payload.get("shopping_list")
        if candidates is None and craft_plan is None and shopping_list is None:
            if is_pob2_shopping_list(payload):
                shopping_list = payload
            elif is_pob2_craft_plan(payload):
                craft_plan = payload

        eff_league = league
        if league == DEFAULT_LEAGUE and isinstance(shopping_list, dict):
            sl_league = str(shopping_list.get("league") or "").strip()
            if sl_league:
                eff_league = sl_league

        return execute_evaluate_upgrades(
            candidates=candidates,
            craft_plan=craft_plan,
            shopping_list=shopping_list,
            budget=budget or payload.get("budget"),
            dps_weight=float(payload.get("dps_weight", 1.0)),
            ehp_weight=float(payload.get("ehp_weight", 0.5)),
            sort_by=sort_by,  # type: ignore[arg-type]
            farming_stage=str(payload.get("farming_stage") or stage).strip().lower(),  # type: ignore[arg-type]
            farming_div_per_hour=(
                div_per_hour
                if div_per_hour is not None
                else payload.get("farming_div_per_hour")
            ),
            league=eff_league,
            force_refresh=force_refresh,
        )

    def _render(data: dict[str, Any]) -> None:
        rates = data["reference_rates"]
        div_ex = rates["divine_exalted"]
        div_s = f"{div_ex:.1f} Ex" if div_ex is not None else "N/A"
        console.print(
            f"[bold cyan]Upgrade & Craft EV Evaluation[/bold cyan] — {data['league']} "
            f"(1 Div = {div_s})"
        )
        if fb := data.get("farming_benchmark"):
            console.print(
                f"  Farming Rate : {fb['estimated_div_per_hour']:.2f} Div/hr "
                f"({fb['strategy_name']} · stage={fb['stage']})"
            )
        if data.get("candidates"):
            tbl = Table(title="Ranked Upgrade Candidates")
            tbl.add_column("#", justify="right")
            tbl.add_column("Candidate", style="bold")
            tbl.add_column("Path", style="cyan")
            tbl.add_column("Cost (Div)", justify="right")
            tbl.add_column("Hrs", justify="right", style="yellow")
            tbl.add_column("DPS/Div", justify="right", style="green")
            tbl.add_column("EHP/Div", justify="right")
            for row in data["candidates"]:
                cost_s = (
                    f"{row['effective_cost_div']:.2f}"
                    if row.get("effective_cost_div") is not None
                    else "N/A"
                )
                hrs_s = (
                    f"{row['hours_to_fund']:.2f}h"
                    if row.get("hours_to_fund") is not None
                    else "-"
                )
                dps_s = (
                    f"{row['dps_per_divine']:,.1f}"
                    if row.get("dps_per_divine") is not None
                    else (
                        f"{row['dps_pct_per_divine']:.2f}%/d"
                        if row.get("dps_pct_per_divine") is not None
                        else "-"
                    )
                )
                ehp_s = (
                    f"{row['ehp_per_divine']:,.1f}"
                    if row.get("ehp_per_divine") is not None
                    else "-"
                )
                tbl.add_row(
                    str(row["rank"]),
                    row["name"],
                    row["recommended_acquisition"],
                    cost_s,
                    hrs_s,
                    dps_s,
                    ehp_s,
                )
            console.print(tbl)
        if sl := data.get("shopping_list_summary"):
            console.print(
                f"  Shopping List: uniques={_price_text(sl.get('uniques_total_div'))} Div | "
                f"consumables={_price_text(sl.get('consumables_total_div'))} Div | "
                f"known total={_price_text(sl.get('known_total_div'))} Div "
                f"({_price_text(sl.get('known_total_hours_to_fund'))} hrs)"
            )
        if cp := data.get("craft_plan"):
            mean_d = _price_text(cp.get("total_mean_div"))
            p80_d = _price_text(cp.get("total_p80_div"))
            p90_d = _price_text(cp.get("total_p90_div"))
            hrs_m = _price_text(cp.get("hours_to_fund_mean"))
            console.print(
                f"  Craft EV ({cp['name']}): mean={mean_d} Div ({hrs_m} hrs) | "
                f"P80={p80_d} Div | P90={p90_d} Div"
            )
            if bvc := cp.get("buy_vs_craft"):
                console.print(
                    f"  Buy-vs-Craft: {bvc['verdict']} "
                    f"(buy={_price_text(bvc.get('buy_price_div'))} Div, "
                    f"savings={_price_text(bvc.get('savings_div'))} Div)"
                )

    _run_cli(json_output, _compute, _render)


@econ_app.command("history")
def econ_history_cmd(
    item: Annotated[str, typer.Argument(help="Item name, currency slug, or Scout item ID.")],
    days: Annotated[int, typer.Option("--days", help="Days of hourly logs.")] = 7,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Show item or currency price history in Exalted Orbs."""
    from poe2brain.mcp.trade_tools import execute_price_history

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"{item} | {data['league']} | {data['source']}")
        table.add_column("Timestamp")
        table.add_column("Exalted")
        table.add_column("Quantity")
        for point in data["history"]:
            values = (point["timestamp"], point["price_exalted"], point["quantity"])
            table.add_row(*(str(value) if value is not None else "—" for value in values))
        console.print(table)

    _run_cli(json_output, lambda: execute_price_history(item, league=league, days=days), _render)


@econ_app.command("rate-limits")
def econ_rate_limits_cmd(json_output: JsonOpt = False) -> None:
    """Inspect observed GGG quotas and next available times without making requests."""
    from poe2brain.http import execute_rate_limits

    def _render(data: dict[str, Any]) -> None:
        if not data["rate_limits"]:
            console.print("No GGG rate limits observed.")
        for row in data["rate_limits"]:
            remaining = row["remaining"] if row["remaining"] is not None else "unknown"
            console.print(
                f"{row['host']} / {row['policy']}  {remaining} remaining  "
                f"next available {row['next_available_at']}"
            )

    _run_cli(json_output, execute_rate_limits, _render, suppress_update_notice=True)


@econ_app.command("rates")
def econ_rates_cmd(
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
    bypass_cache: Annotated[bool, typer.Option("--no-cache")] = False,
) -> None:
    """Show live Exalted / Chaos / Divine reference ratios and active PoE2 leagues."""

    def _compute() -> dict[str, Any]:
        econ = get_economy_service()
        rates = (
            econ.get_reference_rates(league, force_refresh=True)
            if bypass_cache
            else econ.get_reference_rates(league)
        )
        leagues = econ.list_leagues(force_refresh=True) if bypass_cache else econ.list_leagues()
        return {
            "rates": rates.model_dump(mode="json"),
            "leagues": [lg.model_dump(mode="json") for lg in leagues],
        }

    def _render(data: dict[str, Any]) -> None:
        r = data["rates"]
        div = f"{r['divine_exalted']:.1f}" if r["divine_exalted"] is not None else "-"
        chaos = f"{r['chaos_exalted']:.2f}" if r["chaos_exalted"] is not None else "-"
        ratio = f"{r['chaos_per_divine']:.2f}" if r["chaos_per_divine"] is not None else "-"
        console.print(
            f"[bold cyan]{r['league']} Reference Rates[/bold cyan] (Base: Exalted = 1.0): "
            f"1 Divine = [bold green]{div} Ex[/bold green] "
            f"({ratio} Chaos) | 1 Chaos = [bold]{chaos} Ex[/bold]"
        )

    _run_cli(json_output, _compute, _render)


@econ_app.command("scan")
def econ_scan_cmd(
    category: Annotated[
        str | None,
        typer.Option(
            "--category",
            help="Optional category filter (ritual, essences, abyss, runes, unique, etc.).",
        ),
    ] = None,
    min_volume_divine: Annotated[
        float, typer.Option("--min-volume-divine", help="Minimum exchange liquidity in Divines.")
    ] = 5.0,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max opportunities to return.")] = 20,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
    bypass_cache: Annotated[bool, typer.Option("--no-cache")] = False,
) -> None:
    """Scan high-liquidity PoE2 exchange movers, cross-source spreads, and chanceable Uniques."""

    def _compute() -> dict[str, Any]:
        econ = get_economy_service()
        snap = econ._ensure_snapshot(league, force_refresh=bypass_cache)
        rates = snap.rates
        opps = econ.scan_market_opportunities(
            snap=snap,
            league=league,
            category=category,
            min_volume_divine=min_volume_divine,
            limit=limit,
        )
        return {
            "league": league,
            "category": category,
            "min_volume_divine": min_volume_divine,
            "divine_exalted": rates.divine_exalted,
            "chaos_exalted": rates.chaos_exalted,
            "count": len(opps),
            "opportunities": [o.model_dump(mode="json") for o in opps],
        }

    def _render(data: dict[str, Any]) -> None:
        min_vol = data["min_volume_divine"]
        table = Table(title=f"Market Opportunities — {data['league']} (min vol={min_vol} Div)")
        table.add_column("Kind", style="cyan")
        table.add_column("Item", style="bold")
        table.add_column("Price (Ex)", justify="right")
        table.add_column("Vol (Div)", justify="right")
        table.add_column("7d %", justify="right")
        for opp in data.get("opportunities", []):
            vol_s = f"{opp['volume_divine']:.1f}" if opp.get("volume_divine") is not None else "-"
            chg_s = f"{opp['change_7d_pct']:+.1f}%" if opp.get("change_7d_pct") is not None else "-"
            table.add_row(opp["kind"], opp["name"], f"{opp['exalted']:,.1f}", vol_s, chg_s)
        console.print(table)

    _run_cli(json_output, _compute, _render)


@econ_app.command("replay")
def econ_replay_cmd(
    item: Annotated[str | None, typer.Argument(help="Item name or slug.")] = None,
    since: Annotated[str | None, typer.Option(help="Start day (UTC YYYY-MM-DD).")] = None,
    league: str = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Compare an item or rank movers from the first or specified day to the latest sample."""
    from poe2brain.mcp.trade_tools import execute_market_replay

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=f"{data['league']} — market replay (UTC)")
        table.add_column("Item")
        table.add_column(f"{data['since']} Ex", justify="right")
        table.add_column(f"{data['date']} Ex", justify="right")
        table.add_column("Change", justify="right")
        for row in data["items"]:
            pct = row["change_pct"]
            table.add_row(
                row["name"],
                _price_text(row["since_exalted"]),
                _price_text(row["exalted"]),
                f"{pct:+.2f}%" if pct is not None else "N/A",
            )
        console.print(table)
        if not data["since_updated_at"]:
            console.print(f"Missing {data['since']}. First day {data['first_available']}.")

    _run_cli(
        json_output,
        lambda: execute_market_replay(item=item, since=since, league=league),
        _render,
    )


@econ_app.command("bosses")
def econ_bosses_cmd(
    encounter: Annotated[
        str | None,
        typer.Option(
            "--encounter",
            help="Optional filter (arbiter, xesht, simulacrum, king, olroth, sekhema, chaos).",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force_refresh: Annotated[
        bool, typer.Option("--refresh", "--no-cache", help="Force live economy refresh.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Compare live PoE2 Pinnacle Boss & Trial entry costs against chase unique drops."""

    def _compute() -> dict[str, Any]:
        econ = get_economy_service()
        return econ.compare_boss_ev(
            league=league,
            encounter=encounter,
            force_refresh=force_refresh,
        )

    def _render(data: dict[str, Any]) -> None:
        div_ex = data["divine_exalted"]
        table = Table(
            title=f"Pinnacle Boss & Trial Ticket EV — {data['league']} (1 Div = {div_ex:.0f} ex)"
        )
        table.add_column("Encounter", style="bold cyan")
        table.add_column("Entry (Div)", justify="right")
        table.add_column("Top Drop", style="green")
        table.add_column("Drop (Div)", justify="right")
        table.add_column("Ratio", justify="right")
        table.add_column("Variance")
        for enc in data.get("encounters", []):
            ent_s = (
                f"{enc['entry_cost_divine']:.2f}"
                if enc.get("entry_cost_divine") is not None
                else "N/A"
            )
            drp_s = (
                f"{enc['top_standard_drop_divine']:.2f}"
                if enc.get("top_standard_drop_divine") is not None
                else "-"
            )
            rat_s = (
                f"{enc['jackpot_to_ticket_ratio']:.1f}x"
                if enc.get("jackpot_to_ticket_ratio") is not None
                else "-"
            )
            table.add_row(
                enc["name"],
                ent_s,
                enc.get("top_standard_drop") or "-",
                drp_s,
                rat_s,
                enc["variance"],
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@econ_app.command("farming")
def econ_farming_cmd(
    stage: Annotated[
        str,
        typer.Option("--stage", help="League progression stage: day1 | early | mid | endgame."),
    ] = "early",
    budget: Annotated[
        str | None,
        typer.Option("--budget", help="Starting capital in Exalted or Divines (e.g. '100', '5d')."),
    ] = None,
    focus: Annotated[
        str,
        typer.Option("--focus", help="Farming preference: balanced | steady | jackpot | speed."),
    ] = "balanced",
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force_refresh: Annotated[
        bool, typer.Option("--refresh", "--no-cache", help="Force live economy refresh.")
    ] = False,
    atlas_points: Annotated[
        int | None, typer.Option(min=0, help="Plan Atlas passives for each farming loop.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Rank PoE2 league-start & Atlas farming loops with live prices."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.trade_tools import execute_farming_strategy

        return execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            league=league,
            force_refresh=force_refresh,
            atlas_points=atlas_points,
        )

    def _render(data: dict[str, Any]) -> None:
        div_ex = data["divine_exalted"]
        table = Table(
            title=(
                f"PoE2 Farming Strategies — {data['league']} "
                f"(stage={data['stage']} | focus={data['focus']} | 1 Div = {div_ex:.0f} ex)"
            )
        )
        table.add_column("#", justify="right")
        table.add_column("Strategy", style="bold cyan")
        table.add_column("Score", justify="right", style="green")
        table.add_column("Atlas Master", style="yellow")
        table.add_column("Top Drop", style="magenta")
        table.add_column("Variance")
        for s in data.get("strategies", []):
            top_drop = (
                f"{s['top_payout_item']} ({s['top_payout_divine']:.1f}d)"
                if s.get("top_payout_item") and s.get("top_payout_divine") is not None
                else "-"
            )
            table.add_row(
                str(s["rank"]),
                s["name"],
                f"{s['score']:.1f}",
                s["atlas_master"],
                top_drop,
                s["variance"],
            )
        console.print(table)
        for strategy in data["strategies"]:
            if plan := strategy.get("atlas_plan"):
                names = " → ".join(node["name"] for node in plan["nodes"])
                console.print(f"#{strategy['rank']} ({plan['point_cost']} pts) {names}")

    _run_cli(json_output, _compute, _render)


@econ_app.command("chain")
def econ_chain_cmd(
    chain: Annotated[list[str], typer.Argument(help="Currencies in exchange order.")],
    budget: Annotated[
        str | None, typer.Option(help="Ex or Divine, default one starting unit.")
    ] = None,
    gold: Annotated[int | None, typer.Option(help="Available Gold.")] = None,
    league: str = DEFAULT_LEAGUE,
    live_books: bool = True,
    json_output: JsonOpt = False,
) -> None:
    """Quote an exchange chain and its net value in Exalted and fees in Gold."""

    def render(report: dict[str, Any]) -> None:
        table = Table("From", "To", "Rate", "Received", "Gold", "Fetched", "Flags")
        for leg in report["legs"]:
            table.add_row(
                leg["from"],
                leg["to"],
                *(
                    str(leg[k]) if leg[k] is not None else "N/A"
                    for k in ("rate", "received", "gold_cost", "fetched_at")
                ),
                ", ".join(leg["flags"]),
            )
        console.print(table)
        console.print("Net profit (Ex)", report["net_profit_exalted"], "Gold", report["gold_cost"])
        if report["within_gold_budget"] is False:
            console.print("Exceeds Gold budget")

    _run_cli(
        json_output,
        lambda: execute_scan_arbitrage(
            chain=chain,
            budget=budget,
            gold=gold,
            league=league,
            live_books=live_books,
        ),
        render,
    )


@econ_app.command("arbitrage")
def econ_arbitrage_cmd(
    budget: Annotated[
        str | None,
        typer.Option(
            "--budget",
            help=(
                "Unified capital budget: e.g. '500' (Exalted) or '5d' (Divines). "
                "Caps scan investment or sets starting bankroll in ladder mode."
            ),
        ),
    ] = None,
    gold: Annotated[
        int | None,
        typer.Option(
            "--gold",
            help="Unified Gold cap (max/cycle in scan mode, or total Gold in ladder mode).",
        ),
    ] = None,
    min_volume_divine: Annotated[
        float,
        typer.Option("--min-volume-divine", help="Minimum leg liquidity in Divines."),
    ] = 2.0,
    min_roi_pct: Annotated[
        float, typer.Option("--min-roi-pct", help="Minimum gross ROI percentage.")
    ] = 5.0,
    max_investment_divine: Annotated[
        float | None,
        typer.Option("--max-investment-divine", help="Maximum per-cycle capital in Divines."),
    ] = None,
    max_gold: Annotated[
        int | None,
        typer.Option("--max-gold", help="Maximum Alva Gold tax per cycle."),
    ] = None,
    ladder_start_exalted: Annotated[
        float | None,
        typer.Option(
            "--ladder-start-exalted",
            help="Build a multi-rung compounding ladder starting from this Exalted bankroll.",
        ),
    ] = None,
    gold_budget: Annotated[
        int | None,
        typer.Option("--gold-budget", help="Total Gold budget for compounding ladder mode."),
    ] = None,
    ladder_target_divine: Annotated[
        float | None,
        typer.Option("--ladder-target-divine", help="Target bankroll in Divines for ladder mode."),
    ] = None,
    live_books: Annotated[
        bool,
        typer.Option(
            "--live-books/--no-live-books",
            help="Probe live online /api/trade2/exchange order books and triangular cycles.",
        ),
    ] = True,
    encounter_gated: Annotated[
        bool,
        typer.Option(
            "--encounter-gated/--no-encounter-gated",
            help="Include encounter-gated Kalguuran Remnant recipes alongside hideout plays.",
        ),
    ] = True,
    limit: Annotated[
        int | None, typer.Option("--limit", "-n", help="Maximum total opportunities.")
    ] = None,
    lane: Annotated[str | None, typer.Option(help="pure_exchange.")] = None,
    min_leg_volume_div: Annotated[
        float, typer.Option(help="Daily Div floor on each pure exchange leg.")
    ] = 150,
    max_picks: Annotated[
        int | None, typer.Option(help="Picks per lane (default 3, or --limit).")
    ] = None,
    pair_volumes: Annotated[
        Path | None, typer.Option(help="JSON of item-slug/currency to daily Div volume.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Scan PoE2 conversions/spreads or build a Gold-disciplined compounding ladder."""

    def _compute() -> dict[str, Any]:
        return execute_scan_arbitrage(
            lane=lane,
            min_leg_volume_div=min_leg_volume_div,
            max_picks=max_picks,
            pair_volumes_24h_div=json.loads(pair_volumes.read_text()) if pair_volumes else None,
            budget=budget,
            gold=gold,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold,
            starting_exalted=ladder_start_exalted,
            gold_budget=gold_budget,
            target_divine=ladder_target_divine,
            live_books=live_books,
            include_encounter_gated=encounter_gated,
            limit=limit,
            league=league,
        )

    def _render(data: dict[str, Any]) -> None:
        if "rungs" in data:
            table = Table(
                title=(
                    f"PoE2 Compounding Ladder — {data['league']} "
                    f"({data['starting_exalted']:.0f} Ex -> "
                    f"{data['final_bankroll_divine']:.2f} Div | "
                    f"Gold {data['total_gold_spent']:,}/{data['gold_budget']:,})"
                )
            )
            table.add_column("Rung", justify="right", style="cyan")
            table.add_column("Play", style="bold")
            table.add_column("Cycles", justify="right")
            table.add_column("End (Div)", justify="right", style="green")
            table.add_column("Gold Used", justify="right")
            for rg in data.get("rungs", []):
                table.add_row(
                    str(rg["rung_index"]),
                    f"{rg['title'][:60]}\n{rg['execution_depth_status']}",
                    f"{rg['cycles_executed']}x",
                    f"{rg['ending_bankroll_divine']:.2f}",
                    f"{rg['gold_spent_on_rung']:,}",
                )
            console.print(table)
            return

        chaos = data["chaos_exalted"]
        chaos_text = f"{chaos:.2f} Ex" if chaos is not None else "unknown"
        table = Table(
            title=(
                f"PoE2 Arbitrage Scanner — {data['league']} "
                f"(1 Div = {data['divine_exalted']:.1f} Ex, "
                f"1 Chaos = {chaos_text})"
            )
        )
        table.add_column("Lane / depth", style="cyan")
        table.add_column("Title", style="bold")
        table.add_column("Est. Div", justify="right", style="green")
        table.add_column("Ex / click", justify="right")
        table.add_column("ROI %", justify="right")
        table.add_column("Ex / 10k Gold", justify="right")
        for opp in data.get("opportunities", []):
            table.add_row(
                f"{opp['lane']}\n{opp['execution_depth_status']}"
                + ("\nInflation lag" if opp["inflation_guard"] else ""),
                str(opp["title"])[:64],
                f"{opp['gross_profit_divine']:+.2f}",
                f"{opp['profit_per_click_ex']:.2f}",
                f"{opp['roi_pct']:+.1f}%",
                f"{opp['profit_ex_per_10k_gold']:,.1f}",
            )
        console.print(table)
        for trap in data.get("trap_warnings", [])[:5]:
            console.print(
                f"  [yellow]Trap ({trap['kind']} — {trap['item_or_pair']}):[/yellow] "
                f"{trap['explanation']}"
            )

    _run_cli(json_output, _compute, _render)
