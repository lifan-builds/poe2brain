# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Executable repository invariants replacing prose rules in AGENTS.md."""

from __future__ import annotations

import ast
import json
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src" / "poe2brain"
ALLOWED_RAW_HTTPX_MODULES = {
    "http.py",
    "pob/bootstrap.py",
    "pob/oauth.py",
    "setup/doctor.py",
    "setup/updater.py",
}


def test_mcp_configs_and_plugin_version_stay_in_sync() -> None:
    mcp_paths = [
        REPO_ROOT / ".mcp.json",
        REPO_ROOT / ".agents" / "mcp_config.json",
        REPO_ROOT / ".devin" / "mcp_config.json",
    ]
    payloads = [json.loads(p.read_text(encoding="utf-8")) for p in mcp_paths]
    assert payloads[0] == payloads[1] == payloads[2], "MCP config files drifted out of sync"

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    plugin = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    claude_plugin = json.loads(
        (REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    claude_market = json.loads(
        (REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    assert plugin["version"] == pyproject["project"]["version"]
    assert claude_plugin["version"] == pyproject["project"]["version"]
    assert claude_market["metadata"]["version"] == pyproject["project"]["version"]
    assert claude_market["plugins"][0]["version"] == pyproject["project"]["version"]
    assert all(
        a.get("name") == "lifan-builds" for a in pyproject["project"].get("authors", [])
    )


def test_no_poesessid_env_or_cookie_access_and_http_client_routing() -> None:
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                # Reject reading POESESSID from env or passing it as a cookie/header value
                if isinstance(func, ast.Attribute) and func.attr in {"getenv", "get"}:
                    for arg in node.args[:1]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            assert "poesessid" not in arg.value.lower(), (
                                f"GGG ToS violation: POESESSID lookup in {rel}"
                            )
                # Enforce Poe2HttpClient routing outside explicit setup/oauth modules
                if (
                    rel not in ALLOWED_RAW_HTTPX_MODULES
                    and isinstance(func, ast.Attribute)
                    and func.attr in {"Client", "AsyncClient"}
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "httpx"
                ):
                    raise AssertionError(
                        f"Direct httpx.{func.attr} in {rel}; "
                        "route outbound HTTP through Poe2HttpClient"
                    )
            elif isinstance(node, ast.Subscript):
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    assert "poesessid" not in sl.value.lower(), (
                        f"GGG ToS violation: POESESSID subscript in {rel}"
                    )


def test_no_runtime_cache_or_promotion_files_tracked() -> None:
    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    forbidden_prefixes = ("http/", "pob2/", "pob_slots/", "promotion/")
    for path in tracked:
        assert not path.startswith(forbidden_prefixes), f"Tracked forbidden path: {path}"
        assert Path(path).name != "builds.sqlite", f"Tracked runtime cache: {path}"


def test_agent_notice_and_skill_reference_links_intact() -> None:
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert agents_md.startswith("<!-- lifan-builds:agent-notice -->")
    assert "<!-- /lifan-builds:agent-notice -->" in agents_md

    skill_dir = REPO_ROOT / ".agents" / "skills" / "poe2brain"
    trade_ref = (skill_dir / "references" / "trade.md").read_text(encoding="utf-8")
    assert "## Multi-Slot Budget Plans" in trade_ref


def test_crafting_solvers_derive_currency_and_omen_behaviour_from_mechanics() -> None:
    """Solvers must query `crafting/mechanics.py` rules, never hard-code item names."""
    solver_modules = [
        SRC_ROOT / "crafting" / "pool.py",
        SRC_ROOT / "crafting" / "mdp_solver.py",
        SRC_ROOT / "crafting" / "auto_target.py",
        SRC_ROOT / "crafting" / "profit.py",
        SRC_ROOT / "cli" / "_fast_craft.py",
        SRC_ROOT / "cli" / "craft_cmds.py",
        SRC_ROOT / "mcp" / "crafting_tools.py",
        *sorted((SRC_ROOT / "crafting" / "hypergraph").glob("*.py")),
    ]
    banned_prefixes = ("Omen of ", "omen_of_", "Essence of the Abyss", "altered_collarbone")
    offenders = [
        f"{path.relative_to(SRC_ROOT).as_posix()}:{node.lineno}: {node.value!r}"
        for path in solver_modules
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith(banned_prefixes)
    ]
    assert not offenders, "\n".join(offenders)


def test_fast_common_fallbacks_stay_synced_with_config() -> None:
    from poe2brain.cli import _fast_common
    from poe2brain.config import POB2_PINNED_COMMIT

    assert _fast_common._POB2_PINNED_COMMIT_FALLBACK == POB2_PINNED_COMMIT
    assert _fast_common._DEFAULT_LEAGUE_FALLBACK == "Conquerors of Wraeclast"


def test_only_strict_legal_check_requires_both_header_lines(tmp_path: Path, monkeypatch) -> None:
    from runpy import run_path

    main = run_path(str(REPO_ROOT / "scripts/check_legal.py"))["main"]
    source = tmp_path / "example.py"
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: f"{source}\n")
    source.write_text("pass\n", encoding="utf-8")
    assert main([]) == 0

    spdx = "# SPDX-License-Identifier: GPL-3.0-only"
    notice = (
        "# Copyright (C) 2026 lifan-builds. poe2brain; "
        "Section 7 attribution terms in ATTRIBUTION.md."
    )
    for text in (
        "",
        spdx,
        f"{notice}\n{spdx}",
        f"\n{spdx}\n{notice}",
        f"{spdx} OR MIT\n{notice}",
        f"{spdx}\n# See ATTRIBUTION.md",
    ):
        source.write_text(text, encoding="utf-8")
        assert main(["--strict"]) == 1
    source.write_bytes(f"{spdx}\r\n{notice}\r\npass\r\n".encode())
    assert main(["--strict"]) == 0


def test_uniques_table_is_consistent_with_patch_1_0_unique_deltas() -> None:
    """Bundled `uniques` rows must already carry every parsed 1.0 unique delta.

    Re-applying `merge_unique_1_0_delta_mods` (rerolls, additions, removals, verified rolls)
    to the shipped rows must be a no-op; any difference is a stale row that
    `scripts/sync_gamedata.py` failed to refresh.
    """
    import sqlite3

    from poe2brain.knowledge.patch_deltas import load_1_0_deltas, merge_unique_1_0_delta_mods

    deltas_path = REPO_ROOT / "data" / "patch_1_0_deltas.json"
    con = sqlite3.connect(f"file:{REPO_ROOT / 'data' / 'poe2.sqlite'}?mode=ro", uri=True)
    stale: list[str] = []
    checked = 0
    for delta in load_1_0_deltas(deltas_path=deltas_path):
        if delta.entity_type != "unique" or delta.change_type == "removed" or delta.renamed_from:
            continue
        for name, raw in con.execute(
            "SELECT name, explicits_json FROM uniques WHERE lower(name) = lower(?)", (delta.name,)
        ):
            checked += 1
            shipped = json.loads(raw)
            merged = merge_unique_1_0_delta_mods(name, shipped, delta=delta)
            if merged != shipped:
                diff = sorted(set(shipped) ^ set(merged))
                stale.append(f"{name}: {diff}")
    assert checked > 100
    assert not stale, "Stale uniques rows vs patch_1_0_deltas:\n" + "\n".join(stale)

    (fair,) = con.execute(
        "SELECT explicits_json FROM uniques WHERE name = ?", ("Fairgraves' Curse",)
    ).fetchone()
    fair_mods = json.loads(fair)
    assert "(200-300)% increased Flammability Magnitude" in fair_mods
    assert "(75-100)% increased Ignite Magnitude" in fair_mods
    assert not any(m.startswith(("(30-50)%", "(10-20)%")) for m in fair_mods)
    (hinekora,) = con.execute(
        "SELECT explicits_json FROM uniques WHERE name = ?", ("Hinekora's Sight",)
    ).fetchone()
    assert {"+(500-1000) to Accuracy Rating", "+(500-1000) to Evasion Rating"} <= set(
        json.loads(hinekora)
    ), "'(both previously 300-600)' must reroll both modifiers"


def test_unique_reroll_rollback_restores_abbreviated_previous_values() -> None:
    from poe2brain.knowledge.patch_deltas import (
        extract_rerolled_unique_mods,
        load_1_0_deltas,
        rollback_unique_1_0_rerolls,
    )

    deltas_path = REPO_ROOT / "data" / "patch_1_0_deltas.json"
    deltas = {d.name: d for d in load_1_0_deltas(deltas_path=deltas_path)}
    assert extract_rerolled_unique_mods(deltas["Hinekora's Sight"]) == [
        ("+500-1000 Accuracy rating", "300-600"),
        ("+500-1000 Evasion Rating", "300-600"),
    ]
    rathpith = rollback_unique_1_0_rerolls(
        [
            "Non-Channelling Spells have 1% increased Critical Hit Chance per 100 maximum Life",
            "Non-Channelling Spells deal 7% increased Damage per 100 maximum Life",
        ],
        deltas["Rathpith Globe"],
    )
    assert rathpith == [
        "Non-Channelling Spells have 3% increased Critical Hit Chance per 100 maximum Life",
        "Non-Channelling Spells deal 6% increased Damage per 100 maximum Life",
    ]
    assert rollback_unique_1_0_rerolls(
        ["Gain 1 Explosive Rhythm every (1-2) times you use a Grenade Skill"], deltas["Redemption"]
    ) == ["Gain 1 Explosive Rhythm every (2-3) times you use a Grenade Skill"]


def test_mechanics_facts_cover_1_0_hotfixes_and_match_sqlite_and_glossary() -> None:
    import sqlite3

    facts = json.loads((REPO_ROOT / "data" / "mechanics_facts.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{REPO_ROOT / 'data' / 'poe2.sqlite'}?mode=ro", uri=True)
    shipped = {slug: rule for slug, rule in con.execute(
        "SELECT slug, poe2_live_rule FROM mechanics_facts"
    )}
    assert shipped == {f["slug"]: f["poe2_live_rule"] for f in facts}

    corpus = " ".join(f["poe2_live_rule"] + " " + f["source_ref"] for f in facts)
    for post in ("post/6360", "post/7232", "post/8442"):
        assert post in corpus, f"mechanics_facts missing official hotfix source {post}"
    for needle in (
        "Fragmentation Rounds could cause more Freeze consumption explosions than intended",
        "Returning Projectiles copied from Blazing Vortex or Tornado Shot Tornados now deal no "
        "damage",
        "Forge Hammer's fissure aftershocks",
        "Viper's Bite now has its Mana cost",
    ):
        assert needle in corpus

    (withered,) = con.execute(
        "SELECT definition_clean FROM keywords WHERE term = 'Withered'"
    ).fetchone()
    assert "5% increased Damage Over Time Taken" in withered and "10 times" in withered
    wither_fact = next(f for f in facts if f["slug"].startswith("withered_1_0"))
    assert "5% increased Damage over Time Taken per stack (max 10 = +50%" in (
        wither_fact["poe2_live_rule"]
    )
