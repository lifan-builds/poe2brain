# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import gzip
import json
import os
import zlib
from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.config import POE2_PATCH
from poe2brain.http import BrowserVerificationRequired, Poe2HttpClient
from poe2brain.ninja import (
    BuildStore,
    NinjaBuildsService,
    decode_ndic_dictionary,
    decode_pob2_code_to_xml,
    decode_search_result,
    encode_ndic_dictionary,
    encode_varint,
    inspect_pob2_xml_or_code,
)

LIVE_ENABLED = os.environ.get("POE2_LIVE_TESTS") == "1"
SAMPLE_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "sample_builds.json.gz"
)
SAMPLE_LICENSE_PATH = Path(__file__).resolve().parent / "fixtures" / "LICENSE.pobr"


def _pb_tag(field_no: int, wire_type: int) -> bytes:
    return encode_varint((field_no << 3) | wire_type)


def _pb_bytes(field_no: int, payload: bytes) -> bytes:
    return _pb_tag(field_no, 2) + encode_varint(len(payload)) + payload


def _pb_str(field_no: int, text: str) -> bytes:
    return _pb_bytes(field_no, text.encode("utf-8"))


def _pb_uint(field_no: int, val: int) -> bytes:
    return _pb_tag(field_no, 0) + encode_varint(val)


def _pb_packed(field_no: int, vals: list[int]) -> bytes:
    return _pb_bytes(field_no, b"".join(encode_varint(v) for v in vals))


def _make_mock_http_client(
    handler_fn: Any,
) -> Poe2HttpClient:
    transport = httpx.MockTransport(handler_fn)
    sync_c = httpx.Client(transport=transport)
    client = Poe2HttpClient()
    client._sync_client = sync_c
    return client


def _mock_ninja_handler_factory(sample_pob_code: str):
    build_index = {
        "leagueBuilds": [
            {
                "leagueName": "Forbidden Rites",
                "leagueUrl": "forbiddenrites",
                "total": 124092,
                "status": 0,
                "category": 0,
                "hardcore": False,
                "statistics": [
                    {"class": "Gemling Legionnaire", "percentage": 31.85, "trend": -1},
                    {"class": "Martial Artist", "percentage": 10.72, "trend": 1},
                    {"class": "Oracle", "percentage": 7.30, "trend": 1},
                ],
            },
            {
                "leagueName": "HC Forbidden Rites",
                "leagueUrl": "forbiddenriteshc",
                "total": 6396,
                "status": 0,
                "category": 0,
                "hardcore": True,
                "statistics": [
                    {"class": "Smith of Kitava", "percentage": 22.40, "trend": 1},
                ],
            },
            {
                "leagueName": "SSF Forbidden Rites",
                "leagueUrl": "forbiddenritesssf",
                "total": 8248,
                "status": 0,
                "category": 0,
                "hardcore": False,
                "statistics": [
                    {"class": "Deadeye", "percentage": 16.10, "trend": 0},
                ],
            },
            {
                "leagueName": "HC SSF Forbidden Rites",
                "leagueUrl": "forbiddenriteshcssf",
                "total": 3731,
                "status": 0,
                "category": 0,
                "hardcore": True,
                "statistics": [
                    {"class": "Titan", "percentage": 18.50, "trend": 1},
                ],
            },
        ]
    }
    snap_by_slug = {
        "forbiddenrites": ("Forbidden Rites", "forbidden-rites", "aa" * 32),
        "forbiddenriteshc": ("HC Forbidden Rites", "hc-forbidden-rites", "bb" * 32),
        "forbiddenritesssf": ("SSF Forbidden Rites", "ssf-forbidden-rites", "cc" * 32),
        "forbiddenriteshcssf": ("HC SSF Forbidden Rites", "hc-ssf-forbidden-rites", "dd" * 32),
    }
    seen_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        path = request.url.path
        if path.endswith("/build-index-state"):
            return httpx.Response(200, json=build_index)
        if path.endswith("/snapshot-versions"):
            slug = request.url.params.get("league", "forbiddenrites")
            name, snap_name, ver = snap_by_slug.get(
                slug, ("Forbidden Rites", "forbidden-rites", "aa" * 32)
            )
            return httpx.Response(
                200,
                json=[
                    {
                        "url": slug,
                        "name": name,
                        "timeMachineLabels": ["hour-6", "day-1", "week-1", "week-3"],
                        "version": ver,
                        "snapshotName": snap_name,
                        "overviewType": 0,
                        "passiveTree": "PassiveTree-0.5",
                    }
                ],
            )
        if path == "/poe2/pob/raw/overview/code":
            acct = request.url.params.get("account", "")
            char = request.url.params.get("name", "")
            if char == "MissingOrPrivateChar" or acct == "missing-0000":
                return httpx.Response(404, json={"status": 404, "title": "Not Found"})
            if char == "JOJOTENF":
                return httpx.Response(404, json={"status": 404, "title": "Not Found"})
            return httpx.Response(200, text=sample_pob_code)
        if path in (
            "/poe2/pob/raw/Share123",
            "/pob/Poe2db456/raw",
            "/poe2/api/pob/Max789",
            "/Pobbin999/raw",
        ):
            return httpx.Response(200, text=sample_pob_code)
        if path.startswith("/api/lookup/poe2/builds/dictionary/"):
            ndic = encode_ndic_dictionary(["Abyssal Lich", "Gemling Legionnaire", "Oracle"])
            return httpx.Response(200, content=ndic)
        return httpx.Response(404, text="not found")

    return _handler, seen_urls


