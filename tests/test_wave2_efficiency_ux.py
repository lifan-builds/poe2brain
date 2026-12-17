# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
import zlib
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.filters.generator import FilterGenerator
from poe2brain.http import Poe2HttpClient, TradeRateLimited
from poe2brain.mcp import core_tools
from poe2brain.models.items import ParsedItem
from poe2brain.ninja.service import NinjaBuildsService
from poe2brain.pob.local_sync import verify_desktop_build
from poe2brain.pob.profile import BuildSemanticProfile
from poe2brain.pob.what_if import compare_variants
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import ReferenceRates, _LeagueSnapshot, market_prices
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.link_builder import build_trade_link
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.upgrade_queries import converge_weighted_trade_query
from poe2brain.trade.value_picks import _equipped_metric, curate_shopping_list, curate_value_picks

AMAZON = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/amazon_ice_shot.xml"
RATES = {"exalted": 1.0, "chaos": 8.0, "divine": 200.0}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2_REALM", "international")


def listing(
    name, base="Makeshift Crossbow", mod="+80 to maximum Life", currency="exalted", amount=20
):
    return {
        "id": name,
        "listing": {
            "account": {"name": name},
            "price": {"amount": amount, "currency": currency},
            "fee": 10,
        },
        "item": {"baseType": base, "ilvl": 82, "explicitMods": [mod], "pseudoMods": ["Sum: 80"]},
    }


@pytest.mark.parametrize(
    ("counts", "thresholds"),
    [
        ([120, 21], [30, 60]),
        ([3, 18], [30, 15]),
        ([150, 3, 22], [30, 60, 45]),
        ([100, 90, 80, 60], [30, 60, 120]),
    ],
)
def test_adaptive_budget_and_anonymous_link(tmp_path, counts, thresholds):
    with Trade2Client(cache_dir=tmp_path) as client:
        client._resolve_currency_rates = lambda league: (RATES, 200)
        client.search = Mock(
            side_effect=[TradeSearchResponse(id="q", trade_url="sample", total=n) for n in counts]
        )
        result = build_trade_link(
            category="ring",
            weighted_stats={"life": 1},
            min_weight=30,
            adaptive=True,
            status="online",
            trade2_client=client,
            min_price="2c",
            max_price="1d",
            live=True,
        )
        trace = result.convergence
        assert [s["min_weight"] for s in trace["steps"]] == thresholds
        assert client.search.call_count == len(thresholds)
        assert trace["initial_count"] == counts[0]
        assert trace["final_count"] == counts[len(thresholds) - 1]
        for call in client.search.call_args_list:
            query = call.args[0]["query"]
            assert query["status"] == {"option": "securable"}
            assert query["stats"][0]["type"] == "count"
            price = query["filters"]["trade_filters"]["filters"]["price"]
            assert price["min"] >= 16 and price["max"] == 200 and "option" not in price
        decoded = json.loads(parse_qs(urlparse(result.trade_url).query)["q"][0])
        assert decoded == result.trade2_query and decoded["query"]["stats"][0]["type"] == "weight"
        assert result.trade_url == result.prefilled_url == trace["url"]


def test_exact_weight_and_semantics_filter(tmp_path):
    raw = [
        listing("good", currency="chaos", amount=3),
        listing("dead", mod="Adds 2 to 10 Cold Damage"),
        listing("wrong", "Trarthan Cannon"),
        listing("cheap", currency="divine", amount=0.05),
        listing("whisper"),
        listing("low"),
    ]
    raw[-2]["listing"].pop("fee")
    raw[-1]["item"]["pseudoMods"] = ["Sum: 9"]
    link = build_trade_link(
        category="crossbow", weighted_stats={"life": 1}, min_weight=30, min_price="2c", live=False
    )
    with Trade2Client(cache_dir=tmp_path) as client:
        client.search = Mock(
            return_value=TradeSearchResponse(
                id="q", trade_url="test", total=len(raw), result=[r["id"] for r in raw]
            )
        )
        client.fetch = Mock(return_value=raw)
        _, trace, rows = converge_weighted_trade_query(
            link.trade2_query,
            league=DEFAULT_LEAGUE,
            client=client,
            rates=RATES,
            profile=BuildSemanticProfile(weapon_mode="bolts", dead_damage_types=("cold",)),
            category="weapon.crossbow",
            search_budget=1,
        )
        assert [r.listing_id for r in rows] == ["good"]
        assert trace["eligible_count"] == 1 and trace["inspected"] == 6
        client.search.side_effect = TradeRateLimited(40)
        _, trace, rows = converge_weighted_trade_query(
            link.trade2_query, league=DEFAULT_LEAGUE, client=client, rates=RATES
        )
        assert trace["retry_after_seconds"] == 40 and trace["final_count"] is None and not rows


