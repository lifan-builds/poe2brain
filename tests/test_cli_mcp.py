# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.mcp import (
    common,
    core_tools,
    crafting_tools,
    filter_tools,
    knowledge_tools,
    pob_tools,
    trade_tools,
)
from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR

SAMPLE_RARE_WAND_CTRL_C = """Item Class: Wands
Rarity: Rare
Storm Horn
Attuned Wand
--------
Quality: +20% (augmented)
--------
Requires: Level 78, 142 Int
--------
Sockets: S
--------
Item Level: 82
--------
35% increased Spell Damage (rune)
--------
84% increased Spell Damage (fractured)
+4 to Level of all Lightning Spell Skills
26% increased Cast Speed
+115 to maximum Mana (desecrated)
"""


@pytest.fixture()
def isolated_cli_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pob_daemon_socket: Path,
) -> Iterator[dict[str, str]]:
    """Provide an isolated POE2BRAIN_CACHE_DIR linked to the bootstrapped PoB2 runtime."""
    real_pob2 = get_pob2_paths().root_dir
    assert real_pob2.is_dir(), "Expected ~/.cache/poe2brain/pob2 to be bootstrapped"
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(real_pob2))
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    common.close_services()

    env = os.environ.copy()
    env["POE2BRAIN_CACHE_DIR"] = str(cache_dir)
    env["POE2BRAIN_POB2_DIR"] = str(real_pob2)
    env[POB_SOCKET_ENV_VAR] = str(pob_daemon_socket)
    try:
        yield env
    finally:
        common.close_services()


