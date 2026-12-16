# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for the ladder co-occurrence PMI/Lift anomaly radar."""

from __future__ import annotations

import json
import math
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.ninja import cooccurrence
from poe2brain.ninja.cooccurrence import (
    cache_anomalies,
    find_anomalies,
    load_records_file,
    record_entities,
    run_anomaly_radar,
)
from poe2brain.ninja.protobuf import encode_ndic_dictionary, encode_varint

LIVE_ENABLED = os.environ.get("POE2_LIVE_TESTS") == "1"


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "cache"
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache))
    return cache


def _char(
    level: int = 90,
    asc: str = "Deadeye",
    uniques: tuple[str, ...] = (),
    skills: tuple[str, ...] = (),
    supports: tuple[str, ...] = (),
    keystones: tuple[str, ...] = (),
    name: str = "",
) -> dict[str, Any]:
    return {
        "account": "acc",
        "character": name,
        "ascendancy_name": asc,
        "level": level,
        "unique_items": list(uniques),
        "active_skills": list(skills),
        "support_gems": list(supports),
        "keystones": list(keystones),
    }


def _ladder(
    pair_levels: tuple[int, ...] = (88, 90, 95, 99), filler: int = 36
) -> list[dict[str, Any]]:
    """`len(pair_levels)` characters use both A and B; `filler` use only common gear."""
    pair = [
        _char(level=lv, uniques=("The Thaumic Draw",), skills=("Lightning Arrow",), name=f"p{i}")
        for i, lv in enumerate(pair_levels)
    ]
    return pair + [
        _char(uniques=("Tabula Rasa",), skills=("Spark",), name=f"f{i}") for i in range(filler)
    ]


def _earlier(current: list[dict[str, Any]], keep_pair: int) -> list[dict[str, Any]]:
    """Same characters; only the first `keep_pair` pair users had the pair back then."""
    out = []
    for rec in current:
        if rec["character"].startswith("p") and int(rec["character"][1:]) >= keep_pair:
            rec = {**rec, "unique_items": ["Tabula Rasa"], "active_skills": ["Spark"]}
        out.append(rec)
    return out


def test_record_entities_tags_kinds() -> None:
    rec = _char(uniques=("Widowhail",), skills=("Ice Shot",), supports=("Pierce",),
                keystones=("Eldritch Battery",))
    assert record_entities(rec) == {
        ("unique", "Widowhail"),
        ("skill", "Ice Shot"),
        ("support", "Pierce"),
        ("keystone", "Eldritch Battery"),
    }
    assert record_entities({"entities": {"weapon": ["Bow"]}}) == {("weapon", "Bow")}


def test_lift_pmi_share_and_median_level() -> None:
    report = find_anomalies(_ladder(), min_count=4, max_share=20.0, min_lift=5.0)
    assert report["sample_size"] == 40
    [row] = report["anomalies"]
    assert (row["entity_a"], row["kind_a"]) == ("Lightning Arrow", "skill")
    assert (row["entity_b"], row["kind_b"]) == ("The Thaumic Draw", "unique")
    assert (row["count"], row["count_a"], row["count_b"]) == (4, 4, 4)
    assert row["share_pct"] == 10.0
    assert row["lift"] == 10.0
    assert row["pmi"] == round(math.log2(10.0), 3)
    assert row["median_level"] == 92.5
    assert row["velocity_24h"] is None and row["previous_count"] is None


def test_min_level_and_ascendancy_filters() -> None:
    records = _ladder() + [_char(level=80, uniques=("The Thaumic Draw",)) for _ in range(10)]
    assert find_anomalies(records, min_count=4, max_share=20.0, min_lift=5.0)["sample_size"] == 40
    asc = find_anomalies(records, ascendancy="deadeye", min_count=4, max_share=20, min_lift=5)
    assert asc["sample_size"] == 40
    none = find_anomalies(records, ascendancy="Titan", min_count=1, max_share=100, min_lift=0)
    assert none["sample_size"] == 0 and none["anomalies"] == []


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"min_count": 4, "max_share": 20.0, "min_lift": 5.0}, 1),
        ({"min_count": 5, "max_share": 20.0, "min_lift": 5.0}, 0),
        ({"min_count": 4, "max_share": 9.9, "min_lift": 5.0}, 0),
        ({"min_count": 4, "max_share": 20.0, "min_lift": 10.01}, 0),
    ],
)
def test_threshold_filters(kwargs: dict[str, float], expected: int) -> None:
    assert len(find_anomalies(_ladder(), **kwargs)["anomalies"]) == expected


