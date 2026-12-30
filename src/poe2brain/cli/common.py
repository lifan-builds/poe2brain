# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console

from poe2brain.config import (
    NAME_LANGUAGE_NOTICE,
    NAME_LANGUAGES,
    BuildLanguage,
    GameRealm,
    get_game_realm,
    get_preferred_language,
)
from poe2brain.output_guard import (
    DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES,
    classify_error_code,
    get_output_controls,
    large_payload_stderr_hint,
    serialize_json_payload,
)

console = Console()
err_console = Console(stderr=True)

_LARGE_PAYLOAD_THRESHOLD_BYTES = DEFAULT_LARGE_PAYLOAD_THRESHOLD_BYTES

JsonOpt = Annotated[
    bool,
    typer.Option("--json", help="Emit structured JSON output."),
]

FullOpt = Annotated[
    bool,
    typer.Option("--full", help="Return full verbose payload fields instead of slim defaults."),
]

BuildLangOpt = Annotated[
    BuildLanguage | None,
    typer.Option("--lang", help="Output language (en, zh, zh-CN, zh-TW, ru, ko, ja)."),
]

_CLI_OPEN_BROWSER: bool = False


def set_open_browser(enabled: bool) -> None:
    global _CLI_OPEN_BROWSER
    _CLI_OPEN_BROWSER = enabled


def _emit_json(data: Any, *, full: bool = False) -> None:
    serialized = serialize_json_payload(data)
    typer.echo(serialized)
    effective_full = full or get_output_controls().full
    if not effective_full and len(serialized.encode("utf-8")) > _LARGE_PAYLOAD_THRESHOLD_BYTES:
        hint = large_payload_stderr_hint(serialized, full=False)
        if hint:
            typer.echo(hint, err=True)


def _attach_cli_runtime_notices(payload: dict[str, Any]) -> dict[str, Any]:
    mcp_common = sys.modules.get("poe2brain.mcp.common")
    if mcp_common is not None:
        return mcp_common.attach_runtime_notices(payload)

    if get_game_realm() is None:
        return {
            **payload,
            "_runtime_notices": [
                {
                    "code": "game_realm_unset",
                    "message": (
                        "Game realm is unset. Ask whether the player plays 国服 (cn) or "
                        "国际服 (international), then run `poe2 init <cn|international>` "
                        "or set `POE2_REALM`."
                    ),
                    "action": "poe2 init",
                }
            ],
        }
    return payload


def _run_cli(
    json_output: bool,
    compute_fn: Callable[[], Any],
    render_fn: Callable[[Any], None],
    *,
    lang: BuildLanguage | None = None,
    suppress_update_notice: bool = False,
    include_runtime_notices: bool = True,
    full_output: bool = False,
    prompt_realm: bool = True,
) -> None:
    del suppress_update_notice
    from poe2brain.i18n.resolver import localize_report
    from poe2brain.models.common import Poe2Model

    global _CLI_OPEN_BROWSER
    eff_lang: BuildLanguage = lang if lang is not None else get_preferred_language()
    try:
        try:
            if not json_output and prompt_realm:
                _choose_first_realm()
            result = compute_fn()
            if isinstance(result, dict):
                result = localize_report(result, eff_lang, display=not json_output)
        except typer.Exit:
            raise
        except Exception as exc:
            from poe2brain.mcp.common import format_domain_error

            err_payload = format_domain_error(
                exc, lang=eff_lang, open_browser=True if _CLI_OPEN_BROWSER else None
            )
            err_payload.setdefault(
                "error_code",
                classify_error_code(
                    exc,
                    error_type=str(err_payload.get("error_type") or ""),
                    message=str(err_payload.get("error") or ""),
                ),
            )
            if json_output:
                _emit_json(err_payload)
            else:
                err_console.print(
                    f"[bold red]Error ({err_payload['error_type']}):[/bold red] "
                    f"{err_payload['error']}"
                )
                if "browser_url" in err_payload:
                    suffix = " (opened in browser)" if err_payload.get("browser_opened") else ""
                    typer.echo(f"{err_payload['browser_url']}{suffix}", err=True)
                if err_payload.get("hint"):
                    err_console.print(f"[yellow]Hint:[/yellow] {err_payload['hint']}")
            raise typer.Exit(code=1) from None

        if json_output:
            out_payload = (
                result.model_dump(mode="json") if isinstance(result, Poe2Model) else result
            )
            if include_runtime_notices and isinstance(out_payload, dict):
                out_payload = _attach_cli_runtime_notices(out_payload)
            _emit_json(out_payload, full=full_output)
        else:
            render_fn(result)
            if eff_lang in NAME_LANGUAGES and isinstance(result, dict):
                typer.echo(NAME_LANGUAGE_NOTICE)
    finally:
        _CLI_OPEN_BROWSER = False


def _read_item_input(
    *,
    file_path: Path | None = None,
    text: str | None = None,
    positional: str | None = None,
    allow_empty: bool = False,
) -> str | None:
    if file_path is not None:
        if not file_path.is_file():
            raise FileNotFoundError(f"Item file not found: {file_path}")
        return file_path.read_text(encoding="utf-8")
    if text is not None and text.strip():
        return text
    if positional is not None and positional.strip():
        pos = positional.strip()
        if pos == "-":
            return sys.stdin.read()
        cand = Path(pos).expanduser()
        if "\n" not in pos and len(pos) < 512 and cand.is_file():
            return cand.read_text(encoding="utf-8")
        return positional
    if allow_empty:
        return None
    raise ValueError('Provide item text via --text "<ctrl_c>" or --file <path>.')


def _prompt_realm() -> GameRealm:
    return typer.prompt(
        "选择游戏服务器 / Choose your game realm [cn = 国服, international = 国际服]",
        type=GameRealm,
        err=True,
    )


def _choose_first_realm() -> None:
    import poe2brain.cli as cli_pkg

    if cli_pkg.sys.stdin.isatty() and cli_pkg.sys.stderr.isatty() and get_game_realm() is None:
        from poe2brain.mcp.knowledge_tools import poe2_init

        poe2_init(cli_pkg._prompt_realm())
