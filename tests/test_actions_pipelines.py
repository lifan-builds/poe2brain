# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for GitHub Actions data pipelines, remote market bundles, and CN release mirrors."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.config import REPO_ROOT
from poe2brain.http import Poe2HttpClient
from poe2brain.pob.bootstrap import _candidate_github_urls
from poe2brain.trade.economy import (
    EconomyService,
    export_snapshot_dict,
    load_snapshot_from_dict,
)

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _gz_bytes(payload: dict[str, Any]) -> bytes:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=6, mtime=0) as gz:
        gz.write(raw)
    return buf.getvalue()


def test_gitcode_release_mirror_priority_for_own_releases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POE2BRAIN_GITHUB_MIRROR", raising=False)
    gh_asset = (
        "https://github.com/lifan-builds/poe2brain/releases/download/market-data/manifest.json"
    )
    expected_gc = (
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/market-data/manifest.json"
    )

    cn_urls = _candidate_github_urls(gh_asset, cn=True)
    assert cn_urls[0] == expected_gc
    assert cn_urls[-1] == gh_asset

    global_urls = _candidate_github_urls(gh_asset, cn=False)
    assert global_urls[0] == gh_asset
    assert global_urls[1] == expected_gc


def test_economy_stash_item_overview_and_remote_bundle_sync(tmp_path: Path) -> None:
    scout_refs = [
        {"ApiId": "exalted", "RelativePrice": 1.0},
        {"ApiId": "divine", "RelativePrice": 400.0},
        {"ApiId": "chaos", "RelativePrice": 32.0},
    ]
    scout_items = [
        {
            "ItemId": 101,
            "Name": "Against the Darkness",
            "Text": "Against the Darkness",
            "Type": "Time-Lost Diamond",
            "CategoryApiId": "jewel",
            "CurrentPrice": 1800.0,
        }
    ]
    ninja_currency = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "items": [{"id": "divine", "name": "Divine Orb", "detailsId": "divine-orb"}],
        "lines": [{"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 12000.0}],
    }
    ninja_charms = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 366,
                "name": "Rite of Passage",
                "baseType": "Golden Charm",
                "detailsId": "rite-of-passage-golden-charm",
                "primaryValue": 7.0,
                "listingCount": 500,
                "corrupted": False,
                "sparkLine": {"totalChange": 15.0},
            },
            {
                "id": 999,
                "name": "Price Fixed Junk",
                "baseType": "Bronze Charm",
                "detailsId": "price-fixed-junk",
                "primaryValue": 9999.0,
                "listingCount": 1,
                "corrupted": False,
            },
        ],
    }
    ninja_jewels = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 700,
                "name": "Against the Darkness",
                "baseType": "Time-Lost Diamond",
                "detailsId": "against-the-darkness-corrupted",
                "primaryValue": 80.0,
                "listingCount": 25,
                "corrupted": True,
                "sparkLine": {"totalChange": -5.0},
            }
        ],
    }
    ninja_tablets = {
        "core": {"primary": "divine", "rates": {"exalted": 400.0, "chaos": 12.5}, "items": []},
        "lines": [
            {
                "id": 735,
                "name": "Abyss Tablet",
                "baseType": "Abyss Tablet",
                "variant": "Rare",
                "detailsId": "abyss-tablet-abyss-tablet-rare",
                "primaryValue": 0.8,
                "listingCount": 2000,
                "corrupted": False,
                "sparkLine": {"totalChange": 8.0},
            }
        ],
    }

    def upstream_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/ReferenceCurrencies"):
            return httpx.Response(200, json=scout_refs)
        if path.endswith("/Items"):
            return httpx.Response(200, json=scout_items)
        if path.endswith("/economy/exchange/current/overview"):
            return httpx.Response(200, json=ninja_currency)
        if path.endswith("/economy/stash/current/item/overview"):
            itype = request.url.params.get("type")
            if itype == "UniqueCharms":
                return httpx.Response(200, json=ninja_charms)
            if itype == "UniqueJewels":
                return httpx.Response(200, json=ninja_jewels)
            if itype == "PrecursorTablets":
                return httpx.Response(200, json=ninja_tablets)
            return httpx.Response(200, json={"core": ninja_currency["core"], "lines": []})
        raise AssertionError(f"Unexpected upstream request: {request.url}")

    up_http = Poe2HttpClient(sync_transport=httpx.MockTransport(upstream_handler))
    try:
        with EconomyService(
            http_client=up_http,
            cache_dir=tmp_path / "up_cache",
            ninja_exchange_types=("Currency",),
            ninja_item_types=("UniqueCharms", "UniqueJewels", "PrecursorTablets"),
        ) as builder_econ:
            charm = builder_econ.get_price("Rite of Passage", "Forbidden Rites")
            assert charm is not None and charm.exalted == pytest.approx(2800.0)
            assert charm.change_7d_pct == pytest.approx(15.0)

            assert builder_econ.get_price("Price Fixed Junk", "Forbidden Rites") is None

            atd = builder_econ.get_price("Against the Darkness", "Forbidden Rites")
            assert atd is not None and atd.exalted == pytest.approx(1800.0)
            assert atd.change_7d_pct == pytest.approx(-5.0)

            tab = builder_econ.get_price("abyss-tablet-rare", "Forbidden Rites")
            assert tab is not None and tab.exalted == pytest.approx(320.0)

            snap = builder_econ._ensure_snapshot("Forbidden Rites")
            exported = export_snapshot_dict(snap, updated_at="2026-11-30T01:00:00Z")
    finally:
        up_http.close()

    gz_slice = _gz_bytes(exported)
    slice_sha = hashlib.sha256(gz_slice).hexdigest()
    manifest = {
        "schema_version": 1,
        "patch": "1.0.0",
        "updated_at": "2026-11-30T01:00:00Z",
        "slices": [
            {
                "league": "Forbidden Rites",
                "league_slug": "forbiddenrites",
                "mode": "sc",
                "asset": "economy_forbiddenrites_sc.json.gz",
                "sha256": slice_sha,
            }
        ],
    }

    remote_calls: list[str] = []

    def bundle_only_handler(request: httpx.Request) -> httpx.Response:
        remote_calls.append(str(request.url))
        if request.url.path.endswith("/manifest.json"):
            return httpx.Response(200, json=manifest)
        if request.url.path.endswith("/economy_forbiddenrites_sc.json.gz"):
            return httpx.Response(200, content=gz_slice)
        raise AssertionError(f"Should not hit upstream API when bundle matches: {request.url}")

    loaded = load_snapshot_from_dict(exported, fetched_at=500.0)
    assert loaded.rates.divine_exalted == pytest.approx(400.0)

    bundle_http = Poe2HttpClient(sync_transport=httpx.MockTransport(bundle_only_handler))
    try:
        with EconomyService(
            http_client=bundle_http,
            cache_dir=tmp_path / "client_cache",
            remote_snapshot_manifest_url="https://bundle.local/market-data/manifest.json",
        ) as client_econ:
            q = client_econ.get_price("Rite of Passage", "Forbidden Rites")
            assert q is not None and q.exalted == pytest.approx(2800.0)
            item_id = client_econ._resolve_scout_item_id(
                "Against the Darkness", league="Forbidden Rites"
            )
            assert item_id == 101
            assert len(remote_calls) == 2
    finally:
        bundle_http.close()


