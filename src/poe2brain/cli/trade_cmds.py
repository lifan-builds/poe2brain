# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _read_item_input, _run_cli, console
from poe2brain.config import DEFAULT_LEAGUE, trade_league
from poe2brain.models.trade import BudgetObjective, BudgetOffer


def _ranking_text(row: dict[str, Any]) -> str:
    if row.get("attribute_score") is None:
        return ""
    value = " | Best value" if row["best_value"] else ""
    return f" | Score {row['attribute_score']:g} ({row['score_per_exalted']:g}/Ex){value}"


def _pct_text(val: float | None) -> str:
    return "N/A" if val is None else f"{val:+.1f}%"


def _render_curated_picks(data: dict[str, Any], *, title_prefix: str = "Curated Buy Picks") -> None:
    if "slots" in data:
        best_b = data.get("estimated_best_bundle_ex")
        bud_b = data.get("estimated_budget_bundle_ex")
        bundle_txt = (
            f" | Best bundle ~{best_b:g} Ex (Budget ~{bud_b:g} Ex)"
            if best_b is not None and bud_b is not None
            else ""
        )
        console.print(
            f"[bold cyan]{title_prefix} — Shopping List ({data['league']} | "
            f"{data['total_slots']} slots{bundle_txt})[/bold cyan]"
        )
        for slot_entry in data["slots"]:
            _render_curated_picks(slot_entry, title_prefix=f"Slot: {slot_entry['slot']}")
        if cart := data.get("joint_cart"):
            res_s = "/".join(f"{v:.0f}" for v in cart.get("resistances", {}).values())
            skipped = cart.get("skipped_slots") or []
            verdict = "OK" if cart["feasible"] else cart["status"].replace("_", " ").upper()
            scope = " for evaluated slots only" if skipped else ""
            console.print(
                f"[bold cyan]Joint cart[/bold cyan] {verdict}{scope} | "
                f"{cart['total_price_ex']:g} Ex | res {res_s or '?'} | "
                f"DPS {_pct_text(cart.get('dps_gain_pct'))} "
                f"EHP {_pct_text(cart.get('ehp_gain_pct'))}",
                markup=False,
            )
            if skipped:
                console.print(f"  Not simulated: {'; '.join(skipped)}", markup=False)
            unmeasured = [f"{k} unmeasured" for k in cart.get("unmeasured", [])]
            for line in [*cart.get("swaps", []), *cart.get("violations", []), *unmeasured]:
                console.print(f"  {line}", markup=False)
            if cart.get("equip_order"):
                console.print(f"  Equip order: {' -> '.join(cart['equip_order'])}", markup=False)
        for w in data.get("equip_order_warnings", []):
            console.print(f"  [yellow]Equip order:[/yellow] {w}")
        for rec in data.get("socketables", []):
            opts = "; ".join(
                f"{o['name']} x{o['sockets_filled']} {o['total_cost_ex']:g} Ex "
                f"(DPS {_pct_text(o.get('dps_gain_pct'))}, EHP {_pct_text(o.get('ehp_gain_pct'))})"
                for o in rec["options"]
            )
            console.print(
                f"  Sockets {rec['item_label']} ({rec['open_sockets']} open): "
                f"{rec.get('simulation_error') or opts or 'none'}",
                markup=False,
            )
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")
        return

    ms = data.get("market_summary") or {}
    lbl = data.get("target_label") or data.get("equipment_slot") or "Trade2"
    med_ex = ms.get("median_price_ex")
    med_s = f" | median {med_ex:g} Ex" if med_ex is not None else ""
    dp_s = " | dual-pass" if ms.get("dual_pass") else ""
    console.print(
        f"[bold cyan]{title_prefix} — {lbl}[/bold cyan] "
        f"(sampled {ms.get('fetched_count', 0)}, {ms.get('deduplicated_count', 0)} distinct"
        f"{med_s}{dp_s})"
    )
    if deal := data.get("craft_vs_buy"):
        console.print(
            f"  {deal['verdict'] or 'Insufficient quotes'} | "
            f"finished {deal['finished_floor_ex']} Ex | "
            f"expected craft {deal['expected_total_ex']} Ex | "
            f"savings {deal['savings_ex']} Ex"
        )
        if deal.get("lever"):
            console.print("  " + " + ".join([*deal["omens"], deal["lever"]]))
            console.print(f"  {deal['trade_url']}", markup=False)
    picks = data.get("top_picks") or []
    if not picks:
        console.print("  No eligible curated picks matched.")
    for pick in picks:
        div_s = f" ({pick['price_div']:.2f} Div)" if pick.get("price_div") is not None else ""
        fee_s = f", {pick['gold_fee']:,} Gold" if pick.get("gold_fee") is not None else ""
        seller = pick.get("seller_account") or pick.get("account_name") or "unknown"
        seller_s = f" @{seller}" if seller and seller != "unknown" else ""
        pob_s = (
            f" | PoB {pick['pob_gain_pct']:+.1f}% ({pick['gain_per_ex']:+.2f}%/Ex)"
            if pick.get("pob_gain_pct") is not None and pick.get("gain_per_ex") is not None
            else ""
        )
        disc_s = (
            f" | vs median {pick['discount_vs_median_pct']:+.0f}%"
            if pick.get("discount_vs_median_pct") is not None
            else ""
        )
        console.print(
            f"  #{pick['rank']} [{pick['pick_role']}] {pick['label']}{seller_s} — "
            f"{pick['price_ex']:g} Ex{div_s}{fee_s} | "
            f"Value {pick['value_score']:.1f} | Roll {pick['roll_percentile']:.0f}%{pob_s}{disc_s}",
            markup=False,
        )
        console.print(f"     {pick['why_best_value']}", markup=False)
        if pick.get("pin_verified") is not None:
            pin_state = "verified" if pick["pin_verified"] else "unverified"
            console.print(
                f"     Pin {pin_state}: {pick.get('pinned_match_count')} Trade2 match(es)",
                markup=False,
            )
        if pick.get("dead_mods"):
            console.print(f"     Dead mods: {'; '.join(pick['dead_mods'])}", markup=False)
        for line in pick.get("mods", ()):
            console.print(f"     {line}", markup=False)
        if plan := pick.get("socket_plan"):
            console.print(
                f"     {plan['socketable']} uses one socket, {plan['remaining_sockets']} left"
                f" | {plan['total_ex']:g} Ex including socket opportunity cost"
            )
        console.print(f"     Seller Search (Buy): {pick['buy_url']}", markup=False, soft_wrap=True)
        if url := pick.get("permanent_url"):
            console.print(f"     Anonymous search {url}", markup=False, soft_wrap=True)
    receipt = ms.get("verification_receipt", {})
    for comparison in receipt.get("gem_comparisons", ()):
        price = comparison["corrupted_ex"]
        corrupted = f"{price:g} Ex" if price is not None else "no eligible quote"
        console.print(
            f"  {comparison['gem']} Lv{comparison['gem_level']} {comparison['verdict']}"
            f" | clean + 4 GCP {comparison['clean_plus_4gcp_ex']:g} Ex"
            f" | corrupted {corrupted}"
        )
    if receipt:
        console.print(
            f"  {receipt['currency_basis']['source']} | rejected {receipt['rejected_by_reason']}"
            f" | unverified {', '.join(receipt['unverified_steps']) or 'none'}",
            markup=False,
        )
    fb_url = data.get("fallback_search_url") or data.get("trade_url")
    if fb_url:
        console.print(f"  Fallback search: {fb_url}", markup=False, soft_wrap=True)
    for w in data.get("warnings", []):
        console.print(f"  [yellow]Warning:[/yellow] {w}")


def Table(*args: Any, **kwargs: Any) -> Any:
    from rich.table import Table as _RichTable

    return _RichTable(*args, **kwargs)


def TypeAdapter(*args: Any, **kwargs: Any) -> Any:
    from pydantic import TypeAdapter as _PydanticTypeAdapter

    return _PydanticTypeAdapter(*args, **kwargs)


def require_text_for_socket_query(*args: Any, **kwargs: Any) -> Any:
    from poe2brain.knowledge.zh_aliases import require_text_for_socket_query as _impl

    return _impl(*args, **kwargs)


def parse_clipboard_item(*args: Any, **kwargs: Any) -> Any:
    from poe2brain.trade.item_parser import parse_clipboard_item as _impl

    return _impl(*args, **kwargs)


def parsed_item_to_pob2_text(*args: Any, **kwargs: Any) -> Any:
    from poe2brain.trade.item_parser import parsed_item_to_pob2_text as _impl

    return _impl(*args, **kwargs)