def test_ndic_and_search_result_protobuf_roundtrip() -> None:
    vocab_classes = ["Abyssal Lich", "Gemling Legionnaire", "Martial Artist", "Oracle"]
    vocab_skills = ["Comet", "Flicker Strike", "Lightning Bolt", "Twister"]

    ndic_blob = encode_ndic_dictionary(vocab_classes)
    assert ndic_blob[:4] == b"NDIC"
    assert decode_ndic_dictionary(ndic_blob) == vocab_classes

    # Legacy non-NDIC protobuf string dictionary fallback (repeated field 2)
    legacy_blob = b"".join(_pb_str(2, s) for s in vocab_skills)
    assert decode_ndic_dictionary(legacy_blob) == vocab_skills

    with pytest.raises(ValueError, match="Truncated NDIC"):
        decode_ndic_dictionary(b"NDIC\x02\x00")

    # Build full NinjaSearchResult protobuf wire message including nulls and sparse row_ids
    dim_class = (
        _pb_str(1, "class")
        + _pb_str(2, "class")
        + _pb_bytes(3, _pb_uint(1, 1) + _pb_uint(2, 39522))
        + _pb_bytes(3, _pb_uint(1, 3) + _pb_uint(2, 9058))
    )
    dim_skills = (
        _pb_str(1, "skills")
        + _pb_str(2, "skills")
        + _pb_bytes(3, _pb_uint(1, 3) + _pb_uint(2, 12000))
    )
    dict_ref_cls = _pb_str(1, "class") + _pb_str(2, "4b3dfeccb2f4aa52ccc458925cd87f4575a4c25b")
    dict_ref_sk = _pb_str(1, "skills") + _pb_str(2, "99887766554433221100aabbccddeeff00112233")

    col_name = (
        _pb_str(1, "name")
        + _pb_str(7, "ResurrectForbidden")
        + _pb_str(7, "하데스일주년")
        + _pb_str(7, "FR_obi")
        + _pb_uint(13, 3)
    )
    col_acct = (
        _pb_str(1, "account")
        + _pb_str(7, "heygyus-0416")
        + _pb_str(7, "박태준-2959")
        + _pb_str(7, "0bibea-1410")
        + _pb_uint(13, 3)
    )
    col_cls = (
        _pb_str(1, "class") + _pb_packed(6, [1, 2, 3]) + _pb_str(11, "class") + _pb_uint(13, 3)
    )
    col_dps = _pb_str(1, "dps") + _pb_packed(6, [305663, 1016031, 4265765]) + _pb_uint(13, 3)
    # Sparse column: delve_depth only populated on row 0 and row 2 (row 1 omitted via row_ids)
    col_sparse = (
        _pb_str(1, "depth") + _pb_packed(6, [420, 615]) + _pb_uint(13, 3) + _pb_packed(14, [0, 2])
    )
    # Nullable column: row 1 marked null via field 10
    col_es = (
        _pb_str(1, "energyShield")
        + _pb_packed(6, [3031, 9075])
        + _pb_packed(10, [1])
        + _pb_uint(13, 3)
    )

    inner = (
        _pb_uint(1, 124092)
        + _pb_bytes(2, dim_class)
        + _pb_bytes(2, dim_skills)
        + _pb_bytes(6, dict_ref_cls)
        + _pb_bytes(6, dict_ref_sk)
        + _pb_bytes(12, col_name)
        + _pb_bytes(12, col_acct)
        + _pb_bytes(12, col_cls)
        + _pb_bytes(12, col_dps)
        + _pb_bytes(12, col_sparse)
        + _pb_bytes(12, col_es)
    )
    wire = _pb_bytes(1, inner)

    parsed = decode_search_result(wire, {"class": vocab_classes, "skills": vocab_skills})
    assert parsed.total == 124092
    assert len(parsed.dictionaries) == 2
    assert parsed.dimensions["class"][0].label == "Gemling Legionnaire"
    assert parsed.dimensions["class"][0].count == 39522
    assert parsed.dimensions["skills"][0].label == "Twister"
    assert len(parsed.roster) == 3
    assert parsed.roster[1]["name"] == "하데스일주년"
    assert parsed.roster[1]["class"] == "Martial Artist"
    assert parsed.roster[0]["depth"] == 420
    assert parsed.roster[1]["depth"] is None
    assert parsed.roster[2]["depth"] == 615
    assert parsed.columns["energyShield"] == [3031, None, 9075]


def test_sample_fixture_integrity_and_no_bundled_static_corpus() -> None:
    from poe2brain.config import BUNDLED_DATA_DIR

    old_corpus = BUNDLED_DATA_DIR / "ninja" / f"forbidden_rites_{POE2_PATCH}_builds.json.gz"
    assert not old_corpus.exists()
    assert SAMPLE_LICENSE_PATH.is_file()
    assert "MIT License" in SAMPLE_LICENSE_PATH.read_text(encoding="utf-8")
    assert SAMPLE_FIXTURE_PATH.is_file()

    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as handle:
        payload = json.load(handle)

    from poe2brain.config import DEFAULT_LEAGUE
    from poe2brain.ninja.fetchers import _league_family_specs

    assert DEFAULT_LEAGUE == "Conquerors of Wraeclast"
    mode_sc, fam_sc = _league_family_specs("conquerorsofwraeclast")
    assert mode_sc == "sc_trade"
    assert fam_sc["sc_trade"] == (
        "Conquerors of Wraeclast",
        "conquerorsofwraeclast",
        "conquerors-of-wraeclast",
    )
    assert fam_sc["hc_trade"][0] == "HC Conquerors of Wraeclast"
    assert fam_sc["ssf"][0] == "SSF Conquerors of Wraeclast"
    assert fam_sc["hc_ssf"][0] == "HC SSF Conquerors of Wraeclast"

    assert payload["patch"] in ("0.5.5", POE2_PATCH)
    assert 20 <= payload["build_count"] <= 50
    for rec in payload["builds"]:
        assert "Rakiata's Flow" not in rec["active_skills"]
        assert "Dialla's Desire" not in rec["active_skills"]
        assert rec["weapon_types"], f"Empty weapon_types on {rec.get('character')}"


def test_build_store_remote_sync_etag_writethrough_and_day1_degradation(tmp_path: Path) -> None:
    import hashlib

    slice_bytes = SAMPLE_FIXTURE_PATH.read_bytes()
    slice_sha = hashlib.sha256(slice_bytes).hexdigest()
    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as fh:
        sample_rows = json.load(fh)["builds"]
    sample_code = sample_rows[0]["pob_code"]

    manifest_calls = 0
    slice_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal manifest_calls, slice_calls
        url = str(request.url)
        if url.endswith("/manifest.json"):
            manifest_calls += 1
            if request.headers.get("If-None-Match") == '"v1-etag"':
                return httpx.Response(304)
            return httpx.Response(
                200,
                headers={"ETag": '"v1-etag"'},
                json={
                    "schema_version": 1,
                    "patch": POE2_PATCH,
                    "updated_at": "2026-11-26T16:00:00Z",
                    "default_league": "Forbidden Rites",
                    "default_league_slug": "forbiddenrites",
                    "slices": [
                        {
                            "league": "Forbidden Rites",
                            "league_slug": "forbiddenrites",
                            "mode": "sc_trade",
                            "asset": "builds_forbiddenrites_sc_trade.json.gz",
                            "sha256": slice_sha,
                            "build_count": len(sample_rows),
                            "updated_at": "2026-11-26T16:00:00Z",
                        }
                    ],
                },
            )
        if url.endswith("/builds_forbiddenrites_sc_trade.json.gz"):
            slice_calls += 1
            return httpx.Response(200, content=slice_bytes)
        if "build-index-state" in url:
            return httpx.Response(200, json={"leagueBuilds": []})
        if "snapshot-versions" in url:
            return httpx.Response(200, json=[])
        if request.url.path == "/poe2/pob/raw/overview/code":
            return httpx.Response(200, text=sample_code)
        return httpx.Response(404)

    http_client = _make_mock_http_client(_handler)
    clock = [1000.0]

    with NinjaBuildsService(
        http_client=http_client,
        cache_dir=tmp_path / "cache",
        index_manifest_url="https://example.test/build-index/manifest.json",
        index_sync_ttl_seconds=3600.0,
        min_uncached_char_interval_seconds=0.0,
        now_fn=lambda: clock[0],
    ) as svc:
        rep = svc.search_builds("Forbidden Rites", limit=5)
        assert rep.corpus_total_builds == len(sample_rows)
        assert rep.index_updated_at == "2026-11-26T16:00:00Z"
        assert manifest_calls == 1 and slice_calls == 1

        rep2 = svc.search_builds("Forbidden Rites", limit=5)
        assert rep2.corpus_total_builds == len(sample_rows)
        assert manifest_calls == 1 and slice_calls == 1

        clock[0] += 7200.0
        sync_rep = svc.sync_build_index("Forbidden Rites", force_refresh=False)
        assert sync_rep.status == "not_modified"
        assert manifest_calls == 2 and slice_calls == 1

        day1 = svc.search_builds("Brand New League", limit=5)
        assert day1.corpus_total_builds == 0
        assert day1.matched_builds == 0
        assert any("No audited builds indexed yet" in n for n in day1.notes)

        before_cnt = svc.build_store.count_builds()
        svc.fetch_character("FreshPlayer-7777", "DayOneHero", league="Brand New League")
        assert svc.build_store.count_builds() == before_cnt + 1
        found = svc.build_store.find_character("FreshPlayer-7777", "DayOneHero")
        assert found is not None and found["source"] == "poeninja_live_pob"
        assert isinstance(svc.build_store, BuildStore)