def test_offline_weighted_cli_and_mcp():
    result = CliRunner().invoke(
        app,
        [
            "trade",
            "link",
            "--category",
            "ring",
            "--weight",
            "life:1",
            "--adaptive",
            "--offline",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    offline = json.loads(result.output)
    mcp = core_tools.poe2_trade_link(
        category="ring", weighted_stats={"life": 1}, adaptive=True, live=False
    )
    assert offline["convergence"] == mcp["convergence"]
    assert offline["convergence"]["steps"] == []
    assert offline["status"] == "securable"


def test_wave_one_edge_cases(tmp_path):
    names = [("Crimson Copper", 9), ("Sanguar Resin", 3)]
    for pairs in (names, reversed(names)):
        assert market_prices({"crafting_prices_ex": dict(pairs)}).currency["Sanguar Resin"] == 9
    base = ParsedItem(
        base_type="Makeshift Crossbow", physical_dps=200, elemental_dps=10, total_dps=210
    )
    score, _ = _equipped_metric(
        base,
        {},
        {},
        {},
        get_default_bundle(),
        BuildSemanticProfile(dead_damage_types=("physical",)),
    )
    assert score == 10
    evaluate = Mock(return_value={"ring": {"ok": True, "pctChange": {"TotalDPS": 8}}})
    curate_value_picks(
        raw_entries=[listing("ring", "Gold Ring")],
        category="accessory.ring",
        build_xml=str(tmp_path / "missing.xml"),
        currency_rates=RATES,
        pob_eval_fn=evaluate,
    )
    evaluate.assert_called_once()
    cart = Mock(spec_set=["measure", "diff_batch"])
    cart.measure.return_value = {"stats": {"TotalEHP": 2000, "EffectiveDPS": 100}}
    curate_shopping_list(
        [
            {
                "slot": "Ring 1",
                "category": "accessory.ring",
                "raw_entries": [listing("ring", "Gold Ring")],
            }
        ],
        from_build=str(tmp_path / "missing.xml"),
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=cart,
    )
    cart.measure.assert_called()


def test_shared_market_snapshot_ttl_bypass_and_filter(tmp_path, monkeypatch):
    clock = [100]
    calls = []

    def fetch(self, league, *, force_refresh):
        calls.append((league, force_refresh))
        return _LeagueSnapshot(
            clock[0],
            ReferenceRates(
                league=league,
                chaos_exalted=8,
                divine_exalted=200,
                ninja_divine_exalted=200,
                ninja_chaos_per_divine=20,
            ),
            {},
            {},
        )

    monkeypatch.setattr(EconomyService, "_fetch_snapshot", fetch)

    def service():
        return EconomyService(cache_dir=tmp_path, ttl_seconds=10, now_fn=lambda: clock[0])

    with service() as first:
        assert first.get_snapshot_freshness()["inflation_guard"]
    with service() as second:
        raw, _ = FilterGenerator(economy_service=second).market_slice("sc", use_live_economy=True)
        assert market_prices(raw).inflation_guard
        assert calls == [(DEFAULT_LEAGUE, False)]
        second.get_reference_rates(force_refresh=True)
        second.get_reference_rates("Standard")
    clock[0] += 10
    with service() as third:
        third.get_reference_rates()
    assert calls[1:] == [(DEFAULT_LEAGUE, True), ("Standard", False), (DEFAULT_LEAGUE, False)]


def test_cross_process_complete_snapshots(tmp_path):
    code = """
from pathlib import Path
import sys
from poe2brain.pob.what_if import compare_variants
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import ReferenceRates, _LeagueSnapshot
with EconomyService(cache_dir=Path(sys.argv[1])) as service:
    def fetch(league, *, force_refresh):
        rates = ReferenceRates(league=league, divine_exalted=int(sys.argv[2]))
        return _LeagueSnapshot(service._now_fn(), rates, {}, {})
    service._fetch_snapshot = fetch
    for _ in range(10):
        service.get_reference_rates(force_refresh=True)
"""
    writers = [
        subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(rate)])
        for rate in (100, 200)
    ]
    assert [p.wait(timeout=45) for p in writers] == [0, 0]
    with EconomyService(cache_dir=tmp_path) as reader:
        reader._fetch_snapshot = Mock(side_effect=AssertionError("expected shared disk hit"))
        assert reader.get_reference_rates().divine_exalted in (100, 200)
    assert len(list((tmp_path / "snapshots").iterdir())) == 1


