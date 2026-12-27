# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

    from poe2brain.output_guard import OutputControls


def _try_stdlib_fast_path(argv: list[str]) -> int | None:
    """Dispatch hot read-only CLI invocations in pure stdlib (<55ms); return None to fall back."""
    if not argv:
        return None
    if argv in (["--version"], ["-V"]):
        from poe2brain import ATTRIBUTION, LICENSE_SUMMARY, __version__

        sys.stdout.write(f"poe2brain {__version__}\n{ATTRIBUTION}\nLicense: {LICENSE_SUMMARY}\n")
        sys.stdout.flush()
        return 0

    from poe2brain.cli._fast_common import _extract_fast_controls_raw, _fast_version_json

    parsed = _extract_fast_controls_raw(argv)
    if parsed is None:
        return None
    compact, full, fields_raw, json_out, max_bytes, cleaned = parsed
    if not cleaned:
        return None

    ctrl_kw: dict[str, Any] = {
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if cleaned in (["version", "--json"], ["status", "--json"]):
        return _fast_version_json(**ctrl_kw)

    if cleaned[0] == "perf":
        from poe2brain.telemetry import run_perf_cli

        return run_perf_cli(cleaned[1:], **ctrl_kw)

    if len(cleaned) >= 2 and cleaned[0] == "pob":
        from poe2brain.cli._fast_pob import (
            _fast_pob_daemon_command,
            _fast_pob_daemon_status,
            _fast_pob_load_guard,
            _fast_pob_slots,
            _fast_pob_stats,
        )

        sub = cleaned[1]
        rest = cleaned[2:]
        if sub == "stats":
            return _fast_pob_stats(rest, **ctrl_kw)
        if sub == "slots":
            return _fast_pob_slots(rest, **ctrl_kw)
        if sub == "daemon":
            return _fast_pob_daemon_status(rest, **ctrl_kw)
        if sub == "load":
            return _fast_pob_load_guard(rest, **ctrl_kw)
        if sub in (
            "audit",
            "supports",
            "what-if",
            "verify",
            "spirit",
            "nodes",
            "runes",
            "radius-jewels",
            "tree",
            "ablate",
            "eval-item",
            "calc-breakdown",
            "undo",
            "redo",
            "equip",
            "weights",
        ):
            return _fast_pob_daemon_command(sub, rest, **ctrl_kw)

    if len(cleaned) >= 2 and cleaned[0] == "trade" and cleaned[1] == "parse":
        try:
            from poe2brain.cli._fast_trade import try_fast_trade
        except ImportError:
            try_fast_trade = None
        if try_fast_trade is not None:
            trade_rc = try_fast_trade(argv)
            if not isinstance(trade_rc, bool) and isinstance(trade_rc, int):
                return trade_rc

    if len(cleaned) >= 2 and cleaned[0] == "craft":
        try:
            from poe2brain.cli._fast_craft import try_fast_craft
        except ImportError:
            try_fast_craft = None
        if try_fast_craft is not None:
            craft_rc = try_fast_craft(argv)
            if not isinstance(craft_rc, bool) and isinstance(craft_rc, int):
                return craft_rc

    if len(cleaned) >= 2 and cleaned[0] == "wiki":
        sub = cleaned[1]
        rest = cleaned[2:]
        if sub == "mechanic":
            from poe2brain.cli._fast_wiki import _fast_wiki_mechanic

            return _fast_wiki_mechanic(rest, **ctrl_kw)
        if sub == "companion":
            from poe2brain.cli._fast_wiki import _fast_wiki_companion

            return _fast_wiki_companion(rest, **ctrl_kw)

    return None


# Lazy Typer CLI construction (loaded only when fast-path is not eligible
# or when callers import `app` directly, e.g. via CliRunner)


def collect_engine_status() -> Any:
    """Collect runtime readiness status without importing heavy PoB/filter/ninja modules."""
    from poe2brain import ATTRIBUTION, LICENSE_SPDX, __version__
    from poe2brain.cli._fast_common import (
        _fast_local_pob2_tree_version,
        _parse_version_tuple_fast,
        _read_pob2_manifest_commit_fast,
    )
    from poe2brain.config import (
        BUNDLED_DATA_DIR,
        DEFAULT_LEAGUE,
        POB2_PINNED_COMMIT,
        POE2_PATCH,
        GameRealm,
        get_cache_dir,
        get_game_realm,
        get_gamedata_db_path,
        get_pob2_paths,
    )
    from poe2brain.impersonate import impersonation_enabled
    from poe2brain.models.common import EngineStatus
    from poe2brain.setup.updater import get_update_status

    pob2 = get_pob2_paths()
    db_path = get_gamedata_db_path()
    realm = get_game_realm()
    actual_commit = _read_pob2_manifest_commit_fast(pob2.root_dir)
    expected_ref = (
        os.environ.get("POE2BRAIN_POB2_REF", POB2_PINNED_COMMIT).strip() or POB2_PINNED_COMMIT
    )
    matches_pinned: bool | None = None
    if actual_commit:
        act_low = actual_commit.lower()
        exp_low = expected_ref.lower()
        matches_pinned = act_low.startswith(exp_low) or exp_low.startswith(act_low)

    tree_ver = _fast_local_pob2_tree_version()
    return EngineStatus(
        game_realm=realm,
        version=__version__,
        attribution=ATTRIBUTION,
        license=LICENSE_SPDX,
        patch=POE2_PATCH,
        default_league=None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        cache_dir=str(get_cache_dir()),
        bundled_data_dir=str(BUNDLED_DATA_DIR),
        gamedata_db_ready=db_path.is_file(),
        pob2_runtime_ready=pob2.is_ready,
        pob2_luajit_path=(
            str(pob2.luajit_bin)
            if pob2.luajit_bin.is_file()
            else (str(pob2.win_lua_dll) if pob2.win_lua_dll.is_file() else None)
        ),
        pob2_src_dir=str(pob2.src_dir) if pob2.src_dir.is_dir() else None,
        pob2_commit=actual_commit,
        pob2_commit_matches_pinned=matches_pinned,
        pob2_tree_version=tree_ver,
        pob2_tree_native_1_0=bool(
            tree_ver and _parse_version_tuple_fast(tree_ver.replace("_", "."))[:2] >= (1, 0)
        ),
        browser_impersonation=impersonation_enabled(),
        update=get_update_status(),
    )


def _version_flag_callback(value: bool) -> None:
    if value:
        import typer

        from poe2brain import ATTRIBUTION, LICENSE_SUMMARY, __version__

        typer.echo(f"poe2brain {__version__}")
        typer.echo(ATTRIBUTION)
        typer.echo(f"License: {LICENSE_SUMMARY}")
        raise typer.Exit()


_TYPER_APP: Any = None


def _build_typer_app() -> Any:
    global _TYPER_APP
    if _TYPER_APP is not None:
        return _TYPER_APP

    import importlib
    from pathlib import Path
    from typing import Annotated

    import typer
    from typer.core import TyperCommand, TyperGroup

    from poe2brain.cli.common import (
        JsonOpt,
        _choose_first_realm,
        _run_cli,
        set_open_browser,
    )
    from poe2brain.config import GameRealm, realm_override
    from poe2brain.output_guard import (
        OutputControls,
        parse_fields_spec,
        reset_output_controls,
        set_output_controls,
    )

    # Expose annotation names in module globals for PEP 563 (`from __future__ import annotations`)
    # evaluation by Typer's `inspect.signature(..., eval_str=True)`.
    globals().update(
        {
            "Annotated": Annotated,
            "GameRealm": GameRealm,
            "JsonOpt": JsonOpt,
            "typer": typer,
        }
    )

    def _parse_positive_max_bytes(raw_val: str, ctx: typer.Context | None = None) -> int:
        try:
            parsed = int(raw_val)
        except ValueError as exc:
            raise typer.BadParameter(
                f"Invalid integer for --max-bytes: {raw_val!r}",
                ctx=ctx,
                param_hint="'--max-bytes'",
            ) from exc
        if parsed <= 0:
            raise typer.BadParameter(
                f"--max-bytes must be a positive integer (> 0), got {parsed}.",
                ctx=ctx,
                param_hint="'--max-bytes'",
            )
        return parsed

    def _extract_output_controls(
        args: list[str],
        ctx: typer.Context | None = None,
    ) -> tuple[OutputControls, list[str]]:
        """Hoist universal JSON output flags from anywhere in argv (before or after subcommands)."""
        compact = False
        full = False
        fields_raw: list[str] = []
        json_out: Path | None = None
        max_bytes: int | None = None

        cleaned: list[str] = []
        tail_after_dashdash: list[str] = []
        i = 0
        n = len(args)
        while i < n:
            tok = args[i]
            if tok == "--":
                tail_after_dashdash = args[i:]
                break
            if tok == "--compact":
                compact = True
                i += 1
                continue
            if tok == "--full":
                full = True
                i += 1
                continue
            if tok == "--fields":
                if i + 1 >= n or args[i + 1].startswith("--"):
                    raise typer.BadParameter(
                        "Option '--fields' requires a comma-separated value.",
                        ctx=ctx,
                        param_hint="'--fields'",
                    )
                fields_raw.append(args[i + 1])
                i += 2
                continue
            if tok.startswith("--fields="):
                fields_raw.append(tok.split("=", 1)[1])
                i += 1
                continue
            if tok == "--json-out":
                if i + 1 >= n or args[i + 1].startswith("--"):
                    raise typer.BadParameter(
                        "Option '--json-out' requires a file path.",
                        ctx=ctx,
                        param_hint="'--json-out'",
                    )
                json_out = Path(args[i + 1])
                i += 2
                continue
            if tok.startswith("--json-out="):
                json_out = Path(tok.split("=", 1)[1])
                i += 1
                continue
            if tok == "--max-bytes":
                if i + 1 >= n or args[i + 1].startswith("--"):
                    raise typer.BadParameter(
                        "Option '--max-bytes' requires an integer byte limit.",
                        ctx=ctx,
                        param_hint="'--max-bytes'",
                    )
                max_bytes = _parse_positive_max_bytes(args[i + 1], ctx=ctx)
                i += 2
                continue
            if tok.startswith("--max-bytes="):
                max_bytes = _parse_positive_max_bytes(tok.split("=", 1)[1], ctx=ctx)
                i += 1
                continue
            cleaned.append(tok)
            i += 1

        if tail_after_dashdash:
            cleaned.extend(tail_after_dashdash)

        controls = OutputControls(
            compact=compact,
            fields=parse_fields_spec(fields_raw),
            json_out=json_out,
            max_bytes=max_bytes,
            full=full,
        )
        return controls, cleaned

    def _command_accepts_option(cmd: Any, opt_name: str) -> bool:
        for param in getattr(cmd, "params", ()):
            if opt_name in getattr(param, "opts", ()):
                return True
        return False

    def _option_takes_value(cmd: Any, tok: str) -> bool:
        if "=" in tok:
            return False
        for param in getattr(cmd, "params", ()):
            if tok in getattr(param, "opts", ()) or tok in getattr(param, "secondary_opts", ()):
                return not getattr(param, "is_flag", False)
        return False

    def _unwrap_lazy_command(cmd: Any) -> Any:
        if cmd is None:
            return None
        loader = getattr(cmd, "_load", None)
        if callable(loader):
            return loader()
        return cmd

    class _PoE2CliGroup(TyperGroup):
        """Typer group supporting universal token-governance flags on every subcommand."""

        def _resolve_target_command(self, ctx: Any, cleaned: list[str]) -> Any:
            cur: Any = self
            i = 0
            n = len(cleaned)
            while i < n:
                tok = cleaned[i]
                if tok == "--":
                    break
                if tok.startswith("-"):
                    i += 2 if _option_takes_value(cur, tok) else 1
                    continue
                get_cmd = getattr(cur, "get_command", None)
                if callable(get_cmd):
                    nxt = get_cmd(ctx, tok)
                    if nxt is None:
                        return cur
                    cur = _unwrap_lazy_command(nxt) or nxt
                    i += 1
                    if not callable(getattr(cur, "get_command", None)):
                        return cur
                else:
                    return cur
            return cur if cur is not self else None

        def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
            controls, cleaned = _extract_output_controls(list(args), ctx=ctx)
            # Trade and economy accept the one-shot realm after the command too.
            if cleaned[:1] in (["trade"], ["econ"]):
                for pos, arg in enumerate(cleaned):
                    if arg == "--":
                        break
                    if arg == "--realm" or arg.startswith("--realm="):
                        end = pos + (2 if arg == "--realm" else 1)
                        cleaned = cleaned[pos:end] + cleaned[:pos] + cleaned[end:]
                        break
            ctx.meta["poe2_output_controls"] = controls
            if controls.full or controls.compact:
                leaf = self._resolve_target_command(ctx, cleaned)
                if leaf is not None:
                    insert_idx = cleaned.index("--") if "--" in cleaned else len(cleaned)
                    if (
                        controls.full
                        and _command_accepts_option(leaf, "--full")
                        and "--full" not in cleaned[:insert_idx]
                    ):
                        cleaned.insert(insert_idx, "--full")
                        insert_idx += 1
                    if (
                        controls.compact
                        and _command_accepts_option(leaf, "--compact")
                        and "--compact" not in cleaned[:insert_idx]
                    ):
                        cleaned.insert(insert_idx, "--compact")
            return super().parse_args(ctx, cleaned)

        def invoke(self, ctx: Any) -> Any:
            controls = ctx.meta.get("poe2_output_controls") or OutputControls()
            token = set_output_controls(controls)
            try:
                return super().invoke(ctx)
            finally:
                reset_output_controls(token)

    def _make_lazy_subapp(
        name: str,
        module_path: str,
        attr_name: str,
        help_text: str,
    ) -> typer.Typer:
        class _LazySubAppGroup(TyperGroup):
            _cached_group: Any = None

            def _load(self) -> Any:
                if self._cached_group is None:
                    mod = importlib.import_module(module_path)
                    sub_typer = getattr(mod, attr_name)
                    loaded = typer.main.get_group(sub_typer)
                    loaded.name = self.name
                    self._cached_group = loaded
                return self._cached_group

            def list_commands(self, ctx: Any) -> list[str]:
                return self._load().list_commands(ctx)

            def get_command(self, ctx: Any, cmd_name: str) -> Any:
                return self._load().get_command(ctx, cmd_name)

            def make_context(
                self,
                info_name: str | None,
                args: list[str],
                parent: Any = None,
                **extra: Any,
            ) -> Any:
                # Handle the bare switch after root options such as --realm have been parsed.
                if name == "trade" and args[:1] in (["link"], ["search"]) and "--corrupted" in args:
                    pos = args.index("--corrupted") + 1
                    if pos == len(args) or args[pos].startswith("-"):
                        args.insert(pos, "yes")
                return self._load().make_context(info_name, args, parent=parent, **extra)

            def invoke(self, ctx: Any) -> Any:
                return self._load().invoke(ctx)

            def format_help(self, ctx: Any, formatter: Any) -> None:
                self._load().format_help(ctx, formatter)

        return typer.Typer(
            name=name,
            cls=_LazySubAppGroup,
            help=help_text,
            no_args_is_help=True,
        )

    def _register_lazy_command(
        root_app: typer.Typer,
        cmd_name: str,
        module_path: str,
        target_attr: str,
        help_text: str,
        *,
        is_registrar: bool = False,
    ) -> None:
        class _LazyCmd(TyperCommand):
            _cached_cmd: Any = None

            def _load(self) -> Any:
                if self._cached_cmd is None:
                    mod = importlib.import_module(module_path)
                    target = getattr(mod, target_attr)
                    tmp_app = typer.Typer()
                    if is_registrar:
                        target(tmp_app)
                    else:
                        tmp_app.command(cmd_name)(target)
                    group = typer.main.get_group(tmp_app)
                    loaded = group.commands[cmd_name]
                    loaded.name = cmd_name
                    self._cached_cmd = loaded
                return self._cached_cmd

            def make_context(
                self,
                info_name: str | None,
                args: list[str],
                parent: Any = None,
                **extra: Any,
            ) -> Any:
                return self._load().make_context(info_name, args, parent=parent, **extra)

            def invoke(self, ctx: Any) -> Any:
                return self._load().invoke(ctx)

            def format_help(self, ctx: Any, formatter: Any) -> None:
                self._load().format_help(ctx, formatter)

        def _placeholder() -> None:
            pass

        root_app.command(cmd_name, cls=_LazyCmd, help=help_text)(_placeholder)

    def _root_callback(
        ctx: typer.Context,
        realm: Annotated[
            GameRealm | None, typer.Option("--realm", help="Override the realm for this command.")
        ] = None,
        version: Annotated[
            bool,
            typer.Option(
                "--version",
                "-V",
                callback=_version_flag_callback,
                is_eager=True,
                help="Show version, attribution, and license notice and exit.",
            ),
        ] = False,
        open_browser: Annotated[
            bool,
            typer.Option(
                "--open-browser",
                help=(
                    "Open the verification URL in the system browser if Cloudflare "
                    "challenges a call."
                ),
            ),
        ] = False,
    ) -> None:
        """Path of Exile 2 intelligence engine for AI agents and power users."""
        if realm is not None:
            token = realm_override.set(realm)
            ctx.call_on_close(lambda: realm_override.reset(token))
        set_open_browser(open_browser)
        if ctx.invoked_subcommand is None:
            _choose_first_realm()
            typer.echo(ctx.get_help())

    def _fast_version_cmd(json_output: JsonOpt = False) -> None:
        """Show poe2brain version, target PoE2 patch, default league, and runtime readiness."""
        if not json_output:
            from poe2brain.cli.setup_cmds import version_cmd as _setup_version_cmd

            _setup_version_cmd(json_output=False)
            return

        cli_pkg = sys.modules.get("poe2brain.cli")
        status_fn = (
            getattr(cli_pkg, "collect_engine_status", collect_engine_status)
            if cli_pkg is not None
            else collect_engine_status
        )
        _run_cli(
            True,
            status_fn,
            lambda _: None,
            suppress_update_notice=True,
            include_runtime_notices=False,
        )

    built = typer.Typer(
        name="poe2",
        cls=_PoE2CliGroup,
        help=(
            "poe2brain — Path of Exile 2 intelligence CLI. Run 'poe2 mcp' for stdio MCP.\n\n"
            "Universal --json output flags (accepted on any command): "
            "--compact | --fields <dot.paths> | --json-out <file> | --max-bytes <N> | --full "
            "(env: POE2BRAIN_MAX_JSON_BYTES)."
        ),
        invoke_without_command=True,
    )
    built.callback()(_root_callback)

    lazy_subapps: tuple[tuple[str, str, str, str], ...] = (
        (
            "campaign",
            "poe2brain.cli.campaign_cmds",
            "campaign_app",
            "Browse campaign objectives and track progress from Client.txt.",
        ),
        (
            "wiki",
            "poe2brain.cli.wiki_cmds",
            "wiki_app",
            (
                "Pillar 1: Grounded PoE2 gamedata, mechanics, gems, bases, "
                "tablets, relics, & regex."
            ),
        ),
        (
            "pob",
            "poe2brain.cli.pob_cmds",
            "pob_app",
            "Pillar 2: Headless PoB2 calculation, audit, optimizers, tree, supports, & what-if.",
        ),
        (
            "guide",
            "poe2brain.cli.guide_cmds",
            "guide_app",
            "Save, compare and share local PoB2 build and crafting guides.",
        ),
        (
            "notes",
            "poe2brain.cli.notes_cmds",
            "notes_app",
            "Player notes shared with every AI client: rules, learned facts, characters.",
        ),
        (
            "econ",
            "poe2brain.cli.trade_cmds",
            "econ_app",
            "Pillar 3a: Live PoE2 currency & unique economy (Exalted = 1.0).",
        ),
        (
            "trade",
            "poe2brain.cli.trade_cmds",
            "trade_app",
            "Pillar 3b: PoE2 Ctrl+C item parser, price-checker, and live upgrade finder.",
        ),
        (
            "craft",
            "poe2brain.cli.craft_cmds",
            "craft_app",
            "Pillar 4: PoE2 crafting odds, Bellman MDP planner, omens, & craft profit.",
        ),
        (
            "ninja",
            "poe2brain.cli.ninja_cmds",
            "ninja_app",
            "Pillar 5: poe.ninja ladder search, character import, & time-machine timeline.",
        ),
        (
            "filter",
            "poe2brain.cli.filter_cmds",
            "filter_app",
            "Start with 'restyle semi_strict' for a NeverSink-based filter (base-only by default).",
        ),
        (
            "discover",
            "poe2brain.cli.discover_cmds",
            "discover_app",
            "Phase 2 mechanic discovery: MIG, M1-M5 generators, structural detectors.",
        ),
        (
            "auth",
            "poe2brain.cli.setup_cmds",
            "auth_app",
            "Official GGG OAuth 2.1 PKCE login for private/Day-1 PoE2 character imports.",
        ),
        (
            "sync",
            "poe2brain.cli.setup_cmds",
            "sync_app",
            "Rebuild bundled deterministic PoE2 gamedata artifacts.",
        ),
        (
            "bootstrap",
            "poe2brain.cli.setup_cmds",
            "bootstrap_app",
            "Bootstrap local headless runtimes.",
        ),
    )

    for sub_name, sub_mod, sub_attr, sub_help in lazy_subapps:
        built.add_typer(_make_lazy_subapp(sub_name, sub_mod, sub_attr, sub_help), name=sub_name)

    built.command("status")(_fast_version_cmd)
    built.command("version")(_fast_version_cmd)

    lazy_top_commands: tuple[tuple[str, str, str, str, bool], ...] = (
        (
            "plan",
            "poe2brain.cli.setup_cmds",
            "plan_cmd",
            "Plan PoE2 tool calls and show missing inputs for a question.",
            False,
        ),
        (
            "init",
            "poe2brain.cli.setup_cmds",
            "init_cmd",
            "Choose or switch the game realm shared by the CLI and MCP.",
            False,
        ),
        (
            "lang",
            "poe2brain.cli.setup_cmds",
            "lang_cmd",
            "Set the CLI and MCP language. ru, ko and ja localize entity names only.",
            False,
        ),
        (
            "doctor",
            "poe2brain.cli.setup_cmds",
            "doctor_cmd",
            "Verify PoB2 runtime, LuaJIT, SQLite gamedata DB, and MCP readiness.",
            False,
        ),
        (
            "setup-mcp",
            "poe2brain.cli.setup_cmds",
            "setup_mcp_cmd",
            "Configure poe2brain MCP server for AI clients.",
            False,
        ),
        (
            "setup-skill",
            "poe2brain.cli.setup_cmds",
            "setup_skill_cmd",
            "Install poe2brain agent skill into Claude, Codex, Antigravity, OpenCode & Cursor.",
            False,
        ),
        (
            "update",
            "poe2brain.cli.setup_cmds",
            "update_cmd",
            "Check for and install poe2brain updates.",
            False,
        ),
        (
            "uninstall",
            "poe2brain.cli.setup_cmds",
            "uninstall_cmd",
            "Uninstall poe2brain MCP entries and caches.",
            False,
        ),
        (
            "translate",
            "poe2brain.cli.translate_cmds",
            "register_translate_command",
            "Translate PoE2 names in six languages or prose and subtitles in EN/ZH.",
            True,
        ),
        (
            "audit-card",
            "poe2brain.cli.web_cmds",
            "register_web_commands",
            "Audit a PoB2 build for ranked Top 3 DPS/EHP-per-Divine upgrades & HTML share card.",
            True,
        ),
        (
            "overlay",
            "poe2brain.cli.campaign_cmds",
            "overlay_cmd",
            "Open the always-on-top campaign companion.",
            False,
        ),
        (
            "web",
            "poe2brain.cli.web_cmds",
            "register_web_commands",
            "Launch the local interactive PoE2 Build Upgrade Auditor web studio ('GET /').",
            True,
        ),
        (
            "perf",
            "poe2brain.cli.setup_cmds",
            "perf_cmd",
            "Show local zero-phone-home MCP/CLI latency, miss, and alert summary.",
            False,
        ),
    )

    for cmd_name, cmd_mod, cmd_attr, cmd_help, cmd_is_reg in lazy_top_commands:
        _register_lazy_command(
            built,
            cmd_name,
            cmd_mod,
            cmd_attr,
            cmd_help,
            is_registrar=cmd_is_reg,
        )

    _TYPER_APP = built
    globals()["app"] = built
    return built


def _close_loaded_services() -> None:
    mcp_common = sys.modules.get("poe2brain.mcp.common")
    if mcp_common is not None:
        mcp_common.close_services()


def main() -> None:
    if sys.argv[1:2] == ["mcp"]:
        from poe2brain.mcp import main as mcp_main

        mcp_main(sys.argv[2:])
        return

    os.environ.setdefault("POE2BRAIN_POB_AUTO_DAEMON", "1")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass

    fast_rc = _try_stdlib_fast_path(sys.argv[1:])
    if fast_rc is not None:
        if fast_rc != 0:
            raise SystemExit(fast_rc)
        return

    import signal
    import threading

    is_main_thread = threading.current_thread() is threading.main_thread()
    prev_sigterm: Any = None
    if is_main_thread:

        def _handle_sigterm(signum: int, _frame: object) -> None:
            _close_loaded_services()
            raise SystemExit(128 + signum)

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        _build_typer_app()()
    finally:
        _close_loaded_services()
        if is_main_thread and prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)


