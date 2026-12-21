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

auth_app = typer.Typer(
    help="Official GGG OAuth 2.1 PKCE login for private/Day-1 PoE2 character imports.",
    no_args_is_help=True,
)
sync_app = typer.Typer(
    help="Rebuild bundled deterministic PoE2 gamedata artifacts.",
    no_args_is_help=True,
)
bootstrap_app = typer.Typer(help="Bootstrap local headless runtimes.", no_args_is_help=True)


def run_bootstrap_script(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp.common import run_bootstrap_script as _impl

    return _impl(*args, **kwargs)


def plan_cmd(question: str, json_output: JsonOpt = False) -> None:
    """Plan PoE2 tool calls for a question without executing them."""
    import json

    from poe2brain.mcp.planner import execute_plan

    def _render(data: dict[str, Any]) -> None:
        console.print(data["intent"])
        for i, step in enumerate(data["steps"], 1):
            args = json.dumps(step["arguments"], ensure_ascii=False)
            console.print(f"{i}. {step['tool']} {args}", markup=False)
            if step["missing_inputs"]:
                console.print("   Needs " + ", ".join(step["missing_inputs"]))

    _run_cli(json_output, lambda: execute_plan(question), _render, include_runtime_notices=False)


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
    """Show poe2brain version, target PoE2 patch, default league, and runtime readiness."""

    def _render(status: Any) -> None:
        from poe2brain.setup.updater import mark_update_notified

        meta_parts: list[str] = []
        if status.pob2_commit:
            meta_parts.append(status.pob2_commit[:10])
        if status.pob2_tree_version:
            meta_parts.append(f"tree {status.pob2_tree_version}")
        commit_tag = f" ({', '.join(meta_parts)})" if meta_parts else ""
        if not status.pob2_runtime_ready:
            pob_label = "missing (run poe2 bootstrap pob2)"
        elif status.pob2_commit_matches_pinned is False:
            pob_label = f"outdated{commit_tag} (run poe2 update)"
        else:
            pob_label = f"ready{commit_tag}"
        db_label = "ready" if status.gamedata_db_ready else "missing (run poe2 sync gamedata)"
        console.print(
            f"[bold cyan]poe2brain[/bold cyan] v{status.version} "
            f"(PoE2 [bold]{status.patch}[/bold])"
        )
        console.print(f"  Game realm   : {status.game_realm or 'unset (poe2 init)'}")
        if status.default_league:
            console.print(f"  Intl. league : {status.default_league}")
        console.print(f"  {status.attribution}")
        console.print(f"  License      : {status.license} (see ATTRIBUTION.md)")
        console.print(f"  PoB2 runtime : {pob_label}")
        console.print(f"  Gamedata DB  : {db_label}")
        imp_label = "enabled" if status.browser_impersonation else "disabled"
        console.print(f"  CF bypass    : {imp_label} (third-party hosts)")
        console.print(f"  Cache dir    : {status.cache_dir}")
        upd = status.update
        if upd is not None:
            auto_updated_to = getattr(upd, "auto_updated_to", None)
            if upd.patch_outdated:
                live = upd.live_poe2_patch or upd.latest_poe2_patch
                if auto_updated_to:
                    console.print(
                        f"  [bold yellow]! Update     : PoE2 {live} is live — "
                        f"auto-updated to v{auto_updated_to} in background "
                        f"({upd.mcp_reload_hint})[/bold yellow]"
                    )
                else:
                    console.print(
                        f"  [bold yellow]! Update     : PoE2 {live} is live — "
                        f"run `{upd.upgrade_command}`[/bold yellow]"
                    )
            elif auto_updated_to:
                console.print(
                    f"  [green]Update       : auto-updated to v{auto_updated_to} "
                    f"in background ({upd.mcp_reload_hint})[/green]"
                )
            elif upd.update_available and upd.latest_version:
                console.print(
                    f"  [yellow]Update       : v{upd.latest_version} available — "
                    f"run `{upd.upgrade_command}`[/yellow]"
                )
                mark_update_notified(upd.latest_version)
        if status.pob2_runtime_ready and status.gamedata_db_ready:
            console.print("  Connect your AI / 接入客户端（在项目目录执行）")
            console.print("    Cherry Studio")
            console.print("      uv run poe2 setup-mcp --client cherry --profile core --copy")
            console.print("    Trae: uv run poe2 setup-mcp --client trae --profile core")
            console.print("    Windows 中文教程: https://cn.poe2brain.clifan.com/windows.html#clients")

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


@auth_app.command("login")
def auth_login_cmd(
    timeout: Annotated[
        float, typer.Option("--timeout", help="Seconds to wait for browser OAuth callback.")
    ] = 120.0,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print authorize URL without opening a browser.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Authenticate with GGG's official OAuth 2.1 PKCE portal (no POESESSID)."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .login(timeout=timeout, open_browser=not no_browser)
            .model_dump(mode="json")
        ),
        lambda d: console.print(
            f"[bold green]GGG OAuth authenticated[/bold green] "
            f"(client={d['client_id']}, scopes={', '.join(d.get('scopes', []))})"
        ),
    )