def test_multi_facet_search_and_guardrails(tmp_path: Path) -> None:
    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as handle:
        sample_builds = json.load(handle)["builds"]
        sample_code = sample_builds[0]["pob_code"]

    handler, _ = _mock_ninja_handler_factory(sample_code)
    http_client = _make_mock_http_client(handler)

    with NinjaBuildsService(
        http_client=http_client,
        corpus_path=SAMPLE_FIXTURE_PATH,
        cache_dir=tmp_path / "cache",
        min_uncached_char_interval_seconds=0.0,
    ) as svc:
        snap = svc.get_snapshot_state("HC Forbidden Rites")
        assert snap.primary.mode == "hc_trade"
        assert snap.primary.hardcore is True
        assert snap.primary.snapshot_name == "hc-forbidden-rites"
        assert set(snap.modes) == {"sc_trade", "hc_trade", "ssf", "hc_ssf"}
        assert snap.modes["sc_trade"].total_characters == 124092
        assert snap.modes["ssf"].ssf is True
        assert snap.modes["hc_ssf"].hardcore is True and snap.modes["hc_ssf"].ssf is True

        rep_all = svc.search_builds("Forbidden Rites", limit=20)
        assert rep_all.corpus_total_builds == len(sample_builds)
        # Raise Shield is the only blocking attack in two of these utility exports.
        assert rep_all.matched_builds == rep_all.corpus_total_builds - 3
        assert not svc.search_builds("Forbidden Rites", unique_item="Svalinn", max_uniques=5).builds
        assert len(rep_all.builds) == 20
        assert rep_all.top_ascendancies
        assert rep_all.top_skills
        assert rep_all.top_supports
        assert rep_all.top_uniques
        assert rep_all.top_keystones
        assert rep_all.top_weapons
        assert (
            rep_all.dps_distribution.min
            <= rep_all.dps_distribution.median
            <= rep_all.dps_distribution.p90
            <= rep_all.dps_distribution.max
        )

        rep_gemling = svc.search_builds("Forbidden Rites", ascendancy="gemling", limit=10)
        assert rep_gemling.matched_builds >= 3
        assert all(b.ascendancy_name == "Gemling Legionnaire" for b in rep_gemling.builds)

        rep_qs = svc.search_builds("Forbidden Rites", weapon_type="quarterstaff", limit=10)
        assert rep_qs.matched_builds > 0
        assert all("Quarterstaff" in b.weapon_types for b in rep_qs.builds)

        rep_unarmed = svc.search_builds("Forbidden Rites", weapon_type="hollow palm", limit=10)
        assert rep_unarmed.matched_builds > 0

        rep_combo = svc.search_builds(
            "Forbidden Rites",
            unique_item="Temporalis",
            support_gem="Dialla's Desire",
            keystone="Pain Attunement",
            sort_by="es",
            include_pob_code=True,
            limit=5,
        )
        assert rep_combo.matched_builds >= 1
        top_b = rep_combo.builds[0]
        assert "Temporalis" in top_b.unique_items
        assert "Dialla's Desire" in top_b.support_gems
        assert "Pain Attunement" in top_b.keystones
        assert top_b.pob_code is not None and top_b.pob_code.startswith("eN")

        for bad_cls in ("Necromancer", "Scion", "Trickster", "Marauder", "Elementalist"):
            with pytest.raises(LookupError):
                svc.search_builds("Forbidden Rites", class_name=bad_cls)


def test_character_url_routing_pacing_and_fallbacks(tmp_path: Path) -> None:
    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as handle:
        builds = json.load(handle)["builds"]
    sample_code = builds[0]["pob_code"]

    handler, seen_urls = _mock_ninja_handler_factory(sample_code)
    http_client = _make_mock_http_client(handler)

    slept: list[float] = []
    mono_clock = [100.0]

    def _fake_mono() -> float:
        return mono_clock[0]

    def _fake_sleep(sec: float) -> None:
        slept.append(sec)
        mono_clock[0] += sec

    with NinjaBuildsService(
        http_client=http_client,
        corpus_path=SAMPLE_FIXTURE_PATH,
        cache_dir=tmp_path / "cache",
        min_uncached_char_interval_seconds=1.0,
        monotonic_fn=_fake_mono,
        sleep_fn=_fake_sleep,
    ) as svc:
        imp1 = svc.fetch_character(
            "https://poe.ninja/poe2/builds/forbiddenrites/character/acct%231234/TestChar?timemachine=week-3"
        )
        assert imp1.source_kind == "poeninja_live_pob"
        assert imp1.account == "acct-1234"
        assert imp1.character == "TestChar"
        assert imp1.timemachine == "week-3"
        assert imp1.tree_version == "0_5"
        assert imp1.equipped_items
        assert imp1.skill_groups

        url_count_before = len(seen_urls)
        imp1_cached = svc.fetch_character(
            "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-1234/TestChar",
            timemachine="week-3",
        )
        assert len(seen_urls) == url_count_before
        assert imp1_cached.pob_code == imp1.pob_code

        mono_clock[0] += 0.25
        svc.fetch_character("acct2-9999", "SecondChar")
        assert len(slept) == 1 and pytest.approx(slept[0], rel=1e-2) == 0.75

        for url, expected_kind in (
            ("https://poe.ninja/poe2/pob/Share123", "poeninja_share_pob"),
            ("https://poe2db.tw/pob/Poe2db456", "poe2db_pob"),
            ("https://maxroll.gg/poe2/pob/Max789", "maxroll_pob"),
            ("https://pobb.in/u/someone/Pobbin999", "pobbin_pob"),
        ):
            res = svc.fetch_character(url)
            assert res.source_kind == expected_kind
            assert res.pob_code == sample_code

        archived = svc.fetch_character("1031-5196", "JOJOTENF", league="Forbidden Rites")
        assert archived.source_kind == "poeninja_archived_corpus"
        assert archived.ascendancy_name == "Amazon"
        assert archived.notes

        with pytest.raises(LookupError):
            svc.fetch_character("missing-0000", "MissingOrPrivateChar")

        with pytest.raises(ValueError, match="protected"):
            svc.fetch_character(
                "https://poe.ninja/api/protected/poe2/builds/abc/search?overview=forbidden-rites"
            )

        poe1_xml = '<PathOfBuilding><Build className="Scion" level="90"/></PathOfBuilding>'
        poe1_code = base64.urlsafe_b64encode(zlib.compress(poe1_xml.encode("utf-8"))).decode(
            "ascii"
        )
        with pytest.raises(ValueError, match="PathOfBuilding2"):
            inspect_pob2_xml_or_code(poe1_code)

        dict_vals = svc.fetch_dictionary("4b3dfeccb2f4aa52ccc458925cd87f4575a4c25b")
        assert dict_vals == ["Abyssal Lich", "Gemling Legionnaire", "Oracle"]