def test_common_pairs_are_not_anomalies_and_ranking_is_deterministic() -> None:
    records = _ladder() + [
        _char(uniques=("Rare Pair A",), skills=("Rare Pair B",)) for _ in range(4)
    ]
    report = find_anomalies(records, min_count=4, max_share=20.0, min_lift=1.0, limit=5)
    names = [(r["entity_a"], r["entity_b"]) for r in report["anomalies"]]
    assert names == [("Lightning Arrow", "The Thaumic Draw"), ("Rare Pair B", "Rare Pair A")]
    assert ("Spark", "Tabula Rasa") not in names
    assert report == find_anomalies(records, min_count=4, max_share=20.0, min_lift=1.0, limit=5)


@pytest.mark.parametrize(
    ("hours", "velocity"), [(24.0, 100.0), (168.0, None), (6.0, None), (None, None)]
)
def test_velocity_24h_only_for_verified_24h_interval(hours: float | None, velocity: Any) -> None:
    current = _ladder()
    report = find_anomalies(
        current, min_count=4, max_share=20.0, min_lift=5.0,
        previous=_earlier(current, 2), compare_interval_hours=hours,
    )
    [row] = report["anomalies"]
    assert (row["previous_count"], row["share_change_pct"]) == (2, 100.0)
    assert row["velocity_24h"] == velocity
    assert (report["previous_sample_size"], report["compare_interval_hours"]) == (40, hours)
    [new] = find_anomalies(
        current, min_count=4, max_share=20.0, min_lift=5.0,
        previous=_earlier(current, 0), compare_interval_hours=24.0,
    )["anomalies"]
    assert (new["previous_count"], new["share_change_pct"], new["velocity_24h"]) == (0, None, None)


def test_change_uses_only_characters_matched_in_both_snapshots() -> None:
    current = _ladder()
    only_two = [r for r in current if r["character"] in ("p0", "p1")]
    report = find_anomalies(
        current, min_count=4, max_share=20.0, min_lift=5.0, previous=only_two,
        compare_interval_hours=24.0,
    )
    [row] = report["anomalies"]
    assert report["previous_sample_size"] == 2
    assert (row["previous_count"], row["share_change_pct"], row["velocity_24h"]) == (2, 0.0, 0.0)
    anonymous = [{k: v for k, v in r.items() if k != "character"} for r in _earlier(current, 2)]
    report = find_anomalies(
        current, min_count=4, max_share=20.0, min_lift=5.0, previous=anonymous,
        compare_interval_hours=24.0,
    )
    assert report["previous_sample_size"] == 0
    assert report["anomalies"][0]["previous_count"] is None
    assert report["anomalies"][0]["velocity_24h"] is None


def test_edge_cases_empty_and_single_entity_characters() -> None:
    empty = find_anomalies([], min_count=1, max_share=100.0, min_lift=0.0)
    assert (empty["sample_size"], empty["anomalies"], empty["small_sample"]) == (0, [], True)
    singles = [_char(uniques=("Solo",)) for _ in range(30)]
    assert find_anomalies(singles, min_count=1, max_share=100, min_lift=0)["anomalies"] == []
    zero_share = find_anomalies(_ladder(), min_count=1, max_share=0.0, min_lift=0.0)
    assert zero_share["anomalies"] == [] and zero_share["small_sample"] is False


def test_small_sample_notice_reports_required_size() -> None:
    report = find_anomalies(_ladder(), min_count=15, max_share=0.5, min_lift=12.0)
    assert report["small_sample"] is True
    assert "at least 3000 are needed" in report["notes"][0]


def test_load_records_file_formats(tmp_path: Path) -> None:
    recs = _ladder((90,), 1)
    (tmp_path / "a.json").write_text(json.dumps(recs))
    (tmp_path / "b.json").write_text(json.dumps({"builds": recs}, indent=2))
    (tmp_path / "c.ndjson").write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    (tmp_path / "d.ndjson").write_text(json.dumps(recs[0]) + "\n")
    for name in ("a.json", "b.json", "c.ndjson"):
        assert load_records_file(tmp_path / name) == recs
    assert load_records_file(tmp_path / "d.ndjson") == recs[:1]


@pytest.mark.parametrize("key", ["builds", "records"])
def test_load_records_file_keeps_empty_wrapped_collections(tmp_path: Path, key: str) -> None:
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({key: []}))
    assert load_records_file(path) == []
    report = find_anomalies(load_records_file(path), min_level=0, min_count=1, max_share=100)
    assert (report["total_records"], report["sample_size"]) == (0, 0)


def _pb_field(no: int, payload: bytes) -> bytes:
    return encode_varint((no << 3) | 2) + encode_varint(len(payload)) + payload