def test_character_cache_scope_bypass_and_expiry(tmp_path):
    requests = []

    def fetch(req):
        requests.append(req.url)
        return httpx.Response(200, text=f"build-{len(requests)}")

    clock = [100]
    with closing(Poe2HttpClient(sync_transport=httpx.MockTransport(fetch))) as http:

        def read(league, refresh=False):
            with NinjaBuildsService(
                cache_dir=tmp_path, http_client=http, now_fn=lambda: clock[0]
            ) as svc:
                return svc._cached_get_text(
                    svc.char_pob_raw_url,
                    params={"overview": league, "name": "Hero"},
                    force_refresh=refresh,
                )

        assert read("one") == read("one") == "build-1"
        assert read("two") == "build-2"
        assert read("one", True) == "build-3"
        clock[0] += 121
        assert read("one") == "build-4"


def test_batch_gear_tree_conditions_one_rpc(private_pob_service):
    svc = private_pob_service
    baseline = svc.load_build(AMAZON)
    before = svc.export_build(fmt="xml")
    candidates = [{"set_config": {"conditionSurrounded": enabled}} for enabled in (False, True)]
    candidates += [
        {
            "equip_items": {
                f"Ring {i}": (
                    "Rarity: RARE\nBright Hope\nGold Ring\nImplicits: 0\n+99 to maximum Life"
                )
            }
        }
        for i in (1, 2)
    ]
    candidates += [{"dealloc_node_ids": [node]} for node in (28992, 32763)]
    worker = svc.bridge._proc
    with patch.object(svc.bridge, "call", wraps=svc.bridge.call) as calls:
        batch = compare_variants(svc, candidates)
        assert [call.args[0] for call in calls.call_args_list] == ["simulate_variants"]
    assert svc.bridge._proc is worker
    for candidate, result in zip(candidates, batch["results"], strict=True):
        expected = svc.what_if(**candidate).after_stats
        assert result["stats"]["effective_dps"] == pytest.approx(expected.effective_dps)
        assert result["stats"]["total_ehp"] == pytest.approx(expected.total_ehp)
    assert svc.get_stats() == baseline and svc.export_build(fmt="xml") == before


XML = """<PathOfBuilding2>
<Build level="90" className="Mercenary" targetVersion="0_1" mainSocketGroup="1"
 characterLevelAutoMode="false"/>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="2" ascendClassId="0" nodes="50986,55536"/>
</Tree>
<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true">
<Gem nameSpec="Spark" level="15" quality="0" enabled="true"/></Skill></SkillSet></Skills>
<Items activeItemSet="1"><Item id="1">Rarity: RARE
Bright Hope
Gold Ring
Implicits: 0
+80 to maximum Life</Item><ItemSet id="1"><Slot name="Ring 1" itemId="1"/></ItemSet></Items>
<Config activeConfigSet="1"><ConfigSet id="1">
<Input name="conditionSurrounded" boolean="true"/></ConfigSet></Config>
</PathOfBuilding2>"""


