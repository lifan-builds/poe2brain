# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli
from poe2brain.knowledge.campaign import (
    campaign_state,
    execute_campaign_route,
    execute_campaign_status,
)
from poe2brain.knowledge.db import GamedataDB
from poe2brain.pob.client_log import ZONE_MARKERS, zone_entries

campaign_app = typer.Typer(no_args_is_help=True)
ClientLog = Annotated[
    Path, typer.Option("--client-log", exists=True, dir_okay=False, help="Local Client.txt path.")
]


def _objective(area: dict[str, Any]) -> str:
    sources = {q["source"] for q in area["quests"]}
    parts = [area["name"], *(boss for boss in area["boss_names"] if boss not in sources)]
    for q in area["quests"]:
        if q["reward_kind"] == "ascendancy_trial":
            parts.append(f"Ascendancy trial — {q['name']}")
            continue
        source = q["source"]
        reward = q["stat_text"].replace("\n", ", ")
        parts.append(reward if source == area["name"] else f"{source} — {reward}")
    return " · ".join(parts)


@campaign_app.command("route")
def route_cmd(
    act: Annotated[int | None, typer.Option(min=1, help="Filter by act.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Show campaign areas, levels, waypoints, bosses and permanent rewards in order."""

    def compute() -> dict[str, Any]:
        with GamedataDB() as db:
            return execute_campaign_route(db, act)

    def render(data: dict[str, Any]) -> None:
        for area in data["areas"]:
            wp = "WP" if area["has_waypoint"] else "  "
            typer.echo(f"Act {area['act']}  Lv {area['area_level']:2}  {wp}  {_objective(area)}")

    _run_cli(json_output, compute, render)


def overlay_text(state: dict[str, Any], pack: dict[str, Any] | None = None) -> str:
    """Present observed progress without treating visits as quest completion."""
    zone = state["current_zone"] or "Waiting for a zone entry"
    lines = [zone]
    if here := state["current_area"]:
        lines[0] = f"Act {here['act']}  ·  {_objective(here)}"
    if state["area_candidates"]:
        lines.append("Multiple areas share this name.")
    upcoming = state["next_objectives"]
    if area := state["next_area"]:
        lines.append("Next area    " + _objective(area))
    if upcoming and upcoming[0] != state["next_area"]:
        lines.append("Next objective    " + _objective(upcoming[0]))
    if (reward := state["next_reward"]) and reward not in upcoming[:1]:
        lines.append("Next reward    " + _objective(reward))
    if missed := state["possible_missed_rewards"]:
        lines.append(f"Unseen reward areas    {len(missed)}")
    if pack:
        lines.append(f"\n{pack['base_name']}  ·  {pack['class_name']}")
        for step in pack["milestones"]:
            lines.append(
                f"{step['label']}    {step['passive_count']} passives"
                f"  ·  {step['ascendancy_passive_count']} ascendancy"
            )
    return "\n".join(lines)


@campaign_app.command("status")
def status_cmd(
    client_log: ClientLog,
    class_name: Annotated[
        str | None, typer.Option("--class", help="Save this run's zone splits for this base class.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Read Client.txt for the current zone, next objectives and possible missed rewards."""

    def compute() -> dict[str, Any]:
        with GamedataDB() as db, client_log.open(encoding="utf-8-sig", errors="replace") as log:
            return execute_campaign_status(db, log, class_name)

    def render(state: dict[str, Any]) -> None:
        typer.echo(overlay_text(state))
        for area in state["possible_missed_rewards"]:
            typer.echo("Check    " + _objective(area))
        typer.echo(state["evidence"])
        if state["splits"]:
            typer.echo(f"Elapsed since first zone    {state['splits'][-1]['elapsed_seconds']}s")
            if state["class_name"]:
                typer.echo(f"Saved {len(state['splits'])} splits for {state['class_name']}.")

    _run_cli(json_output, compute, render)


def follow_campaign(path: Path, areas: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Poll complete lines, resetting on rotation and keeping only zone entries."""
    entries = []
    offset = 0
    file_id = None
    state = campaign_state(areas, entries)
    while True:
        with path.open("rb") as log:
            stat = os.fstat(log.fileno())
            reset = stat.st_ino != file_id or stat.st_size < offset
            if reset:
                entries.clear()
                file_id = stat.st_ino
                offset = 0
            log.seek(offset)
            before = len(entries)
            for line in log:
                if not line.endswith(b"\n"):
                    break
                offset += len(line)
                if any(marker in line for marker in ZONE_MARKERS):
                    entries.extend(zone_entries([line.decode("utf-8-sig", errors="replace")]))
        if reset or len(entries) != before:
            state = campaign_state(areas, entries)
        yield state


def overlay_cmd(
    client_log: ClientLog,
    slot: Annotated[
        str | None, typer.Option(help="Include leveling milestones from this loaded PoB2 slot.")
    ] = None,
) -> None:
    """Float a read-only campaign companion above the desktop."""

    def launch() -> None:
        try:
            import tkinter as tk
        except ImportError as exc:
            raise RuntimeError("Overlay requires tkinter. Install Python with Tk support.") from exc

        pack = None
        if slot:
            from poe2brain.mcp import common

            service = common.get_build_service()
            common.ensure_pob_slot_loaded(service, slot=slot, require_existing=True)
            pack = json.loads(service.export_build(slot=slot, fmt="ggg_build_pack"))
        with GamedataDB() as db:
            states = follow_campaign(client_log, execute_campaign_route(db)["areas"])
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            raise RuntimeError(f"Overlay requires a Tk desktop display. {exc}") from exc
        window.title("poe2brain · Campaign")
        window.attributes("-topmost", True)
        label = tk.Label(
            window,
            justify="left",
            anchor="w",
            wraplength=360,
            padx=14,
            pady=12,
            background="#151925",
            foreground="#f4e4bd",
        )
        label.pack(fill="both", expand=True)

        def poll() -> None:
            label.configure(text=overlay_text(next(states), pack))
            window.after(1000, poll)

        poll()
        window.mainloop()

    _run_cli(False, launch, lambda _: None)