def test_pastebin_share_urls(tmp_path: Path) -> None:
    url = "https://pastebin.com/Ab12Cd34?x=1"
    raw_url = "https://pastebin.com/raw/Ab12Cd34"
    with gzip.open(SAMPLE_FIXTURE_PATH, "rt", encoding="utf-8") as handle:
        code = json.load(handle)["builds"][0]["pob_code"]
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, text=f"  {code}\r\n")

    with NinjaBuildsService(http_client=_make_mock_http_client(handler), cache_dir=tmp_path) as svc:
        result = svc.fetch_character(url)
        assert result.requested_source == url
        assert result.resolved_url == raw_url
        assert result.source_kind == "pastebin_pob"
        assert result.pob_code == code
        assert svc.fetch_character(raw_url).pob_code == code
        assert requests == [raw_url]


def test_pastebin_share_empty_code(tmp_path: Path) -> None:
    client = _make_mock_http_client(lambda request: httpx.Response(200, text="  \n"))
    with NinjaBuildsService(http_client=client, cache_dir=tmp_path) as svc:
        with pytest.raises(ValueError, match="Empty PoB2 code"):
            svc.fetch_character("https://pastebin.com/Ab12Cd34")


def test_pastebin_share_challenge(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"cf-mitigated": "challenge"}, text="<html/>")

    with NinjaBuildsService(http_client=_make_mock_http_client(handler), cache_dir=tmp_path) as svc:
        with pytest.raises(BrowserVerificationRequired) as exc:
            svc.fetch_character("https://pastebin.com/raw/Ab12Cd34")
        assert exc.value.browser_url == "https://pastebin.com/Ab12Cd34"


@pytest.mark.skipif(not LIVE_ENABLED, reason="Set POE2_LIVE_TESTS=1 for live poe.ninja tests")
def test_live_poeninja_snapshots_dictionary_and_pob2_roundtrip(tmp_path: Path) -> None:
    with NinjaBuildsService(cache_dir=tmp_path / "live_cache") as svc:
        snap_rep = svc.get_snapshot_state("Forbidden Rites", force_refresh=True)
        assert snap_rep.primary.total_characters > 50_000
        assert snap_rep.primary.snapshot_name == "forbidden-rites"
        assert snap_rep.primary.version and len(snap_rep.primary.version) >= 32
        assert snap_rep.primary.passive_tree == "PassiveTree-0.5"
        assert "week-3" in snap_rep.primary.time_machine_labels

        for mode_key, expected_snap in (
            ("hc_trade", "hc-forbidden-rites"),
            ("ssf", "ssf-forbidden-rites"),
            ("hc_ssf", "hc-ssf-forbidden-rites"),
        ):
            m_info = snap_rep.modes[mode_key]
            assert m_info.total_characters > 1_000
            assert m_info.snapshot_name == expected_snap
            assert m_info.version is not None

        classes = svc.fetch_dictionary(
            "4b3dfeccb2f4aa52ccc458925cd87f4575a4c25b", force_refresh=True
        )
        assert "Gemling Legionnaire" in classes
        assert "Abyssal Lich" in classes
        assert "Martial Artist" in classes
        assert len(classes) >= 31

        kor_import = svc.fetch_character(
            "https://poe.ninja/poe2/builds/forbiddenrites/character/박태준-2959/하데스일주년",
            load_into_pob=False,
            force_refresh=True,
        )
        assert kor_import.source_kind == "poeninja_live_pob"
        assert kor_import.ascendancy_name == "Martial Artist"
        assert kor_import.level >= 95
        assert kor_import.equipped_items

        cur_obi = svc.fetch_character(
            "0bibea-1410",
            "FR_obi",
            load_into_pob=True,
            slot="ninja_live",
            force_refresh=True,
        )
        tm_obi = svc.fetch_character(
            "0bibea-1410", "FR_obi", timemachine="week-3", force_refresh=True
        )
        assert cur_obi.source_kind == "poeninja_live_pob"
        assert cur_obi.loaded_into_pob is True
        assert cur_obi.pob_stats is not None
        assert cur_obi.pob_stats.level >= 95
        assert cur_obi.pob_stats.total_dps > 100_000
        assert cur_obi.pob_stats.total_ehp > 10_000
        assert tm_obi.source_kind == "poeninja_live_pob"
        assert tm_obi.timemachine == "week-3"
        assert "<PathOfBuilding2>" in decode_pob2_code_to_xml(tm_obi.pob_code)

        search_rep = svc.search_builds(
            ascendancy="Abyssal Lich",
            skill="Comet",
            refresh_live_top=1,
            limit=3,
        )
        assert search_rep.matched_builds >= 1
        assert search_rep.builds[0].live_refreshed is True
        assert search_rep.builds[0].effective_dps > 100_000


@pytest.mark.parametrize("blocked_path", ["/data/build-index-state", "/poe2/pob/raw/overview/code"])
def test_character_challenge_returns_player_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked_path: str
) -> None:
    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.mcp import common, ninja_tools

    normal, _ = _mock_ninja_handler_factory("")
    requests = []

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(blocked_path):
            requests.append(request)
            return httpx.Response(200, headers={"cf-mitigated": "challenge"}, text="<html/>")
        return normal(request)

    url = "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-1234/TestChar?timemachine=day-2"
    client = _make_mock_http_client(upstream)
    with NinjaBuildsService(http_client=client, cache_dir=tmp_path) as svc:
        monkeypatch.setattr(common, "get_ninja_service", lambda: svc)
        result = CliRunner().invoke(app, ["ninja", "character", url, "--json"])
        assert result.exit_code == 1
        error = json.loads(result.stdout)
        assert error["error_type"] == "BrowserVerificationRequired"
        assert error["browser_url"] == url
        assert "poe2 pob load" in error["hint"]
        assert ninja_tools.poe2_ninja_character(account_or_url=url) == error
        assert len(requests) == 2