def test_skill_readme_mcp_and_cli_catalogs() -> None:
    from typer import Context
    from typer.core import TyperGroup
    from typer.main import get_command

    from poe2brain.setup_tools import CORE_MCP_TOOL_NAMES

    skill_dir = REPO_ROOT / ".agents" / "skills" / "poe2brain"
    skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    readme_zh_text = (REPO_ROOT / "README_ZH.md").read_text(encoding="utf-8")
    agent_setup_zh = (REPO_ROOT / "docs" / "zh" / "AGENT_SETUP.md").read_text(encoding="utf-8")
    cn_free_setup_zh = (REPO_ROOT / "docs" / "zh" / "CN_FREE_SETUP.md").read_text(encoding="utf-8")

    readme_tools = set(re.findall(r"\|\s*`?(poe2_[a-z0-9_]+)`?\s*\|", readme_text))
    registered_tools = {t.name for t in common.get_mcp_server("full")._tool_manager.list_tools()}
    full_count = len(common.full_registry())
    core_count = len(CORE_MCP_TOOL_NAMES)
    assert len(registered_tools) == full_count >= 55
    assert readme_tools == registered_tools
    assert "poe2_craft_semi_plan" in registered_tools
    assert len(skill_text.encode("utf-8")) <= 2500, "Keep SKILL.md slim (<=2.5 KB)"
    assert not list((skill_dir / "references").glob("mechanics-*.md"))
    assert "mechanics-" not in skill_text
    assert "CN_REALM.md" not in skill_text
    assert (REPO_ROOT / "docs" / "zh" / "CN_REALM.md").is_file()

    assert "tools/list" in skill_text and "poe2_module" in skill_text

    def count_commands(cmd):
        if not isinstance(cmd, TyperGroup):
            return 1
        ctx = Context(cmd)
        return sum(count_commands(cmd.get_command(ctx, name)) for name in cmd.list_commands(ctx))

    cli_count = count_commands(get_command(app))
    assert "poe2 --help" in skill_text
    assert f"{cli_count} CLI commands" in readme_text
    assert f"{cli_count} 个 CLI 命令" in readme_zh_text
    assert f"{full_count} MCP tools" in readme_text
    assert f"{core_count} core tools" in readme_text
    assert f"{full_count} 个" in readme_zh_text
    assert f"精简 {core_count} 工具" in readme_zh_text
    assert f"精简 {core_count} 核心工具" in agent_setup_zh
    assert f"{full_count} 个 `poe2_*` 工具" in agent_setup_zh
    assert f"全部 {full_count} 个工具" in agent_setup_zh
    assert "48 个" not in agent_setup_zh and "19 核心" not in agent_setup_zh
    assert f"全量 {full_count} 工具" in cn_free_setup_zh
    assert "48 工具" not in cn_free_setup_zh

    mcp_help = subprocess.run(
        ["poe2brain-mcp", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    mcp_help_flat = " ".join(mcp_help.stdout.split())
    assert f"all {full_count} tools" in mcp_help_flat
    assert f"{core_count} core tools" in mcp_help_flat

    runner = CliRunner()
    setup_help = runner.invoke(app, ["setup-mcp", "--help"])
    assert setup_help.exit_code == 0
    plain_help = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", setup_help.stdout)
    setup_help_flat = " ".join(re.sub(r"[│╭╮╰╯─]+", " ", plain_help).split())
    assert f"({full_count} tools)" in setup_help_flat
    assert f"({core_count} core tools" in setup_help_flat

    for group in (
        "wiki",
        "pob",
        "econ",
        "trade",
        "craft",
        "ninja",
        "filter",
        "auth",
        "sync",
        "bootstrap",
    ):
        assert f"`{group}`" in skill_text or group in skill_text
        res = runner.invoke(app, [group, "--help"])
        assert res.exit_code == 0, f"Failed --help for group {group}: {res.stdout}"

    for sub_args in (
        ["lang", "--help"],
        ["wiki", "regex", "--help"],
        ["wiki", "tablet", "--help"],
        ["wiki", "relic", "--help"],
        ["pob", "audit", "--help"],
        ["pob", "compare", "--help"],
        ["pob", "hc-audit", "--help"],
        ["pob", "calc-breakdown", "--help"],
        ["pob", "supports", "--help"],
        ["pob", "radius-jewels", "--help"],
        ["pob", "what-if", "--help"],
        ["pob", "fix-gaps", "--help"],
        ["pob", "spirit", "--help"],
        ["pob", "tree", "--help"],
        ["pob", "ablate", "--help"],
        ["pob", "verify", "--help"],
        ["pob", "daemon", "--help"],
        ["trade", "link", "--help"],
        ["trade", "picks", "--help"],
        ["craft", "next", "--help"],
        ["craft", "sweetspot", "--help"],
        ["craft", "omens", "--help"],
        ["craft", "semi-recipes", "--help"],
        ["trade", "triage", "--help"],
        ["trade", "stash", "track", "--help"],
        ["trade", "stash", "history", "--help"],
        ["trade", "stash", "diff", "--help"],
        ["econ", "replay", "--help"],
        ["trade", "plan", "--help"],
        ["ninja", "snapshots", "--help"],
        ["ninja", "search", "--help"],
        ["ninja", "character", "--help"],
        ["ninja", "heatmap", "--help"],
        ["filter", "presets", "--help"],
        ["filter", "generate", "--help"],
        ["filter", "restyle", "--help"],
        ["filter", "validate", "--help"],
        ["filter", "heal", "--help"],
    ):
        sub_res = runner.invoke(app, sub_args)
        assert sub_res.exit_code == 0, f"Failed --help for {sub_args}: {sub_res.stdout}"
        if sub_args[1] == "what-if":
            plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", sub_res.stdout)
            assert "--main-skill-group" in plain and "--main-active-skill" in plain


async def test_budget_plan_live_cli_and_supplied_stdio(
    isolated_cli_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from poe2brain.http import Poe2HttpClient
    from poe2brain.trade import Trade2Client

    svc = common.get_build_service()
    svc.create_character("Sorceress", "Stormweaver", level=80, slot="budget")
    svc.set_gem_links(["Spark 20/20"], set_main=True, slot="budget")
    common.save_pob_slot_snapshot(svc, "budget")
    build_xml = common.get_pob_slot_snapshot_path("budget").read_text(encoding="utf-8")
    searches = []
    fetches = []

    def market(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = json.loads(request.content)
            stats = body["query"]["stats"]
            direction = body["sort"].get("price")
            strategy = direction or "attribute"
            if not direction:
                assert body["sort"] == {"stat." + stats[0]["filters"][0]["id"]: "desc"}
            if stats and stats[0]["type"] == "and":
                strategy = "high" if len(stats[0]["filters"]) == 1 else "paired"
            searches.append(strategy)
            assert body["query"]["status"] == {"option": "securable"}
            assert body["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 50}
            assert body["query"]["filters"]["req_filters"]["filters"]["lvl"] == {"max": 80}
            ids = list(map(str, range(1, 21) if direction == "asc" else range(50, 30, -1)))
            if strategy in ("high", "paired"):
                ids = ["target", "1", "20"]
            return httpx.Response(200, json={"id": strategy, "result": ids, "total": 1234})
        ids = request.url.path.split("/")[-1].split(",")
        fetches.append(ids)
        rows = []
        for listing_id in ids:
            roll = 75 if listing_id == "target" else int(listing_id)
            price = min(roll, 50)
            rows.append(
                {
                    "id": listing_id,
                    "listing": {
                        "price": {"amount": price / 10, "currency": "chaos"},
                        "fee": price * 100,
                        "account": {
                            "name": "two-rings"
                            if listing_id in ("1", "target")
                            else f"seller-{listing_id}"
                        },
                    },
                    "item": {
                        "name": "Storm Circle",
                        "baseType": "Sapphire Ring",
                        "rarity": "Rare",
                        "ilvl": 86,
                        "requirements": [{"name": "Level", "values": [["65", 0]]}],
                        "explicitMods": [f"{roll}% increased Lightning Damage"],
                    },
                }
            )
        return httpx.Response(200, json={"result": rows})

    with closing(Poe2HttpClient(sync_transport=httpx.MockTransport(market))) as http:
        trade = Trade2Client(http_client=http)
        monkeypatch.setattr(trade, "_resolve_currency_rates", lambda _: ({"chaos": 10.0}, None))
        monkeypatch.setattr(common, "get_trade2_client", lambda: trade)
        runner = CliRunner()
        cmd = ["trade", "plan", "--slot", "budget", "--budget", "50", "--budget", "1", "--json"]
        live = runner.invoke(app, [*cmd, "--equip-slot", "Ring 1"])
        assert live.exit_code == 0, live.output
        report = json.loads(live.stdout)
        source = report["offer_source"]
        assert searches == ["attribute", "asc", "high", "paired"]
        assert list(map(len, fetches)) == [10, 1]
        requested = [listing_id for batch in fetches for listing_id in batch]
        assert len(set(requested)) == len(requested)
        assert source["kind"] == "international_trade2"
        assert source["searches"][0]["market_matches"] == 1234
        broad, budget = source["searches"][0]["queries"][:2]
        assert broad["price_sort"] is None and next(iter(broad["sort"])).startswith("stat.")
        assert budget["price_sort"] == "asc"
        assert len(source["offers"]) == 11
        expensive, cheap = (plan["picks"][0] for plan in report["plans"])
        assert (expensive["listing_id"], cheap["listing_id"]) == ("target", "1")
        assert (expensive["price_amount"], expensive["price_currency"]) == (5.0, "chaos")
        assert (expensive["price_exalted"], expensive["gold_fee"]) == (50.0, 5000)
        assert expensive["required_level"] == 65
        assert expensive["trade_url"].endswith("/paired")

        replay = tmp_path / "offers.json"
        replay.write_text(json.dumps(source["offers"]), encoding="utf-8")
        assert runner.invoke(app, ["init", "cn", "--json"]).exit_code == 0
        blocked = runner.invoke(app, [*cmd, "--equip-slot", "Ring 1"])
        assert blocked.exit_code != 0 and "--offers" in json.loads(blocked.stdout)["hint"]
        svc = common.get_build_service()
        svc.load_build(build_xml, slot="budget")
        common.save_pob_slot_snapshot(svc, "budget")
        saved = runner.invoke(app, [*cmd, "--offers", str(replay)])
        assert saved.exit_code == 0, saved.output
        assert json.loads(saved.stdout)["plans"] == report["plans"]
        assert searches == ["attribute", "asc", "high", "paired"]

    target = next(o for o in source["offers"] if o["listing_id"] == "target")
    target["item_text"] = "\r\n".join(
        (
            "物品类别: 戒指",
            "稀有度: 稀有",
            "Storm Circle",
            "Sapphire Ring",
            "--------",
            "Requires: Level 65",
            "--------",
            "物品等级: 86",
            "--------",
            "75% increased Lightning Damage",
        )
    )
    params = StdioServerParameters(
        command="poe2brain-mcp",
        args=["--profile", "full"],
        env=isolated_cli_env,
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        response = await session.call_tool(
            "poe2_plan_upgrades",
            {
                "slot": "budget",
                "budgets": [50, 1],
                "offers": source["offers"],
            },
        )
        result = json.loads(response.content[0].text)
        assert result["offer_source"]["kind"] == "supplied"
        assert result["plans"] == report["plans"]


def test_mature_filter_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = common.get_neversink_adapter()
    upstream = (
        'Show\n\tBaseType == "Divine Orb" "Fist of Kalguur"\n'
        "\tSetTextColor 11 22 33\n\tPlayAlertSound 4 173\n"
    )
    monkeypatch.setattr(adapter, "fetch_neversink_text", lambda strictness: upstream)
    monkeypatch.setattr(
        adapter.generator, "collect_market_prices", lambda **kwargs: pytest.fail("Fetched prices")
    )
    out = tmp_path / "mine.filter"
    run = CliRunner().invoke(
        app, ["filter", "restyle", "semi_strict", "--base-only", "--out", str(out), "--json"]
    )
    assert run.exit_code == 0, run.stdout
    result = json.loads(run.stdout)
    assert result["validation"]["valid"]
    assert result["injected_override_blocks"] == 0
    assert result["sound_pack"] is None
    assert result["healed_basetypes"] == ["Fist of Kalguur"]
    assert "filter_text" not in result
    assert result["out_path"] == str(out)
    assert result["filter_bytes"] > 0
    assert result["line_count"] > 0
    written = out.read_text(encoding="utf-8")
    assert "Copyright (c) 2026 NeverSink" in written
    assert "SetTextColor 11 22 33" in written
    assert "PlayAlertSound 4 173" in written
    out2 = tmp_path / "mine_inc.filter"
    run_inc = CliRunner().invoke(
        app,
        [
            "filter",
            "restyle",
            str(out),
            "--base-only",
            "--out",
            str(out2),
            "--include-text",
            "--json",
        ],
    )
    assert run_inc.exit_code == 0, run_inc.stdout
    assert json.loads(run_inc.stdout)["filter_text"] == written
    branch = filter_tools.poe2_filter_restyle(source=str(out), base_only=True)
    assert branch["filter_text"] == written
    source = branch["filter_text"] + 'Import "addon.filter" Optional\nHide\n\tBaseType == "Gold"\n'
    recolored = filter_tools.poe2_filter_restyle(
        source=source, base_only=True, theme="cyberpunk_neon"
    )
    assert "SetTextColor 11 22 33" not in recolored["filter_text"]
    assert "PlayAlertSound 4 173" in recolored["filter_text"]
    assert (
        recolored["filter_text"].index('BaseType == "Divine Orb"')
        < recolored["filter_text"].index('Import "addon.filter" Optional')
        < recolored["filter_text"].index('BaseType == "Gold"')
    )
    unsupported = filter_tools.poe2_filter_restyle(
        source='Show\n\tBaseType == "神圣石"\n', base_only=True, out_path=str(out)
    )
    assert not unsupported["ok"]
    assert out.read_text(encoding="utf-8") == written


def test_cli_wiki_and_trade_parse(isolated_cli_env: dict[str, str]) -> None:
    del isolated_cli_env
    runner = CliRunner()

    s_res = runner.invoke(app, ["wiki", "search", "Deflection", "--limit", "5", "--json"])
    assert s_res.exit_code == 0
    s_data = json.loads(s_res.stdout)
    assert s_data["count"] >= 1

    m_res = runner.invoke(app, ["wiki", "mechanic", "Chaos vs Energy Shield", "--json"])
    assert m_res.exit_code == 0
    m_data = json.loads(m_res.stdout)
    assert len(m_data["facts"]) >= 1

    g_res = runner.invoke(app, ["wiki", "gem", "Grim Feast", "--json"])
    assert g_res.exit_code == 0
    g_data = json.loads(g_res.stdout)
    assert g_data["name"] == "Grim Feast"

    b_res = runner.invoke(app, ["wiki", "base", "Expert Hexer's Robe", "--ilvl", "82", "--json"])
    assert b_res.exit_code == 0
    b_data = json.loads(b_res.stdout)
    assert b_data.get("warning")

    a_res = runner.invoke(app, ["wiki", "augment", "Iron Rune", "--json"])
    assert a_res.exit_code == 0
    a_data = json.loads(a_res.stdout)
    assert len(a_data["augments"]) >= 1

    rf_res = runner.invoke(app, ["wiki", "runeforge", "Ward", "--limit", "5", "--json"])
    assert rf_res.exit_code == 0
    rf_data = json.loads(rf_res.stdout)
    assert rf_data["count"] >= 1

    p_res = runner.invoke(app, ["trade", "parse", "--text", SAMPLE_RARE_WAND_CTRL_C, "--json"])
    assert p_res.exit_code == 0
    p_data = json.loads(p_res.stdout)
    assert p_data["base_type"] == "Attuned Wand"
    assert p_data["fractured"] is True
    assert "Rarity: RARE" in p_data["pob_item_text"]

    asc_list_res = runner.invoke(app, ["wiki", "ascendancy", "--json"])
    assert asc_list_res.exit_code == 0
    asc_list = json.loads(asc_list_res.stdout)
    assert asc_list["class_count"] == 10
    assert asc_list["count"] == 27

    asc_human_res = runner.invoke(app, ["wiki", "ascendancy"])
    assert asc_human_res.exit_code == 0
    assert "Adaptive Capability" in asc_human_res.stdout

    gemling_res = runner.invoke(app, ["wiki", "ascendancy", "Gemling Legionnaire", "--json"])
    assert gemling_res.exit_code == 0
    gemling_data = json.loads(gemling_res.stdout)
    assert gemling_data["primary"]["name"] == "Gemling Legionnaire"
    assert gemling_data["primary"]["choice_option_count"] == 3

    abyss_res = runner.invoke(app, ["wiki", "ascendancy", "Abyssal Lich", "--json"])
    assert abyss_res.exit_code == 0
    abyss_data = json.loads(abyss_res.stdout)
    assert abyss_data["primary"]["replaces_ascendancy"] == "Lich"
    assert "Steward of Kulemak" in abyss_data["primary"]["notable_names"]

    necro_res = runner.invoke(app, ["wiki", "ascendancy", "Necromancer", "--json"])
    assert necro_res.exit_code == 1
    assert "Traceback" not in necro_res.stdout
    necro_err = json.loads(necro_res.stdout)
    assert necro_err["ok"] is False
    assert necro_err["error_type"] == "LookupError"
    assert "Necromancer" in necro_err["error"]

    sample_ws = (
        "Item Class: Waystones\nRarity: Rare\nDoomed Trail\nWaystone (Tier 15)\n--------\n"
        "Waystone Tier: 15\nRevives Available: 0 (augmented)\n"
        "Waystone Drop Chance: +185% (augmented)\n--------\n"
        "Players have 36% less Recovery Rate of Life and Energy Shield\n"
        "Area has patches of Mana Siphoning Ground\n"
    )
    rx_res = runner.invoke(
        app,
        [
            "wiki",
            "regex",
            "--archetype",
            "ci,archmage_mom,crit",
            "--min-waystone-drop",
            "150",
            "--min-pack-size",
            "20",
            "--test-item",
            sample_ws,
            "--json",
        ],
    )
    assert rx_res.exit_code == 0, rx_res.stdout
    rx_data = json.loads(rx_res.stdout)
    assert rx_data["within_client_limit"] is True
    assert rx_data["char_length"] <= 250
    assert rx_data["brick_regex"]["within_client_limit"] is True
    assert rx_data["test_results"][0]["matched"] is False
    assert runner.invoke(app, ["wiki", "regex", "--archetype", "ci"]).exit_code == 0

    multi_dump = (
        f"{SAMPLE_RARE_WAND_CTRL_C.strip()}\n"
        "Item Class: Body Armours\nRarity: Rare\nHexer's Robe\n--------\n"
        "Item Level: 82\n--------\nUnidentified (Tier 4)\n\n"
        "Rarity: Gem\nCast on Shock\n--------\nLevel: 20 (Max)\n--------\nSockets: G G G G G\n"
        "Item Class: Socketable\nRarity: Currency\nSoul Core of Azcapa\n--------\nStack Size: 3/10"
    )
    triage_res = runner.invoke(
        app,
        ["trade", "triage", "--text", multi_dump, "--no-live-trade", "--json"],
    )
    assert triage_res.exit_code == 0, triage_res.stdout
    triage_data = json.loads(triage_res.stdout)
    assert triage_data["total_items"] == 4
    buckets = {e["bucket"] for e in triage_data["entries"]}
    assert "craft_finish_ev" in buckets
    assert "high_variance_id_or_unveil" in buckets
    assert triage_data["entries"][3]["stack_size"] == 3
    assert (
        runner.invoke(app, ["trade", "triage", "--text", multi_dump, "--no-live-trade"]).exit_code
        == 0
    )


def test_cli_craft_odds_plan_and_removed_lever_structured_error(
    isolated_cli_env: dict[str, str],
) -> None:
    del isolated_cli_env
    runner = CliRunner()

    odds_res = runner.invoke(
        app,
        [
            "craft",
            "odds",
            "--base",
            "Attuned Wand",
            "--ilvl",
            "82",
            "--lever",
            "Greater Exalted Orb",
            "--target",
            "MoreSpellDamageOnWeapon8",
            "--offline-prices",
            "--json",
        ],
    )
    assert odds_res.exit_code == 0, odds_res.stdout
    odds_data = json.loads(odds_res.stdout)
    assert odds_data["assumed_rarity"] == "rare"
    assert odds_data["hit_probability"] > 0.0
    assert odds_data["step_cost_exalted"] > 0.0

    plan_res = runner.invoke(
        app,
        [
            "craft",
            "plan",
            "--base",
            "Attuned Wand",
            "--ilvl",
            "82",
            "--target",
            "MoreSpellDamageOnWeapon8",
            "--buy-exalted",
            "900",
            "--sims",
            "400",
            "--offline-prices",
            "--json",
        ],
    )
    assert plan_res.exit_code == 0, plan_res.stdout
    plan_data = json.loads(plan_res.stdout)
    assert plan_data["expected_cost_exalted"] > 0
    assert plan_data["p80_cost_exalted"] >= plan_data["p50_cost_exalted"]
    assert plan_data["trade_vs_craft"]["recommendation"] in ("buy", "craft", "tie")

    rem_res = runner.invoke(
        app,
        [
            "craft",
            "odds",
            "--base",
            "Attuned Wand",
            "--ilvl",
            "82",
            "--lever",
            "Exalted Orb",
            "--omen",
            "Omen of Homogenising Exaltation",
            "--offline-prices",
            "--json",
        ],
    )
    assert rem_res.exit_code == 1
    assert "Traceback" not in rem_res.stdout
    rem_err = json.loads(rem_res.stdout)
    assert rem_err["ok"] is False
    assert rem_err["error_type"] == "RemovedLeverError"
    assert "0.4" in rem_err["error"]

    prof_res = runner.invoke(
        app,
        [
            "craft",
            "profit",
            "--budget",
            "low",
            "--offline-prices",
            "--sims",
            "250",
            "--json",
        ],
    )
    assert prof_res.exit_code == 0, prof_res.stdout
    prof_data = json.loads(prof_res.stdout)
    assert prof_data["_payload_mode"] == "slim"
    assert prof_data["total_recipes_evaluated"] >= 2
    assert prof_data["profitable_count"] >= 1
    assert prof_data["evaluations"][0]["expected_roi_pct"] > 0.0

    prof_full_res = runner.invoke(
        app,
        [
            "craft",
            "profit",
            "--budget",
            "low",
            "--offline-prices",
            "--sims",
            "250",
            "--full",
            "--json",
        ],
    )
    assert prof_full_res.exit_code == 0, prof_full_res.stdout
    prof_full = json.loads(prof_full_res.stdout)
    assert prof_full["top_overall"][0]["expected_roi_pct"] > 0.0
    assert len(prof_full["top_overall"][0]["execution_steps"]) >= 3

    half_finished = (
        "Item Class: Body Armours\nRarity: Rare\nVortex Mantle\nHexer's Robe\n--------\n"
        "Item Level: 82\n--------\n"
        "+49 to Spirit\n108% increased Energy Shield\n+9 to maximum Life\n"
        "+45% to Cold Resistance\n"
    )
    prot_res = runner.invoke(
        app,
        [
            "craft",
            "odds",
            "--base",
            "Hexer's Robe",
            "--ilvl",
            "82",
            "--target",
            "IncreasedLife9",
            "--item-text",
            half_finished,
            "--protect-existing",
            "--offline-prices",
            "--json",
        ],
    )
    assert prot_res.exit_code == 0, prot_res.stdout
    prot_data = json.loads(prot_res.stdout)
    assert prot_data["protect_existing_targets"] is True
    assert len(prot_data["evaluations"]) >= 1


def test_cli_meta_and_arbitrage_commands_mocked(
    isolated_cli_env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del isolated_cli_env
    import httpx

    from poe2brain.http import GGGRateLimiter, Poe2HttpClient
    from poe2brain.knowledge import MetaService
    from poe2brain.trade import ArbitrageScanner, EconomyService, Trade2Client

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/build-index-state"):
            return httpx.Response(
                200,
                json={
                    "leagueBuilds": [
                        {
                            "leagueName": "Forbidden Rites",
                            "leagueUrl": "forbidden-rites",
                            "total": 1000,
                            "status": 0,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "count": 320, "trend": 1},
                                {"class": "Martial Artist", "count": 120, "trend": 1},
                                {"class": "Disciple of Varashta", "count": 90, "trend": 1},
                            ],
                        }
                    ]
                },
            )
        if "/api/ladders" in path:
            return httpx.Response(404, json={"error": "not found"})
        if path.endswith("/ReferenceCurrencies"):
            return httpx.Response(
                200,
                json=[
                    {"ApiId": "exalted", "Text": "Exalted Orb", "CurrentPrice": 1.0},
                    {"ApiId": "chaos", "Text": "Chaos Orb", "CurrentPrice": 36.0},
                    {"ApiId": "divine", "Text": "Divine Orb", "CurrentPrice": 450.0},
                ],
            )
        if path.endswith("/Items"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ItemId": 1,
                        "ApiId": "divine",
                        "Text": "Divine Orb",
                        "CategoryApiId": "currency",
                        "CurrentPrice": 450.0,
                    },
                    {
                        "ItemId": 2,
                        "ApiId": "chaos",
                        "Text": "Chaos Orb",
                        "CategoryApiId": "currency",
                        "CurrentPrice": 36.0,
                    },
                    {
                        "ItemId": 3,
                        "ApiId": "origin-spark",
                        "Text": "Origin Spark",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 1800.0,
                    },
                    {
                        "ItemId": 4,
                        "ApiId": "origin-cradle",
                        "Text": "Origin Cradle",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 2000.0,
                    },
                    {
                        "ItemId": 5,
                        "ApiId": "origin-core",
                        "Text": "Origin Core",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 4600.0,
                    },
                ],
            )
        if path.endswith("/economy/exchange/current/overview"):
            extype = request.url.params.get("type", "Currency")
            if extype == "Fragments":
                return httpx.Response(
                    200,
                    json={
                        "core": {
                            "primary": "divine",
                            "secondary": "chaos",
                            "rates": {"exalted": 450.0, "chaos": 12.5},
                            "items": [],
                        },
                        "items": [
                            {"id": "origin-spark", "name": "Origin Spark"},
                            {"id": "origin-cradle", "name": "Origin Cradle"},
                            {"id": "origin-core", "name": "Origin Core"},
                        ],
                        "lines": [
                            {
                                "id": "origin-spark",
                                "primaryValue": 4.0,
                                "volumePrimaryValue": 80.0,
                            },
                            {
                                "id": "origin-cradle",
                                "primaryValue": 4.4,
                                "volumePrimaryValue": 85.0,
                            },
                            {
                                "id": "origin-core",
                                "primaryValue": 10.2,
                                "volumePrimaryValue": 120.0,
                            },
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "core": {
                        "primary": "divine",
                        "secondary": "chaos",
                        "rates": {"exalted": 450.0, "chaos": 12.5},
                        "items": [],
                    },
                    "items": [],
                    "lines": [],
                },
            )
        return httpx.Response(200, json={"result": []})

    limiter = GGGRateLimiter(safety_buffer=0.0, sleep_sync=lambda _: None)
    http_client = Poe2HttpClient(rate_limiter=limiter, sync_transport=httpx.MockTransport(handler))
    econ = EconomyService(http_client=http_client, cache_dir=tmp_path / "http_mock")
    t2 = Trade2Client(http_client=http_client, economy=econ, cache_dir=tmp_path / "http_mock")
    meta_svc = MetaService(
        http_client=http_client,
        economy_service=econ,
        cache_dir=tmp_path / "http_mock",
    )
    arb_scanner = ArbitrageScanner(
        economy=econ,
        trade2=t2,
        db=common.get_knowledge_service().db,
    )
    monkeypatch.setattr(common, "_META_SVC", meta_svc)
    monkeypatch.setattr(common, "_ARBITRAGE_SCANNER", arb_scanner)

    runner = CliRunner()
    meta_res = runner.invoke(app, ["wiki", "meta", "--no-economy", "--json"])
    assert meta_res.exit_code == 0, meta_res.stdout
    meta_data = json.loads(meta_res.stdout)
    assert meta_data["ascendancy_rankings"][0]["ascendancy_name"] == "Gemling Legionnaire"
    assert len(meta_data["ascendancy_rankings"]) == 27

    meta_human = runner.invoke(app, ["wiki", "meta", "--no-economy"])
    assert meta_human.exit_code == 0, meta_human.stdout
    assert "Gemling Legionnaire" in meta_human.stdout

    arb_res = runner.invoke(
        app,
        ["econ", "arbitrage", "--no-live-books", "--min-volume-divine", "2.0", "--json"],
    )
    assert arb_res.exit_code == 0, arb_res.stdout
    arb_data = json.loads(arb_res.stdout)
    assert len(arb_data["opportunities"]) >= 1
    assert arb_data["opportunities"][0]["profit_ex_per_10k_gold"] > 0
    assert len(arb_data["trap_warnings"]) >= 3

    arb_human = runner.invoke(
        app,
        ["econ", "arbitrage", "--no-live-books", "--min-volume-divine", "2.0"],
    )
    assert arb_human.exit_code == 0, arb_human.stdout

    cap_res = runner.invoke(
        app,
        [
            "econ",
            "arbitrage",
            "--no-live-books",
            "--max-investment-divine",
            "10.0",
            "--max-gold",
            "15000",
            "--json",
        ],
    )
    assert cap_res.exit_code == 0, cap_res.stdout
    cap_data = json.loads(cap_res.stdout)
    assert cap_data["max_investment_divine"] == 10.0
    assert cap_data["max_gold_per_cycle"] == 15000

    ladder_res = runner.invoke(
        app,
        [
            "econ",
            "arbitrage",
            "--ladder-start-exalted",
            "4000",
            "--gold-budget",
            "80000",
            "--ladder-target-divine",
            "15",
            "--json",
        ],
    )
    assert ladder_res.exit_code == 0, ladder_res.stdout
    ladder_data = json.loads(ladder_res.stdout)
    assert ladder_data["starting_exalted"] == 4000.0
    assert ladder_data["final_bankroll_exalted"] > 4000.0
    assert len(ladder_data["rungs"]) >= 1
    assert (
        runner.invoke(
            app,
            [
                "econ",
                "arbitrage",
                "--ladder-start-exalted",
                "4000",
                "--gold-budget",
                "80000",
                "--ladder-target-divine",
                "15",
            ],
        ).exit_code
        == 0
    )


def test_cross_process_cli_pob_slot_persistence(isolated_cli_env: dict[str, str]) -> None:
    def _run_poe2(*args: str) -> dict[str, object]:
        proc = subprocess.run(
            [sys.executable, "-m", "poe2brain.cli", *args, "--json"],
            cwd=REPO_ROOT,
            env=isolated_cli_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return json.loads(proc.stdout)

    created = _run_poe2(
        "pob",
        "slots",
        "--create",
        "main",
        "--class",
        "Sorceress",
        "--ascendancy",
        "Stormweaver",
        "--level",
        "85",
        "--gems",
        "Spark 20/20  1\nArcane Tempo 1/0  1\nControlled Destruction 1/0  1",
        "--config",
        "buffOnslaught=true",
        "--config",
        "conditionEnemyShocked=true",
        "--config",
        "conditionShockEffect=60",
        "--config",
        "enemyIsBoss=None",
    )
    assert created["slot"] == "main"
    assert float(created["full_dps"]) > 100.0  # type: ignore[arg-type]

    exported = _run_poe2("pob", "export", "--slot", "main", "--format", "code")
    share_code = str(exported["exported"])
    assert share_code.startswith("eN")

    loaded_ref = _run_poe2("pob", "load", share_code, "--slot", "ref")
    assert loaded_ref["slot"] == "ref"
    assert float(loaded_ref["full_dps"]) == pytest.approx(float(created["full_dps"]), rel=1e-3)  # type: ignore[arg-type]

    audit = _run_poe2("pob", "audit", "--slot", "main")
    assert float(audit["dps_inflation_pct"]) > 50.0  # type: ignore[arg-type]
    assert len(audit["stripped_flags"]) >= 2  # type: ignore[arg-type]

    diff = _run_poe2(
        "pob",
        "eval-item",
        "--equip-slot",
        "Weapon 1",
        "--item-text",
        SAMPLE_RARE_WAND_CTRL_C,
        "--price-exalted",
        "25",
        "--slot",
        "main",
    )
    assert float(diff["full_dps_delta"]) > 0.0  # type: ignore[arg-type]
    assert float(diff["dps_per_exalted"]) > 0.0  # type: ignore[arg-type]

    _run_poe2(
        "pob",
        "equip",
        "--equip-slot",
        "Weapon 1",
        "--item-text",
        SAMPLE_RARE_WAND_CTRL_C,
        "--slot",
        "main",
    )
    compared = _run_poe2("pob", "compare", "--slot-a", "ref", "--slot-b", "main", "--dewater")
    assert compared["slot_a"] == "ref"
    assert compared["slot_b"] == "main"
    assert compared["dewatered"] is True
    assert float(compared["effective_dps_delta"]) > 0.0  # type: ignore[arg-type]
    assert int(compared["respec_estimate"]["gold_per_passive_point"]) > 0  # type: ignore[index]

    hc_audit = _run_poe2("pob", "hc-audit", "--slot", "main", "--top-nodes", "3")
    assert hc_audit["slot_name"] == "main"
    assert "physical" in hc_audit["max_hits"]  # type: ignore[operator]
    assert isinstance(hc_audit["rip_risks"], list)

    ws_rx = _run_poe2("wiki", "regex", "--slot", "main", "--max-chars", "50")
    assert ws_rx["slot"] == "main"
    assert "archmage_mom" in ws_rx["detected_archetypes"]  # type: ignore[operator]
    assert int(ws_rx["brick_regex"]["char_length"]) <= 50  # type: ignore[index]
    assert int(ws_rx["char_length"]) <= 50


def test_cli_ninja_and_filter_commands_and_structured_errors(
    isolated_cli_env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del isolated_cli_env
    import httpx

    from poe2brain.http import Poe2HttpClient
    from poe2brain.ninja import NinjaBuildsService

    def ninja_mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/build-index-state"):
            return httpx.Response(
                200,
                json={
                    "leagueBuilds": [
                        {
                            "leagueName": "Conquerors of Wraeclast",
                            "leagueUrl": "conquerorsofwraeclast",
                            "total": 124092,
                            "hardcore": False,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "percentage": 16.4, "trend": 1},
                                {"class": "Martial Artist", "percentage": 11.2, "trend": 1},
                            ],
                        },
                        {
                            "leagueName": "HC Conquerors of Wraeclast",
                            "leagueUrl": "conquerorsofwraeclasthc",
                            "total": 6396,
                            "hardcore": True,
                            "statistics": [],
                        },
                    ]
                },
            )
        if path.endswith("/snapshot-versions"):
            lg = request.url.params.get("league", "conquerorsofwraeclast")
            return httpx.Response(
                200,
                json=[
                    {
                        "url": lg,
                        "name": "Conquerors of Wraeclast",
                        "version": "cd" * 32,
                        "snapshotName": "conquerors-of-wraeclast",
                        "overviewType": 0,
                        "passiveTree": "PassiveTree-1.0",
                        "timeMachineLabels": ["day-3", "week-3"],
                    }
                ],
            )
        if path == "/poe2/pob/raw/overview/code":
            return httpx.Response(404, json={"title": "Not Found", "status": 404})
        raise AssertionError(f"Unexpected ninja mock URL: {request.url}")

    n_http = Poe2HttpClient(sync_transport=httpx.MockTransport(ninja_mock_handler))
    n_svc = NinjaBuildsService(
        http_client=n_http,
        corpus_path=Path(__file__).parent / "fixtures" / "sample_builds.json.gz",
        build_service=common.get_build_service(),
        cache_dir=tmp_path / "ninja_http_mock",
        min_uncached_char_interval_seconds=0.0,
    )
    monkeypatch.setattr(common, "_NINJA_SVC", n_svc)

    runner = CliRunner()

    snap_res = runner.invoke(app, ["ninja", "snapshots", "--json"])
    assert snap_res.exit_code == 0, snap_res.stdout
    snap_data = json.loads(snap_res.stdout)
    assert snap_data["primary"]["total_characters"] == 124092
    assert set(snap_data["modes"]) == {"sc_trade", "hc_trade", "ssf", "hc_ssf"}
    assert "week-3" in snap_data["primary"]["time_machine_labels"]
    assert runner.invoke(app, ["ninja", "snapshots"]).exit_code == 0

    srch_res = runner.invoke(
        app,
        [
            "ninja",
            "search",
            "--league",
            "Forbidden Rites",
            "--ascendancy",
            "Gemling Legionnaire",
            "--limit",
            "5",
            "--json",
        ],
    )
    assert srch_res.exit_code == 0, srch_res.stdout
    srch_data = json.loads(srch_res.stdout)
    assert srch_data["matched_builds"] >= 5
    assert len(srch_data["builds"]) == 5
    assert srch_data["dps_distribution"]["max"] >= srch_data["dps_distribution"]["median"] > 0
    assert (
        runner.invoke(
            app, ["ninja", "search", "--ascendancy", "Gemling Legionnaire", "--limit", "3"]
        ).exit_code
        == 0
    )

    ssf_res = runner.invoke(
        app,
        [
            "ninja",
            "search",
            "--league",
            "Forbidden Rites",
            "--unique",
            "Svalinn",
            "--exclude-unique",
            "Temporalis,Mageblood",
            "--max-uniques",
            "5",
            "--ssf-viable",
            "--sort",
            "ehp",  # The only low-unique Svalinn row has no damage group.
            "--limit",
            "5",
            "--json",
        ],
    )
    assert ssf_res.exit_code == 0, ssf_res.stdout
    ssf_data = json.loads(ssf_res.stdout)
    assert ssf_data["matched_builds"] >= 1
    for row in ssf_data["builds"]:
        assert "Temporalis" not in row["unique_items"]
        assert "Mageblood" not in row["unique_items"]
        assert len(row["unique_items"]) <= 5

    tl_res = runner.invoke(
        app,
        [
            "ninja",
            "character",
            "nobody-0000",
            "--name",
            "GhostChar999",
            "--probe-timeline",
            "--json",
        ],
    )
    assert tl_res.exit_code == 0, tl_res.stdout
    tl_data = json.loads(tl_res.stdout)
    assert tl_data["account"] == "nobody-0000"
    assert len(tl_data["probed_points"]) >= 2
    assert (
        runner.invoke(
            app,
            ["ninja", "character", "nobody-0000", "--name", "GhostChar999", "--probe-timeline"],
        ).exit_code
        == 0
    )

    trap_srch = runner.invoke(app, ["ninja", "search", "--ascendancy", "Necromancer", "--json"])
    assert trap_srch.exit_code == 1
    trap_err = json.loads(trap_srch.stdout)
    assert trap_err["ok"] is False
    assert trap_err["error_type"] == "LookupError"

    miss_char = runner.invoke(
        app,
        ["ninja", "character", "nobody-0000", "--name", "GhostChar999", "--json"],
    )
    assert miss_char.exit_code == 1
    miss_err = json.loads(miss_char.stdout)
    assert miss_err["ok"] is False
    assert miss_err["error_type"] == "LookupError"

    prot_char = runner.invoke(
        app,
        ["ninja", "character", "https://poe.ninja/api/protected/poe2/builds/xyz/search", "--json"],
    )
    assert prot_char.exit_code == 1
    prot_err = json.loads(prot_char.stdout)
    assert prot_err["ok"] is False
    assert prot_err["error_type"] == "ValueError"
    assert "protected" in prot_err["error"].lower()

    presets_res = runner.invoke(app, ["filter", "presets", "--json"])
    assert presets_res.exit_code == 0, presets_res.stdout
    presets_data = json.loads(presets_res.stdout)
    assert presets_data["theme_count"] == 8
    assert presets_data["strictness_count"] == 7
    assert presets_data["sound_style_count"] == 6
    assert runner.invoke(app, ["filter", "presets"]).exit_code == 0

    out_dir = tmp_path / "filter_out"
    filter_file = out_dir / "cyber_strict.filter"
    preview_file = out_dir / "cyber_preview.html"
    install_target = tmp_path / "mock_poe2_install"

    gen_res = runner.invoke(
        app,
        [
            "filter",
            "generate",
            "--strictness",
            "strict",
            "--look",
            "cyberpunk neon magenta and cyan on deep obsidian, huge divine labels",
            "--sound-style",
            "cyber_synth",
            "--musical-key",
            "F#",
            "--scale",
            "phrygian",
            "--out",
            str(filter_file),
            "--sound-dir",
            str(out_dir),
            "--preview-html",
            str(preview_file),
            "--install",
            "--install-dir",
            str(install_target),
            "--offline",
            "--json",
        ],
    )
    assert gen_res.exit_code == 0, gen_res.stdout
    gen_data = json.loads(gen_res.stdout)
    assert gen_data["validation"]["valid"] is True
    assert gen_data["validation"]["error_count"] == 0
    assert gen_data["validation"]["warning_count"] == 0
    assert filter_file.is_file()
    assert preview_file.is_file()
    preview_txt = preview_file.read_text(encoding="utf-8")
    assert "data:audio/" in preview_txt
    assert "Agent-composed theme from &#x27;cyberpunk_neon&#x27;" in preview_txt
    assert (install_target / "cyber_strict.filter").is_file()
    assert (install_target / "poe2brain_cyber_synth" / "s_plus.wav").is_file()

    stale_ns = tmp_path / "stale_neversink.filter"
    stale_ns.write_text(
        "\n".join(
            [
                "# [[0100]] OVERRIDE AREA 1",
                "Show # $type->currency $tier->s",
                '\tBaseType == "Divine Orb" "Fist of Kalguur" "Fragments of the Past"',
                "\tSetFontSize 45",
                "\tSetTextColor 255 0 0 255",
                "\tSetBorderColor 255 0 0 255",
                "\tSetBackgroundColor 255 255 255 255",
                "Show # $type->rare $tier->t1",
                '\tClass == "Wands"',
                "\tRarity Rare",
                '\tHasExplicitMod >= 2 "Merciless"',
                "\tSetFontSize 38",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    healed_out = out_dir / "healed_ns.filter"
    restyle_res = runner.invoke(
        app,
        [
            "filter",
            "restyle",
            str(stale_ns),
            "--no-base-only",
            "--theme",
            "darkmode_obsidian",
            "--sound-style",
            "zen_minimal",
            "--out",
            str(healed_out),
            "--sound-dir",
            str(out_dir),
            "--offline",
            "--json",
        ],
    )
    assert restyle_res.exit_code == 0, restyle_res.stdout
    restyle_data = json.loads(restyle_res.stdout)
    assert restyle_data["validation"]["valid"] is True
    assert restyle_data["validation"]["error_count"] == 0
    assert "Fist of Kalguur" in restyle_data["healed_basetypes"]
    assert "Fragments of the Past" in restyle_data["healed_basetypes"]
    assert restyle_data["injected_override_blocks"] >= 1

    overwrite_denied = runner.invoke(
        app,
        ["filter", "restyle", str(healed_out), "--out", str(healed_out), "--json"],
    )
    assert overwrite_denied.exit_code == 1
    assert "overwrite" in json.loads(overwrite_denied.stdout)["error"].lower()

    overwrite_ok = runner.invoke(
        app,
        [
            "filter",
            "restyle",
            str(healed_out),
            "--out",
            str(healed_out),
            "--overwrite",
            "--json",
        ],
    )
    assert overwrite_ok.exit_code == 0, overwrite_ok.stdout

    from poe2brain.filters import NeverSinkAdapter

    ns_http = Poe2HttpClient(
        sync_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text=stale_ns.read_text(encoding="utf-8"))
        )
    )
    monkeypatch.setattr(
        common,
        "_NEVERSINK_ADAPTER",
        NeverSinkAdapter(generator=common.get_filter_generator(), http_client=ns_http),
    )
    restyle_remote = runner.invoke(
        app,
        [
            "filter",
            "restyle",
            "strict",
            "--look",
            "cyberpunk neon magenta and cyan on deep obsidian, huge divine labels",
            "--offline",
            "--json",
        ],
    )
    assert restyle_remote.exit_code == 0, restyle_remote.stdout
    restyle_remote_data = json.loads(restyle_remote.stdout)
    assert restyle_remote_data["strictness"] == "strict"
    assert restyle_remote_data["validation"]["valid"] is True
    assert restyle_remote_data["validation"]["error_count"] == 0
    assert "Fist of Kalguur" in restyle_remote_data["healed_basetypes"]

    val_ok = runner.invoke(app, ["filter", "validate", str(healed_out), "--json"])
    assert val_ok.exit_code == 0
    assert json.loads(val_ok.stdout)["valid"] is True

    val_bad = runner.invoke(
        app,
        [
            "filter",
            "validate",
            'Show\n\tClass == "Body Armour"\n\tSetFontSize 50',
            "--json",
        ],
    )
    assert val_bad.exit_code == 0
    bad_report = json.loads(val_bad.stdout)
    assert bad_report["valid"] is False
    assert bad_report["error_count"] >= 2

    broken_poe1_filter = (
        'Show\n\tClass == "Body Armour"\n\tBaseType "Expert Hexer\'s Robe" "Orb of Alteration"\n'
        '\tHasExplicitMod >= 2 "Merciless"\n\tSetFontSize 55\n\tContinue\n'
        "\tSetTextColor 255 255 255 255\n"
        'Show\n\tMapTier >= 15\n\tClass "Map"\n\tSetFontSize 40\n'
        'Show\n\tSocketGroup "RGB"\n\tLinkedSockets >= 5\n\tSetFontSize 42\n'
    )
    doctor_out = out_dir / "doctored.filter"
    heal_res = runner.invoke(
        app,
        ["filter", "heal", broken_poe1_filter, "--out", str(doctor_out), "--json"],
    )
    assert heal_res.exit_code == 0, heal_res.stdout
    heal_data = json.loads(heal_res.stdout)
    assert heal_data["valid"] is True
    assert heal_data["validation"]["error_count"] == 0
    assert heal_data["original_error_count"] >= 4
    assert heal_data["pruned_blocks"] >= 1
    assert doctor_out.is_file()
    assert runner.invoke(app, ["filter", "heal", broken_poe1_filter]).exit_code == 0

    cvd_warm_res = runner.invoke(
        app,
        [
            "filter",
            "generate",
            "--strictness",
            "strict",
            "--cvd-safe",
            "deuteranopia",
            "--warm-night",
            "--callout",
            "s_plus=Divine drop!",
            "--sound-dir",
            str(out_dir / "warm_snd"),
            "--offline",
            "--json",
        ],
    )
    assert cvd_warm_res.exit_code == 0, cvd_warm_res.stdout
    cvd_warm_data = json.loads(cvd_warm_res.stdout)
    assert cvd_warm_data["validation"]["valid"] is True
    assert cvd_warm_data["validation"]["error_count"] == 0
    assert cvd_warm_data["cvd_audit"]["cvd_safe"] is True
    assert cvd_warm_data["sound_pack"]["params"]["warm_night_mode"] is True
    assert cvd_warm_data["sound_pack"]["clips"]["s_plus"]["hf_energy_ratio_above_2500hz"] < 0.015


def test_cross_process_ninja_character_to_pob_and_filter_generate(
    isolated_cli_env: dict[str, str],
    tmp_path: Path,
) -> None:
    from poe2brain.http import get_cached_json
    from poe2brain.ninja.service import (
        DEFAULT_BUILD_INDEX_TTL_SECONDS,
        DEFAULT_CHAR_POB_TTL_SECONDS,
        DEFAULT_SNAPSHOT_TTL_SECONDS,
        POENINJA_BUILD_INDEX_URL,
        POENINJA_CHAR_POB_RAW_URL,
        POENINJA_SNAPSHOT_VERSIONS_URL,
        NinjaBuildsService,
    )

    sample_fixture = Path(__file__).resolve().parent / "fixtures" / "sample_builds.json.gz"
    corpus_svc = NinjaBuildsService(corpus_path=sample_fixture)
    _, corpus_rows = corpus_svc._ensure_corpus_loaded()
    sample = next(r for r in corpus_rows if r.get("ascendancy_name") == "Martial Artist")
    acct = str(sample["account"])
    char_name = str(sample["character"])
    pob_code = str(sample["pob_code"])

    # When running offline, pre-warm HTTP disk cache inside isolated POE2BRAIN_CACHE_DIR
    if os.environ.get("POE2_LIVE_TESTS") != "1":
        cache_root = Path(isolated_cli_env["POE2BRAIN_CACHE_DIR"]) / "http"
        get_cached_json(
            POENINJA_BUILD_INDEX_URL,
            ttl_seconds=DEFAULT_BUILD_INDEX_TTL_SECONDS,
            fetcher=lambda: {
                "leagueBuilds": [
                    {
                        "leagueName": "Conquerors of Wraeclast",
                        "leagueUrl": "conquerorsofwraeclast",
                        "total": 124092,
                        "hardcore": False,
                        "statistics": [],
                    }
                ]
            },
            cache_dir=cache_root,
            force_refresh=True,
        )
        for slug in (
            "conquerorsofwraeclast",
            "conquerorsofwraeclasthc",
            "conquerorsofwraeclastssf",
            "conquerorsofwraeclasthcssf",
        ):
            get_cached_json(
                POENINJA_SNAPSHOT_VERSIONS_URL,
                params={"league": slug},
                ttl_seconds=DEFAULT_SNAPSHOT_TTL_SECONDS,
                fetcher=lambda s=slug: [
                    {
                        "url": s,
                        "name": "Conquerors of Wraeclast",
                        "version": "ef" * 32,
                        "snapshotName": "conquerors-of-wraeclast",
                        "overviewType": 0,
                        "passiveTree": "PassiveTree-1.0",
                        "timeMachineLabels": ["week-3"],
                    }
                ],
                cache_dir=cache_root,
                force_refresh=True,
            )
        get_cached_json(
            POENINJA_CHAR_POB_RAW_URL,
            params={
                "overview": "conquerors-of-wraeclast",
                "type": "exp",
                "account": acct,
                "name": char_name,
            },
            ttl_seconds=DEFAULT_CHAR_POB_TTL_SECONDS,
            fetcher=lambda: {"code": pob_code},
            cache_dir=cache_root,
            force_refresh=True,
        )

    def _run_poe2(*args: str) -> dict[str, object]:
        proc = subprocess.run(
            [sys.executable, "-m", "poe2brain.cli", *args, "--json"],
            cwd=REPO_ROOT,
            env=isolated_cli_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return json.loads(proc.stdout)

    imported = _run_poe2(
        "ninja",
        "character",
        acct,
        "--name",
        char_name,
        "--load-pob",
        "--slot",
        "ninja_main",
    )
    assert imported["loaded_into_pob"] is True
    assert imported["pob_slot"] == "ninja_main"
    assert Path(str(imported["snapshot_path"])).is_file()

    out_filter = tmp_path / "ninja_bundle" / "martial_artist.filter"
    out_html = tmp_path / "ninja_bundle" / "martial_artist.html"
    compiled = _run_poe2(
        "filter",
        "generate",
        "--strictness",
        "strict",
        "--theme",
        "forbidden_abyss",
        "--sound-style",
        "celestial_chime",
        "--slot",
        "ninja_main",
        "--out",
        str(out_filter),
        "--preview-html",
        str(out_html),
        "--offline",
    )
    assert compiled["build_context"] is not None
    assert compiled["build_context"]["ascendancy_name"] == "Martial Artist"  # type: ignore[index]
    assert compiled["validation"]["valid"] is True  # type: ignore[index]
    assert compiled["validation"]["error_count"] == 0  # type: ignore[index]
    assert out_filter.is_file()
    assert out_html.is_file()

    validated = _run_poe2("filter", "validate", str(out_filter))
    assert validated["valid"] is True
    assert validated["error_count"] == 0


async def test_mcp_server_stdio_roundtrip(isolated_cli_env: dict[str, str], tmp_path: Path) -> None:
    params = StdioServerParameters(
        command="poe2brain-mcp",
        args=["--profile", "full"],
        cwd=str(REPO_ROOT),
        env=isolated_cli_env,
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_resp = await session.list_tools()
            names = {t.name for t in tools_resp.tools}
            assert len(names) == 65
            assert {
                "poe2_status",
                "poe2_farming_strategy",
                "poe2_inspect_ascendancy",
                "poe2_meta_ladder",
                "poe2_regex",
                "poe2_trade_link",
                "poe2_tablet_plan",
                "poe2_relic_plan",
                "poe2_scan_sleepers",
                "poe2_pob_compare",
                "poe2_pob_hc_audit",
                "poe2_pob_calc_breakdown",
                "poe2_pob_supports",
                "poe2_pob_radius_jewels",
                "poe2_pob_what_if",
                "poe2_pob_fix_gaps",
                "poe2_pob_spirit",
                "poe2_pob_tree",
                "poe2_pob_ablate",
                "poe2_pob_undo",
                "poe2_pob_redo",
                "poe2_craft_semi_plan",
                "poe2_craft_next",
                "poe2_craft_sweetspot",
                "poe2_craft_omens",
                "poe2_triage_dump",
                "poe2_plan_upgrades",
                "poe2_scan_craft_profit",
                "poe2_scan_arbitrage",
                "poe2_craft_plan",
                "poe2_ninja_snapshots",
                "poe2_ninja_search",
                "poe2_ninja_character",
                "poe2_filter_presets",
                "poe2_filter_generate",
                "poe2_filter_restyle",
                "poe2_filter_validate",
                "poe2_filter_heal",
            }.issubset(names)

            from poe2brain.config import POE2_PATCH

            st_res = await session.call_tool("poe2_status", {})
            st_json = json.loads(st_res.content[0].text)  # type: ignore[union-attr]
            assert st_json["patch"] == POE2_PATCH
            assert st_json["gamedata_db_ready"] is True
            assert st_json["pob2_runtime_ready"] is True

            asc_res = await session.call_tool(
                "poe2_inspect_ascendancy", {"name_or_class": "Gemling Legionnaire"}
            )
            asc_json = json.loads(asc_res.content[0].text)  # type: ignore[union-attr]
            assert asc_json["primary"]["name"] == "Gemling Legionnaire"

            trap_res = await session.call_tool(
                "poe2_inspect_ascendancy", {"name_or_class": "Necromancer"}
            )
            trap_json = json.loads(trap_res.content[0].text)  # type: ignore[union-attr]
            assert trap_json["ok"] is False
            assert trap_json["error_type"] == "LookupError"

            prof_res = await session.call_tool(
                "poe2_scan_craft_profit",
                {"budget": "low", "offline_prices": True, "sims": 200},
            )
            prof_json = json.loads(prof_res.content[0].text)  # type: ignore[union-attr]
            assert prof_json["profitable_count"] >= 1

            fp_res = await session.call_tool("poe2_filter_presets", {})
            fp_json = json.loads(fp_res.content[0].text)  # type: ignore[union-attr]
            assert fp_json["theme_count"] == 8
            assert fp_json["strictness_count"] == 7
            assert fp_json["sound_style_count"] == 6

            mcp_filter_path = tmp_path / "mcp_studio" / "synth.filter"
            mcp_html_path = tmp_path / "mcp_studio" / "synth.html"
            fg_res = await session.call_tool(
                "poe2_filter_generate",
                {
                    "strictness": "strict",
                    "look": "synthwave neon pink and cyan on obsidian, huge divine labels",
                    "sound_style": "arcade_retro",
                    "out_path": str(mcp_filter_path),
                    "preview_html": str(mcp_html_path),
                    "offline": True,
                },
            )
            fg_json = json.loads(fg_res.content[0].text)  # type: ignore[union-attr]
            assert fg_json["validation"]["valid"] is True
            assert fg_json["validation"]["error_count"] == 0
            assert fg_json["validation"]["warning_count"] == 0
            assert mcp_filter_path.is_file()
            assert mcp_html_path.is_file()
            assert "cyberpunk_neon" in mcp_html_path.read_text(encoding="utf-8")

            fv_res = await session.call_tool(
                "poe2_filter_validate",
                {"filter_file_or_text": str(mcp_filter_path)},
            )
            fv_json = json.loads(fv_res.content[0].text)  # type: ignore[union-attr]
            assert fv_json["valid"] is True
            assert fv_json["error_count"] == 0

            wr_res = await session.call_tool(
                "poe2_regex",
                {
                    "domain": "item",
                    "item_class": ["Boots"],
                    "must_match": ["movement speed >= 30", "t1-t2 chaos resistance"],
                    "any_match": ["maximum life >= 80", "energy shield"],
                },
            )
            wr_json = json.loads(wr_res.content[0].text)  # type: ignore[union-attr]
            assert wr_json["domain"] == "item"
            assert wr_json["within_client_limit"] is True
            assert wr_json["char_length"] <= 250
            assert "hazards" not in wr_json

            wh_res = await session.call_tool(
                "poe2_regex",
                {
                    "domain": "waystone",
                    "archetypes": ["ci", "archmage_mom"],
                    "max_chars": 50,
                },
            )
            wh_json = json.loads(wh_res.content[0].text)  # type: ignore[union-attr]
            assert wh_json["brick_regex"]["char_length"] <= 50
            assert wh_json["char_length"] <= 50

            tl_res = await session.call_tool(
                "poe2_trade_link",
                {
                    "preset": "triple_flat_ring",
                    "max_price": "5d",
                    "live": False,
                },
            )
            tl_json = json.loads(tl_res.content[0].text)  # type: ignore[union-attr]
            assert tl_json["preset"] == "triple_flat_ring"
            assert tl_json["category"] == "accessory.ring"
            assert "?q=" in tl_json["trade_url"]

            td_res = await session.call_tool(
                "poe2_triage_dump",
                {
                    "items": (
                        f"{SAMPLE_RARE_WAND_CTRL_C.strip()}\n\n"
                        "Item Class: Socketable\nRarity: Currency\nSoul Core of Azcapa\n"
                        "--------\nStack Size: 2/10"
                    ),
                    "live_trade": False,
                },
            )
            td_json = json.loads(td_res.content[0].text)  # type: ignore[union-attr]
            assert td_json["total_items"] == 2
            assert td_json["entries"][1]["stack_size"] == 2

            fh_res = await session.call_tool(
                "poe2_filter_heal",
                {
                    "filter_file_or_text": (
                        'Show\n\tClass == "Body Armour"\n'
                        '\tBaseType "Expert Hexer\'s Robe" "Orb of Alteration"\n'
                        "\tMapTier >= 15\n\tSetFontSize 50"
                    )
                },
            )
            fh_json = json.loads(fh_res.content[0].text)  # type: ignore[union-attr]
            assert fh_json["valid"] is True
            assert fh_json["validation"]["error_count"] == 0

            from poe2brain.ninja import NinjaBuildsService

            sample_fixture = (
                Path(__file__).resolve().parent / "fixtures" / "sample_builds.json.gz"
            )
            _, c_rows = NinjaBuildsService(corpus_path=sample_fixture)._ensure_corpus_loaded()
            monk_row = next(r for r in c_rows if r.get("ascendancy_name") == "Martial Artist")
            lich_row = next(r for r in c_rows if r.get("ascendancy_name") == "Lich")

            await session.call_tool(
                "poe2_pob_load", {"source": monk_row["pob_code"], "slot": "mcp_p1"}
            )
            await session.call_tool(
                "poe2_pob_load", {"source": lich_row["pob_code"], "slot": "mcp_p2"}
            )

            exported = await session.call_tool("poe2_pob_export", {"slot": "mcp_p1"})
            code = json.loads(exported.content[0].text)["exported"]
            imported = await session.call_tool("poe2_pob_load", {"source": code, "slot": "复核"})
            assert json.loads(imported.content[0].text)["ascendancy_name"] == "Martial Artist"

            rejected = await session.call_tool(
                "poe2_pob_load", {"source": "<PathOfBuilding/>", "slot": "复核"}
            )
            assert "Path of Exile 2" in json.loads(rejected.content[0].text)["error"]
            unchanged = await session.call_tool("poe2_pob_stats", {"slot": "复核"})
            assert json.loads(unchanged.content[0].text)["ascendancy_name"] == "Martial Artist"

            # A separate CLI process can replace the snapshot while this MCP session stays open.
            child_env = isolated_cli_env.copy()
            child_env.pop(POB_SOCKET_ENV_VAR, None)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "poe2brain.cli",
                    "pob",
                    "load",
                    str(REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot.xml"),
                    "--slot",
                    "复核",
                    "--json",
                ],
                cwd=REPO_ROOT,
                env=child_env,
                capture_output=True,
                check=True,
            )
            refreshed = await session.call_tool("poe2_pob_stats", {"slot": "复核"})
            assert json.loads(refreshed.content[0].text)["ascendancy_name"] == "Amazon"

            cmp_res = await session.call_tool(
                "poe2_pob_compare",
                {"slot_a": "mcp_p1", "slot_b": "mcp_p2", "dewater": False},
            )
            cmp_json = json.loads(cmp_res.content[0].text)  # type: ignore[union-attr]
            assert cmp_json["slot_a"] == "mcp_p1"
            assert cmp_json["slot_b"] == "mcp_p2"
            assert "respec_estimate" in cmp_json

            hca_res = await session.call_tool(
                "poe2_pob_hc_audit",
                {"slot": "mcp_p2", "top_nodes": 3},
            )
            hca_json = json.loads(hca_res.content[0].text)  # type: ignore[union-attr]
            assert hca_json["slot_name"] == "mcp_p2"
            assert hca_json["max_hits"]["physical"] > 0

            coop_res = await session.call_tool(
                "poe2_filter_generate",
                {
                    "strictness": "very_strict",
                    "cvd_safe": "deuteranopia",
                    "warm_night_mode": True,
                    "custom_callouts": {"s_plus": "Split this Divine!"},
                    "slots": ["mcp_p1", "mcp_p2"],
                    "sound_dir": str(tmp_path / "mcp_coop_snd"),
                    "offline": True,
                },
            )
            coop_json = json.loads(coop_res.content[0].text)  # type: ignore[union-attr]
            assert coop_json["validation"]["valid"] is True
            assert coop_json["validation"]["error_count"] == 0
            assert len(coop_json["build_context"]["party_members"]) == 2
            assert coop_json["cvd_audit"]["cvd_safe"] is True
            assert coop_json["sound_pack"]["params"]["warm_night_mode"] is True

            if os.environ.get("POE2_LIVE_TESTS") == "1":
                meta_res = await session.call_tool(
                    "poe2_meta_ladder", {"league": "Forbidden Rites"}
                )
                meta_json = json.loads(meta_res.content[0].text)  # type: ignore[union-attr]
                assert len(meta_json["ascendancy_rankings"]) == 23

                arb_res = await session.call_tool(
                    "poe2_scan_arbitrage",
                    {"league": "Forbidden Rites", "live_books": False},
                )
                arb_json = json.loads(arb_res.content[0].text)  # type: ignore[union-attr]
                assert len(arb_json["opportunities"]) >= 1

                lad_res = await session.call_tool(
                    "poe2_scan_arbitrage",
                    {
                        "league": "Forbidden Rites",
                        "starting_exalted": 250.0,
                        "gold_budget": 80000,
                        "target_divine": 50.0,
                    },
                )
                lad_json = json.loads(lad_res.content[0].text)  # type: ignore[union-attr]
                assert lad_json["final_bankroll_divine"] >= 1.0
                assert len(lad_json["rungs"]) >= 1

                ns_res = await session.call_tool(
                    "poe2_ninja_search",
                    {
                        "ascendancy": "Martial Artist",
                        "ssf_viable_first": True,
                        "exclude_uniques": ["Temporalis"],
                        "limit": 3,
                    },
                )
                ns_json = json.loads(ns_res.content[0].text)  # type: ignore[union-attr]
                assert ns_json["matched_builds"] >= 1
                top_char = ns_json["builds"][0]

                tl_mcp_res = await session.call_tool(
                    "poe2_ninja_character",
                    {
                        "account_or_url": top_char["account"],
                        "character": top_char["character"],
                        "probe_timeline": True,
                    },
                )
                tl_mcp_json = json.loads(tl_mcp_res.content[0].text)  # type: ignore[union-attr]
                assert len(tl_mcp_json["probed_points"]) >= 2

                nc_res = await session.call_tool(
                    "poe2_ninja_character",
                    {
                        "account_or_url": top_char["account"],
                        "character": top_char["character"],
                        "load_into_pob": True,
                        "slot": "mcp_live_ninja",
                    },
                )
                nc_json = json.loads(nc_res.content[0].text)  # type: ignore[union-attr]
                assert nc_json["loaded_into_pob"] is True
                assert nc_json["pob_stats"]["level"] >= 90

                fr_res = await session.call_tool(
                    "poe2_filter_restyle",
                    {
                        "source": "semi_strict",
                        "look": "cyberpunk neon magenta and cyan on deep obsidian",
                        "offline": True,
                    },
                )
                fr_json = json.loads(fr_res.content[0].text)  # type: ignore[union-attr]
                assert fr_json["validation"]["valid"] is True
                assert fr_json["validation"]["error_count"] == 0
                assert "Fist of Kalguur" in fr_json["healed_basetypes"]

            err_res = await session.call_tool(
                "poe2_craft_odds",
                {
                    "base": "Attuned Wand",
                    "ilvl": 82,
                    "lever": "Omen of Homogenising Exaltation",
                },
            )
            err_json = json.loads(err_res.content[0].text)  # type: ignore[union-attr]
            assert err_json["ok"] is False
            assert err_json["error_type"] == "RemovedLeverError"


def test_direct_cli_pob_exits_without_orphan_luajit(tmp_path: Path) -> None:
    real_pob2 = get_pob2_paths().root_dir
    assert real_pob2.is_dir(), "Expected ~/.cache/poe2brain/pob2 to be bootstrapped"
    cache_dir = tmp_path / "direct_cli_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["POE2BRAIN_CACHE_DIR"] = str(cache_dir)
    env["POE2BRAIN_POB2_DIR"] = str(real_pob2)
    env.pop(POB_SOCKET_ENV_VAR, None)

    if os.name != "nt":
        runtime = cache_dir / "pob2"
        runtime.mkdir()
        for name in ("bin", "PathOfBuilding-PoE2"):
            (runtime / name).symlink_to(real_pob2 / name, target_is_directory=True)
        env["POE2BRAIN_POB2_DIR"] = str(runtime)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "poe2brain.cli",
            "pob",
            "slots",
            "--create",
            "orphan_check",
            "--class",
            "Sorceress",
            "--ascendancy",
            "Stormweaver",
            "--level",
            "85",
            "--json",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["slot"] == "orphan_check"

    if os.name != "nt":
        probe = subprocess.run(
            ["pgrep", "-f", re.escape(str(runtime / "bin" / "luajit"))],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert probe.returncode == 1, probe.stdout or probe.stderr


def test_pob_audit_skill_group_and_cn_auto_lang_e2e(
    isolated_cli_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del isolated_cli_env
    from poe2brain.config import GameRealm

    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    svc = common.get_build_service()
    svc.create_character("Sorceress", "Stormweaver", level=85, slot="sg_test")
    svc.set_gem_links(["Spark 20/20"], set_main=True, slot="sg_test")
    svc.set_gem_links(["Arc 20/20"], set_main=False, slot="sg_test")
    common.save_pob_slot_snapshot(svc, "sg_test")

    knowledge_tools.poe2_init(GameRealm.INTERNATIONAL)
    audit_arc = core_tools.poe2_pob_audit(slot="sg_test", skill_group=2)
    assert audit_arc["sustainable_pinnacle_stats"]["calculated_skill_group"] == 2
    assert audit_arc["sustainable_pinnacle_stats"]["main_skill"] == "Arc"
    assert all(
        n["code"] not in ("game_realm_unset", "patch_outdated")
        for n in (audit_arc.get("_runtime_notices") or ())
    )

    still_spark = pob_tools.poe2_pob_stats(slot="sg_test")
    assert still_spark["main_skill"] == "Spark"
    assert "names_zh" not in still_spark

    runner = CliRunner()
    cli_arc = runner.invoke(
        app, ["pob", "audit", "--slot", "sg_test", "--skill-group", "2", "--json"]
    )
    assert cli_arc.exit_code == 0, cli_arc.output
    cli_arc_json = json.loads(cli_arc.stdout)
    assert cli_arc_json["sustainable_pinnacle_stats"]["calculated_skill_group"] == 2
    assert cli_arc_json["sustainable_pinnacle_stats"]["main_skill"] == "Arc"

    knowledge_tools.poe2_init(GameRealm.CN)
    svc = common.get_build_service()
    svc.create_character("Sorceress", "Stormweaver", level=85, slot="cn_lang")
    svc.set_gem_links(["Spark 20/20"], set_main=True, slot="cn_lang")
    common.save_pob_slot_snapshot(svc, "cn_lang")

    cn_stats = pob_tools.poe2_pob_stats(slot="cn_lang")
    assert cn_stats["names_zh"]["skill"]["Spark"] == "电球"
    assert cn_stats["names_zh"]["ascendancy"]["Stormweaver"] == "风暴编织者"
    assert all(
        n["code"] not in ("game_realm_unset", "patch_outdated")
        for n in (cn_stats.get("_runtime_notices") or ())
    )


def test_cli_translate_entity_and_srt(tmp_path: Path) -> None:
    import json

    from typer.testing import CliRunner

    from poe2brain.cli import app

    runner = CliRunner()
    res = runner.invoke(app, ["translate", "鹰隼雕像", "--to", "en,zh-TW", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["mode"] == "entity"
    assert data["translations"]["en"] == "Hawk Idol"
    assert data["translations"]["zh-TW"]

    srt = tmp_path / "sample.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n流放之路2用神圣石买鹰隼雕像\n",
        encoding="utf-8",
    )
    out_srt = tmp_path / "out.srt"
    res2 = runner.invoke(
        app,
        [
            "translate",
            "--file",
            str(srt),
            "--from",
            "zh-CN",
            "--to",
            "zh-TW",
            "--output",
            str(out_srt),
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output
    written = out_srt.read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:03,000" in written
    assert "流亡黯道" in written or "神聖石" in written


def test_fast_eval_item_canonical_slots(isolated_cli_env: dict[str, str]) -> None:
    svc = common.get_build_service()
    svc.create_character("Ranger", level=80, slot="gear")
    common.save_pob_slot_snapshot(svc, "gear")
    # Windows uses the Typer CLI because the daemon fast path requires AF_UNIX.
    python_flags = [] if os.name == "nt" else ["-S"]
    for equip_slot, base in (("Charm 6", "Stone Charm"), ("Weapon 1 Set 3", "Shortbow")):
        item = f"Rarity: NORMAL\n{base}"
        args = [
            "pob",
            "eval-item",
            "--slot",
            "gear",
            "--equip-slot",
            equip_slot,
            "--item-text",
            item,
            "--json",
        ]
        proc = subprocess.run(
            [sys.executable, *python_flags, "-m", "poe2brain.cli", *args],
            env={**isolated_cli_env, "PYTHONPATH": str(REPO_ROOT / "src")},
            capture_output=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        fast = json.loads(proc.stdout)
        assert fast["equipment_slot"] == equip_slot
        mcp = pob_tools.poe2_pob_eval_item(equip_slot=equip_slot, item_text=item, slot="gear")
        assert fast["item_fit"] == mcp["item_fit"]


def test_fast_craft_odds_blocking_matches_cli_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    args = [
        "craft",
        "odds",
        "--base",
        "Prismatic Ring",
        "--target",
        "T1 maximum Life",
        "--block",
        "Fire Resistance",
        "--offline-prices",
        "--json",
    ]
    proc = subprocess.run(
        [sys.executable, "-S", "-m", "poe2brain.cli", *args],
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    fast = json.loads(proc.stdout)
    regular = CliRunner().invoke(app, args)
    assert regular.exit_code == 0, regular.stdout
    mcp = crafting_tools.poe2_craft_odds(
        base="Prismatic Ring",
        target="T1 maximum Life",
        block="Fire Resistance",
        offline_prices=True,
    )
    assert fast["blocked_weight"] > 0
    assert fast["probability_gain_pct"] > 0
    fields = (
        "blocked_groups",
        "blocked_weight",
        "unblocked_hit_probability",
        "blocked_hit_probability",
        "probability_gain_pct",
        "evaluations",
    )
    for output in (json.loads(regular.stdout), mcp):
        for key in fields:
            assert fast[key] == output[key]


def test_pob_tree_region_and_path_cli_mcp(isolated_cli_env: dict[str, str]) -> None:
    svc = common.get_build_service()
    svc.create_character("Ranger", level=80, slot="region")
    common.save_pob_slot_snapshot(svc, "region")
    nearby = pob_tools.poe2_pob_tree(slot="region", class_region="Ranger", reachable_within=1)
    assert nearby["matches"]
    distant = pob_tools.poe2_pob_tree(slot="region", class_region="Warrior", reachable_within=1)
    assert distant["matches"] == []
    target = nearby["matches"][-1]
    route = pob_tools.poe2_pob_tree(
        slot="region", class_region="Ranger", reachable_within=1, path_to=target["name"], top_n=1
    )
    assert route["path_node_ids"] == [target["node_id"]]
    assert route["point_cost"] == 1
    by_id = pob_tools.poe2_pob_tree(slot="region", path_to=target["node_id"])
    assert by_id["path_node_ids"] == route["path_node_ids"]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "poe2brain.cli",
            "pob",
            "tree",
            "--slot",
            "region",
            "--class-region",
            "Ranger",
            "--reachable-within",
            "1",
            "--path-to",
            str(target["node_id"]),
            "--json",
        ],
        env=isolated_cli_env,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(proc.stdout) == route


def test_cli_and_mcp_preserve_unpriced_currency(monkeypatch, tmp_path) -> None:
    from poe2brain.config import DEFAULT_LEAGUE
    from poe2brain.trade.economy import EconomyService, _build_league_snapshot

    query = "Orb of Transmutation"
    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=100,
        scout_refs=[],
        scout_items=[
            {"ApiId": "transmute", "Text": query},
            {
                "ApiId": "greater-orb-of-transmutation",
                "Text": f"Greater {query}",
                "CurrentPrice": 8,
            },
        ],
        ninja_payloads={},
    )
    with EconomyService(cache_dir=tmp_path, now_fn=lambda: 100) as econ:
        econ._snapshots[DEFAULT_LEAGUE] = snap
        monkeypatch.setattr(common, "get_economy_service", lambda: econ)
        assert econ.get_price(query) is None
        assert econ.search_prices(query)[0].exalted == 8
        cli = CliRunner().invoke(app, ["econ", "price", query, "--json"])
        assert cli.exit_code == 1
        for result in (json.loads(cli.stdout), trade_tools.poe2_currency_price(query)):
            assert result["error_type"] == "KeyError"
            assert query in result["error"]
            assert "exalted" not in result


def test_plan_exalted_budgets_and_unavailable_divine_rate(monkeypatch) -> None:
    from unittest.mock import Mock

    from poe2brain.mcp.trade_tools import _resolve_plan_budgets_exalted

    econ = Mock()
    econ.get_reference_rates.return_value.divine_exalted = None
    monkeypatch.setattr(common, "get_economy_service", lambda: econ)
    assert _resolve_plan_budgets_exalted(["100 exalted", "50ex"], league="Standard") == [100, 50]
    econ.get_reference_rates.assert_not_called()
    with pytest.raises(ValueError, match="rate unavailable"):
        _resolve_plan_budgets_exalted("2d", league="Standard")


@pytest.mark.parametrize("live_books", [True, False])
def test_ladder_forwards_volume_and_live_books(monkeypatch, live_books) -> None:
    from unittest.mock import Mock

    scanner = Mock()
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scanner)
    trade_tools.execute_scan_arbitrage(
        starting_exalted=100, min_volume_divine=3.5, live_books=live_books
    )
    args = scanner.build_compounding_ladder.call_args.kwargs
    assert args["min_volume_divine"] == 3.5
    assert args["include_live_exchange"] is live_books


@pytest.mark.parametrize(
    ("term", "en", "zh"),
    [
        ("冰喷", "Permafrost Bolts", "永冻弩箭"),
        ("电喷", "Galvanic Rounds", "电能弹药"),
        ("地炼", "Gemling Legionnaire", "古灵使徒斗士"),
        ("冰射", "Ice Shot", "冰霜射击"),
        ("电箭", "Lightning Arrow", "闪电箭矢"),
        ("毒雨", "Toxic Rain", "腐蚀毒雨"),
        ("旋风", "Cyclone", "旋风斩"),
        ("大锤", "Hammer of the Gods", "诸天之锤"),
        ("地震", "Tremors", "地震"),
    ],
)
def test_community_alias_translation_and_knowledge(term: str, en: str, zh: str) -> None:
    from poe2brain.i18n import translate_zh_query

    res = CliRunner().invoke(app, ["translate", term, "--to", "en,zh-CN", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["mode"] == "community_alias"
    assert data["translations"] == {"en": en, "zh-CN": zh}
    assert translate_zh_query(term) == en
    hits = core_tools.poe2_search_knowledge(term)["results"]
    assert hits[0]["title"] == en
    assert len(hits) == len(data["entities"])
    for hit, entity in zip(hits, data["entities"], strict=True):
        assert hit["kind"] == entity["kind"]
        assert hit["title"] == entity["en"]
        assert hit["metadata"]["locales"]["zh-CN"] == entity["zh"]
        assert hit["metadata"]["community_alias"] == term
        assert hit["metadata"]["archetype_note"] == data["note"]


def test_community_alias_batch_and_category_filters() -> None:
    batch = core_tools.poe2_search_knowledge(queries=["电喷", "地炼", "毒雨"], limit=6)
    lightning, ground, toxic = batch["queries"]
    assert [r["title"] for r in lightning["results"]] == ["Galvanic Rounds", "Stormblast Bolts"]
    assert [r["title"] for r in ground["results"]] == [
        "Gemling Legionnaire",
        "Oil Grenade",
        "Flameblast",
        "Cast on Elemental Ailment",
        "Virtuous Barrier",
        "Tornado",
    ]
    assert toxic["results"][0]["kind"] == "granted_skill"
    assert core_tools.poe2_search_knowledge("毒雨", category="skill")["count"] == 1
    assert core_tools.poe2_search_knowledge("毒雨", category="gem")["count"] == 0
    gems = core_tools.poe2_search_knowledge("地炼", category="gem", limit=1)
    assert [r["title"] for r in gems["results"]] == ["Oil Grenade"]
    assert core_tools.poe2_search_knowledge("冰喷", category="unique")["count"] == 0


def test_cli_tablet_plan_respects_regex_limit() -> None:
    res = CliRunner().invoke(app, ["wiki", "tablet", "--max-chars", "80", "--json"])
    assert res.exit_code == 0, res.output
    plan = json.loads(res.stdout)
    assert plan["stash_regex"]["max_chars"] == 80
    assert all(slot["slot_regex"]["max_chars"] == 80 for slot in plan["slots"])