def execute_find_upgrades(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import trade_tools

    return dict(trade_tools.execute_find_upgrades(*args, **kwargs))


def execute_plan_upgrades(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import trade_tools

    return dict(trade_tools.execute_plan_upgrades(*args, **kwargs))


def execute_scan_arbitrage(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import trade_tools

    return dict(trade_tools.execute_scan_arbitrage(*args, **kwargs))


def execute_triage_dump(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import trade_tools

    return dict(trade_tools.execute_triage_dump(*args, **kwargs))


def get_economy_service() -> Any:
    from poe2brain.mcp import common

    return common.get_economy_service()


def get_trade_advisor() -> Any:
    from poe2brain.mcp import common

    return common.get_trade_advisor()


econ_app = typer.Typer(
    help="Pillar 3a: Live PoE2 currency & unique economy (Exalted = 1.0).",
    no_args_is_help=True,
)
trade_app = typer.Typer(
    help="Pillar 3b: PoE2 Ctrl+C item parser, price-checker, and live upgrade finder.",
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
        from poe2brain.mcp.trade_tools import require_live_market

        require_text_for_socket_query(query)
        require_live_market(league, query=query, category=category)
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
        from poe2brain.mcp.trade_tools import require_live_market

        require_live_market(league, query="rates")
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
        typer.Option(
            "--stage",
            help="League progression stage: day1 | early | mid | endgame.",
        ),
    ] = "early",
    budget: Annotated[
        str | None,
        typer.Option(
            "--budget",
            help="Optional starting capital in Exalted or Divines (e.g. '100', '5d').",
        ),
    ] = None,
    focus: Annotated[
        str,
        typer.Option(
            "--focus",
            help="Farming preference: balanced | steady | jackpot | speed.",
        ),
    ] = "balanced",
    slot: Annotated[
        str | None,
        typer.Option(
            "--slot",
            help="Optional persisted PoB2 slot (e.g. 'main') to score build fit, IIR, and safety.",
        ),
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    force_refresh: Annotated[
        bool, typer.Option("--refresh", "--no-cache", help="Force live economy refresh.")
    ] = False,
    atlas_points: Annotated[
        int | None, typer.Option(min=0, help="Plan Atlas passives for each farming loop.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Rank PoE2 league-start & Atlas farming loops with live prices & optional PoB2 fit."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.trade_tools import execute_farming_strategy

        return execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            slot=slot,
            league=league,
            force_refresh=force_refresh,
            atlas_points=atlas_points,
        )

    def _render(data: dict[str, Any]) -> None:
        div_ex = data["divine_exalted"]
        bp = data.get("build_profile")
        if bp:
            console.print(
                f"[bold cyan]Build Fit Profile ({bp['slot']}):[/bold cyan] "
                f"{bp['ascendancy']} Lv{bp['level']} {bp['main_skill']} | "
                f"DPS={bp['effective_dps']:,.0f} | EHP={bp['total_ehp']:,.0f} | "
                f"PhysMH={bp['phys_max_hit']:,.0f} | MS={bp['movement_speed_mod']:.2f}x | "
                f"IIR={bp['item_rarity_pct']:+.0f}%"
            )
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
    lane: Annotated[str | None, typer.Option(help="light_craft or pure_exchange.")] = None,
    min_leg_volume_div: Annotated[
        float, typer.Option(help="Daily Div floor on each pure exchange leg.")
    ] = 150,
    max_picks: Annotated[
        int | None, typer.Option(help="Picks per lane (default 3, or --limit).")
    ] = None,
    light_crafts: Annotated[
        Path | None,
        typer.Option(
            help="JSON array of kind, base, finished rows or finished_query and prices_ex."
        ),
    ] = None,
    pair_volumes: Annotated[
        Path | None, typer.Option(help="JSON of item-slug/currency to daily Div volume.")
    ] = None,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Scan PoE2 conversions/spreads or build a Gold-disciplined compounding ladder."""

    def _compute() -> dict[str, Any]:
        import json

        return execute_scan_arbitrage(
            lane=lane,
            min_leg_volume_div=min_leg_volume_div,
            max_picks=max_picks,
            light_crafts=json.loads(light_crafts.read_text()) if light_crafts else None,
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


@trade_app.command("parse")
def trade_parse_cmd(
    positional: Annotated[str | None, typer.Argument(help="Optional path or Ctrl+C text.")] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", "-f", help="Path to PoE2 Ctrl+C item file.")
    ] = None,
    text: Annotated[
        str | None, typer.Option("--text", "-t", help="Raw PoE2 Ctrl+C / Ctrl+Alt+C item text.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Parse PoE2 Ctrl+C / Ctrl+Alt+C clipboard text into ParsedItem and PoB2 text."""

    def _compute() -> dict[str, Any]:
        raw_txt = _read_item_input(file_path=file_path, text=text, positional=positional)
        assert raw_txt is not None
        parsed = parse_clipboard_item(raw_txt)
        out = parsed.model_dump(mode="json")
        out["pob_item_text"] = parsed_item_to_pob2_text(parsed)
        return out

    def _render(data: dict[str, Any]) -> None:
        title = (
            f"{data['name']} {data['base_type']}".strip() if data.get("name") else data["base_type"]
        )
        console.print(
            f"[bold cyan]{title}[/bold cyan] [{data['rarity']}] "
            f"(Class: {data.get('item_class')} | ilvl: {data.get('item_level')} | "
            f"Rune Sockets: {data.get('rune_sockets')})"
        )
        for m in data.get("mods", []):
            console.print(f"  [{m['domain']}] {m['raw_text']}")

    _run_cli(json_output, _compute, _render)


@trade_app.command("import-text")
def trade_import_text_cmd(
    positional: Annotated[str | None, typer.Argument(help="Text, path, or - for stdin.")] = None,
    file_path: Annotated[Path | None, typer.Option("--file", "-f")] = None,
    text: Annotated[str | None, typer.Option("--text", "-t")] = None,
    slot: Annotated[str, typer.Option("--slot", help="Loaded PoB2 build.")] = "main",
    json_output: JsonOpt = False,
) -> None:
    """Rank copied EN/CN Trade2 offers by PoB2 DPS change offline."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.trade_tools import execute_import_text

        raw = _read_item_input(file_path=file_path, text=text, positional=positional)
        assert raw is not None
        return execute_import_text(raw, slot)

    def _render(data: dict[str, Any]) -> None:
        for row in sorted(data["offers"], key=lambda r: r["rank"] or float("inf")):
            price = row.get("price_text", "unpriced")
            name = row.get("name") or row.get("base_type", "")
            label = f"#{row['rank']}" if row["rank"] else "Unranked"
            parts = [f"{label} (input {row['index']}) {name}", price]
            for metric in ("dps", "ehp"):
                value = row[f"{metric}_delta"]
                change = f"{value:+,.2f}" if value is not None else "n/a"
                parts.append(f"{metric.upper()} {change}")
            if row["error"]:
                parts.append(row["error"])
            console.print(" | ".join(parts + row["warnings"]), markup=False)

    _run_cli(json_output, _compute, _render, suppress_update_notice=True, prompt_realm=False)


@trade_app.command("check")
def trade_check_cmd(
    positional: Annotated[str | None, typer.Argument(help="Optional path or Ctrl+C text.")] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", "-f", help="Path to PoE2 Ctrl+C item file.")
    ] = None,
    text: Annotated[
        str | None, typer.Option("--text", "-t", help="Raw PoE2 Ctrl+C / Ctrl+Alt+C item text.")
    ] = None,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default (pass --include-whisper to include whispers).",
        ),
    ] = True,
    roll_tolerance: Annotated[
        float, typer.Option("--roll-tolerance", help="Minimum affix roll fraction (0.0..1.0).")
    ] = 0.9,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    slot: Annotated[
        str | None, typer.Option("--slot", help="PoB2 slot to evaluate the swap.")
    ] = None,
    match_level: Annotated[
        bool,
        typer.Option(
            "--match-level/--any-level",
            help="Compare leveling gear only with items needing at most its level + 5.",
        ),
    ] = True,
    match_attributes: Annotated[
        bool,
        typer.Option(
            "--match-attributes/--any-attributes",
            help="Compare armour and weapons only with bases needing the same attributes.",
        ),
    ] = True,
    own_account: Annotated[
        str | None,
        typer.Option(
            "--own-account",
            help="Your trade account(s), comma-separated; their listings are left out "
            "(default: POE2BRAIN_PLAYER_ACCOUNT).",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Price an item and optionally compare it to a loaded build."""

    def _compute() -> dict[str, Any]:
        raw_txt = _read_item_input(file_path=file_path, text=text, positional=positional)
        assert raw_txt is not None
        from poe2brain.mcp.trade_tools import execute_price_check

        return execute_price_check(
            raw_txt,
            league=league,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            slot=slot,
            match_level=match_level,
            match_attributes=match_attributes,
            own_account=own_account,
        )

    def _render(data: dict[str, Any]) -> None:
        if swap := data.get("swap"):
            console.print(
                f"{data['verdict']} | {swap['equipment_slot']} | "
                f"DPS {swap['full_dps_pct']:+.1f}% | EHP {swap['total_ehp_pct']:+.1f}%"
            )
        dist = data["distribution"]
        console.print(
            f"[bold cyan]Price Check ({data['league']})[/bold cyan] — "
            f"Est: [bold green]{data.get('estimated_exalted')} Ex[/bold green] "
            f"({data['total_matches']} total matches)"
        )
        min_ex = dist.get("securable_min_exalted") or dist.get("min_exalted")
        med_ex = dist.get("securable_median_exalted") or dist.get("median_exalted")
        n_list = dist["count_securable"] or dist["count_total"]
        if n_list:
            console.print(
                f"  Market range: min={min_ex} Ex | median={med_ex} Ex ({n_list} listings)"
            )
        if data.get("price_range_low_exalted") is not None:
            console.print(
                f"  Price range: {data['price_range_low_exalted']:g}–"
                f"{data['price_range_high_exalted']:g} Ex (confidence: {data['confidence']})"
            )
        for note in data.get("market_fit") or []:
            console.print(f"  {note}", markup=False)
        if data.get("query_strategy"):
            relax = int(data.get("relaxation_steps") or 0)
            relax_note = f" (relaxed {relax}x)" if relax > 0 else ""
            console.print(f"  Query strategy: {data['query_strategy']}{relax_note}")
        if data.get("matched_filters"):
            console.print(f"  Matched filters: {', '.join(data['matched_filters'])}", markup=False)
        if data.get("dropped_filters"):
            console.print(f"  Relaxed/pruned: {', '.join(data['dropped_filters'])}", markup=False)
        console.print(f"  Valued: {data['valued_at']}")
        for listing in data["listings"]:
            if listing["indexed_at"]:
                console.print(
                    f"  {listing['price_amount']:g} {listing['price_currency']} | "
                    f"Indexed: {listing['indexed_at']}",
                    markup=False,
                )
        if dist.get("count_whisper", 0) > 0:
            console.print(
                f"  Including whispers: min={dist.get('min_exalted')} Ex | "
                f"median={dist.get('median_exalted')} Ex ({dist['count_whisper']} whisper)"
            )
        if data.get("trade_url"):
            console.print(f"  Trade URL: {data['trade_url']}")
        for w in data.get("fixer_warnings", []):
            console.print(f"  [yellow]Fixer Warning:[/yellow] {w}")

    _run_cli(json_output, _compute, _render)


def _render_unfinished(report: dict[str, Any]) -> None:
    best = report["complete_min_exalted"]
    comparison = f"{best:g} Ex" if best is not None else "no complete offer sampled"
    console.print(f"  Complete ({report['strategy']}) — {comparison}")
    if report["reason"]:
        console.print(f"  {report['reason']}")
    for row in report["comparisons"]:
        cost = row["expected_finish_exalted"]
        estimate = (
            row["reason"]
            if cost is None
            else (
                f"{row['listing_exalted']:g} + {cost:.2f} = {row['expected_total_exalted']:.2f} Ex "
                f"({row['options'][0]['lever']}, {row['options'][0]['hit_probability']:.2%} hit)"
            )
        )
        console.print(
            f"  {row['listing_id']} {row['base_type']} | open {row['open_side']} "
            f"for {row['missing_stat']} | {estimate}",
            markup=False,
        )
        console.print(f"    {row['trade_url']}", markup=False)
    console.print(f"  {report['cost_basis']}")


@trade_app.command("upgrades")
def trade_upgrades_cmd(
    equip_slot: Annotated[
        str,
        typer.Option(
            "--equip-slot", help="Equipment slot (e.g. 'Weapon 1', 'Body Armour', 'Amulet')."
        ),
    ],
    max_exalted: Annotated[
        float | None, typer.Option("--max-exalted", help="Maximum budget in Exalted Orbs.")
    ] = 50.0,
    min_spirit: Annotated[
        int, typer.Option("--min-spirit", help="Minimum required Spirit on candidate items.")
    ] = 0,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default (pass --include-whisper to include whispers).",
        ),
    ] = True,
    slot: Annotated[str, typer.Option("--slot", help="Loaded PoB2 build slot name.")] = "main",
    build: Annotated[
        str | None,
        typer.Option("--build", help="Optional PoB2 code/URL/file to load into --slot first."),
    ] = None,
    objective: Annotated[
        str | None,
        typer.Option(
            "--objective",
            help=(
                "PoB2 ranking objective: FullDPS/dps, TotalEHP/ehp, or balanced "
                "(auto-balanced for armour/jewellery)."
            ),
        ),
    ] = None,
    stat: Annotated[
        list[str] | None,
        typer.Option(
            "--stat",
            help="Required item stat, e.g. 'movement speed >= 25' or '+80 to maximum Life'.",
        ),
    ] = None,
    sort: Annotated[
        str | None,
        typer.Option(
            "--sort", help="Sample by pdps_desc, dps_desc, weight_desc, ev_desc or price_asc."
        ),
    ] = None,
    no_pob: Annotated[
        bool,
        typer.Option("--no-pob", help="Rank capped trade candidates by their rolls without PoB2."),
    ] = False,
    include_semi_finished: Annotated[
        bool,
        typer.Option(
            "--include-semi-finished", help="Compare finished asks with expected crafting costs."
        ),
    ] = False,
    include_unfinished: Annotated[
        bool, typer.Option("--include-unfinished", help="Compare open affixes plus crafting cost.")
    ] = False,
    normalize_topoff: Annotated[
        bool,
        typer.Option(
            "--normalize-topoff/--no-normalize-topoff",
            help="Normalize uncrafted listings to +20% Quality & open Rune sockets.",
        ),
    ] = True,
    limit: Annotated[
        int, typer.Option("--limit", "-n", help="Max ranked listings to return.")
    ] = 10,
    curate: Annotated[
        bool,
        typer.Option(
            "--curate/--no-curate",
            help="Curate concise Top-K best stat/PoB-per-price picks with direct buy URLs.",
        ),
    ] = False,
    top_k: Annotated[
        int, typer.Option("--top-k", min=1, max=10, help="Number of curated picks to return.")
    ] = 3,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Query live trade2 for slot upgrades and rank candidates via PoB2 GetMiscCalculator()."""

    def _compute() -> dict[str, Any]:
        return execute_find_upgrades(
            equip_slot=equip_slot,
            max_exalted=max_exalted,
            min_spirit=min_spirit,
            securable_only=securable_only,
            slot=slot,
            build_source=build,
            objective=objective,
            stat_filters=stat,
            no_pob=no_pob,
            sort=sort,
            normalize_craft_topoff=normalize_topoff,
            include_semi_finished=include_semi_finished,
            include_unfinished=include_unfinished,
            limit=limit,
            curate=curate,
            top_k=top_k,
            league=league,
        )

    def _render(data: dict[str, Any]) -> None:
        if data.get("unfinished"):
            _render_unfinished(data["unfinished"])
        if curate and "top_picks" in data:
            _render_curated_picks(data, title_prefix="Curated Slot Upgrade Picks")
            return
        if "candidates" in data:
            max_ex = data.get("max_price_exalted")
            tot_m = data["total_market_matches"]
            console.print(
                f"[bold cyan]Live PoB2 Upgrades — {data['equipment_slot']}[/bold cyan] "
                f"(budget <= {max_ex} Ex | broad search matches={tot_m})"
            )
            if data.get("trade_url"):
                console.print(f"  Trade URL: {data['trade_url']}")
            for cand in data["candidates"]:
                lst = cand["listing"]
                diff = cand["upgrade_diff"]
                fee_s = f", Gold fee={lst['fee']}" if lst.get("fee") is not None else ""
                item_lbl = f"{lst.get('item_name') or ''} {lst['base_type']}".strip()
                topoff_s = ""
                if plan := cand.get("finishing_plan"):
                    steps = " + ".join([*plan["omens"], plan["lever"]])
                    topoff_s = f" | {steps} @ {plan['expected_total_ex']:.2f} Ex expected"
                if cand.get("top_off_applied"):
                    all_in = cand.get("effective_total_cost_exalted")
                    steps = ", ".join(cand["top_off_applied"])
                    topoff_s = f" | Top-off ({steps}) @ {all_in} Ex"
                console.print(
                    f"  #{cand['rank']} [{lst['sale_type']}] {item_lbl} — "
                    f"[bold green]{lst['price_exalted']} Ex[/bold green]{fee_s} | "
                    f"Effective DPS {diff['full_dps_pct']:+.1f}% "
                    f"({diff['full_dps_delta']:+,.1f}) | "
                    f"EHP {diff['total_ehp_pct']:+.1f}%{topoff_s}"
                )
                if cand.get("best_value"):
                    console.print("     Best gain per Ex")
                if cand["trade_url"] != data["trade_url"]:
                    console.print(f"     {cand['trade_url']}")
        else:
            console.print(
                f"[bold cyan]Trade Candidates — {data.get('equipment_slot')}[/bold cyan] "
                f"({len(data.get('listings', []))} fetched, url={data.get('trade_url')})"
            )
            for lst in data.get("listings", [])[:10]:
                item_lbl = f"{lst.get('item_name') or ''} {lst['base_type']}".strip()
                fee = f", {lst['fee']:,} Gold" if lst.get("fee") is not None else ""
                console.print(
                    f"  • [{lst['sale_type']}] {item_lbl} — {lst['price_exalted']} Ex{fee}"
                    + _ranking_text(lst),
                    markup=False,
                )

    _run_cli(json_output, _compute, _render)


@trade_app.command("plan")
def trade_plan_cmd(
    budget: Annotated[
        list[str] | None,
        typer.Option("--budget", help="Exalted or Divine budget. Optional for owned items."),
    ] = None,
    floor: Annotated[
        list[str] | None, typer.Option("--floor", help="Minimum PoB stat, e.g. Life=4000. Repeat.")
    ] = None,
    offers: Annotated[
        Path | None, typer.Option("--offers", help="JSON array. Omit price_exalted for owned gear.")
    ] = None,
    equip_slot: Annotated[
        list[str] | None,
        typer.Option("--equip-slot", help="Focus a slot. Omit to scan equipped gear."),
    ] = None,
    slot: Annotated[str, typer.Option("--slot", help="Saved PoB2 build slot.")] = "main",
    include_unfinished: Annotated[
        bool, typer.Option("--include-unfinished", help="Compare open affixes plus crafting cost.")
    ] = False,
    objective: Annotated[
        BudgetObjective, typer.Option("--objective", help="Maximize effective DPS or EHP.")
    ] = "dps",
    league: Annotated[
        str, typer.Option("--league", help="League for live international listings.")
    ] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Find the best PoB2 gear combination from the sampled offers for each budget."""

    def _compute() -> dict[str, Any]:
        supplied = (
            TypeAdapter(list[BudgetOffer]).validate_json(offers.read_bytes()) if offers else None
        )
        floors = {}
        for entry in floor or []:
            stat, sep, minimum = entry.replace(">=", "=").partition("=")
            if not sep:
                raise ValueError("Expected --floor Stat=value")
            floors[stat.strip()] = float(minimum)
        return execute_plan_upgrades(
            slot=slot,
            offers=supplied,
            equip_slots=equip_slot,
            include_unfinished=include_unfinished,
            budgets=budget,
            floors=floors or None,
            objective=objective,
            league=league,
        )

    def _render(data: dict[str, Any]) -> None:
        source = data["offer_source"]
        if source["kind"] == "international_trade2":
            console.print(f"International buyout sample in {source['league']}", markup=False)
            for search in source["searches"]:
                count = f"{search['market_matches']:,}" + (
                    "+" if search["market_matches_inexact"] else ""
                )
                console.print(
                    f"  {search['slot']}  {search['offers_sampled']} sampled from {count} matches",
                    markup=False,
                )
                if search.get("weighted_url"):
                    console.print(f"    [link={search['weighted_url']}]Weighted Trade2[/link]")
                if search.get("unfinished"):
                    _render_unfinished(search["unfinished"])
        else:
            console.print(f"{data['offers_received']} supplied offers")
        for check in data["floor_checks"]:
            if check["best_stats"] is None:
                console.print(f"No feasible combination at {check['budget_exalted']:g} Ex.")
            if check["binding_constraints"]:
                console.print(check)
        for plan in data["plans"]:
            console.print(
                f"[bold]{plan['budget_exalted']:g} Ex budget[/bold]  "
                f"{plan['spent_exalted']:g} Ex spent  "
                f"DPS {plan['effective_dps']:,.1f} ({plan['dps_delta']:+,.1f})  "
                f"EHP {plan['total_ehp']:,.1f} ({plan['ehp_delta']:+,.1f})"
            )
            for rank in plan.get("slot_ranking", []):
                console.print(
                    f"  {rank['slot']}  DPS {rank['dps_delta']:+,.1f}  "
                    f"EHP {rank['ehp_delta']:+,.1f}  {rank['price_exalted']:g} Ex"
                )
            if not plan["picks"]:
                console.print("  Keep the current equipment.")
            for pick in plan["picks"]:
                fee = f", {pick['gold_fee']:,} Gold" if pick["gold_fee"] is not None else ""
                cost = pick["price_exalted"]
                price = f"{cost:g} Ex" if cost is not None else "owned"
                if pick["price_amount"] is not None and pick["price_currency"] not in (
                    None,
                    "exalted",
                ):
                    price = f"{pick['price_amount']:g} {pick['price_currency']} ({price})"
                console.print(
                    f"  {pick['slot']}  {pick['label'] or pick['listing_id']}  "
                    f"{price}{fee}  [{pick['listing_id']}]",
                    markup=False,
                )
                if pick["trade_url"]:
                    console.print(f"    {pick['trade_url']}", markup=False, soft_wrap=True)

    _run_cli(json_output, _compute, _render)


stash_app = typer.Typer(help="Local history of pasted stash dumps.", no_args_is_help=True)
trade_app.add_typer(stash_app, name="stash")


def _price_text(value: float | None) -> str:
    return f"{value:,}" if value is not None else "N/A"


def _render_stash_diff(diff: dict[str, Any] | None) -> None:
    if diff is None:
        console.print("No earlier dump for this league.")
        return
    console.print(f"{diff['before']['timestamp']} → {diff['after']['timestamp']}")
    table = Table(title=f"Value change (Ex)  {_price_text(diff['delta_exalted'])}")
    for column in ("Item", "Units", "Quantity (Ex)", "Price (Ex)"):
        table.add_column(column)
    for row in diff["changes"]:
        table.add_row(
            row["name"],
            f"{row['quantity_delta']:+d}",
            _price_text(row["quantity_effect_exalted"]),
            _price_text(row["price_effect_exalted"]),
        )
    table.add_row(
        "Total",
        "",
        _price_text(diff["quantity_effect_exalted"]),
        _price_text(diff["price_effect_exalted"]),
    )
    console.print(table)


@stash_app.command("track")
def stash_track_cmd(
    positional: Annotated[str | None, typer.Argument(help="Paste, file or - for stdin.")] = None,
    file_path: Annotated[Path | None, typer.Option("--file", "-f")] = None,
    text: Annotated[str | None, typer.Option("--text", "-t")] = None,
    live_trade: bool = True,
    league: str = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Save a priced dump locally and compare it with the previous one in this league."""

    def _compute() -> dict[str, Any]:
        raw = _read_item_input(file_path=file_path, text=text, positional=positional)
        return execute_triage_dump(items=raw, league=league, live_trade=live_trade, track=True)[
            "stash"
        ]

    def _render(data: dict[str, Any]) -> None:
        console.print(f"Saved {data['timestamp']}  {_price_text(data['total_exalted'])} Ex")
        _render_stash_diff(data["diff"])

    _run_cli(json_output, _compute, _render)


@stash_app.command("history")
def stash_history_cmd(league: str = DEFAULT_LEAGUE, json_output: JsonOpt = False) -> None:
    """Show saved totals and quote timestamps for one league."""
    from poe2brain.trade.stash import stash_history

    def _render(data: dict[str, Any]) -> None:
        table = Table(title=data["league"])
        for column in ("Timestamp", "Fetched", "Units", "Unpriced", "Total (Ex)"):
            table.add_column(column)
        for row in data["history"]:
            table.add_row(
                row["timestamp"],
                row["fetched_at"] or "N/A",
                str(row["quantity"]),
                str(row["unpriced_quantity"]),
                _price_text(row["total_exalted"]),
            )
        console.print(table)

    _run_cli(json_output, lambda: stash_history(trade_league(league)), _render)


@stash_app.command("diff")
def stash_diff_cmd(
    compare_to: Annotated[str, typer.Option(help="previous or a saved timestamp.")] = "previous",
    league: str = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Compare the latest saved dump with an earlier one, using their saved prices."""
    from poe2brain.trade.stash import stash_history

    _run_cli(
        json_output,
        lambda: stash_history(trade_league(league), compare_to),
        lambda data: _render_stash_diff(data["diff"]),
    )


@trade_app.command("triage")
def trade_triage_cmd(
    positional: Annotated[
        str | None, typer.Argument(help="Optional path or multi-item Ctrl+C dump text.")
    ] = None,
    file_path: Annotated[
        Path | None, typer.Option("--file", "-f", help="Path to multi-item PoE2 Ctrl+C dump file.")
    ] = None,
    text: Annotated[
        str | None, typer.Option("--text", "-t", help="Multi-item PoE2 Ctrl+C clipboard dump text.")
    ] = None,
    min_exalted: Annotated[
        float,
        typer.Option("--min-exalted", help="Minimum Exalted threshold before salvage/vendor."),
    ] = 5.0,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Query buyout listings by default (pass --include-whisper to include whispers).",
        ),
    ] = True,
    live_trade: Annotated[
        bool,
        typer.Option(
            "--live-trade/--no-live-trade",
            help="Query live trade2 for non-currency equipment/gems/tablets.",
        ),
    ] = True,
    roll_tolerance: Annotated[
        float, typer.Option("--roll-tolerance", help="Minimum affix roll fraction (0.0..1.0).")
    ] = 0.9,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    match_level: Annotated[
        bool,
        typer.Option(
            "--match-level/--any-level",
            help="Compare leveling gear only with items needing at most its level + 5.",
        ),
    ] = True,
    match_attributes: Annotated[
        bool,
        typer.Option(
            "--match-attributes/--any-attributes",
            help="Compare armour and weapons only with bases needing the same attributes.",
        ),
    ] = True,
    own_account: Annotated[
        str | None,
        typer.Option(
            "--own-account",
            help="Your trade account(s), comma-separated; their listings are left out "
            "(default: POE2BRAIN_PLAYER_ACCOUNT).",
        ),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Batch price-check & classify a dump tab of mixed PoE2 Ctrl+C items into 4 action buckets."""

    def _compute() -> dict[str, Any]:
        raw_dump = _read_item_input(file_path=file_path, text=text, positional=positional)
        assert raw_dump is not None
        return execute_triage_dump(
            items=raw_dump,
            min_exalted=min_exalted,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            live_trade=live_trade,
            league=league,
            match_level=match_level,
            match_attributes=match_attributes,
            own_account=own_account,
        )

    def _render(data: dict[str, Any]) -> None:
        div_lbl = (
            f" (~{data['total_estimated_divine']:.2f} Div)"
            if data.get("total_estimated_divine") is not None
            else ""
        )
        table = Table(
            title=(
                f"Quad-Tab Dump Triage — {data['league']} "
                f"({data['total_items']} items | "
                f"Total Est: {_price_text(data['total_estimated_exalted'])} Ex{div_lbl})"
            )
        )
        table.add_column("#", justify="right", style="dim")
        table.add_column("Bucket", style="cyan")
        table.add_column("Item", style="bold")
        table.add_column("Est (Ex)", justify="right", style="green")
        table.add_column("Next Step")
        for ent in data.get("entries", []):
            est_s = (
                f"{ent['estimated_total_exalted']:,.1f}"
                if ent.get("estimated_total_exalted") is not None
                else "-"
            )
            if ent.get("confidence") == "low" and ent.get("estimated_total_exalted") is not None:
                est_s += " (uncertain)"
            table.add_row(
                str(ent["index"] + 1),
                str(ent["bucket"]),
                str(ent["item_label"])[:46],
                est_s,
                str(ent["recommended_next_step"])[:72],
            )
        console.print(table)

    _run_cli(json_output, _compute, _render)


@trade_app.command("search")
@trade_app.command("link")
def trade_link_cmd(
    from_build: Annotated[
        str | None,
        typer.Option(
            "--from-build",
            help="PoB2 export or path. Use its stats for weighting and requirements.",
        ),
    ] = None,
    online: Annotated[bool | None, typer.Option("--online", help="In person, online.")] = None,
    securable: Annotated[
        bool | None, typer.Option("--securable", help="Instant buyout only.")
    ] = None,
    buyout_only: Annotated[
        bool | None, typer.Option("--buyout-only", help="Instant buyout only.")
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option(
            "--preset",
            "-p",
            help="Scenario preset (e.g. triple_flat_ring, ms_boots, craft_base, waystone_juice).",
        ),
    ] = None,
    category: Annotated[
        list[str] | None,
        typer.Option(
            "--category",
            "-c",
            help="Repeat for multiple slots. Multi-slot links default to offline.",
        ),
    ] = None,
    base_type: Annotated[
        str | None,
        typer.Option(
            "--base", "--base-type", help="Exact PoE2 base type (e.g. 'Breach Ring', 'Gemini Bow')."
        ),
    ] = None,
    unique_name: Annotated[
        str | None,
        typer.Option("--unique", help="Unique item name (e.g. 'Ingenuity', 'Headhunter')."),
    ] = None,
    rarity: Annotated[
        str | None,
        typer.Option("--rarity", help="Rarity: normal|magic|rare|unique|uniquefoil|nonunique."),
    ] = None,
    stat: Annotated[
        list[str] | None,
        typer.Option(
            "--stat",
            "-s",
            help=(
                "Required query:min[:max] (repeatable), e.g. 'life >= 80', 't1 chaos res', "
                "'fractured:flat fire', 'anoint Void'."
            ),
        ),
    ] = None,
    any_stat: Annotated[
        list[str] | None,
        typer.Option(
            "--any-stat",
            "--count-stat",
            help="COUNT-group stat (repeatable), paired with --min-any (e.g. 3 of 4 flat damages).",
        ),
    ] = None,
    min_any: Annotated[
        int | None,
        typer.Option(
            "--min-any", "--min-count", help="Minimum matches required from --any-stat group."
        ),
    ] = None,
    max_any: Annotated[
        int | None,
        typer.Option("--max-any", help="Maximum matches allowed from --any-stat group."),
    ] = None,
    count_group: Annotated[
        list[str] | None,
        typer.Option(
            "--count-group",
            help=(
                "JSON count group (repeatable), e.g. "
                '\'{"min":3,"stats":["flat phys","flat fire","flat cold","flat lightning"]}\'.'
            ),
        ),
    ] = None,
    weight_group: Annotated[
        list[str] | None,
        typer.Option(
            "--weight-group",
            help='Repeat for independent sums, e.g. {"stats":{"life":1},"min":50}.',
        ),
    ] = None,
    weight: Annotated[
        list[str] | None,
        typer.Option(
            "--weight",
            "-w",
            help="Weighted stat (repeatable), e.g. 'flat phys:1.5', 'flat fire*1.0'.",
        ),
    ] = None,
    min_weight: Annotated[
        float | None,
        typer.Option("--min-weight", help="Minimum weighted sum threshold for --weight group."),
    ] = None,
    max_weight: Annotated[float | None, typer.Option("--max-weight", help="Max weight.")] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", "--not-stat", "-x", help="Excluded NOT-group stat (repeatable)."),
    ] = None,
    min_ilvl: Annotated[int | None, typer.Option("--min-ilvl", help="Minimum item level.")] = None,
    max_ilvl: Annotated[int | None, typer.Option("--max-ilvl", help="Maximum item level.")] = None,
    min_quality: Annotated[
        int | None, typer.Option("--min-quality", help="Minimum quality %.")
    ] = None,
    max_quality: Annotated[int | None, typer.Option("--max-quality", help="Max quality.")] = None,
    min_dps: Annotated[
        float | None, typer.Option("--min-dps", help="Minimum total weapon DPS.")
    ] = None,
    max_dps: Annotated[float | None, typer.Option("--max-dps", help="Maximum total DPS.")] = None,
    min_pdps: Annotated[
        float | None, typer.Option("--min-pdps", help="Minimum physical DPS.")
    ] = None,
    max_pdps: Annotated[
        float | None, typer.Option("--max-pdps", help="Maximum physical DPS.")
    ] = None,
    min_edps: Annotated[
        float | None, typer.Option("--min-edps", help="Minimum elemental DPS.")
    ] = None,
    max_edps: Annotated[
        float | None, typer.Option("--max-edps", help="Maximum elemental DPS.")
    ] = None,
    min_aps: Annotated[
        float | None, typer.Option("--min-aps", help="Minimum attacks per second.")
    ] = None,
    max_aps: Annotated[
        float | None, typer.Option("--max-aps", help="Maximum attacks per second.")
    ] = None,
    min_crit: Annotated[
        float | None, typer.Option("--min-crit", help="Minimum critical hit chance.")
    ] = None,
    max_crit: Annotated[
        float | None, typer.Option("--max-crit", help="Maximum critical hit chance.")
    ] = None,
    min_ar: Annotated[int | None, typer.Option("--min-ar", help="Minimum Armour.")] = None,
    max_ar: Annotated[int | None, typer.Option("--max-ar", help="Maximum Armour.")] = None,
    min_block: Annotated[int | None, typer.Option("--min-block", help="Minimum Block.")] = None,
    max_block: Annotated[int | None, typer.Option("--max-block", help="Maximum Block.")] = None,
    min_ev: Annotated[int | None, typer.Option("--min-ev", help="Minimum Evasion.")] = None,
    max_ev: Annotated[int | None, typer.Option("--max-ev", help="Maximum Evasion.")] = None,
    min_es: Annotated[int | None, typer.Option("--min-es", help="Minimum Energy Shield.")] = None,
    max_es: Annotated[int | None, typer.Option("--max-es", help="Maximum Energy Shield.")] = None,
    min_spirit: Annotated[int | None, typer.Option("--min-spirit", help="Minimum Spirit.")] = None,
    max_spirit: Annotated[int | None, typer.Option("--max-spirit", help="Maximum Spirit.")] = None,
    min_rune_sockets: Annotated[
        int | None, typer.Option("--min-rune-sockets", help="Minimum augmentable sockets.")
    ] = None,
    max_rune_sockets: Annotated[
        int | None, typer.Option("--max-rune-sockets", help="Maximum augmentable sockets.")
    ] = None,
    min_sockets: Annotated[
        int | None, typer.Option("--min-sockets", help="Minimum total augment sockets.")
    ] = None,
    max_sockets: Annotated[
        int | None, typer.Option("--max-sockets", help="Maximum total augment sockets.")
    ] = None,
    min_empty_sockets: Annotated[
        int | None, typer.Option("--min-empty-sockets", help="Minimum augmentable/empty sockets.")
    ] = None,
    min_level: Annotated[
        int | None, typer.Option("--min-level", help="Minimum required level.")
    ] = None,
    max_level: Annotated[
        int | None, typer.Option("--max-level", help="Maximum required level.")
    ] = None,
    max_str: Annotated[
        int | None, typer.Option("--max-str", help="Maximum Strength requirement.")
    ] = None,
    max_dex: Annotated[
        int | None, typer.Option("--max-dex", help="Maximum Dexterity requirement.")
    ] = None,
    max_int: Annotated[
        int | None, typer.Option("--max-int", help="Maximum Intelligence requirement.")
    ] = None,
    min_map_tier: Annotated[
        int | None, typer.Option("--min-map-tier", help="Minimum Waystone tier.")
    ] = None,
    min_revives: Annotated[
        int | None, typer.Option("--min-revives", help="Minimum Waystone revives.")
    ] = None,
    min_pack_size: Annotated[
        int | None, typer.Option("--min-pack-size", help="Minimum Waystone pack size.")
    ] = None,
    min_map_bonus: Annotated[
        int | None, typer.Option("--min-map-bonus", help="Minimum Waystone drop chance %.")
    ] = None,
    gem_level: Annotated[int | None, typer.Option("--gem-level", help="Exact gem level.")] = None,
    gem_sockets: Annotated[
        int | None, typer.Option("--gem-sockets", help="Exact number of gem sockets.")
    ] = None,
    min_gem_level: Annotated[
        int | None, typer.Option("--min-gem-level", help="Minimum Gem level.")
    ] = None,
    max_gem_level: Annotated[
        int | None, typer.Option("--max-gem-level", help="Max gem level.")
    ] = None,
    min_gem_sockets: Annotated[
        int | None, typer.Option("--min-gem-sockets", help="Minimum Gem sockets.")
    ] = None,
    max_gem_sockets: Annotated[
        int | None, typer.Option("--max-gem-sockets", help="Max gem sockets.")
    ] = None,
    min_area_level: Annotated[
        int | None, typer.Option("--min-area-level", help="Minimum area level.")
    ] = None,
    corrupted: Annotated[
        str | None, typer.Option("--corrupted", help="yes, no or any. Bare flag means yes.")
    ] = None,
    uncorrupted: Annotated[
        bool, typer.Option("--uncorrupted", help="Only uncorrupted items.")
    ] = False,
    identified: Annotated[
        bool | None, typer.Option("--identified/--unidentified", help="Filter by identified state.")
    ] = None,
    fractured: Annotated[
        bool | None, typer.Option("--fractured/--no-fractured", help="Filter by fractured state.")
    ] = None,
    empty_prefix: Annotated[bool, typer.Option("--empty-prefix")] = False,
    empty_suffix: Annotated[bool, typer.Option("--empty-suffix")] = False,
    prefix_count: Annotated[
        str | None, typer.Option("--prefix-count", help="Affix count, e.g. 1..1.")
    ] = None,
    suffix_count: Annotated[
        str | None, typer.Option("--suffix-count", help="Affix count, e.g. 1..1.")
    ] = None,
    undesecrated: Annotated[bool, typer.Option("--undesecrated")] = False,
    unsanctified: Annotated[bool, typer.Option("--unsanctified")] = False,
    semi_finished_preset: Annotated[
        str | None,
        typer.Option(
            "--semi-finished-preset",
            help="magic_essence, exact1_alloy, open_desecrate or 3pref_battle.",
        ),
    ] = None,
    include_semi_finished: Annotated[
        bool,
        typer.Option(
            "--include-semi-finished", help="Compare finished asks with expected crafting costs."
        ),
    ] = False,
    desecrated: Annotated[
        bool | None,
        typer.Option("--desecrated/--no-desecrated", help="Filter by desecrated state."),
    ] = None,
    sanctified: Annotated[
        bool | None,
        typer.Option("--sanctified/--no-sanctified", help="Filter by sanctified state."),
    ] = None,
    mirrored: Annotated[
        bool | None, typer.Option("--mirrored/--no-mirrored", help="Filter by mirrored state.")
    ] = None,
    min_price: Annotated[
        str | None, typer.Option("--min-price", help="Minimum price (e.g. '10', '1d').")
    ] = None,
    max_price: Annotated[
        str | None, typer.Option("--max-price", help="Maximum price (e.g. '200', '5d', '50c').")
    ] = None,
    price_currency: Annotated[
        str | None,
        typer.Option("--currency", help="Explicit price currency (exalted|divine|chaos|mirror)."),
    ] = None,
    max_gold_fee: Annotated[
        int | None, typer.Option("--max-gold-fee", help="Maximum Instant Buyout Gold fee.")
    ] = None,
    indexed: Annotated[
        str | None,
        typer.Option("--indexed", help="Listing recency (1hour|3hours|12hours|1day|3days|1week)."),
    ] = None,
    collapse: Annotated[
        bool, typer.Option("--collapse", help="Collapse listings by seller account.")
    ] = False,
    status: Annotated[
        str,
        typer.Option(
            "--status", help="Listing status: securable|available|onlineleague|online|any."
        ),
    ] = "securable",
    sort: Annotated[
        str | None,
        typer.Option(
            "--sort",
            help=(
                "Capped equipment defaults to strongest rolls. Override with price_asc, "
                "price_desc, weight_desc, dps_desc, pdps_desc, edps_desc, es_desc, ar_desc, "
                "ev_desc, ilvl_desc or indexed_desc."
            ),
        ),
    ] = None,
    want: Annotated[
        list[str] | None,
        typer.Option(
            "--want",
            help="Bulk exchange item(s) you want (e.g. 'Divine Orb', 'Omen of Whittling').",
        ),
    ] = None,
    have: Annotated[
        list[str] | None,
        typer.Option("--have", help="Bulk exchange currency you pay with (e.g. 'Exalted Orb')."),
    ] = None,
    min_stock: Annotated[
        int | None, typer.Option("--min-stock", help="Minimum seller stock for bulk exchange.")
    ] = None,
    live: Annotated[
        bool | None,
        typer.Option(
            "--live/--offline",
            help=(
                "POST to GGG trade2 for a verified short URL + match count "
                "(or --offline for instant ?q= URL)."
            ),
        ),
    ] = None,
    adaptive: Annotated[
        bool, typer.Option("--adaptive", help="Aim for 10–35 buyouts with a weighted search.")
    ] = False,
    fetch_sample: Annotated[
        int,
        typer.Option(
            "--fetch-sample",
            help="Optional number of top listings (0-10) to preview alongside the link.",
        ),
    ] = 0,
    list_presets: Annotated[
        bool, typer.Option("--list-presets", help="List all built-in trade link presets.")
    ] = False,
    search_stats: Annotated[
        str | None,
        typer.Option(
            "--search-stats", help="Search official Trade2 stat IDs instead of building a link."
        ),
    ] = None,
    search_domain: Annotated[
        str,
        typer.Option(
            "--search-domain",
            help="Stat domain for --search-stats (explicit|pseudo|fractured|enchant|any).",
        ),
    ] = "explicit",
    curate: Annotated[
        bool,
        typer.Option(
            "--curate",
            help="Fetch and curate Top-K best stat-per-price picks with direct buy URLs.",
        ),
    ] = False,
    top_k: Annotated[
        int, typer.Option("--top-k", min=1, max=10, help="Number of curated picks to return.")
    ] = 3,
    open_browser: Annotated[
        bool, typer.Option("--open", help="Open the generated Trade2 URL in your default browser.")
    ] = False,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Generate a verified PoE2 Trade2 search or bulk exchange URL for any trade scenario."""

    def _compute() -> dict[str, Any]:
        import json as _json

        from poe2brain.mcp.trade_tools import execute_trade_link

        parsed_cg: list[dict[str, Any]] | None = None
        if count_group:
            parsed_cg = [_json.loads(raw_cg) for raw_cg in count_group]

        # Allow `--want "fire res >= 30"` as an ergonomic stat-filter alias when `--have`
        # is not passed (while preserving `--want <item> --have <currency>` for bulk exchange).
        eff_stats: list[str] | None = list(stat) if stat else None
        eff_exchange_want: list[str] | None = want
        if want and not have and min_stock is None:
            looks_like_stat = any(
                any(op in w for op in (">=", "<=", ">", "<", "=", ":")) for w in want
            )
            if looks_like_stat:
                eff_stats = [*(eff_stats or []), *want]
                eff_exchange_want = None

        if uncorrupted and corrupted is not None:
            raise ValueError("Choose --uncorrupted or --corrupted.")
        data = execute_trade_link(
            preset=preset,
            buyout_only=buyout_only,
            securable=securable,
            online=online,
            from_build=from_build,
            league=league,
            status=status,
            sort=sort,
            live=live,
            open_browser=open_browser,
            fetch_sample=fetch_sample,
            adaptive=adaptive,
            category=category,
            base_type=base_type,
            unique_name=unique_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_quality=min_quality,
            max_quality=max_quality,
            stats=eff_stats,
            any_stats=any_stat,
            min_any_match=min_any,
            max_any_match=max_any,
            count_groups=parsed_cg,
            weight_groups=[_json.loads(raw) for raw in weight_group] if weight_group else None,
            weighted_stats=weight,
            min_weight=min_weight,
            max_weight=max_weight,
            exclude_stats=exclude,
            min_dps=min_dps,
            max_dps=max_dps,
            min_pdps=min_pdps,
            max_pdps=max_pdps,
            min_edps=min_edps,
            max_edps=max_edps,
            min_aps=min_aps,
            max_aps=max_aps,
            min_crit=min_crit,
            max_crit=max_crit,
            min_ar=min_ar,
            min_block=min_block,
            max_block=max_block,
            max_ar=max_ar,
            min_ev=min_ev,
            max_ev=max_ev,
            min_es=min_es,
            max_es=max_es,
            min_spirit=min_spirit,
            max_spirit=max_spirit,
            min_sockets=min_sockets,
            max_sockets=max_sockets,
            max_rune_sockets=max_rune_sockets,
            min_rune_sockets=min_rune_sockets,
            min_empty_sockets=min_empty_sockets,
            max_level=max_level,
            min_level=min_level,
            max_str=max_str,
            max_dex=max_dex,
            max_int=max_int,
            min_map_tier=min_map_tier,
            min_revives=min_revives,
            min_pack_size=min_pack_size,
            min_map_bonus=min_map_bonus,
            gem_level=gem_level,
            gem_sockets=gem_sockets,
            min_gem_level=min_gem_level,
            max_gem_level=max_gem_level,
            min_gem_sockets=min_gem_sockets,
            max_gem_sockets=max_gem_sockets,
            min_area_level=min_area_level,
            corrupted=False if uncorrupted else corrupted,
            identified=identified,
            fractured=fractured,
            empty_prefix=empty_prefix,
            empty_suffix=empty_suffix,
            prefix_count=prefix_count,
            suffix_count=suffix_count,
            undesecrated=undesecrated,
            unsanctified=unsanctified,
            semi_finished_preset=semi_finished_preset,
            include_semi_finished=include_semi_finished,
            desecrated=desecrated,
            sanctified=sanctified,
            mirrored=mirrored,
            min_price=min_price,
            max_price=max_price,
            price_currency=price_currency,
            max_gold_fee=max_gold_fee,
            indexed=indexed,
            collapse_by_account=collapse,
            exchange_want=eff_exchange_want,
            exchange_have=have,
            min_stock=min_stock,
            list_presets=list_presets,
            search_stats=search_stats,
            search_domain=search_domain,
            curate=curate,
            top_k=top_k,
        )
        return data

    def _render(data: dict[str, Any]) -> None:
        from rich.table import Table

        if "top_picks" in data or "slots" in data:
            _render_curated_picks(data)
            return
        if "links" in data:
            for link in data["links"]:
                _render(link)
            return
        if "presets" in data:
            table = Table(title=f"PoE2 Trade2 Link Presets ({data['count']})")
            table.add_column("Preset", style="bold cyan")
            table.add_column("Category", style="yellow")
            table.add_column("Description")
            for p in data["presets"]:
                table.add_row(p["name"], p.get("category") or "any", p["description"])
            console.print(table)
            return

        if "stats" in data and "trade_url" not in data:
            table = Table(title=f"Trade2 Stat Matches for {data['query']!r} ({data['count']})")
            table.add_column("Domain", style="cyan")
            table.add_column("Stat Text", style="bold")
            table.add_column("Trade IDs", style="green")
            table.add_column("Score", justify="right")
            for h in data["stats"]:
                table.add_row(
                    h["domain"],
                    h["ref"],
                    ", ".join(h["trade_ids"]),
                    f"{h['score']:.1f}",
                )
            console.print(table)
            return

        verified_tag = (
            "[green]verified[/green]" if data.get("verified") else "[yellow]offline ?q=[/yellow]"
        )
        console.print(
            f"[bold cyan]PoE2 Trade2 Link[/bold cyan] ({verified_tag}) — {data['summary']}",
            markup=True,
        )
        if trace := data.get("convergence"):
            for step in trace["steps"]:
                console.print(
                    f"  Sum ≥ {step['min_weight']:g} · {step['floor_ex']:g} Ex floor"
                    f" · {step['count']} candidates"
                )
            if trace["inspected"] is not None:
                console.print(
                    f"  {trace['eligible_count']} of {trace['inspected']} inspected listings passed"
                )
        console.print(f"  URL: {data['trade_url']}", markup=False, soft_wrap=True)
        if (
            data.get("query_id")
            and data["trade_url"] != data["prefilled_url"]
            and any(group["type"] == "weight" for group in data["trade2_query"]["query"]["stats"])
        ):
            console.print(f"  Weighted URL: {data['prefilled_url']}", markup=False, soft_wrap=True)
        for rf in data.get("resolved_filters", []):
            bounds = []
            if rf.get("min") is not None:
                bounds.append(f">={rf['min']:g}")
            if rf.get("max") is not None:
                bounds.append(f"<={rf['max']:g}")
            if rf.get("weight") is not None:
                bounds.append(f"w={rf['weight']:g}")
            if rf.get("option") is not None:
                bounds.append(f"opt={rf['option']}")
            if rf.get("resolved_tier"):
                bounds.append(str(rf["resolved_tier"]))
            b_str = f" ({', '.join(bounds)})" if bounds else ""
            console.print(
                f"  [{rf['group_type']}/{rf['domain']}] {rf['label']}{b_str}", markup=False
            )
        if dist := data.get("distribution"):
            console.print(
                f"Sample ({dist['count_deduplicated']} sellers) | "
                f"floor {dist['min_exalted']} Ex | median {dist['median_exalted']} Ex"
            )
        for lst in data.get("sample_listings", []):
            fee_s = f", {lst['gold_fee']:,} Gold" if lst.get("gold_fee") is not None else ""
            console.print(
                f"  • [{lst['sale_type']}] {lst['label']} — {lst['price_amount']:g} "
                f"{lst['price_currency']} ({lst['price_exalted']:g} Ex{fee_s})"
                + _ranking_text(lst),
                markup=False,
            )
        for line in data.get("cn_filter_guide", []):
            console.print(f"  {line}", markup=False)
        for w in data.get("warnings", []):
            console.print(f"  [yellow]Warning:[/yellow] {w}")

    _run_cli(json_output, _compute, _render)


@trade_app.command("picks")
def trade_picks_cmd(
    include_semi_finished: Annotated[
        bool,
        typer.Option(
            "--include-semi-finished", help="Compare finished asks with expected crafting costs."
        ),
    ] = False,
    shopping_list: Annotated[
        Path | None,
        typer.Option(
            "--shopping-list",
            help="JSON array of multi-slot shopping targets to curate Top-K picks per slot.",
        ),
    ] = None,
    category: Annotated[
        list[str] | None,
        typer.Option("--category", "-c", help="Item category or slot (repeatable for multi-slot)."),
    ] = None,
    base_type: Annotated[
        str | None, typer.Option("--base", "--base-type", help="Exact PoE2 base or skill gem name.")
    ] = None,
    unique_name: Annotated[
        str | None, typer.Option("--unique", help="Unique item name (e.g. 'Belly of the Beast').")
    ] = None,
    preset: Annotated[
        str | None, typer.Option("--preset", "-p", help="Built-in trade search preset.")
    ] = None,
    rarity: Annotated[
        str | None, typer.Option("--rarity", help="Rarity filter (rare|unique|nonunique|etc.).")
    ] = None,
    stat: Annotated[
        list[str] | None,
        typer.Option("--stat", "-s", help="Required stat constraint, e.g. 'life >= 80'."),
    ] = None,
    any_stat: Annotated[
        list[str] | None, typer.Option("--any-stat", help="COUNT-group stat alternative.")
    ] = None,
    min_any: Annotated[
        int | None, typer.Option("--min-any", help="Minimum matches from --any-stat.")
    ] = None,
    weight: Annotated[
        list[str] | None,
        typer.Option("--weight", "-w", help="Desired stat weight, e.g. 'total res:2', 'life:1'."),
    ] = None,
    exclude: Annotated[
        list[str] | None, typer.Option("--exclude", "-x", help="Excluded stat modifier.")
    ] = None,
    from_build: Annotated[
        str | None,
        typer.Option("--from-build", "--build", help="Optional PoB2 build XML/code/path."),
    ] = None,
    slot: Annotated[
        str | None,
        typer.Option(
            "--slot",
            help="Target PoB2 equip slot (e.g. 'Body Armour', 'Weapon 1 Swap', 'Ring 1').",
        ),
    ] = None,
    pob_objective: Annotated[
        str | None,
        typer.Option(
            "--pob-objective",
            help=(
                "PoB2 objective: 'balanced', 'FullDPS', or 'TotalEHP' "
                "(auto-balanced for armour/hybrid)."
            ),
        ),
    ] = None,
    min_price: Annotated[
        str | None, typer.Option("--min-price", help="Minimum price (e.g. '5', '1d').")
    ] = None,
    max_price: Annotated[
        str | None,
        typer.Option("--max-price", "--budget", help="Maximum price cap (e.g. '50ex', '2d')."),
    ] = None,
    min_dps: Annotated[float | None, typer.Option("--min-dps", help="Minimum total DPS.")] = None,
    min_pdps: Annotated[
        float | None, typer.Option("--min-pdps", help="Minimum physical DPS.")
    ] = None,
    min_edps: Annotated[
        float | None, typer.Option("--min-edps", help="Minimum elemental DPS.")
    ] = None,
    min_ar: Annotated[int | None, typer.Option("--min-ar", help="Minimum Armour.")] = None,
    min_ev: Annotated[int | None, typer.Option("--min-ev", help="Minimum Evasion.")] = None,
    min_es: Annotated[int | None, typer.Option("--min-es", help="Minimum Energy Shield.")] = None,
    min_spirit: Annotated[int | None, typer.Option("--min-spirit", help="Minimum Spirit.")] = None,
    min_sockets: Annotated[
        int | None, typer.Option("--min-sockets", help="Minimum augment sockets.")
    ] = None,
    min_quality: Annotated[
        int | None, typer.Option("--min-quality", help="Minimum item/gem quality %.")
    ] = None,
    min_ilvl: Annotated[int | None, typer.Option("--min-ilvl", help="Minimum item level.")] = None,
    max_level: Annotated[
        int | None,
        typer.Option(
            "--max-req-level", "--max-level", help="Reject items above this required level."
        ),
    ] = None,
    gem_level: Annotated[int | None, typer.Option("--gem-level", help="Exact gem level.")] = None,
    min_gem_level: Annotated[
        int | None, typer.Option("--min-gem-level", help="Minimum gem level.")
    ] = None,
    gem_sockets: Annotated[
        int | None, typer.Option("--gem-sockets", help="Exact gem support sockets.")
    ] = None,
    min_gem_sockets: Annotated[
        int | None, typer.Option("--min-gem-sockets", help="Minimum gem support sockets.")
    ] = None,
    corrupted: Annotated[str | None, typer.Option("--corrupted", help="yes, no, or any.")] = None,
    uncorrupted: Annotated[
        bool, typer.Option("--uncorrupted", help="Only uncorrupted items.")
    ] = False,
    securable_only: Annotated[
        bool,
        typer.Option(
            "--securable-only/--include-whisper",
            help="Instant Buyout listings only by default.",
        ),
    ] = True,
    build_archetype: Annotated[
        str | None,
        typer.Option(
            "--build-archetype",
            help="JSON with defence, weapon_mode, damage_type, physical_thorns and optional "
            "fire_conversion (price_ex and socket_opportunity_cost_ex).",
        ),
    ] = None,
    equipped_item: Annotated[
        str | None,
        typer.Option(
            "--equipped-item",
            help="Equipped item as JSON with panel stats or mods for weighted comparison.",
        ),
    ] = None,
    allow_degraded_gems: Annotated[bool, typer.Option("--allow-degraded-gems")] = False,
    clean_gem_price_ex: Annotated[float | None, typer.Option("--clean-gem-price-ex", min=0)] = None,
    gcp_price_ex: Annotated[float | None, typer.Option("--gcp-price-ex", min=0)] = None,
    exclude_mods: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-mods", help="Reject items with this whole-word mod text, e.g. 'Thorns'."
        ),
    ] = None,
    exclude_bases: Annotated[
        list[str] | None, typer.Option("--exclude-bases", help="Reject this base type.")
    ] = None,
    require_any_stat: Annotated[
        list[str] | None,
        typer.Option(
            "--require-any-stat",
            help="Keep only items with at least one matching mod ('#' = any number).",
        ),
    ] = None,
    zero_dead_mods: Annotated[
        bool,
        typer.Option("--zero-dead-mods", help="Drop rare jewels with off-archetype mods."),
    ] = False,
    verify_pins: Annotated[
        bool,
        typer.Option(
            "--verify-pins", help="Tighten buy links until Trade2 shows exactly one match."
        ),
    ] = False,
    joint_cart: Annotated[
        bool,
        typer.Option(
            "--joint-cart",
            help="Multi-slot: check the full cart in PoB2 (75% res, attributes, Spirit).",
        ),
    ] = False,
    socket_budget: Annotated[
        float | None,
        typer.Option(
            "--socket-budget",
            help="Multi-slot: rank Runes/Soul Cores for open sockets at <= this Ex per unit.",
        ),
    ] = None,
    top_k: Annotated[
        int,
        typer.Option(
            "--top-k", "--max-picks", "-k", min=1, max=10, help="Curated Top-K picks to return."
        ),
    ] = 3,
    open_browser: Annotated[
        bool, typer.Option("--open", help="Open the #1 curated buy URL in your browser.")
    ] = False,
    league: Annotated[str, typer.Option("--league", help="PoE2 league name.")] = DEFAULT_LEAGUE,
    json_output: JsonOpt = False,
) -> None:
    """Curate Top-K best stat-per-price Softcore Trade picks (or a multi-slot shopping list)."""

    def _compute() -> dict[str, Any]:
        import json as _json

        from poe2brain.mcp.trade_tools import execute_trade_link

        if uncorrupted and corrupted is not None:
            raise ValueError("Choose --uncorrupted or --corrupted.")
        parsed_list: list[dict[str, Any]] | None = None
        if shopping_list is not None:
            raw_loaded = _json.loads(shopping_list.read_text(encoding="utf-8"))
            if not isinstance(raw_loaded, list):
                raise ValueError("--shopping-list must contain a JSON array of slot specs.")
            parsed_list = raw_loaded

        return dict(
            execute_trade_link(
                include_semi_finished=include_semi_finished,
                shopping_list=parsed_list,
                curate=True,
                top_k=top_k,
                preset=preset,
                category=category,
                base_type=base_type,
                unique_name=unique_name,
                rarity=rarity,
                stats=list(stat) if stat else None,
                any_stats=list(any_stat) if any_stat else None,
                min_any_match=min_any,
                weighted_stats=list(weight) if weight else None,
                exclude_stats=list(exclude) if exclude else None,
                from_build=from_build,
                slot=slot,
                pob_objective=pob_objective,
                min_price=min_price,
                max_price=max_price,
                min_dps=min_dps,
                min_pdps=min_pdps,
                min_edps=min_edps,
                min_ar=min_ar,
                min_ev=min_ev,
                min_es=min_es,
                min_spirit=min_spirit,
                min_sockets=min_sockets,
                min_quality=min_quality,
                min_ilvl=min_ilvl,
                max_level=max_level,
                gem_level=gem_level,
                min_gem_level=min_gem_level,
                gem_sockets=gem_sockets,
                min_gem_sockets=min_gem_sockets,
                corrupted=False if uncorrupted else corrupted,
                status="securable" if securable_only else "available",
                open_browser=open_browser,
                league=league,
                exclude_mods=list(exclude_mods) if exclude_mods else None,
                build_archetype=_json.loads(build_archetype) if build_archetype else None,
                equipped_item=_json.loads(equipped_item) if equipped_item else None,
                allow_degraded_gems=allow_degraded_gems,
                clean_gem_price_ex=clean_gem_price_ex,
                gcp_price_ex=gcp_price_ex,
                exclude_bases=list(exclude_bases) if exclude_bases else None,
                require_any_stat=list(require_any_stat) if require_any_stat else None,
                zero_dead_mods=zero_dead_mods,
                verify_pins=verify_pins,
                joint_cart=joint_cart,
                socket_budget_ex=socket_budget,
            )
        )

    _run_cli(json_output, _compute, _render_curated_picks)