def test_scoring_presets_sleeper_and_ssf_helpers() -> None:
    import pytest

    import poe2brain.ninja.scoring as ninja_scoring

    assert ninja_scoring.normalize_search_preset("zoom-mapper") == "zoom_mapper"
    assert ninja_scoring.resolve_preset_sort("sleeper", None) == "sleeper"
    assert ninja_scoring.resolve_preset_sort("zoom_mapper", None) == "mobility"
    assert ninja_scoring.resolve_preset_sort("hc_tank", None) == "ehp"
    assert ninja_scoring.resolve_preset_sort("boss_killer", "life") == "life"
    with pytest.raises(ValueError, match="Unsupported preset"):
        ninja_scoring.normalize_search_preset("invalid_preset")

    rec = {
        "active_skills": ["Blink", "Spark", "Herald of Thunder"],
        "unique_items": ["Choir of the Storm", "Temporalis"],
        "dewatered_dps": 850_000.0,
        "dewatered_ehp": 28_000.0,
        "movement_speed_mod": 1.35,
        "movement_speed_while_using_skill": 0.4,
        "dps_inflation_pct": 12.0,
    }
    mob_tags, chase = ninja_scoring._derive_mobility_and_chase(rec)
    assert "blink_teleport" in mob_tags
    assert "temporalis_zero_cd" in mob_tags
    assert chase == ["Temporalis"]

    score = ninja_scoring._compute_sleeper_score(
        rec,
        ascendancy_share_pct=1.8,
        corpus_skill_count=3,
        mobility_tags=mob_tags,
        t0_chase_uniques=chase,
    )
    assert score > 5.0

    t0_norms = {
        ninja_scoring._norm_token(u): u
        for u in ninja_scoring._T0_TRADE_CHASE_UNIQUES
        if ninja_scoring._norm_token(u) != "choirofthestorm"
    }
    warnings = ninja_scoring.detect_ssf_chase_codependencies(
        [rec, rec],
        t0_norms=t0_norms,
        q_uniq_norm="choirofthestorm",
    )
    assert len(warnings) == 1
    assert "Temporalis" in warnings[0]
    assert "Choir of the Storm" in warnings[0]

    budget_rec = {
        "main_skill": "Spark",
        "unique_items": [],
        "effective_dps": 250_000.0,
        "total_ehp": 25_000.0,
    }
    chase_rec = {
        "main_skill": "Spark",
        "unique_items": ["Temporalis", "Astramentis"],
        "effective_dps": 2_500_000.0,
        "total_ehp": 50_000.0,
    }
    k_budget = ninja_scoring.build_sort_key(
        budget_rec,
        eff_sort="dps",
        norm_preset="league_start",
        eff_ssf_first=True,
        q_skill_norm="spark",
        t0_norms=t0_norms,
    )
    k_chase = ninja_scoring.build_sort_key(
        chase_rec,
        eff_sort="dps",
        norm_preset="league_start",
        eff_ssf_first=True,
        q_skill_norm="spark",
        t0_norms=t0_norms,
    )
    assert k_budget > k_chase


def test_fetchers_url_parsers_and_time_machine_helpers() -> None:
    import pytest

    import poe2brain.ninja.fetchers as ninja_fetchers

    assert ninja_fetchers.sort_time_machine_labels(
        ["week-3", "day-2", "hour-12", "week-1", "day-2"]
    ) == ["hour-12", "day-2", "week-1", "week-3"]

    acct, char, league_hint, tm = ninja_fetchers.parse_character_target(
        "https://poe.ninja/poe2/builds/forbiddenrites/character/Foo%231234/BarChar?timemachine=week-2"
    )
    assert (acct, char, league_hint, tm) == ("Foo-1234", "BarChar", "forbiddenrites", "week-2")

    assert ninja_fetchers._POBBIN_POB_RE.match("https://pobb.in/abc123XYZ") is not None
    assert ninja_fetchers._POE2DB_POB_RE.match("https://poe2db.tw/us/pob/XVcovIc9T1") is not None
    assert ninja_fetchers._MAXROLL_POB_RE.match("https://maxroll.gg/poe2/pob/12ab34cd") is not None

    with pytest.raises(ValueError, match="/api/protected/"):
        ninja_fetchers.assert_not_protected_url("https://poe.ninja/poe2/api/protected/builds")


def test_patch_1_0_skill_renames_score_and_match_cleanly() -> None:
    import poe2brain.ninja.scoring as ninja_scoring
    from poe2brain.models.ninja import NinjaSnapshotInfo

    # 1. Projected Mirage carries the auto_clear mobility tag alongside legacy Mirage Archer
    mirage_rec = {
        "active_skills": ["Lightning Arrow", "Projected Mirage"],
        "unique_items": [],
        "movement_speed_mod": 1.18,
    }
    mob_tags, _ = ninja_scoring._derive_mobility_and_chase(mirage_rec)
    assert "auto_clear" in mob_tags
    assert ninja_scoring.has_fast_mobility(1.18, mob_tags) is True

    # 2. Shockburst Shards <-> Galvanic Shards and Galvanic Rounds <-> Shockburst Rounds
    #    match across 0.5.5 and Day-0 1.0 poe.ninja corpora without cross-contaminating the swap.
    snap = NinjaSnapshotInfo(
        league_name="Conquerors of Wraeclast",
        league_url="conquerorsofwraeclast",
        mode="sc_trade",
        total_characters=1000,
    )
    corpus = [
        {
            "account": "a1",
            "character": "Day0Shards",
            "class_name": "Mercenary",
            "ascendancy_name": "Witchhunter",
            "level": 94,
            "main_skill": "Shockburst Shards",
            "active_skills": ["Shockburst Shards", "Projected Mirage"],
            "skill_groups": [
                {
                    "active_skill": "Shockburst Shards",
                    "active_gems": ["Shockburst Shards"],
                    "support_gems": ["Lightning Infusion", "Primal Armament"],
                    "is_main_group": True,
                }
            ],
            "effective_dps": 900_000.0,
            "total_ehp": 24_000.0,
            "movement_speed_mod": 1.20,
        },
        {
            "account": "a2",
            "character": "LegacyShards",
            "class_name": "Mercenary",
            "ascendancy_name": "Gemling Legionnaire",
            "level": 95,
            "main_skill": "Galvanic Shards",
            "active_skills": ["Galvanic Shards", "Mirage Archer"],
            "skill_groups": [
                {
                    "active_skill": "Galvanic Shards",
                    "active_gems": ["Galvanic Shards"],
                    "support_gems": ["Lightning Infusion"],
                    "is_main_group": True,
                }
            ],
            "effective_dps": 800_000.0,
            "total_ehp": 26_000.0,
            "movement_speed_mod": 1.18,
        },
        {
            "account": "a3",
            "character": "Day0Rounds",
            "class_name": "Mercenary",
            "ascendancy_name": "Tactician",
            "level": 93,
            "main_skill": "Galvanic Rounds",
            "active_skills": ["Galvanic Rounds"],
            "skill_groups": [
                {
                    "active_skill": "Galvanic Rounds",
                    "active_gems": ["Galvanic Rounds"],
                    "support_gems": ["Chain", "Lightning Infusion"],
                    "is_main_group": True,
                }
            ],
            "effective_dps": 950_000.0,
            "total_ehp": 25_000.0,
            "movement_speed_mod": 1.22,
        },
        {
            "account": "a4",
            "character": "LegacyRounds",
            "class_name": "Mercenary",
            "ascendancy_name": "Witchhunter",
            "level": 92,
            "main_skill": "Shockburst Rounds",
            "active_skills": ["Shockburst Rounds"],
            "skill_groups": [
                {
                    "active_skill": "Shockburst Rounds",
                    "active_gems": ["Shockburst Rounds"],
                    "support_gems": ["Chain"],
                    "is_main_group": True,
                }
            ],
            "effective_dps": 750_000.0,
            "total_ehp": 23_000.0,
            "movement_speed_mod": 1.20,
        },
    ]

    q_shards = ninja_scoring.parse_search_query(skill="Shockburst Shards")
    res_shards = ninja_scoring.filter_and_rank_builds(corpus, q_shards, primary_snap=snap)
    assert {r["character"] for r in res_shards.matched} == {"Day0Shards", "LegacyShards"}
    assert any(s.name == "Lightning Infusion" and s.count == 2 for s in res_shards.top_supports)

    q_rounds = ninja_scoring.parse_search_query(skill="Galvanic Rounds")
    res_rounds = ninja_scoring.filter_and_rank_builds(corpus, q_rounds, primary_snap=snap)
    assert {r["character"] for r in res_rounds.matched} == {"Day0Rounds", "LegacyRounds"}
    assert any(s.name == "Chain" and s.count == 2 for s in res_rounds.top_supports)

    q_mirage = ninja_scoring.parse_search_query(skill="Projected Mirage", preset="zoom_mapper")
    res_mirage = ninja_scoring.filter_and_rank_builds(corpus, q_mirage, primary_snap=snap)
    assert {r["character"] for r in res_mirage.matched} == {"Day0Shards", "LegacyShards"}
    assert all("auto_clear" in r["mobility_tags"] for r in res_mirage.matched)


