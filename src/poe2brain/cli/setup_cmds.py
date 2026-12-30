# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import (
    JsonOpt,
    _emit_json,
    _prompt_realm,
    _run_cli,
    console,
)
from poe2brain.config import (
    NAME_LANGUAGE_NOTICE,
    NAME_LANGUAGES,
    SUPPORTED_LANGUAGES,
    GameRealm,
    get_preferred_language,
    normalize_language_code,
    set_preferred_language,
)

sync_app = typer.Typer(
    help="Rebuild bundled deterministic PoE2 gamedata artifacts.",
    no_args_is_help=True,
)


def init_cmd(
    realm: Annotated[
        GameRealm | None, typer.Argument(help="Game realm: cn (国服) or international (国际服).")
    ] = None,
    lang: Annotated[
        str | None,
        typer.Option("--lang", help="Output language (en, zh-CN, zh-TW, ru, ko, ja)."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Choose or switch the game realm shared by the CLI and MCP."""
    if realm is None:
        if not sys.stdin.isatty() or json_output:
            raise typer.BadParameter("Specify cn (国服) or international (国际服).")
        cli_pkg = sys.modules.get("poe2brain.cli")
        prompt_fn = (
            getattr(cli_pkg, "_prompt_realm", _prompt_realm)
            if cli_pkg is not None
            else _prompt_realm
        )
        realm = prompt_fn()
    norm_lang = normalize_language_code(lang) if lang is not None else None
    from poe2brain.mcp.knowledge_tools import poe2_init

    result = poe2_init(realm, lang=norm_lang) if norm_lang is not None else poe2_init(realm)
    if json_output:
        _emit_json(result)
    else:
        typer.echo(f"Game realm / 游戏服务器: {realm.value} (lang: {result['language']})")


def version_cmd(json_output: JsonOpt = False) -> None:
    """Show poe2brain version, target PoE2 patch, default league, and readiness."""

    def _render(status: Any) -> None:
        db_label = "ready" if status.gamedata_db_ready else "missing (run poe2 sync gamedata)"
        console.print(
            f"[bold cyan]poe2brain[/bold cyan] v{status.version} "
            f"(PoE2 [bold]{status.patch}[/bold])"
        )
        console.print(f"  Companion of : {status.companion_of} ({status.tool_count} MCP tools)")
        p4a = status.pob4agents
        if p4a.detected:
            ver = p4a.version or "unknown"
            eng = (
                "engine + 1_0 tree ready"
                if (p4a.engine_ready and p4a.tree_1_0_ready)
                else ("engine ready (no 1_0 tree)" if p4a.engine_ready else "engine unbootstrapped")
            )
            badge = "READY" if (p4a.version_ok is not False and p4a.tree_1_0_ready) else "WARN"
            console.print(f"  Dual stack   : {badge} (pob2 {ver} @ {p4a.binary_path}, {eng})")
            for warn in p4a.compatibility_warnings:
                console.print(f"  [yellow]! {warn}[/yellow]")
        else:
            console.print("  Dual stack   : poe2brain-only (pob2 CLI not detected on PATH)")
        console.print(f"  Game realm   : {status.game_realm or 'unset (poe2 init)'}")
        if status.default_league:
            console.print(f"  Intl. league : {status.default_league}")
        console.print(f"  {status.attribution}")
        console.print(f"  License      : {status.license} (see ATTRIBUTION.md)")
        console.print(f"  Gamedata DB  : {db_label}")
        imp_label = "enabled" if status.browser_impersonation else "disabled"
        console.print(f"  CF bypass    : {imp_label} (third-party hosts)")
        console.print(f"  Cache dir    : {status.cache_dir}")

    cli_pkg = sys.modules.get("poe2brain.cli")
    status_fn = getattr(cli_pkg, "collect_engine_status", None) if cli_pkg is not None else None
    if status_fn is None:
        from poe2brain.mcp.common import collect_engine_status as status_fn
    _run_cli(
        json_output,
        status_fn,
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
        prompt_realm=False,
    )


@sync_app.command("gamedata")
def sync_gamedata_cmd(
    out: Annotated[Path | None, typer.Option("--out", help="Output SQLite database path.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Compile deterministic PoE2 SQLite + FTS5 gamedata database."""

    def _compute() -> dict[str, Any]:
        from poe2brain.mcp.common import run_sync_gamedata

        return run_sync_gamedata(out_path=out)

    _run_cli(
        json_output,
        _compute,
        lambda d: console.print(
            f"[green]Built gamedata DB:[/green] {d['db_path']} ({d['size_bytes']:,} bytes)"
        ),
    )


def doctor_cmd(
    network: Annotated[
        bool,
        typer.Option("--network", help="Probe GitHub and China mirror reachability."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Diagnose local poe2brain paths, uv, SQLite gamedata DB, AI clients, and network."""
    from poe2brain.setup.doctor import run_doctor

    def _render(d: dict[str, Any]) -> None:
        badge = (
            "[bold green]OK[/bold green]" if d["ok"] else "[bold yellow]ISSUES FOUND[/bold yellow]"
        )
        console.print(
            f"[bold cyan]poe2brain doctor[/bold cyan] — {badge} "
            f"(v{d['version']} · PoE2 {d['patch']})"
        )
        console.print(f"  Game realm   : {d['game_realm'] or 'unset (poe2 init)'}")
        console.print(f"  Repo dir     : {d['repo_dir']}")
        console.print(f"  uv path      : {d['uv_path'] or '[red]missing[/red]'}")
        db_ok = "[green]ready[/green]" if d["gamedata_db_ready"] else "[red]missing[/red]"
        console.print(f"  Gamedata DB  : {db_ok}")
        p4a = d.get("pob4agents") or {}
        if p4a.get("detected"):
            p4a_ver = p4a.get("version") or "unknown"
            tree_tag = "1_0 tree ready" if p4a.get("tree_1_0_ready") else "1_0 tree missing"
            state_badge = (
                "[green]ready[/green]"
                if (p4a.get("version_ok") is not False and p4a.get("tree_1_0_ready"))
                else "[yellow]needs upgrade[/yellow]"
            )
            console.print(
                f"  pob4agents   : {state_badge} "
                f"(pob2 {p4a_ver} @ {p4a.get('binary_path')}, {tree_tag})"
            )
        else:
            console.print(
                "  pob4agents   : [yellow]not detected[/yellow] "
                "(optional companion: https://github.com/Path-of-Agents/pob4agents)"
            )
        console.print(f"  Cache dir    : {d['cache_dir']} ({d['cache_size_mb']} MB)")
        detected = [k for k, v in d["clients"].items() if v["detected"]] or ["none"]
        configured = [k for k, v in d["clients"].items() if v["configured"]] or ["none"]
        console.print(f"  AI clients   : detected={detected} | configured={configured}")
        if d.get("network"):
            for k, v in d["network"].items():
                st = (
                    f"[green]OK ({v.get('status')})[/green]"
                    if v["ok"]
                    else f"[red]FAIL ({v.get('error')})[/red]"
                )
                console.print(f"  Net {k:<17}: {st}")
        for issue in d["issues"]:
            console.print(f"  [yellow]! {issue['message']}[/yellow]")
            console.print(f"    Fix: [cyan]{issue['fix']}[/cyan]")

    _run_cli(
        json_output,
        lambda: run_doctor(check_network=network),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
        prompt_realm=False,
    )


def setup_mcp_cmd(
    client: Annotated[
        list[str] | None,
        typer.Option(
            "--client",
            "-c",
            help=(
                "Repeat for cursor, trae, claude, claude-desktop, codex, antigravity, "
                "opencode, windsurf, cherry, generic, or all."
            ),
        ),
    ] = None,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            envvar="POE2BRAIN_MCP_PROFILE",
            help="MCP profile ('core' or 'full'; both expose the 15 companion tools).",
        ),
    ] = "core",
    with_pob4agents: Annotated[
        bool,
        typer.Option(
            "--with-pob4agents",
            help=(
                "Emit unified dual-MCP config (`poe2brain` + `pob4agents`), auto-detecting "
                "the local `pob2` binary and verifying zero tool-name collisions."
            ),
        ),
    ] = False,
    pob4agents_url: Annotated[
        str | None,
        typer.Option(
            "--pob4agents-url",
            help="Optional Streamable HTTP URL for remote/local `pob2-mcp` (e.g. http://127.0.0.1:38420/mcp).",
        ),
    ] = None,
    copy: Annotated[
        bool,
        typer.Option(
            "--copy",
            help="Copy generated JSON snippet to system clipboard (great for Cherry Studio).",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview changes without modifying any config files."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Install MCP config for desktop clients or preview with --dry-run."""
    from poe2brain.setup.mcp_clients import setup_mcp_clients

    targets = list(client) if client else (["generic"] if with_pob4agents else ["cursor", "cherry"])

    def _render(d: dict[str, Any]) -> None:
        if d.get("with_pob4agents"):
            chk = d.get("tool_collision_check") or {}
            p4a = d.get("pob4agents") or {}
            p4a_ver = p4a.get("version") or "not detected"
            p4a_cmd = p4a.get("configured_command") or p4a.get("url") or "pob2"
            console.print(
                f"[bold green]Dual-MCP setup ready[/bold green] "
                f"(poe2brain + pob4agents | {chk.get('combined_tool_count', 25)} tools | "
                f"collisions={chk.get('collision_count', 0)} | dry_run={d['dry_run']})"
            )
            console.print(f"  pob4agents : {p4a_cmd} (version={p4a_ver})")
        else:
            console.print(
                f"[bold green]MCP setup ready[/bold green] (profile=[cyan]{d['profile']}[/cyan], "
                f"{d['tool_count']} tools, dry_run={d['dry_run']})"
            )
        for name, info in d["clients"].items():
            if name == "cherry":
                clip_note = "（已复制到剪贴板！）" if info.get("copied_to_clipboard") else ""
                console.print(f"  [bold]Cherry Studio[/bold] {clip_note}")
                for step in info["steps_zh"]:
                    console.print(f"    • {step}")
            elif name == "generic":
                console.print("  [bold]Generic mcp.json[/bold] (ready-to-paste)")
            elif isinstance(info, list):
                for item in info:
                    console.print(
                        f"  [bold]{name}[/bold] -> {item['path']} (written={item['written']})"
                    )
            else:
                console.print(
                    f"  [bold]{name}[/bold] -> {info['path']} (written={info['written']})"
                )
            if dry_run and name not in ("cherry", "generic"):
                preview = info[0] if isinstance(info, list) else info
                console.print(preview["snippet"], markup=False, highlight=False)
        if "cherry" in d["clients"] or "generic" in d["clients"]:
            console.print(d["json_snippet"], markup=False, highlight=False)

    _run_cli(
        json_output,
        lambda: setup_mcp_clients(
            targets,
            profile=profile,
            dry_run=dry_run,
            copy_clipboard=copy,
            with_pob4agents=with_pob4agents,
            pob4agents_url=pob4agents_url,
        ),
        _render,
    )


def setup_skill_cmd(
    host: Annotated[
        list[str] | None,
        typer.Option(
            "--host",
            "-H",
            help=(
                "Target agent host(s): claude, codex, antigravity, opencode, cursor, all. "
                "Repeatable."
            ),
        ),
    ] = None,
    global_install: Annotated[
        bool,
        typer.Option(
            "--global/--project",
            help="Install into user home skill directories (default) or current workspace.",
        ),
    ] = True,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview skill installations without writing files."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Install poe2brain agent skill into Claude, Codex, Antigravity, OpenCode & Cursor."""
    from poe2brain.setup.skill_installer import setup_skill_hosts

    targets = list(host) if host else ["claude", "codex", "antigravity"]

    def _render(d: dict[str, Any]) -> None:
        console.print(
            f"[bold green]Skill setup ready[/bold green] "
            f"(scope=[cyan]{d['scope']}[/cyan], dry_run={d['dry_run']})"
        )
        for hname, info in d["hosts"].items():
            bak_note = f" (backup={info['backed_up_to']})" if info.get("backed_up_to") else ""
            console.print(f"  [bold]{hname}[/bold] -> {info['path']} [{info['status']}]{bak_note}")

    _run_cli(
        json_output,
        lambda: setup_skill_hosts(targets, global_install=global_install, dry_run=dry_run),
        _render,
    )


def lang_cmd(
    locale: Annotated[
        str | None,
        typer.Argument(help="Output language (en, zh-CN, zh-TW, ru, ko, ja)."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Set the CLI and MCP language. ru, ko and ja localize entity names only."""
    if locale is not None:
        current = set_preferred_language(locale)
        changed = True
    else:
        current = get_preferred_language()
        changed = False
    payload = {
        "language": current,
        "changed": changed,
        "supported": SUPPORTED_LANGUAGES,
    }
    if current in NAME_LANGUAGES:
        payload["language_notice"] = NAME_LANGUAGE_NOTICE
    if json_output:
        _emit_json(payload)
    else:
        action = "Saved language" if changed else "Current language"
        typer.echo(f"{action}: {current} (supported: {', '.join(SUPPORTED_LANGUAGES)})")
        if current in NAME_LANGUAGES:
            typer.echo(NAME_LANGUAGE_NOTICE)