@auth_app.command("status")
def auth_status_cmd(json_output: JsonOpt = False) -> None:
    """Show current GGG OAuth 2.1 login status and token expiry."""
    from poe2brain.pob.oauth import GggOAuthClient

    def _render(d: dict[str, Any]) -> None:
        state = (
            "[green]authenticated[/green]"
            if d["authenticated"]
            else "[yellow]not logged in[/yellow]"
        )
        console.print(f"GGG OAuth 2.1: {state} (client_id={d['client_id']})")
        if d.get("note"):
            console.print(f"  {d['note']}")

    _run_cli(
        json_output,
        lambda: GggOAuthClient().status().model_dump(mode="json"),
        _render,
    )


@auth_app.command("start")
def auth_start_cmd(
    redirect_uri: Annotated[
        str,
        typer.Option("--redirect-uri", help="Registered OAuth redirect URI."),
    ] = "http://localhost:45781/callback",
    state_file: Annotated[
        Path | None,
        typer.Option("--state-file", help="Optional pending PKCE state file path."),
    ] = None,
    open_browser: Annotated[
        bool,
        typer.Option("--open-browser", help="Open the authorize URL in the system browser."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Start a non-blocking two-step GGG OAuth 2.1 PKCE login."""
    from poe2brain.pob.oauth import GggOAuthClient

    def _render(d: dict[str, Any]) -> None:
        console.print("[bold cyan]GGG OAuth 2.1 pending session started[/bold cyan]")
        console.print(f"  Authorize URL : {d['authorize_url']}")
        console.print(f"  State file    : {d['state_path']}")
        console.print(
            "  Next step     : poe2 auth complete \"<redirect_url_or_code>\""
        )

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .start_login(
                redirect_uri=redirect_uri,
                state_path=state_file,
                open_browser=open_browser,
            )
            .model_dump(mode="json")
        ),
        _render,
    )


@auth_app.command("complete")
def auth_complete_cmd(
    callback_url_or_code: Annotated[
        str,
        typer.Argument(help="Full redirected callback URL or authorization code."),
    ],
    state: Annotated[
        str | None,
        typer.Option("--state", help="Optional state value when passing a raw code."),
    ] = None,
    state_file: Annotated[
        Path | None,
        typer.Option("--state-file", help="Optional pending PKCE state file path."),
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Complete a two-step GGG OAuth 2.1 PKCE login using the callback URL or code."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: (
            GggOAuthClient()
            .complete_login(callback_url_or_code, state=state, state_path=state_file)
            .model_dump(mode="json")
        ),
        lambda d: console.print(
            f"[bold green]GGG OAuth authenticated[/bold green] "
            f"(client={d['client_id']}, scopes={', '.join(d.get('scopes', []))})"
        ),
    )


@auth_app.command("logout")
def auth_logout_cmd(json_output: JsonOpt = False) -> None:
    """Delete locally stored GGG OAuth 2.1 tokens."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: GggOAuthClient().logout(),
        lambda d: console.print(f"Logged out (removed token file: {d['had_saved_token']})."),
    )


@auth_app.command("exchange")
def auth_exchange_cmd(
    realm: Annotated[str, typer.Option("--realm", help="PoE realm (poe2 or pc).")] = "poe2",
    cursor_id: Annotated[
        str | None, typer.Option("--cursor", help="Optional hourly change cursor ID.")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Fetch official GGG hourly Currency Exchange digest (requires service:cxapi scope)."""
    from poe2brain.pob.oauth import GggOAuthClient

    _run_cli(
        json_output,
        lambda: GggOAuthClient().fetch_currency_exchange(realm=realm, cursor_id=cursor_id),
        lambda d: console.print(
            f"GGG Currency Exchange: {len(d.get('markets', []))} markets "
            f"(next_change_id={d.get('next_change_id')})"
        ),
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


@bootstrap_app.command("pob2")
def bootstrap_pob2_cmd(
    force: Annotated[
        bool, typer.Option("--force", help="Force re-seed/rebuild of LuaJIT + PathOfBuilding-PoE2.")
    ] = False,
    cn: Annotated[
        bool | None,
        typer.Option(
            "--cn/--no-cn",
            help=(
                "Prefer China GitHub mirrors before falling back to github.com "
                "(auto-enabled when `poe2 init cn` is set)."
            ),
        ),
    ] = None,
    mirror: Annotated[
        str | None,
        typer.Option(
            "--mirror", help="Custom GitHub mirror prefix URL (e.g. https://ghfast.top/)."
        ),
    ] = None,
    pob2_app_dir: Annotated[
        Path | None,
        typer.Option(
            "--pob2-app-dir",
            help=(
                "Path to an existing desktop Path of Building (PoE2) install directory "
                "(saved for future reuse & import-local)."
            ),
        ),
    ] = None,
    slim: Annotated[
        bool,
        typer.Option(
            "--slim/--full-repo",
            help=(
                "Strip PoB2 .git history and GUI-only image/font assets after verifying "
                "headless LuaJIT works (default: --slim; use --full-repo to keep all)."
            ),
        ),
    ] = True,
    json_output: JsonOpt = False,
) -> None:
    """Bootstrap local headless LuaJIT + PathOfBuilding-PoE2 runtime."""

    def _compute() -> dict[str, Any]:
        if not slim:
            res = run_bootstrap_script(
                force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir
            )
            return {**res, "slim": False}
        import json as _json

        from poe2brain.mcp.common import collect_engine_status
        from poe2brain.pob.bootstrap import bootstrap_pob2_runtime

        paths = bootstrap_pob2_runtime(
            force=force, cn=cn, mirror=mirror, pob2_app_dir=pob2_app_dir, slim=True
        )
        freed_bytes = 0
        manifest_path = paths.root_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(manifest, dict):
                    freed_bytes = int(manifest.get("slim_bytes_freed") or 0)
            except (OSError, ValueError):
                freed_bytes = 0
        status = collect_engine_status()
        freed_mb = freed_bytes / (1024 * 1024)
        return {
            "ok": True,
            "slim": True,
            "slim_bytes_freed": freed_bytes,
            "output": (
                f"PoB2 runtime ready (slim, freed {freed_mb:.1f} MB) "
                f"at {paths.root_dir} (src={paths.src_dir})"
            ),
            "status": status.model_dump(mode="json"),
        }

    _run_cli(
        json_output,
        _compute,
        lambda d: console.print(d["output"]),
    )


def doctor_cmd(
    network: Annotated[
        bool,
        typer.Option("--network", help="Probe GitHub and China mirror (Aliyun/NJU) reachability."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Diagnose local poe2brain paths, uv, PoB2 runtime, AI clients, and mirror reachability."""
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
        tree_suffix = (
            f" (tree {d['pob2_tree_version']})" if d.get("pob2_tree_version") else ""
        )
        if not d["pob2_runtime_ready"]:
            pob_ok = "[red]missing[/red]"
        elif d.get("pob2_commit_matches_pinned") is False:
            pob_ok = f"[yellow]outdated{tree_suffix}[/yellow]"
        else:
            pob_ok = f"[green]ready{tree_suffix}[/green]"
        console.print(f"  Gamedata DB  : {db_ok}")
        console.print(f"  PoB2 runtime : {pob_ok}")
        console.print(f"  Cache dir    : {d['cache_dir']} ({d['cache_size_mb']} MB)")
        upd = d.get("update") or {}
        auto_state = (
            "[green]enabled[/green]"
            if upd.get("auto_update_enabled")
            else f"[dim]disabled ({upd.get('install_kind', 'unknown')})[/dim]"
        )
        console.print(f"  Auto-update  : {auto_state}")
        if upd.get("auto_updated_to"):
            console.print(
                f"  Update       : [green]auto-updated to v{upd['auto_updated_to']} "
                f"in background[/green] ({upd.get('mcp_reload_hint', '')})"
            )
        elif upd.get("update_available") and upd.get("latest_version"):
            console.print(
                f"  Update       : [yellow]v{upd['latest_version']} available[/yellow] "
                f"(`{upd['upgrade_command']}`)"
            )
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
                "opencode, windsurf, cherry or all."
            ),
        ),
    ] = None,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            envvar="POE2BRAIN_MCP_PROFILE",
            help=(
                "MCP profile: 'full' (65 tools) or 'core' "
                "(6 core tools including poe2_module)."
            ),
        ),
    ] = "core",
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

    targets = list(client) if client else ["cursor", "cherry"]

    def _render(d: dict[str, Any]) -> None:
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
            elif isinstance(info, list):
                for item in info:
                    console.print(
                        f"  [bold]{name}[/bold] -> {item['path']} (written={item['written']})"
                    )
            else:
                console.print(
                    f"  [bold]{name}[/bold] -> {info['path']} (written={info['written']})"
                )
            if dry_run and name != "cherry":
                preview = info[0] if isinstance(info, list) else info
                console.print(preview["snippet"], markup=False, highlight=False)
        if "cherry" in d["clients"]:
            console.print(d["json_snippet"], markup=False, highlight=False)

    _run_cli(
        json_output,
        lambda: setup_mcp_clients(targets, profile=profile, dry_run=dry_run, copy_clipboard=copy),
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


def update_cmd(
    cn: Annotated[
        bool,
        typer.Option(
            "--cn", help="Use China mirrors (Aliyun PyPI + NJU Python + GitHub mirror fallback)."
        ),
    ] = False,
    mirror: Annotated[
        str | None,
        typer.Option("--mirror", help="Custom GitHub mirror prefix URL."),
    ] = None,
    force_pob2: Annotated[
        bool,
        typer.Option(
            "--force-pob2",
            help="Force refresh of the headless PoB2 runtime (recommended on 1.0 launch).",
        ),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """One-command upgrade (git pull + uv sync + bootstrap pob2) for patch updates like 1.0."""
    from poe2brain.setup.updater import run_update

    def _render(d: dict[str, Any]) -> None:
        if d["ok"]:
            console.print(
                f"[bold green]poe2brain updated[/bold green] — "
                f"v{d.get('version')} (PoE2 {d['patch']})"
            )
        else:
            console.print(f"[bold red]Update failed:[/bold red] {d.get('error')}")
        for s in d["steps"]:
            ok_step = s.get("ok") or s.get("skipped")
            console.print(f"  • {s['step']}: {'OK' if ok_step else 'FAILED'}")
            if not ok_step:
                if s.get("dirty_files"):
                    console.print(f"    dirty: {', '.join(s['dirty_files'][:5])}")
                elif s.get("stderr"):
                    console.print(f"    stderr: {str(s['stderr']).splitlines()[-1]}")
        if d["ok"] and d.get("mcp_reload_hint"):
            console.print(f"  [cyan]Next:[/cyan] {d['mcp_reload_hint']}")

    _run_cli(
        json_output,
        lambda: run_update(cn=cn, mirror=mirror, force_pob2=force_pob2),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
    )


def uninstall_cmd(
    keep_cache: Annotated[
        bool,
        typer.Option("--keep-cache", help="Keep ~/.cache/poe2brain instead of deleting it."),
    ] = False,
    keep_mcp: Annotated[
        bool,
        typer.Option("--keep-mcp", help="Leave MCP entries in AI client configs untouched."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview what would be removed without deleting anything."),
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Cleanly remove poe2brain MCP entries and local cache (zero Windows registry edits)."""
    from poe2brain.setup.uninstall import run_uninstall

    def _render(d: dict[str, Any]) -> None:
        prefix = "[DRY RUN] " if d["dry_run"] else ""
        console.print(f"[bold cyan]{prefix}poe2brain uninstall summary[/bold cyan]")
        console.print(f"  MCP configs cleaned : {d['removed_mcp_configs'] or ['none']}")
        console.print(f"  Cache removed       : {d['cache_removed']} ({d['cache_dir']})")
        if d["final_step_delete_repo"]:
            console.print("  Final step (delete repo folder)", d["final_step_delete_repo"])
        else:
            console.print("  Remove poe2brain with the package manager used to install it.")

    _run_cli(
        json_output,
        lambda: run_uninstall(
            remove_cache=not keep_cache, remove_mcp=not keep_mcp, dry_run=dry_run
        ),
        _render,
        suppress_update_notice=True,
        include_runtime_notices=False,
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


def perf_cmd(
    days: Annotated[
        int,
        typer.Option("--days", min=1, max=90, help="Lookback window in days (1-90)."),
    ] = 7,
    json_output: JsonOpt = False,
) -> None:
    """Show local zero-phone-home MCP/CLI latency, error, miss, and alert summary."""
    from poe2brain.telemetry import collect_perf_summary, format_perf_report

    summary = collect_perf_summary(days=days)
    if json_output:
        _emit_json(summary)
    else:
        typer.echo(format_perf_report(summary, fmt="markdown"))