def test_sync_build_index_skips_closed_ninja_urls_and_exports_multimode(
    tmp_path: Path, monkeypatch
) -> None:
    import sync_build_index as sbi

    monkeypatch.setattr(sbi.NinjaBuildsService, "_cached_get_json", lambda *a, **kw: {})
    assert sbi._is_closed_batch_build_url("https://poe.ninja/poe2/builds/char/a/b") is True
    assert sbi._is_closed_batch_build_url("https://pobb.in/abc123") is False
    assert sbi._is_closed_batch_build_url("https://poe2db.tw/pob/xyz789") is False

    fixture_xml = (REPO_ROOT / "benchmarks" / "fixtures" / "amazon_ice_shot.xml").read_text(
        encoding="utf-8"
    )
    feed_file = tmp_path / "submissions.json"
    feed_file.write_text(
        json.dumps(
            {
                "submissions": [
                    {
                        "url": "https://poe.ninja/poe2/builds/forbiddenrites/character/a/b",
                    },
                    {
                        "account": "hc_tester",
                        "character": "IronAmazon",
                        "league": "HC Forbidden Rites",
                        "mode": "hc_trade",
                        "pob_code": fixture_xml,
                        "url": "https://pobb.in/hcamazon",
                    },
                    {
                        "account": "sc_tester",
                        "character": "GlassAmazon",
                        "league": "Forbidden Rites",
                        "mode": "sc_trade",
                        "pob_code": fixture_xml,
                        "url": "https://poe2db.tw/pob/scamazon",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    manifest_path = sbi.sync_build_index(
        league="Forbidden Rites",
        out_dir=out_dir,
        previous_manifest_url="",
        community_feeds=[str(feed_file)],
        skip_pob_audit=True,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    modes = {s["mode"]: s["build_count"] for s in manifest["slices"]}
    assert modes == {"hc_trade": 1, "sc_trade": 1}

    web_builds = json.loads((out_dir / "web_builds.json").read_text(encoding="utf-8"))
    assert len(web_builds["builds"]) == 2
    assert {b["mode"] for b in web_builds["builds"]} == {"sc_trade", "hc_trade"}


@pytest.mark.parametrize("source,expect_drift", [("direct-datc64", False), ("repoe", True)])
def test_repoe_update_only_triggers_rebuild_for_consumers(
    monkeypatch: pytest.MonkeyPatch, source: str, expect_drift: bool
) -> None:
    import check_upstreams as cu

    meta = {"source_pipeline": source, "generated_at": "2026-12-12T22:05:35Z"}
    monkeypatch.setattr(cu, "read_sqlite_meta", lambda: meta)

    def respond(request: httpx.Request) -> httpx.Response:
        payload = {}
        if "/repoe-fork/" in request.url.path:
            payload = {
                "sha": "7e93110c83",
                "commit": {"committer": {"date": "2026-12-13T08:51:32Z"}},
            }
        return httpx.Response(200, json=payload)

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond))
    )
    report = cu.check_upstreams()
    assert report["drift_detected"] is report["gamedata_drift"] is expect_drift
    assert (
        "Informational (direct-datc64)" in cu.format_upstream_markdown(report)
    ) is not expect_drift


def test_canary_and_upstream_markdown_formatters() -> None:
    import check_upstreams as cu
    import run_canary as rc

    canary_md = rc.format_markdown_summary(
        {
            "ok": True,
            "detected_league": "Forbidden Rites",
            "required_passed": 2,
            "required_total": 2,
            "advisory_warnings": 0,
            "checks": [
                {
                    "name": "poe.ninja /economy/leagues",
                    "required": True,
                    "ok": True,
                    "latency_ms": 42.0,
                    "detail": "6 leagues",
                }
            ],
        }
    )
    assert "HEALTHY" in canary_md
    assert "poe.ninja /economy/leagues" in canary_md

    up_md = cu.format_upstream_markdown(
        {
            "checked_at": "2026-11-30T01:00:00Z",
            "patch": "1.0.0",
            "default_league": "Forbidden Rites",
            "detected_active_league": "Forbidden Rites",
            "drift_detected": True,
            "drift_reasons": ["New PoB2 TreeData folder(s) detected: `1_0`"],
            "upstreams": {
                "pob2": {
                    "pinned_sha": "601768bd1058",
                    "latest_sha": "abcdef123456",
                    "changed": True,
                    "tree_versions": ["0_5", "1_0"],
                },
                "ee2": {
                    "pinned_sha": "cca30662bf31",
                    "latest_sha": "cca30662bf31",
                    "changed": False,
                },
                "repoe": {
                    "used_by_build": True,
                    "db_generated_at": "2026-11-30T00:00:00Z",
                    "latest_sha": "4eb0262760c8",
                    "latest_date": "2026-11-29T13:42:38Z",
                    "changed": False,
                },
            },
            "count_diffs": [{"metric": "gems_count", "before": 1711, "after": 1750, "delta": 39}],
        }
    )
    assert "DRIFT DETECTED" in up_md
    assert "+39" in up_md


def test_publish_gitcode_release_replaces_attachments_by_name(tmp_path: Path) -> None:
    import publish_gitcode_release as pgr

    web_file = tmp_path / "web_builds.json"
    manifest_file = tmp_path / "manifest.json"
    web_file.write_bytes(b'{"builds":[]}')
    manifest_file.write_bytes(b'{"version":1}')
    assets = [
        {"id": 1, "name": "web_builds.json", "type": "source"},
        {"id": 2, "name": "web_builds.json", "type": "attach"},
        {"id": 3, "name": "web_builds.json"},
        {"id": 4, "name": "unrelated.json", "type": "attach"},
    ]
    events: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/releases/tags/build-index"):
            assert request.headers.get("PRIVATE-TOKEN") == "tok-secret"
            events.append("GET")
            return httpx.Response(200, json={"tag_name": "build-index", "assets": assets})
        if request.method == "PATCH" and path.endswith("/releases/build-index"):
            events.append("PATCH")
            return httpx.Response(200, json={"tag_name": "build-index"})
        if request.method == "DELETE" and "/releases/build-index/attach_files/" in path:
            events.append(f"DELETE:{path.rsplit('/', 1)[-1]}")
            return httpx.Response(204)
        if request.method == "GET" and path.endswith("/releases/build-index/upload_url"):
            fname = request.url.params["file_name"]
            events.append(f"UPLOAD_URL:{fname}")
            return httpx.Response(
                200,
                json={
                    "url": f"https://obs.example.invalid/releases/new_uuid/{fname}",
                    "headers": {"x-obs-callback": "cb-token"},
                },
            )
        if request.method == "PUT" and request.url.host == "obs.example.invalid":
            assert "PRIVATE-TOKEN" not in request.headers
            assert request.headers["x-obs-callback"] == "cb-token"
            fname = path.rsplit("/", 1)[-1]
            assert request.content == (tmp_path / fname).read_bytes()
            events.append(f"PUT:{fname}")
            return httpx.Response(200)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        urls = pgr.publish_gitcode_release(
            token="tok-secret",
            tag="build-index",
            title="PoE2 Build Index",
            notes="notes",
            files=[web_file, manifest_file],
            prerelease=True,
            client=client,
        )

    assert events == [
        "GET",
        "PATCH",
        "DELETE:2",
        "DELETE:3",
        "UPLOAD_URL:web_builds.json",
        "PUT:web_builds.json",
        "UPLOAD_URL:manifest.json",
        "PUT:manifest.json",
    ]
    assert urls == [
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/build-index/web_builds.json",
        "https://gitcode.com/lifan-builds/poe2brain/releases/download/build-index/manifest.json",
    ]


def test_publish_gitcode_release_raises_on_failed_upload(tmp_path: Path) -> None:
    import publish_gitcode_release as pgr

    web_file = tmp_path / "web_builds.json"
    web_file.write_bytes(b'{"builds":[]}')

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/releases/tags/build-index"):
            return httpx.Response(404)
        if request.method == "POST" and path.endswith("/releases"):
            return httpx.Response(201, json={"tag_name": "build-index"})
        if request.method == "GET" and path.endswith("/upload_url"):
            return httpx.Response(200, json={"url": "https://obs.example.invalid/web_builds.json"})
        if request.method == "PUT":
            return httpx.Response(500)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError, match="500") as error:
            pgr.publish_gitcode_release(
                token="tok-secret",
                tag="build-index",
                title="PoE2 Build Index",
                notes="notes",
                files=[web_file],
                client=client,
            )
        assert error.value.request.method == "PUT"


def _make_canary_mock_client(
    *,
    leagues_payload: list[dict[str, str]],
    stash_payload: dict[str, Any],
    exchange_payload: dict[str, Any] | None = None,
    scout_status: int = 200,
) -> Poe2HttpClient:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/economy/leagues" in url:
            return httpx.Response(200, json=leagues_payload)
        if "/economy/exchange/current/overview" in url:
            if exchange_payload is not None:
                return httpx.Response(200, json=exchange_payload)
            return httpx.Response(
                200,
                json={
                    "core": {"rates": {"exalted": 1500}},
                    "lines": [{"id": f"cur-{i}"} for i in range(6)],
                },
            )
        if "/economy/stash/current/item/overview" in url:
            assert request.url.params["type"] == "UniqueWeapons"
            return httpx.Response(200, json=stash_payload)
        if "/ReferenceCurrencies" in url:
            return httpx.Response(scout_status, json=[{"apiId": "exalted"}])
        if "NeverSink" in url or ".filter" in url:
            return httpx.Response(200, text="Show\n" + ("# filter line\n" * 100))
        if "/api/version" in url:
            return httpx.Response(
                200, json={"latest_version": "0.4.2", "latest_poe2_patch": "1.0.0"}
            )
        if "api.gitcode.com" in url:
            return httpx.Response(200, json=[])
        if "manifest.json" in url:
            return httpx.Response(200, json={"updated_at": "2026-12-09T00:00:00Z"})
        if "poe2db.tw/cn" in url:
            return httpx.Response(200, text="<html>GemEffects</html>")
        raise AssertionError(f"Unexpected canary URL: {url}")

    return Poe2HttpClient(sync_transport=httpx.MockTransport(handler))


def test_canary_distinguishes_launch_data_gaps_from_exchange_schema_errors() -> None:
    import run_canary as rc

    league = "Conquerors of Wraeclast"
    for payload, expected in [({"lines": []}, "Empty Currency"), ({}, "Malformed exchange")]:
        client = _make_canary_mock_client(
            leagues_payload=[{"id": league}],
            exchange_payload=payload,
            stash_payload={"lines": []},
            scout_status=400,
        )
        try:
            report = rc.run_canary_checks(http_client=client)
        finally:
            client.close()
        assert report["detected_league"] == league
        assert not report["ok"] and report["required_passed"] == 3
        exchange, stash, scout = [c for c in report["checks"] if c["required"] and not c["ok"]]
        assert expected in exchange["detail"]
        assert "Empty UniqueWeapons" in stash["detail"]
        assert scout["status_code"] == 400 and league in scout["detail"]


def test_canary_accepts_priced_unique_weapons_in_active_league() -> None:
    import run_canary as rc

    client = _make_canary_mock_client(
        leagues_payload=[{"id": "Conquerors of Wraeclast"}],
        stash_payload={"lines": [{"name": "Widowhail"}]},
    )
    try:
        report = rc.run_canary_checks(http_client=client)
    finally:
        client.close()
    stash = next(c for c in report["checks"] if "UniqueWeapons" in c["name"])
    assert stash["required"] and stash["ok"]
    assert report["ok"]


def test_canary_allows_empty_stash_lines_only_during_permanent_inter_league() -> None:
    import run_canary as rc

    c_std = _make_canary_mock_client(
        leagues_payload=[{"id": "Standard", "name": "Standard"}],
        stash_payload={"lines": []},
    )
    try:
        rep_std = rc.run_canary_checks(http_client=c_std)
    finally:
        c_std.close()
    assert rep_std["ok"] is True
    assert rep_std["detected_league"] == "Standard"
    stash_std = next(c for c in rep_std["checks"] if "UniqueWeapons" in c["name"])
    assert stash_std["ok"] is True
    assert "inter-league permanent" in stash_std["detail"]

    c_active = _make_canary_mock_client(
        leagues_payload=[{"id": "Conquerors of Wraeclast", "name": "Conquerors of Wraeclast"}],
        stash_payload={"lines": []},
    )
    try:
        rep_active = rc.run_canary_checks(http_client=c_active)
    finally:
        c_active.close()
    assert rep_active["ok"] is False
    stash_active = next(c for c in rep_active["checks"] if "UniqueWeapons" in c["name"])
    assert stash_active["ok"] is False
    assert "Empty UniqueWeapons lines" in stash_active["detail"]

    c_bad = _make_canary_mock_client(
        leagues_payload=[{"id": "Standard", "name": "Standard"}],
        stash_payload={"error": "schema changed"},
    )
    try:
        rep_bad = rc.run_canary_checks(http_client=c_bad)
    finally:
        c_bad.close()
    assert rep_bad["ok"] is False
    stash_bad = next(c for c in rep_bad["checks"] if "UniqueWeapons" in c["name"])
    assert stash_bad["ok"] is False
    assert "Malformed UniqueWeapons payload" in stash_bad["detail"]


def test_rolling_index_recovers_prior_family_from_rows(tmp_path: Path, monkeypatch) -> None:
    import sync_build_index as sbi

    monkeypatch.delenv("GGG_OAUTH_CLIENT_ID", raising=False)
    previous = tmp_path / "previous"
    expected = {"sc_trade": "Forbidden Rites", "hc_ssf": "HC SSF Forbidden Rites"}
    for mode, name in expected.items():
        sbi.write_gzip_json(
            previous / f"builds_{mode}.json.gz",
            {
                "league": "Conquerors of Wraeclast",
                "league_slug": "forbiddenrites",
                "mode": mode,
                "builds": [{"account": "a", "character": "c", "league": name}],
            },
        )
    for out in (tmp_path / "first", tmp_path / "second"):
        manifest = json.loads(
            sbi.sync_build_index(
                league="Conquerors of Wraeclast",
                previous_dir=previous,
                out_dir=out,
                skip_pob_audit=True,
            ).read_text()
        )
        assert {s["mode"]: s["league"] for s in manifest["slices"]} == expected
        for entry in manifest["slices"]:
            data = (out / entry["asset"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == entry["sha256"]
            payload = json.loads(gzip.decompress(data))
            assert payload["league"] == payload["builds"][0]["league"] == entry["league"]
        assert not (out / "web_builds.json").exists()
        previous = out


def test_current_league_curated_guide_sync_with_historical_index(tmp_path, monkeypatch):
    import sync_build_index as sbi

    from poe2brain.ninja import NinjaBuildsService

    monkeypatch.delenv("GGG_OAUTH_CLIENT_ID", raising=False)
    previous, out = tmp_path / "previous", tmp_path / "index"
    sbi.write_gzip_json(
        previous / "builds_old.json.gz",
        {
            "league": "Forbidden Rites",
            "mode": "sc_trade",
            "builds": [{"account": "old", "character": "old", "league": "Forbidden Rites"}],
        },
    )
    xml = (REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot.xml").read_text()

    def guide(self, url):
        assert url.startswith("https://poe2brain.clifan.com/guides/")
        return httpx.Response(200, text=xml, request=httpx.Request("GET", url))

    monkeypatch.setattr(Poe2HttpClient, "get_response", guide)
    monkeypatch.setattr(NinjaBuildsService, "_cached_get_json", lambda *a, **kw: {})
    manifest = sbi.sync_build_index(
        league="conquerorsofwraeclast",
        previous_dir=previous,
        out_dir=out,
        skip_pob_audit=True,
        community_feeds=[str(SCRIPTS_DIR / "curated_builds.json")],
    )
    data = json.loads(manifest.read_text())
    assert {s["league_slug"]: s["build_count"] for s in data["slices"]} == {
        "forbiddenrites": 1,
        "conquerorsofwraeclast": 2,
    }
    current = next(s for s in data["slices"] if s["league_slug"] == "conquerorsofwraeclast")

    def serve(req):
        if req.url.path == "/manifest.json":
            return httpx.Response(200, json=data)
        assert req.url.path == "/" + current["asset"]
        return httpx.Response(200, content=(out / current["asset"]).read_bytes())

    client = Poe2HttpClient(sync_transport=httpx.MockTransport(serve))
    with NinjaBuildsService(
        http_client=client,
        cache_dir=tmp_path / "cache",
        index_manifest_url="https://example.test/manifest.json",
    ) as service:
        missing = service.sync_build_index("conquerorsofwraeclasthc")
        assert missing.status == "unavailable" and missing.synced_builds == 0
        assert "hc_trade" in missing.notes[0]
        report = service.sync_build_index("conquerorsofwraeclast")
        assert report.synced_builds == report.total_store_builds == 2
        assert service.sync_build_index("Conquerors of Wraeclast").status == "cached_fresh"
        del current["league_slug"]
        assert (
            service.sync_build_index("conquerorsofwraeclast", force_refresh=True).synced_builds == 2
        )
    client.close()
