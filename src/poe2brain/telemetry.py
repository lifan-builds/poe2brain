# SPDX-License-Identifier: GPL-3.0-only
"""Zero-phone-home local performance & miss telemetry for poe2brain CLI/MCP.

Writes privacy-safe JSONL records to ``~/.poe2brain/logs/perf-YYYY-MM-DD.jsonl``
(overridable via ``POE2BRAIN_LOG_DIR``; disableable via ``POE2BRAIN_LOG=0``).
Never transmits any data over the network.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
from typing import Any

DEFAULT_RETENTION_DAYS = 30
_SENSITIVE_KEY_RE = re.compile(r"email|token|secret|password|cookie|poesessid|raw|xml|prompt", re.IGNORECASE)
_TOKEN_CLEAN_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff &+_./-]+")


def get_log_dir(log_dir: Path | None = None) -> Path:
    if log_dir is not None:
        return Path(log_dir)
    override = os.environ.get("POE2BRAIN_LOG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".poe2brain" / "logs"


def sanitize_query_token(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = re.sub(r"\S+@\S+", " ", raw.lower())
    cleaned = re.sub(r"\d{4,}", " ", cleaned)
    cleaned = _TOKEN_CLEAN_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:48].strip()
    return cleaned if len(cleaned) >= 2 and re.search(r"[a-z\u4e00-\u9fff]", cleaned) else None


def sanitize_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(meta, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in list(meta.items())[:10]:
        if not k or _SENSITIVE_KEY_RE.search(str(k)):
            continue
        if isinstance(v, (bool, int, float)):
            out[str(k)[:48]] = v
        elif isinstance(v, str):
            val = sanitize_query_token(v) if k in ("zero_match_query", "missing_token") else v.strip()[:64]
            if val:
                out[str(k)[:48]] = val
    return out


def record_tool_event(
    *,
    tool: str,
    ok: bool,
    duration_ms: float,
    surface: str = "mcp",
    error_code: str | None = None,
    meta: dict[str, Any] | None = None,
    log_dir: Path | None = None,
) -> Path | None:
    """Append a single local JSONL telemetry record; never raises."""
    if os.environ.get("POE2BRAIN_LOG", "1").strip() == "0":
        return None
    try:
        base = get_log_dir(log_dir)
        base.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        target = base / f"perf-{now.strftime('%Y-%m-%d')}.jsonl"
        payload = {
            "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "surface": surface[:24],
            "tool": tool[:64],
            "ok": bool(ok),
            "duration_ms": max(0, int(round(duration_ms))),
            **({"error_code": str(error_code)[:64]} if error_code else {}),
            **({"meta": sanitize_meta(meta)} if meta else {}),
        }
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return target
    except OSError:
        return None


def _percentile(sorted_vals: list[int], p: float) -> int:
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil((p / 100.0) * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def load_perf_events(days: int = 7, log_dir: Path | None = None) -> list[dict[str, Any]]:
    base = get_log_dir(log_dir)
    if not base.is_dir():
        return []
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).strftime("%Y-%m-%d")
    events: list[dict[str, Any]] = []
    for path in sorted(base.glob("perf-*.jsonl")):
        day_str = path.stem.removeprefix("perf-")
        if day_str < cutoff:
            continue
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    events.append(json.loads(line))
        except (OSError, json.JSONDecodeError):
            continue
    return events


def summarize_perf_events(
    events: list[dict[str, Any]],
    *,
    days: int = 7,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    by_tool_ms: dict[str, list[int]] = defaultdict(list)
    by_tool_fail: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    misses: Counter[str] = Counter()

    total = len(events)
    failed = 0
    for ev in events:
        tool = str(ev.get("tool") or "unknown")
        by_tool_ms[tool].append(int(ev.get("duration_ms") or 0))
        if not ev.get("ok", True):
            failed += 1
            by_tool_fail[tool] += 1
            if ev.get("error_code"):
                errors[str(ev["error_code"])] += 1
        meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
        tok = meta.get("zero_match_query") or meta.get("missing_token")
        if isinstance(tok, str) and tok:
            misses[tok] += 1

    tools_summary: dict[str, dict[str, Any]] = {}
    alerts: list[dict[str, Any]] = []
    for tool, vals in sorted(by_tool_ms.items(), key=lambda kv: -len(kv[1])):
        sv = sorted(vals)
        n = len(sv)
        f = by_tool_fail[tool]
        p50 = _percentile(sv, 50)
        p95 = _percentile(sv, 95)
        rate = round(100.0 * f / n, 1) if n else 0.0
        tools_summary[tool] = {"calls": n, "failed": f, "failure_rate_pct": rate, "p50_ms": p50, "p95_ms": p95}
        if n >= 5 and p95 > 3000:
            alerts.append({"code": "high_p95_latency", "severity": "warning", "tool": tool, "value": p95, "threshold": 3000})

    overall_fail_pct = round(100.0 * failed / total, 1) if total else 0.0
    if total >= 10 and overall_fail_pct > 5.0:
        alerts.append(
            {
                "code": "high_error_rate",
                "severity": "critical" if overall_fail_pct >= 15.0 else "warning",
                "value": overall_fail_pct,
                "threshold": 5.0,
            }
        )

    return {
        "window_days": days,
        "log_dir": str(get_log_dir(log_dir)),
        "total_calls": total,
        "failed_calls": failed,
        "failure_rate_pct": overall_fail_pct,
        "tools": tools_summary,
        "top_errors": [{"error": k, "count": v} for k, v in errors.most_common(6)],
        "top_misses": [{"token": k, "count": v} for k, v in misses.most_common(8)],
        "alerts": alerts,
    }


def format_perf_report(summary: dict[str, Any], fmt: str = "markdown") -> str:
    if fmt == "json":
        return json.dumps(summary, indent=2, ensure_ascii=False)
    lines = [
        f"# poe2brain-perf window={summary['window_days']}d calls={summary['total_calls']} "
        f"failed={summary['failed_calls']} ({summary['failure_rate_pct']}%)"
    ]
    if summary.get("alerts"):
        lines.append("## Alerts")
        for al in summary["alerts"]:
            lines.append(f"- [{al['severity'].upper()}] {al['code']}: {al['value']} > {al['threshold']}")
    for tool, st in list((summary.get("tools") or {}).items())[:10]:
        lines.append(f"- {tool}: calls={st['calls']} fail={st['failed']} p50={st['p50_ms']}ms p95={st['p95_ms']}ms")
    if summary.get("top_misses"):
        lines.append("## Top Unmatched Queries")
        for m in summary["top_misses"][:5]:
            lines.append(f"- {m['token']} ({m['count']}x)")
    return "\n".join(lines)


def build_perf_report(days: int = 7, fmt: str = "markdown", log_dir: Path | None = None) -> str:
    events = load_perf_events(days=days, log_dir=log_dir)
    summary = summarize_perf_events(events, days=days, log_dir=log_dir)
    return format_perf_report(summary, fmt=fmt)


def run_perf_cli(argv: list[str], *, json_out: bool = False) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="poe2 perf", add_help=True)
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7)")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output JSON summary")
    args = parser.parse_args(argv)
    fmt = "json" if (args.as_json or json_out) else "markdown"
    sys.stdout.write(build_perf_report(days=max(1, min(90, args.days)), fmt=fmt) + "\n")
    sys.stdout.flush()
    return 0


def perf_cmd(
    days: int = 7,
    json_out: bool = False,
) -> None:
    """Show local zero-phone-home MCP/CLI latency, error, miss, and alert summary."""
    import sys

    fmt = "json" if json_out else "markdown"
    sys.stdout.write(build_perf_report(days=max(1, min(90, days)), fmt=fmt) + "\n")
    sys.stdout.flush()