def test_build_store_older_snapshot_cannot_replace_newer_build(tmp_path: Path) -> None:
    store = BuildStore(tmp_path / "builds.sqlite")
    identity = {"account": "Player", "character": "Hero"}
    newer = dict(identity, main_skill="Spark", fetched_at="2026-12-11T01:00:00Z", pob_code="new")
    older = dict(identity, main_skill="Arc", fetched_at="2026-12-10T01:00:00Z", pob_code="old")
    store.upsert_build(newer)
    original = store.find_character("Player", "Hero")
    store.upsert_many([older])
    assert store.find_character("Player", "Hero") == original


@pytest.mark.parametrize("changed", [{"pob_code": "new"}, {"pob_hash": "new-hash"}])
def test_build_store_audit_belongs_to_one_pob(tmp_path: Path, changed: dict[str, str]) -> None:
    store = BuildStore(tmp_path / "builds.sqlite")
    identity = {"account": "Player", "character": "Hero"}
    audit = {
        "dewatered_dps": 900,
        "dewatered_ehp": 1000,
        "dps_inflation_pct": 10,
        "phys_max_hit": 800,
        "chaos_max_hit": 200,
        "movement_speed_mod": 1.3,
        "movement_speed_while_using_skill": 0.5,
    }
    store.upsert_build(dict(identity, pob_code="old", chaos_immune=True, **audit))
    store.upsert_build(dict(identity, pob_code="old"))
    assert store.find_character("Player", "Hero")["dewatered_dps"] == 900
    store.upsert_build({**identity, **changed})
    row = store.find_character("Player", "Hero")
    assert all(row[field] is None for field in audit)
    assert row["audit_patch"] is None and not row["chaos_immune"]
    assert row["pob_code"] == changed.get("pob_code")


@pytest.mark.parametrize("offline", [False, True])
def test_character_404_requires_matching_league_and_mode(tmp_path: Path, offline: bool) -> None:
    handler, _ = _mock_ninja_handler_factory("")
    identity = {"account": "missing-0000", "character": "Hero", "pob_code": "<PathOfBuilding2/>"}
    builds = [
        dict(identity, league="Standard", mode="hc_trade"),
        dict(identity, league="Conquerors of Wraeclast", mode="sc_trade"),
    ]
    corpus = tmp_path / "builds.json.gz" if offline else None
    if corpus:
        with gzip.open(corpus, "wt") as handle:
            json.dump({"builds": builds}, handle)
    with NinjaBuildsService(
        http_client=_make_mock_http_client(handler),
        cache_dir=tmp_path,
        corpus_path=corpus,
        min_uncached_char_interval_seconds=0,
    ) as svc:
        if not offline:
            svc.build_store.upsert_many(builds)
        with pytest.raises(LookupError, match="404") as public:
            svc.fetch_character("missing-0000", "Hero", league="HC Conquerors of Wraeclast")
        assert "/poe2/profile/" not in str(public.value)
        with pytest.raises(LookupError, match="404.*signed-in browser.*poe2 pob load"):
            svc.fetch_character(
                "https://poe.ninja/poe2/profile/missing-0000/"
                "HC%20Conquerors%20of%20Wraeclast/character/Hero?view=skills"
            )
        found = svc.fetch_character("missing-0000", "Hero", league="Conquerors of Wraeclast")
        assert found.source_kind == "poeninja_archived_corpus"


@pytest.mark.parametrize(
    "items_attr, set_attr, slot",
    [
        ('weaponSet="2"', "", "Weapon 1 Set 2"),
        ('weaponSet="1"', 'weaponSet="3"', "Weapon 1 Set 3"),
        ("", 'useSecondWeaponSet="true"', "Weapon 1 Swap"),
    ],
)
def test_inspector_selects_active_weapon_set(items_attr: str, set_attr: str, slot: str) -> None:
    xml = f"""<PathOfBuilding2><Items {items_attr}>
        <Item id="1">Rarity: NORMAL
Artillery Bow</Item>
        <Item id="2">Rarity: NORMAL
Acrid Wand</Item>
        <ItemSet id="1" {set_attr}>
            <Slot name="Weapon 1" itemId="1"/><Slot name="{slot}" itemId="2"/>
        </ItemSet></Items></PathOfBuilding2>"""
    assert inspect_pob2_xml_or_code(xml).weapon_types == ["Wand"]


@pytest.mark.parametrize(
    "base, expected",
    [
        ("Amphora Trap", "Trap"),
        ("Aureate Targe", "Targe"),
        ("Aegis Buckler", "Buckler"),
        ("Aged Tower Shield", "Tower Shield"),
        ("Blacksteel Crest Shield", "Crest Shield"),
    ],
)
def test_inspector_trap_and_split_shields(base: str, expected: str) -> None:
    xml = (
        f'<PathOfBuilding2><Items><Item id="1">Rarity: NORMAL\n{base}</Item>'
        '<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items></PathOfBuilding2>'
    )
    assert inspect_pob2_xml_or_code(xml).weapon_types == [expected]


