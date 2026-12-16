# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-hardcoding audit gate.

1. Static: AST-scan modules for string literals equal to, or containing as a whole word, any
   universe entity name (live gems, uniques, ascendancy passives; length >= 6, generic words
   excluded) -> violation list.
2. Perturbation: `rename_snapshot()` rewrites every entity name and every textual reference to it
   with a random token while keeping eids; a compliant engine is invariant at eid level.

    uv run python -m benchmarks.discovery.evaluator.zero_hardcoding_audit [paths...]
"""

from __future__ import annotations

import ast
import json
import random
import re
import sqlite3
import string
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB = REPO_ROOT / "data" / "poe2.sqlite"
DEFAULT_SCAN_ROOT = REPO_ROOT / "src" / "poe2brain" / "discovery"
# Core stat / resource / ailment vocabulary that also happens to be an entity name.
GENERIC_WORDS = frozenset(
    {
        "life",
        "mana",
        "energy shield",
        "strength",
        "intelligence",
        "dexterity",
        "armour",
        "evasion",
        "accuracy",
        "attributes",
        "spirit",
        "freeze",
        "flammability",
        "knockback",
        "impale",
        "pinned",
        "phasing",
        "skill speed",
        "fire damage",
        "chaos damage",
        "physical damage",
        "life leech",
        "mana leech",
        "runic ward",
    }
)
_NO_RENAME_KEYS = frozenset(
    {
        "eid",
        "fid",
        "snapshot_id",
        "schema_version",
        "kind",
        "applies_to_eids",
        "fact_class",
        "stat_ids",
        "skill_types",
    }
)


def universe_names(db_path: Path = DEFAULT_DB) -> set[str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    names: set[str] = set()
    for q in (
        "SELECT name FROM gems WHERE is_live_poe2 = 1",
        "SELECT name FROM uniques WHERE is_live_poe2 = 1",
        "SELECT name FROM passive_nodes "
        "WHERE ascendancy_name IS NOT NULL AND ascendancy_name != ''",
    ):
        names |= {
            str(r[0]).strip().lower()
            for r in con.execute(q)
            if r[0] and len(str(r[0]).strip()) >= 6
        }
    return names - GENERIC_WORDS


def scan_file(path: Path, names: set[str]) -> list[dict]:
    hits = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        low = node.value.lower().lstrip("=")
        if len(low) < 6:
            continue
        found = [
            n for n in names if n == low or re.search(rf"(?<![\w']){re.escape(n)}(?![\w'])", low)
        ]
        if found:
            hits.append(
                {
                    "file": str(path),
                    "line": node.lineno,
                    "literal": node.value[:60],
                    "matches": sorted(found)[:3],
                }
            )
    return hits


def audit(paths: list[Path] | None = None, db_path: Path = DEFAULT_DB) -> dict:
    names = universe_names(db_path)
    targets = paths or sorted(DEFAULT_SCAN_ROOT.rglob("*.py"))
    files = [p for t in targets for p in (sorted(t.rglob("*.py")) if t.is_dir() else [t])]
    items = [h for p in files for h in scan_file(p, names)]
    return {
        "universe_names": len(names),
        "files": len(files),
        "violations": len(items),
        "items": items,
    }


def rename_snapshot(snapshot: dict, seed: int = 7) -> dict:
    """Replace every entity name (and each whole-word textual reference) with a random token."""
    rnd = random.Random(seed)
    mapping = {
        e["name"]: "X" + "".join(rnd.choices(string.ascii_uppercase, k=7))
        for e in sorted(snapshot["entities"], key=lambda e: e["eid"])
    }
    alts = "|".join(re.escape(n) for n in sorted(mapping, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w'])(?:{alts})(?![\w'])")

    def walk(node: object, key: str | None = None) -> object:
        if isinstance(node, dict):
            return {k: walk(v, k) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, key) for v in node]
        if isinstance(node, str) and key not in _NO_RENAME_KEYS:
            return pattern.sub(lambda m: mapping[m.group(0)], node)
        return node

    return walk(snapshot)  # type: ignore[return-value]


if __name__ == "__main__":
    print(json.dumps(audit([Path(p) for p in sys.argv[1:]] or None), ensure_ascii=False, indent=1))