_LAZY_ATTR_EXPORTS: dict[str, tuple[str, str]] = {
    "BuildLangOpt": ("poe2brain.cli.common", "BuildLangOpt"),
    "JsonOpt": ("poe2brain.cli.common", "JsonOpt"),
    "_choose_first_realm": ("poe2brain.cli.common", "_choose_first_realm"),
    "_display_effective_dps": ("poe2brain.cli.common", "_display_effective_dps"),
    "_display_pob_selection": ("poe2brain.cli.common", "_display_pob_selection"),
    "_emit_json": ("poe2brain.cli.common", "_emit_json"),
    "_fast_is_valid_equip_slot": ("poe2brain.cli._fast_pob", "_fast_is_valid_equip_slot"),
    "_fast_is_valid_rune_equip_slot": (
        "poe2brain.cli._fast_pob",
        "_fast_is_valid_rune_equip_slot",
    ),
    "_maybe_print_tty_update_notice": ("poe2brain.cli.common", "_maybe_print_tty_update_notice"),
    "_prompt_realm": ("poe2brain.cli.common", "_prompt_realm"),
    "_read_item_input": ("poe2brain.cli.common", "_read_item_input"),
    "_render_audited_spirit": ("poe2brain.cli.common", "_render_audited_spirit"),
    "_render_build_stats": ("poe2brain.cli.common", "_render_build_stats"),
    "_run_cli": ("poe2brain.cli.common", "_run_cli"),
    "auth_app": ("poe2brain.cli.setup_cmds", "auth_app"),
    "bootstrap_app": ("poe2brain.cli.setup_cmds", "bootstrap_app"),
    "classify_error_code": ("poe2brain.cli.common", "classify_error_code"),
    "console": ("poe2brain.cli.common", "console"),
    "craft_app": ("poe2brain.cli.craft_cmds", "craft_app"),
    "doctor_cmd": ("poe2brain.cli.setup_cmds", "doctor_cmd"),
    "econ_app": ("poe2brain.cli.trade_cmds", "econ_app"),
    "err_console": ("poe2brain.cli.common", "err_console"),
    "filter_app": ("poe2brain.cli.filter_cmds", "filter_app"),
    "init_cmd": ("poe2brain.cli.setup_cmds", "init_cmd"),
    "ninja_app": ("poe2brain.cli.ninja_cmds", "ninja_app"),
    "pob_app": ("poe2brain.cli.pob_cmds", "pob_app"),
    "set_open_browser": ("poe2brain.cli.common", "set_open_browser"),
    "setup_mcp_cmd": ("poe2brain.cli.setup_cmds", "setup_mcp_cmd"),
    "setup_skill_cmd": ("poe2brain.cli.setup_cmds", "setup_skill_cmd"),
    "sync_app": ("poe2brain.cli.setup_cmds", "sync_app"),
    "trade_app": ("poe2brain.cli.trade_cmds", "trade_app"),
    "uninstall_cmd": ("poe2brain.cli.setup_cmds", "uninstall_cmd"),
    "update_cmd": ("poe2brain.cli.setup_cmds", "update_cmd"),
    "version_cmd": ("poe2brain.cli.setup_cmds", "version_cmd"),
    "wiki_app": ("poe2brain.cli.wiki_cmds", "wiki_app"),
}


def __getattr__(name: str) -> Any:
    if name == "app":
        return _build_typer_app()
    spec = _LAZY_ATTR_EXPORTS.get(name)
    if spec is not None:
        import importlib

        mod_path, attr_name = spec
        val = getattr(importlib.import_module(mod_path), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BuildLangOpt",
    "JsonOpt",
    "_choose_first_realm",
    "_display_effective_dps",
    "_display_pob_selection",
    "_emit_json",
    "_maybe_print_tty_update_notice",
    "_prompt_realm",
    "_read_item_input",
    "_render_audited_spirit",
    "_render_build_stats",
    "_run_cli",
    "app",
    "auth_app",
    "bootstrap_app",
    "classify_error_code",
    "collect_engine_status",
    "console",
    "craft_app",
    "doctor_cmd",
    "econ_app",
    "err_console",
    "filter_app",
    "init_cmd",
    "main",
    "ninja_app",
    "pob_app",
    "setup_mcp_cmd",
    "setup_skill_cmd",
    "sync_app",
    "sys",
    "trade_app",
    "uninstall_cmd",
    "update_cmd",
    "version_cmd",
    "wiki_app",
]
