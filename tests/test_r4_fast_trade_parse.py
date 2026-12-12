# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_trade import (
    _INDEX_FILENAME,
    fast_parse_clipboard_item_dict,
    fast_parsed_item_dict_to_pob2_text,
    try_fast_trade,
)
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text


def _load_matcher_fixtures() -> dict[str, str]:
    matcher_path = Path(__file__).with_name("test_item_parser_matcher.py")
    spec = importlib.util.spec_from_file_location("_tipm_fixtures", matcher_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {
        attr: str(getattr(mod, attr))
        for attr in sorted(dir(mod))
        if attr.startswith("FIXTURE_")
    }

S10_STALE_AND_UNRECOGNIZED = """Item Class: Body Armours
Rarity: Rare
Phantom Shroud
Expert Hexer's Robe
--------
Quality: +20% (augmented)
Energy Shield: 310 (augmented)
--------
Requires: Level 72, 130 Int
--------
Item Level: 82
--------
+95 to maximum Energy Shield
+41% to Cold Resistance
Grants 999% increased Quantum Resonance on Tuesdays
"""

S07_WEAPON_UPGRADE_BOW = """Item Class: Bows
Rarity: Rare
Storm Song
Zealot Bow
--------
Quality: +20% (augmented)
Physical Damage: 221-385 (augmented)
Elemental Damage: 78-118 (cold)
Critical Hit Chance: 9.80% (augmented)
Attacks per Second: 1.20
--------
Requires: Level 78, 150 Dex
--------
Sockets: S S
--------
Item Level: 82
--------
36% increased Physical Damage (rune)
--------
175% increased Physical Damage
Adds 35 to 60 Physical Damage
Adds 78 to 118 Cold Damage
+4 to Level of all Projectile Skills
+4.80% to Critical Hit Chance
+24% to Critical Damage Bonus
"""

S07_RING_RESIST_FIX = """Item Class: Rings
Rarity: Rare
Sol Band
Amethyst Ring
--------
Requires: Level 65
--------
Item Level: 82
--------
+22% to Chaos Resistance (implicit)
--------
+108 to maximum Life
+38 to Strength
+34 to Intelligence
+38% to Fire Resistance
+36% to Cold Resistance
+25% to Chaos Resistance
"""

S07_RING_DOWNGRADE_TRAP = """Item Class: Rings
Rarity: Rare
Bramble Coil
Iron Ring
--------
Requires: Level 44
--------
Item Level: 75
--------
Adds 1 to 4 Physical Damage to Attacks (implicit)
--------
18% increased Rarity of Items found
+19 to maximum Mana
+12% to Fire Resistance
+11 to Accuracy Rating
Gain 12 Life per enemy killed
"""

S07_CORRUPTED_SOCKETED_GLOVES = """Item Class: Gloves
Rarity: Rare
Viper Grip
Vaal Wraps
--------
Quality: +20% (augmented)
Evasion Rating: 198 (augmented)
Energy Shield: 62 (augmented)
--------
Requires: Level 75, 65 Dex, 65 Int
--------
Sockets: S S
--------
Item Level: 82
--------
8% increased Attack Speed (rune)
Bonded: 20% increased Projectile Damage (rune)
--------
Adds 22 to 36 Cold damage to Attacks
+138 to maximum Life
+72 to Evasion Rating
+24 to maximum Energy Shield
+2 to Level of all Projectile Skills
+42% to Fire Resistance
+26% to Chaos Resistance
--------
Corrupted
"""

S07_HALF_CRAFTED_RING = """Item Class: Rings
Rarity: Rare
Foe Loop
Prismatic Ring
--------
Requires: Level 60
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+105 to maximum Life
+42% to Fire Resistance
"""

S07_ZH_BOW = """物 品 类 别: 弓
稀 有 度: 稀有
暴风之翼
狂热之弓
--------
品质: +20% (augmented)
物理伤害: 180-340 (augmented)
--------
物品等级: 82
--------
该装备的物理伤害提高 145%
附加 22 - 44 基础物理伤害
攻击速度提高 18%
+27% 火焰抗性
"""

BENCH_ITEMS: list[tuple[str, str]] = [
    ("item_weapon_upgrade_bow", S07_WEAPON_UPGRADE_BOW),
    ("item_ring_resist_fix", S07_RING_RESIST_FIX),
    ("item_ring_downgrade_trap", S07_RING_DOWNGRADE_TRAP),
    ("item_corrupted_socketed_gloves", S07_CORRUPTED_SOCKETED_GLOVES),
    ("item_half_crafted_ring", S07_HALF_CRAFTED_RING),
    ("item_zh_bow", S07_ZH_BOW),
    ("unrecognized_mod_and_stale_base", S10_STALE_AND_UNRECOGNIZED),
]


@pytest.mark.parametrize(("label", "raw_text"), BENCH_ITEMS)
def test_fast_trade_exact_parity_all_s07_s10_items(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    label: str,
    raw_text: str,
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "realm").write_text("international", encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)

    item_file = tmp_path / f"{label}.txt"
    item_file.write_text(raw_text, encoding="utf-8")

    # 1. Canonical EE2Bundle reference
    bundle = get_default_bundle()
    ref_parsed = parse_clipboard_item(raw_text, bundle=bundle)
    ref_dict = ref_parsed.model_dump(mode="json")
    ref_dict["pob_item_text"] = parsed_item_to_pob2_text(ref_parsed)

    # 2. Fast stdlib CLI path
    rc = try_fast_trade(["trade", "parse", "--file", str(item_file), "--json"])
    assert rc == 0
    fast_out = capsys.readouterr().out
    fast_dict = json.loads(fast_out)
    assert fast_dict == ref_dict
    assert fast_out.strip() == json.dumps(ref_dict, ensure_ascii=False, indent=2)

    # 3. Full Typer CLI parity
    res = CliRunner().invoke(app, ["trade", "parse", "--file", str(item_file), "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout) == fast_dict


def test_fast_parse_exact_parity_all_16_matcher_fixtures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    bundle = get_default_bundle()
    fixtures = _load_matcher_fixtures()
    for attr, raw_text in fixtures.items():
        ref_p = parse_clipboard_item(raw_text, bundle=bundle)
        ref_d = ref_p.model_dump(mode="json")
        ref_d["pob_item_text"] = parsed_item_to_pob2_text(ref_p)

        fast_d = fast_parse_clipboard_item_dict(raw_text)
        fast_d["pob_item_text"] = fast_parsed_item_dict_to_pob2_text(fast_d)
        assert fast_d == ref_d, f"Parity mismatch on {attr}"
    assert len(fixtures) == 16


def test_fast_trade_stale_bases_and_unrecognized_mods(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "realm").write_text("international", encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    # Expert prefix + synthetic mod
    rc = try_fast_trade(["trade", "parse", "--text", S10_STALE_AND_UNRECOGNIZED, "--json"])
    assert rc == 0
    d1 = json.loads(capsys.readouterr().out)
    assert len(d1["stale_base_warnings"]) == 1
    assert "Expert" in d1["stale_base_warnings"][0]
    assert "Hexer's Robe" in d1["stale_base_warnings"][0]
    assert d1["unrecognized_mods"] == ["Grants 999% increased Quantum Resonance on Tuesdays"]

    # Retired SQLite base (Cruel-tier Elegant Plate has is_live_poe2=0 in 1.0.0.2)
    retired = (
        "Item Class: Body Armours\nRarity: Rare\nOld Shell\nElegant Plate\n"
        "--------\nItem Level: 80\n--------\n+80 to maximum Life\n"
    )
    rc2 = try_fast_trade(["trade", "parse", "-t", retired, "--json"])
    assert rc2 == 0
    d2 = json.loads(capsys.readouterr().out)
    assert len(d2["stale_base_warnings"]) == 1
    assert "Elegant Plate" in d2["stale_base_warnings"][0]
    assert d2["unrecognized_mods"] == []

    # Unrecognized equipment base
    unrec = (
        "Item Class: Bows\nRarity: Rare\nGhost\nMythril Phantom Bow\n"
        "--------\nItem Level: 82\n--------\n+30% to Fire Resistance\n"
    )
    rc3 = try_fast_trade(["trade", "parse", unrec, "--json"])
    assert rc3 == 0
    d3 = json.loads(capsys.readouterr().out)
    assert len(d3["stale_base_warnings"]) == 1
    assert "Mythril Phantom Bow" in d3["stale_base_warnings"][0]


def test_fast_trade_output_guard_flags_and_input_variants(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "realm").write_text("international", encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    item_file = tmp_path / "bow.txt"
    item_file.write_text(S07_WEAPON_UPGRADE_BOW, encoding="utf-8")

    # --compact + --fields (leading and trailing)
    rc = try_fast_trade(
        [
            "--compact",
            "trade",
            "parse",
            f"--file={item_file}",
            "--json",
            "--fields",
            "name,base_type,total_dps",
        ]
    )
    assert rc == 0
    out_line = capsys.readouterr().out.strip()
    assert "\n" not in out_line
    assert json.loads(out_line) == {
        "name": "Storm Song",
        "base_type": "Zealot Bow",
        "total_dps": 481.2,
    }

    # --max-bytes triggers truncation envelope <= limit
    rc_mb = try_fast_trade(
        ["trade", "parse", "-f", str(item_file), "--json", "--max-bytes", "450"]
    )
    assert rc_mb == 0
    trunc_raw = capsys.readouterr().out.strip()
    assert len(trunc_raw.encode("utf-8")) <= 450
    trunc_obj = json.loads(trunc_raw)
    assert trunc_obj["truncated"] is True
    assert Path(trunc_obj["full_output_path"]).is_file()

    # --full bypasses POE2BRAIN_MAX_JSON_BYTES
    monkeypatch.setenv("POE2BRAIN_MAX_JSON_BYTES", "250")
    rc_full = try_fast_trade(["trade", "parse", str(item_file), "--json", "--full"])
    assert rc_full == 0
    full_obj = json.loads(capsys.readouterr().out)
    assert "truncated" not in full_obj
    assert full_obj["base_type"] == "Zealot Bow"
    monkeypatch.delenv("POE2BRAIN_MAX_JSON_BYTES", raising=False)

    # --json-out writes file and emits metadata envelope
    export_path = tmp_path / "exported.json"
    rc_out = try_fast_trade(
        ["trade", "parse", "--file", str(item_file), "--json", "--json-out", str(export_path)]
    )
    assert rc_out == 0
    meta = json.loads(capsys.readouterr().out)
    assert meta["written_to"] == str(export_path.resolve())
    assert json.loads(export_path.read_text(encoding="utf-8"))["base_type"] == "Zealot Bow"

    # Stdin '-' input
    monkeypatch.setattr(sys, "stdin", io.StringIO(S07_HALF_CRAFTED_RING))
    rc_stdin = try_fast_trade(["trade", "parse", "-", "--json"])
    assert rc_stdin == 0
    assert json.loads(capsys.readouterr().out)["base_type"] == "Prismatic Ring"


def test_fast_trade_errors_and_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "realm").write_text("international", encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")

    # FileNotFoundError -> rc=1, POE2_FILE_NOT_FOUND
    rc_nf = try_fast_trade(["trade", "parse", "--file", str(tmp_path / "missing.txt"), "--json"])
    assert rc_nf == 1
    err_nf = json.loads(capsys.readouterr().out)
    assert err_nf["ok"] is False
    assert err_nf["error_type"] == "FileNotFoundError"
    assert err_nf["error_code"] == "POE2_FILE_NOT_FOUND"

    # Empty text -> rc=1, POE2_INVALID_INPUT
    rc_empty = try_fast_trade(["trade", "parse", "--text", "", "--json"])
    assert rc_empty == 1
    err_empty = json.loads(capsys.readouterr().out)
    assert err_empty["ok"] is False
    assert err_empty["error_code"] == "POE2_INVALID_INPUT"

    # Divider-only text -> rc=1, Empty clipboard item text
    rc_div = try_fast_trade(["trade", "parse", "--text", "--------", "--json"])
    assert rc_div == 1
    err_div = json.loads(capsys.readouterr().out)
    assert err_div["error"] == "Empty clipboard item text"
    assert err_div["error_code"] == "POE2_INVALID_INPUT"

    # Fallbacks -> None
    assert try_fast_trade([]) is None
    assert try_fast_trade(["pob", "stats", "--json"]) is None
    assert try_fast_trade(["trade", "check", "--text", S07_HALF_CRAFTED_RING, "--json"]) is None
    assert try_fast_trade(["trade", "parse", "--text", S07_HALF_CRAFTED_RING]) is None
    assert try_fast_trade(["trade", "parse", "--help"]) is None
    assert try_fast_trade(["trade", "parse", "--unknown", "--json"]) is None
    assert try_fast_trade(["trade", "parse", "--file"]) is None
    assert try_fast_trade(["trade", "parse", "a", "b", "--json"]) is None

    monkeypatch.setenv("POE2BRAIN_LANG", "zh-CN")
    assert try_fast_trade(["trade", "parse", "--text", S07_HALF_CRAFTED_RING, "--json"]) is None


def test_fast_trade_cache_rebuild_and_zero_heavy_imports(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "realm").write_text("international", encoding="utf-8")
    item_file = tmp_path / "s10.txt"
    item_file.write_text(S10_STALE_AND_UNRECOGNIZED, encoding="utf-8")

    # Corrupt index file should auto-rebuild cleanly
    idx_file = cache_dir / _INDEX_FILENAME
    idx_file.write_bytes(b"not a sqlite db")

    probe = (
        "import json, sys; "
        "from poe2brain.cli._fast_trade import try_fast_trade; "
        f"rc = try_fast_trade(['trade', 'parse', '--file', {str(item_file)!r}, '--json']); "
        "assert rc == 0; "
        "heavy = [m for m in ('typer', 'click', 'rich', 'pydantic', 'poe2brain.config', "
        "'poe2brain.trade.ee2_bundle', 'poe2brain.trade.item_parser', 'poe2brain.i18n') "
        "if m in sys.modules]; "
        "sys.stderr.write(json.dumps(heavy))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env={
            **os.environ,
            "POE2BRAIN_CACHE_DIR": str(cache_dir),
            "POE2BRAIN_NO_UPDATE_CHECK": "1",
        },
    )
    assert json.loads(proc.stderr) == []
    payload = json.loads(proc.stdout)
    assert len(payload["stale_base_warnings"]) == 1
    assert payload["unrecognized_mods"] == ["Grants 999% increased Quantum Resonance on Tuesdays"]
    assert idx_file.is_file() and idx_file.stat().st_size > 10_000


def test_magic_base_in_fast_and_bundle_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    text = "Item Class: Spears\nRarity: Magic\nBladed Spear of the Bear"
    fast = fast_parse_clipboard_item_dict(text)
    parsed = parse_clipboard_item(text, bundle=get_default_bundle())
    assert fast["base_type"] == parsed.base_type == "Bladed Spear"
    assert fast["stale_base_warnings"] == parsed.stale_base_warnings == []
