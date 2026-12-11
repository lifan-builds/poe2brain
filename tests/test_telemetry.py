"""Tests for zero-phone-home local poe2brain telemetry."""

from __future__ import annotations

from pathlib import Path

from poe2brain.telemetry import (
    format_perf_report,
    load_perf_events,
    record_tool_event,
    sanitize_meta,
    summarize_perf_events,
)


def test_sanitize_meta_strips_secrets_and_pii():
    clean = sanitize_meta(
        {
            "poesessid": "secret-cookie",
            "xml": "<PathOfBuilding2/>",
            "zero_match_query": "user@example.com 987654 霜爆",
            "count": 3,
        }
    )
    assert clean == {"zero_match_query": "霜爆", "count": 3}


def test_record_summarize_and_alerts(tmp_path: Path):
    for i in range(10):
        record_tool_event(
            tool="pob_inspect",
            ok=(i < 8),
            duration_ms=3500 if i == 9 else 120,
            error_code="pob_parse_error" if i >= 8 else None,
            meta={"zero_match_query": "电球血法"} if i == 0 else None,
            log_dir=tmp_path,
        )

    events = load_perf_events(days=7, log_dir=tmp_path)
    assert len(events) == 10
    summary = summarize_perf_events(events, days=7, log_dir=tmp_path)
    assert summary["failed_calls"] == 2
    assert summary["failure_rate_pct"] == 20.0
    codes = {a["code"] for a in summary["alerts"]}
    assert codes == {"high_error_rate", "high_p95_latency"}
    assert summary["top_misses"][0]["token"] == "电球血法"
    md = format_perf_report(summary)
    assert "poe2brain-perf" in md and "Alerts" in md


def test_wrap_mcp_wire_and_perf_cli(tmp_path: Path, monkeypatch, capsys):
    import json

    from poe2brain.cli import _try_stdlib_fast_path
    from poe2brain.mcp.common import _wrap_mcp_wire

    monkeypatch.setenv("POE2BRAIN_LOG_DIR", str(tmp_path))

    def poe2_search_fake(query: str) -> dict:
        return {"ok": True, "results": []}

    wrapped = _wrap_mcp_wire(poe2_search_fake)
    raw = wrapped(query="missing-unique-ring")
    assert json.loads(raw) == {"ok": True, "results": []}

    rc = _try_stdlib_fast_path(["perf", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["total_calls"] == 1
    assert "poe2_search_fake" in out["tools"]
    assert out["top_misses"][0]["token"] == "missing-unique-ring"


def test_perf_cli_typer_and_json_out_and_corrupt_line(tmp_path: Path, monkeypatch, capsys):
    import json
    import re

    from typer.testing import CliRunner

    from poe2brain.cli import _try_stdlib_fast_path, app
    from poe2brain.mcp.common import _wrap_mcp_wire

    monkeypatch.setenv("POE2BRAIN_LOG_DIR", str(tmp_path))

    def poe2_failing_tool() -> dict:
        return {"ok": False, "error_type": "DomainFailure", "error": "boom"}

    wrapped = _wrap_mcp_wire(poe2_failing_tool)
    assert json.loads(wrapped())["ok"] is False

    # Inject a corrupted line into today's log and verify valid events still load.
    log_file = next(tmp_path.glob("perf-*.jsonl"))
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")

    record_tool_event(tool="poe2_ok_tool", ok=True, duration_ms=15, log_dir=tmp_path)

    # Fast path with universal --json-out <file>
    out_file = tmp_path / "perf-summary.json"
    rc = _try_stdlib_fast_path(["perf", "--json", "--days", "14", "--json-out", str(out_file)])
    assert rc == 0
    capsys.readouterr()
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert written["window_days"] == 14
    assert written["total_calls"] == 2
    assert written["failed_calls"] == 1
    assert written["top_errors"][0]["error"] == "DomainFailure"

    # Typer path (--help and --json)
    runner = CliRunner()
    help_res = runner.invoke(app, ["perf", "--help"], env={"NO_COLOR": "1", "TERM": "dumb"})
    assert help_res.exit_code == 0
    plain_help = re.sub(r"\x1b\[[0-9;]*m", "", help_res.output)
    assert "--json" in plain_help
    assert "--json-out" not in plain_help

    typer_res = runner.invoke(app, ["perf", "--json", "--days", "14"])
    assert typer_res.exit_code == 0
    typer_out = json.loads(typer_res.output)
    assert typer_out["window_days"] == 14
    assert typer_out["total_calls"] == 2
    assert typer_out["failed_calls"] == 1