def _pb_column(col_id: str, *, strs: list[str] | None = None, ints: list[int] | None = None,
               dict_id: str | None = None) -> bytes:
    body = _pb_field(1, col_id.encode())
    for s in strs or ():
        body += _pb_field(7, s.encode())
    if ints is not None:
        body += _pb_field(6, b"".join(encode_varint(i) for i in ints))
    if dict_id:
        body += _pb_field(11, dict_id.encode())
    return _pb_field(12, body)


def test_load_records_from_saved_search_result_protobuf(tmp_path: Path) -> None:
    dict_hash = "ab" * 16
    blob = (
        encode_varint(1 << 3) + encode_varint(2)
        + _pb_field(6, _pb_field(1, b"uniques") + _pb_field(2, dict_hash.encode()))
        + _pb_column("name", strs=["One", "Two"])
        + _pb_column("account", strs=["a", "b"])
        + _pb_column("class", strs=["Deadeye", "Titan"])
        + _pb_column("level", ints=[92, 89])
        + _pb_column("uniques", ints=[1, 0], dict_id="uniques")
    )
    (tmp_path / "search.pb").write_bytes(blob)
    (tmp_path / dict_hash).write_bytes(encode_ndic_dictionary(["Headhunter", "Widowhail"]))
    recs = load_records_file(tmp_path / "search.pb")
    assert [(r["character"], r["ascendancy"], r["level"]) for r in recs] == [
        ("One", "Deadeye", 92),
        ("Two", "Titan", 89),
    ]
    assert record_entities(recs[0]) == {("unique", "Widowhail")}


def test_missing_ndic_dictionary_is_rejected(tmp_path: Path) -> None:
    dict_hash = "ef" * 16
    blob = (
        encode_varint(1 << 3) + encode_varint(1)
        + _pb_field(6, _pb_field(1, b"items") + _pb_field(2, dict_hash.encode()))
        + _pb_column("name", strs=["One"])
        + _pb_column("account", strs=["a"])
        + _pb_column("level", ints=[92])
        + _pb_column("uniques", ints=[0], dict_id="items")
    )
    (tmp_path / "now.pb").write_bytes(blob)
    with pytest.raises(FileNotFoundError, match=dict_hash):
        load_records_file(tmp_path / "now.pb")
    (tmp_path / f"{dict_hash}.ndic").write_bytes(encode_ndic_dictionary(["Widowhail"]))
    assert record_entities(load_records_file(tmp_path / "now.pb")[0]) == {("unique", "Widowhail")}


def test_protobuf_and_json_kinds_match_for_comparisons(tmp_path: Path) -> None:
    dict_hash = "cd" * 16
    blob = (
        encode_varint(1 << 3) + encode_varint(2)
        + _pb_field(6, _pb_field(1, b"items") + _pb_field(2, dict_hash.encode()))
        + _pb_column("name", strs=["One", "Two"])
        + _pb_column("account", strs=["a", "b"])
        + _pb_column("class", strs=["Deadeye", "Deadeye"])
        + _pb_column("level", ints=[92, 90])
        + _pb_column("uniques", ints=[0, 0], dict_id="items")
        + _pb_column("skills", strs=["Ice Shot", "Ice Shot"])
    )
    (tmp_path / "now.pb").write_bytes(blob)
    (tmp_path / dict_hash).write_bytes(encode_ndic_dictionary(["Widowhail"]))
    current = load_records_file(tmp_path / "now.pb")
    previous = [
        {"account": acc, "character": name, "level": 90, "unique_items": ["Widowhail"],
         "active_skills": ["Ice Shot"]}
        for acc, name in (("a", "One"), ("b", "Two"))
    ]
    [row] = find_anomalies(
        current, min_count=1, max_share=100.0, min_lift=0.0, previous=previous
    )["anomalies"]
    assert (row["kind_a"], row["kind_b"]) == ("skill", "unique")
    assert (row["previous_count"], row["share_change_pct"]) == (2, 0.0)


def test_cache_anomalies_writes_runtime_summary_table(_isolated_cache: Path) -> None:
    report = {
        "league": "Conquerors of Wraeclast",
        "sample_size": 40,
        **find_anomalies(_ladder(), min_count=4, max_share=20.0, min_lift=5.0),
    }
    path = cache_anomalies(report)
    assert path.parent == _isolated_cache
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT entity_a, entity_b, lift FROM ninja_cooccurrence").fetchall()
    assert rows == [("Lightning Arrow", "The Thaumic Draw", 10.0)]


class _StubService:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = records

    def get_snapshot_state(self, league: str) -> Any:
        return SimpleNamespace(
            primary=SimpleNamespace(total_characters=1000, snapshot_name="conquerors-of-wraeclast")
        )

    def _load_builds_for_query(self, **_: Any) -> tuple[list[dict[str, Any]], None, list, bool]:
        return self.records, None, [], True


