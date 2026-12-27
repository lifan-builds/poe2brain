# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli

notes_app = typer.Typer(no_args_is_help=True)


@notes_app.command("show")
def show(
    character: Annotated[
        str | None, typer.Option("--character", "-c", help="Only this character's file.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Show the player notes folder, rules, notes and character files."""
    from poe2brain.notes import read_notes

    def _render(data: dict[str, Any]) -> None:
        typer.echo(f"Folder: {data['folder']}\n")
        typer.echo(data["rules"].rstrip() + "\n")
        typer.echo(data["notes"].rstrip() + "\n")
        for char in data["characters"]:
            fields = ", ".join(f"{k}: {v}" for k, v in char["fields"].items())
            typer.echo(char.get("text", f"{char['file']}: {fields or 'no fields'}").rstrip() + "\n")
        if len(data["characters"]) > 1:
            typer.echo("Use --character NAME for a character's full text.")
        if data.get("truncated"):
            typer.echo(f"Too long, only the first 64 KB are shown: {', '.join(data['truncated'])}")
        if "missing_character" in data:
            typer.echo(f"No notes for {data['missing_character']} yet.")

    _run_cli(json_output, lambda: read_notes(character), _render, localize=False)


@notes_app.command("path")
def path(json_output: JsonOpt = False) -> None:
    """Create the notes folder if needed and print where it is."""
    from poe2brain.notes import ensure_notes

    _run_cli(
        json_output,
        lambda: {"folder": str(ensure_notes())},
        lambda data: typer.echo(data["folder"]),
        localize=False,
    )