def test_sync_receipt_and_rejections(tmp_path):
    path = tmp_path / "One.xml"
    path.write_bytes(XML.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    cmd = ["pob", "sync-verify", "One", "--dir", str(tmp_path), "--json"]
    result = CliRunner().invoke(app, [*cmd, "--sha256", digest])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["sha256"] == digest and data["size_bytes"] == len(XML.encode())
    assert data["class_name"] == "Mercenary" and data["level"] == 90 and data["xml_valid"]
    assert CliRunner().invoke(app, [*cmd, "--sha256", "bad"]).exit_code != 0
    with pytest.raises(FileNotFoundError):
        verify_desktop_build("On", builds_dir=tmp_path)
    path.write_text("<broken>")
    with pytest.raises(ValueError, match="Malformed"):
        verify_desktop_build("One", builds_dir=tmp_path)
    path.write_text("<PathOfBuilding2><Build/></PathOfBuilding2>")
    with pytest.raises(ValueError, match="class"):
        verify_desktop_build("One", builds_dir=tmp_path)


def test_diff_cli_saved_name_file_code_and_mcp(tmp_path, private_pob_service, monkeypatch):
    from poe2brain.mcp import pob_tools

    monkeypatch.setattr(
        "poe2brain.pob.service.get_default_build_service", lambda: private_pob_service
    )
    monkeypatch.setattr("poe2brain.mcp.common.get_build_service", lambda: private_pob_service)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    (cwd / "One").write_text("unrelated")
    first = tmp_path / "One.xml"
    first.write_text(XML)
    other = (
        XML.replace("Spark", "Fireball")
        .replace(",55536", "")
        .replace("+80", "+100")
        .replace('boolean="true"', 'boolean="false"')
    )
    code = base64.urlsafe_b64encode(zlib.compress(other.encode())).decode()
    runner = CliRunner()
    cmd = ["pob", "diff", "One", code, "--dir", str(tmp_path)]
    res = runner.invoke(app, [*cmd, "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert "Ring 1" in data["gear"] and data["stats"]["life"]["delta"] > 0
    assert data["passives"]["removed"] and data["skills"] and data["profile"]
    assert data["conditions"]["a"]["conditionSurrounded"]
    text = runner.invoke(app, cmd)
    assert text.exit_code == 0 and "effective_dps" in text.output and "Ring 1" in text.output
    assert pob_tools.poe2_pob_compare(build_a=str(first), build_b=code)["gear"] == data["gear"]


def test_adaptive_relaxes_on_local_rejections_and_reuses_listings(tmp_path):
    link = build_trade_link(category="ring", weighted_stats={"life": 1}, min_weight=60, live=False)
    first = [listing(str(i), "Gold Ring") for i in range(12)]
    for entry in first[3:]:
        entry["item"]["pseudoMods"] = ["Sum: 48"]
    added = [listing("extra", "Gold Ring")]
    with Trade2Client(cache_dir=tmp_path) as client:
        client.search = Mock(
            side_effect=[
                TradeSearchResponse(
                    id="q", trade_url="sample", total=len(rows), result=[r["id"] for r in rows]
                )
                for rows in (first, first + added)
            ]
        )
        client.fetch = Mock(side_effect=[first, added])
        _, trace, rows = converge_weighted_trade_query(
            link.trade2_query, league=DEFAULT_LEAGUE, client=client, rates=RATES
        )
        assert [s["eligible_count"] for s in trace["steps"]] == [3, 13]
        assert [s["floor_ex"] for s in trace["steps"]] == [1, 0.5]
        assert len(rows) == 13 and trace["converged"] and trace["selected_step"] == 1
        assert client.fetch.call_args.args[0] == ["extra"]


def test_market_no_cache_cli_and_mcp(monkeypatch, tmp_path):
    from poe2brain.mcp import trade_tools

    with EconomyService(cache_dir=tmp_path) as econ:
        monkeypatch.setattr("poe2brain.mcp.common.get_economy_service", lambda: econ)
        monkeypatch.setattr(econ, "list_leagues", Mock(return_value=[]))

        def fetch(league, *, force_refresh):
            assert force_refresh
            return _LeagueSnapshot(
                econ._now_fn(), ReferenceRates(league=league, divine_exalted=150), {}, {}
            )

        monkeypatch.setattr(econ, "_fetch_snapshot", Mock(side_effect=fetch))
        result = CliRunner().invoke(app, ["econ", "rates", "--no-cache", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["rates"]["divine_exalted"] == 150
        assert trade_tools.poe2_currency_price("rates", bypass_cache=True)["divine_exalted"] == 150
        assert econ._fetch_snapshot.call_count == 2


def test_planner_reuses_policy_across_seeds_and_reprices():
    from poe2brain.crafting.planner import CraftingPlanner

    planner = CraftingPlanner()

    def plan(seed, cost):
        return planner.plan_craft(
            "Gemini Bow",
            target_mods=["ColdDamage", "t3 CriticalStrikeChanceIncrease"],
            n_sims=300,
            seed=seed,
            base_cost_ex=cost,
        )

    try:
        with patch.object(planner, "solve_mdp", wraps=planner.solve_mdp) as solve:
            first = plan(10, 0)
            changed_seed = plan(11, 0)
            assert first.expected_cost_exalted == changed_seed.expected_cost_exalted
            assert solve.call_count == 1
            assert plan(11, 2).expected_cost_exalted > first.expected_cost_exalted
            assert solve.call_count == 2
    finally:
        planner.engine.close()