def test_disabled_groups_cannot_select_main_skill_or_contribute_supports() -> None:
    inspected = inspect_pob2_xml_or_code("""<PathOfBuilding2><Build mainSocketGroup="1"/>
        <Skills>
            <Skill enabled="false"><Gem nameSpec="Arc"/><Gem nameSpec="Pierce I"/></Skill>
            <Skill><Gem nameSpec="Spark"/><Gem nameSpec="Rapid Attacks I"/></Skill>
            <Skill enabled="false"><Gem nameSpec="Spark"/><Gem nameSpec="Pierce I"/></Skill>
        </Skills></PathOfBuilding2>""")
    assert inspected.main_skill == "Spark"
    assert inspected.active_skills == ["Spark"]
    assert inspected.main_skill_supports == inspected.support_gems == ["Rapid Attacks I"]
    assert [group.index for group in inspected.skill_groups] == [2]


@pytest.mark.parametrize("term, expected", [("Witch", "Witch"), ("!Witch", "Mercenary")])
def test_canonical_class_filter_distinguishes_witchhunter(term: str, expected: str) -> None:
    from poe2brain.models.ninja import NinjaSnapshotInfo
    from poe2brain.ninja.scoring import filter_and_rank_builds, parse_search_query

    result = filter_and_rank_builds(
        [
            {"class_name": "Mercenary", "ascendancy_name": "Witchhunter"},
            {"class_name": "Witch", "ascendancy_name": "Infernalist"},
        ],
        parse_search_query(class_name=term),
        primary_snap=NinjaSnapshotInfo(league_name="Standard", league_url="standard"),
    )
    assert [row["class_name"] for row in result.top_records] == [expected]


def test_live_refresh_clears_previous_audit_in_results_and_store(tmp_path: Path) -> None:
    xml = '<PathOfBuilding2><Build level="91"/></PathOfBuilding2>'
    handler, _ = _mock_ninja_handler_factory(xml)
    with NinjaBuildsService(
        http_client=_make_mock_http_client(handler), cache_dir=tmp_path, auto_sync_index=False
    ) as svc:
        svc.build_store.upsert_build(
            {
                "account": "Player",
                "character": "Hero",
                "league": "Forbidden Rites",
                "pob_code": '<PathOfBuilding2><Build level="90"/></PathOfBuilding2>',
                "main_skill": "Ice Shot",
                "dewatered_dps": 900,
            }
        )
        result = svc.search_builds("Forbidden Rites", refresh_live_top=1)
        assert not result.builds
        entry = svc.search_builds("Forbidden Rites", sort_by="level").builds[0]
        assert entry.main_skill is None
        assert entry.level == 91 and entry.dewatered_dps is None
        assert svc.build_store.find_character("Player", "Hero")["dewatered_dps"] is None


def test_low_sample_note_uses_league_slice_before_filtering(tmp_path: Path) -> None:
    from poe2brain.config import DEFAULT_LEAGUE

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/build-index-state"):
            league = {
                "leagueName": DEFAULT_LEAGUE,
                "total": 41000,
                "statistics": [{"class": "Titan", "percentage": 12.25}],
            }
            return httpx.Response(200, json={"leagueBuilds": [league]})
        assert request.url.path.endswith("/snapshot-versions")
        return httpx.Response(200, json=[])

    with NinjaBuildsService(
        http_client=_make_mock_http_client(handler), cache_dir=tmp_path, auto_sync_index=False
    ) as svc:
        builds = [
            {
                "account": "Player",
                "character": f"Hero{i}",
                "league": DEFAULT_LEAGUE,
                "ascendancy_name": "Titan" if i == 0 else "Deadeye",
            }
            for i in range(30)
        ]
        empty = svc.search_builds()
        assert empty.corpus_total_builds == 0
        assert empty.mode_ascendancy_share[0].share_pct == 12.25
        svc.build_store.upsert_many(builds[:6])
        report = svc.search_builds(ascendancy="Titan", limit=1)
        assert report.corpus_total_builds == 6 and report.matched_builds == 1
        assert any("Low sample" in n and "6 indexed" in n and "41,000" in n for n in report.notes)
        assert report.snapshot.class_statistics[0].share_pct == 12.25
        assert report.mode_ascendancy_share[0].share_pct == 12.25
        assert report.top_ascendancies[0].share_pct == 100
        svc.build_store.upsert_many(builds[6:])
        report = svc.search_builds(ascendancy="Titan", limit=1)
        assert report.matched_builds == 1
        assert not any("Low sample" in n for n in report.notes)


def test_live_refresh_without_snapshot_uses_requested_league(tmp_path: Path) -> None:
    from poe2brain.models.ninja import NinjaSnapshotInfo, NinjaSnapshotStateReport
    from poe2brain.ninja.fetchers import refresh_live_top_records

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["overview"] == "hc-conquerors-of-wraeclast"
        return httpx.Response(200, text='<PathOfBuilding2><Build level="91"/></PathOfBuilding2>')

    primary = NinjaSnapshotInfo(
        league_name="HC Conquerors of Wraeclast",
        league_url="conquerorsofwraeclasthc",
        mode="hc_trade",
    )
    with NinjaBuildsService(http_client=_make_mock_http_client(handler), cache_dir=tmp_path) as svc:
        notes = refresh_live_top_records(
            svc,
            [{"account": "Player", "character": "Hero"}],
            snap_report=NinjaSnapshotStateReport(primary=primary),
            refresh_live_top=1,
        )
        assert not notes


def test_claim_fixed_campaign_quests_for_live_ninja_import(
    tmp_path: Path, unclaimed_campaign_code: str
) -> None:
    from poe2brain.pob import BuildService, Pob2Bridge

    handler, _ = _mock_ninja_handler_factory(unclaimed_campaign_code)
    with (
        BuildService(
            bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
        ) as pob,
        NinjaBuildsService(
            http_client=_make_mock_http_client(handler),
            build_service=pob,
            corpus_path=SAMPLE_FIXTURE_PATH,
            cache_dir=tmp_path,
        ) as ninja,
    ):
        result = ninja.fetch_character("acct-1234", "TestChar", load_into_pob=True)
    assert result.pob_stats.spirit_total == 100
    notes = [w for w in result.pob_stats.import_warnings if "fixed campaign" in w]
    assert len(notes) == 1
    assert "+40 to Spirit" in notes[0] and "Choice rewards" in notes[0]