def test_run_anomaly_radar_build_store_and_timemachine(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    def _fake_tm(svc: Any, records: Any, *, overview_slug: str, label: str) -> Any:
        calls.update(n=len(records), slug=overview_slug, label=label)
        return _earlier(list(records), 2), []

    monkeypatch.setattr(cooccurrence, "timemachine_records", _fake_tm)
    report = run_anomaly_radar(
        _StubService(_ladder()),
        league="Conquerors of Wraeclast",
        min_count=4,
        max_share=20.0,
        min_lift=5.0,
        compare_snapshot="day-1",
    )
    assert calls == {"n": 40, "slug": "conquerors-of-wraeclast", "label": "day-1"}
    assert report["source"] == "build_store"
    assert report["ladder_total_characters"] == 1000
    assert report["anomalies"][0]["velocity_24h"] == 100.0
    assert report["compare_interval_hours"] == 24.0
    assert any("40 of 1,000 live ladder characters" in n for n in report["notes"])
    week = run_anomaly_radar(
        _StubService(_ladder()), league="Conquerors of Wraeclast", min_count=4,
        max_share=20.0, min_lift=5.0, compare_snapshot="week-1",
    )
    assert week["compare_interval_hours"] == 168.0
    assert (week["anomalies"][0]["share_change_pct"], week["anomalies"][0]["velocity_24h"]) == (
        100.0,
        None,
    )
    with pytest.raises(ValueError, match="compare-snapshot"):
        run_anomaly_radar(_StubService([]), league="x", compare_snapshot="yesterday")


def _write_input(tmp_path: Path) -> Path:
    path = tmp_path / "ladder.json"
    path.write_text(json.dumps(_ladder()))
    return path


def test_cli_json_output(tmp_path: Path) -> None:
    path = _write_input(tmp_path)
    prev = tmp_path / "prev.ndjson"
    prev.write_text("\n".join(json.dumps(r) for r in _earlier(_ladder(), 2)))
    args = ["ninja", "anomalies", "--input", str(path), "--min-count", "4", "--max-share",
            "20", "--min-lift", "5", "--compare-snapshot", str(prev), "--json"]
    res = CliRunner().invoke(app, args)
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["source"] == "input_file" and data["sample_size"] == 40
    assert data["filters"]["min_level"] == 88
    [row] = data["anomalies"]
    assert (row["entity_b"], row["lift"]) == ("The Thaumic Draw", 10.0)
    assert (row["share_change_pct"], row["velocity_24h"]) == (100.0, None)
    assert json.loads(CliRunner().invoke(app, args).output)["anomalies"] == data["anomalies"]


def test_cli_table_rendering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from poe2brain.cli.common import console

    monkeypatch.setenv("POE2_REALM", "international")
    monkeypatch.setattr(console, "width", 200)
    path = _write_input(tmp_path)
    res = CliRunner().invoke(
        app,
        ["ninja", "anomalies", "--input", str(path), "--min-count", "4", "--max-share", "20",
         "--min-lift", "5"],
    )
    assert res.exit_code == 0, res.output
    assert "Co-occurrence Anomalies" in res.output
    assert "The Thaumic Draw" in res.output and "10.0" in res.output
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(_earlier(_ladder(), 2)))
    cmp_res = CliRunner().invoke(
        app,
        ["ninja", "anomalies", "--input", str(path), "--min-count", "4", "--max-share", "20",
         "--min-lift", "5", "--compare-snapshot", str(prev)],
    )
    assert "Δ share" in cmp_res.output and "Vel 24h" not in cmp_res.output
    assert "+100.0%" in cmp_res.output
    empty = CliRunner().invoke(app, ["ninja", "anomalies", "--input", str(path)])
    assert "No pairs passed the filters." in empty.output
    assert "Small sample" in empty.output


@pytest.mark.live
@pytest.mark.skipif(not LIVE_ENABLED, reason="set POE2_LIVE_TESTS=1 for live poe.ninja smoke")
def test_live_anomalies_smoke_build_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2_REALM", "international")
    res = CliRunner().invoke(
        app,
        ["ninja", "anomalies", "--league", "conquerors-of-wraeclast", "--min-level", "88",
         "--max-share", "0.5", "--min-count", "10", "--min-lift", "10", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["source"] == "build_store"
    assert data["ladder_total_characters"] and data["ladder_total_characters"] > 0
    assert data["sample_size"] <= data["total_records"]
    for row in data["anomalies"]:
        assert row["count"] >= 10 and row["share_pct"] <= 0.5 and row["lift"] >= 10