@pytest.mark.parametrize(
    "selected, expected",
    [(1, "Concussive Trap"), (2, "Freezing Trap"), (3, "Concussive Trap")],
)
def test_inspector_ranks_damage_groups_and_tracks_their_supports(
    selected: int, expected: str
) -> None:
    inspected = inspect_pob2_xml_or_code(f"""<PathOfBuilding2>
        <Build mainSocketGroup="{selected}">
            <FullDPSSkill stat="Wind Dancer" value="10000"/>
            <FullDPSSkill stat="Freezing Trap" value="80"/>
            <FullDPSSkill stat="2x Concussive Trap" value="900"/>
        </Build>
        <Skills activeSkillSet="2">
            <SkillSet id="1"><Skill><Gem nameSpec="Spark"/></Skill></SkillSet>
            <SkillSet id="2">
                <Skill><Gem nameSpec="Wind Dancer"/><Gem nameSpec="Knockback"/></Skill>
                <Skill><Gem nameSpec="Freezing Trap"/><Gem nameSpec="Pierce I"/></Skill>
                <Skill><Gem nameSpec="Concussive Trap"/></Skill>
            </SkillSet>
        </Skills></PathOfBuilding2>""")
    assert inspected.main_skill == expected
    assert [g.active_skill for g in inspected.skill_groups if g.is_main_group] == [expected]
    assert inspected.main_skill_supports == (["Pierce I"] if selected == 2 else [])


def test_inspector_rejects_zero_damage_and_utility_only_exports() -> None:
    xml = """<PathOfBuilding2>
        <Build mainSocketGroup="2">
            <PlayerStat stat="TotalDPS" value="0"/>
            <PlayerStat stat="FullDPS" value="4000"/>
        </Build>
        <Skills>
            <Skill><Gem nameSpec="War Banner"/><Gem nameSpec="Clarity I"/></Skill>
            <Skill><Gem nameSpec="Ice Shot"/></Skill>
            <Skill><Gem nameSpec="Herald of Ice"/></Skill>
            <Skill><Gem nameSpec="Wind Dancer"/></Skill>
            <Skill><Gem nameSpec="Despair"/></Skill>
            <Skill><Gem nameSpec="Charged Slash" enabled="false"/></Skill>
        </Skills></PathOfBuilding2>"""
    inspected = inspect_pob2_xml_or_code(xml)
    assert inspected.main_skill is None
    assert not any(g.is_main_group for g in inspected.skill_groups)
    assert inspected.main_skill_supports == []
    enabled = inspect_pob2_xml_or_code(xml.replace('enabled="false"', 'enabled="true"'))
    assert enabled.main_skill == "Charged Slash"


def test_character_import_uses_calculated_skill_in_summary_and_audit(tmp_path: Path) -> None:
    from poe2brain.pob import BuildService, Pob2Bridge

    xml = """<PathOfBuilding2><Build level="50" targetVersion="0_1" mainSocketGroup="1"/>
        <Skills><SkillSet id="1">
            <Skill enabled="true">
                <Gem nameSpec="War Banner" level="10" quality="0" enabled="true"/>
            </Skill>
            <Skill enabled="true" includeInFullDPS="true">
                <Gem nameSpec="Spark" level="1" quality="0" enabled="true"/>
            </Skill>
            <Skill enabled="true" includeInFullDPS="true">
                <Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>
            </Skill>
        </SkillSet></Skills></PathOfBuilding2>"""
    code = base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()
    handler, _ = _mock_ninja_handler_factory(code)
    with (
        BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as pob,
        NinjaBuildsService(
            http_client=_make_mock_http_client(handler),
            build_service=pob,
            corpus_path=SAMPLE_FIXTURE_PATH,
            cache_dir=tmp_path,
        ) as ninja,
    ):
        result = ninja.fetch_character(
            "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-1234/TestChar",
            load_into_pob=True,
            audit=True,
        )
    assert result.main_skill == "Arc"
    assert [g.index for g in result.skill_groups if g.is_main_group] == [3]
    assert result.pob_stats.source_main_skill == "War Banner"
    for stats in (result.pob_stats, result.dewatered_audit.sustainable_pinnacle_stats):
        assert (stats.main_skill, stats.calculated_skill_group) == ("Arc", 3)
        assert stats.player_skill_dps > 0


@pytest.mark.parametrize("empty", [False, True])
def test_character_export_without_damage_skills_is_flagged(tmp_path: Path, empty: bool) -> None:
    xml = (
        '<PathOfBuilding2><Build className="Duelist" ascendClassName="Knight" level="87" '
        'mainSocketGroup="1"/><Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1"><Gem nameSpec="Herald of Ice" '
        'gemId="Metadata/Items/Gems/SkillGemHeraldOfIce" skillId="HeraldOfIcePlayer" '
        'level="13" enabled="true"/></Skill><Skill enabled="true"><Gem nameSpec="War Banner" '
        'gemId="Metadata/Items/Gem/SkillGemWarBanner" skillId="WarBannerReservationPlayer" '
        'level="17" enabled="true"/></Skill></SkillSet></Skills></PathOfBuilding2>'
    )
    if empty:
        xml = xml.split("<Skills")[0] + "</PathOfBuilding2>"
    code = base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"))).decode("ascii")
    handler, _seen = _mock_ninja_handler_factory(code)
    with NinjaBuildsService(
        http_client=_make_mock_http_client(handler),
        corpus_path=SAMPLE_FIXTURE_PATH,
        cache_dir=tmp_path / "cache",
        min_uncached_char_interval_seconds=0.0,
    ) as svc:
        imp = svc.fetch_character("acct-1234", "UtilityOnly")
        assert svc.build_store.find_character("acct-1234", "UtilityOnly") is None
    assert imp.notes and imp.notes[0].startswith("export_missing_main_skill:")
    assert ("none" if empty else "Herald of Ice") in imp.notes[0]
    assert any(note.startswith("export_missing_ascendancy:") for note in imp.notes)


@pytest.mark.parametrize("skill", ["Shield Wall", "Flameblast", "Ice Shot", "Resonating Shield"])
def test_utility_selection_uses_exported_damage_group(skill: str) -> None:
    inspected = inspect_pob2_xml_or_code(f"""<PathOfBuilding2><Build mainSocketGroup="1"/>
        <Skills>
            <Skill><Gem nameSpec="War Banner"/></Skill>
            <Skill><Gem nameSpec="Wind Dancer"/></Skill>
            <Skill><Gem nameSpec="{skill}"/></Skill>
        </Skills></PathOfBuilding2>""")
    assert inspected.main_skill == skill


def test_dps_ranking_excludes_utility_and_zero_damage_exports() -> None:
    from poe2brain.models.ninja import NinjaSnapshotInfo
    from poe2brain.ninja.scoring import filter_and_rank_builds, parse_search_query

    records = [
        {"main_skill": "War Banner", "active_skills": ["Wind Dancer"], "effective_dps": 999},
        {"main_skill": None, "active_skills": ["Ice Shot"], "effective_dps": 800},
        {"main_skill": "Wind Dancer", "active_skills": ["Ice Shot"], "effective_dps": 50},
    ]
    snap = NinjaSnapshotInfo(league_name="Standard", league_url="standard")
    ranked = filter_and_rank_builds(records, parse_search_query(sort_by="dps"), primary_snap=snap)
    assert [r["main_skill"] for r in ranked.top_records] == ["Ice Shot"]
    by_level = filter_and_rank_builds(
        records, parse_search_query(sort_by="level"), primary_snap=snap
    )
    assert len(by_level.top_records) == 3
    assert by_level.dps_distribution.max == 50
