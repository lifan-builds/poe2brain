# SPDX-License-Identifier: GPL-3.0-only
"""Build (流派) import: load a PoB2 build through poe2brain's headless PoB2 and fill in
the character sheet (resistances) and the equipped item in every gear slot.

PoB2 calls are blocking and the bridge isn't thread-safe, so everything runs on one
worker thread. If the PoB2 runtime isn't installed, callers get a BuildUnavailable with
the command that installs it.
"""

from __future__ import annotations

import asyncio
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from poe2brain.buyer.settings import _Store, app_dir

# PoB2 slot name -> dashboard slot key.
POB_SLOTS = {
    "Weapon 1": "weapon",
    "Weapon 2": "offhand",
    "Helmet": "helmet",
    "Body Armour": "body",
    "Gloves": "gloves",
    "Boots": "boots",
    "Amulet": "amulet",
    "Ring 1": "ring1",
    "Ring 2": "ring2",
    "Belt": "belt",
}

_META = re.compile(
    r"^(Unique ID|Item Level|Quality|Sockets|Rune|LevelReq|Implicits|Radius|Limited to|"
    r"Requires|Armour|Evasion|Energy Shield|Ward|Catalyst|CatalystQuality|Prefix|Suffix|"
    r"Selected Variant|Variant|League|Has Alt Variant|Talisman Tier|Spirit|Item Class|"
    r"Crafted|ModRange|Source|Cluster|Charm|Flask)\b.*:",
    re.I,
)
_TAG = re.compile(r"\{[^}]*\}")


class BuildUnavailable(RuntimeError):
    pass


INSTALL_HINT = "uv run poe2 bootstrap pob2"


def pob_raw_to_clipboard(raw: str, item_class: str = "") -> str:
    """PoB2 item text -> the game's clipboard layout, so parse_item/summarize_item work."""
    lines = [ln.rstrip() for ln in (raw or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    rarity = lines[0].split(":", 1)[-1].strip().title() if lines[0].startswith("Rarity") else ""
    rest = lines[1:]
    header = []
    if rarity in ("Rare", "Unique", "Relic"):
        header = rest[:2]
        rest = rest[2:]
    elif rest:
        header = rest[:1]
        rest = rest[1:]
    ilvl = quality = None
    n_impl = 0
    corrupted = False
    body: list[str] = []
    for ln in rest:
        m = re.match(r"^(Item Level|Quality|Implicits):\s*\+?(\d+)", ln)
        if m:
            v = int(m.group(2))
            if m.group(1) == "Item Level":
                ilvl = v
            elif m.group(1) == "Quality":
                quality = v
            else:
                n_impl = v
            continue
        if ln.strip() == "Corrupted":
            corrupted = True
            continue
        if _META.match(ln):
            continue
        body.append(ln)
    impl, expl = body[:n_impl], body[n_impl:]

    def clean(ln: str) -> tuple[str, str]:
        tags = _TAG.findall(ln)
        text = _TAG.sub("", ln).strip()
        kind = ""
        if any("rune" in t for t in tags):
            kind = " (rune)"
        elif any("enchant" in t for t in tags):
            kind = " (enchant)"
        return text, kind

    out = []
    if item_class:
        out.append(f"Item Class: {item_class}")
    out.append(f"Rarity: {rarity or 'Rare'}")
    out += header
    out.append("--------")
    if quality:
        out += [f"Quality: +{quality}%", "--------"]
    if ilvl:
        out += [f"Item Level: {ilvl}", "--------"]
    sec = []
    for ln in impl:
        t, kind = clean(ln)
        if t:
            sec.append(t + (kind or " (implicit)"))
    if sec:
        out += sec + ["--------"]
    sec = []
    for ln in expl:
        t, kind = clean(ln)
        if t:
            sec.append(t + kind)
    if sec:
        out += sec + ["--------"]
    if corrupted:
        out += ["Corrupted", "--------"]
    while out and out[-1] == "--------":
        out.pop()
    return "\n".join(out) + "\n"


def character_from_stats(raw: dict[str, Any]) -> dict[str, float]:
    """PoB2 stat table -> dashboard character sheet (resists shown in-game, and caps)."""
    out: dict[str, float] = {}
    for el, key in (
        ("fire", "Fire"),
        ("cold", "Cold"),
        ("lightning", "Lightning"),
        ("chaos", "Chaos"),
    ):
        v = raw.get(f"{key}Resist")
        if v is None:
            continue
        v = float(v)
        out[el] = v
        cap = raw.get(f"{key}ResistMax") or raw.get(f"Max{key}Resist")
        if cap:
            out[f"cap_{el}"] = float(cap)
        over = float(raw.get(f"{key}ResistOverCap") or 0)
        if over:
            # PoB reports capped value + overcap; the sheet value is the uncapped total.
            out[el] = v + over
    return out


class BuildLink:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pob2")
        self._svc: Any = None
        self._store = _Store(app_dir() / "build.json")
        self.info: dict[str, Any] = self._store.read({}) or {}

    # --- blocking side (worker thread) ------------------------------------
    def _service(self) -> Any:
        if self._svc is None:
            try:
                from poe2brain.pob.bootstrap import get_pob2_paths
                from poe2brain.pob.service import BuildService
            except ImportError as exc:  # pragma: no cover - extras missing
                raise BuildUnavailable(f"缺少套件：{exc.name}") from exc
            if not get_pob2_paths().is_ready:
                raise BuildUnavailable(
                    f"還沒安裝 PoB2 執行環境。在 poe2brain 資料夾執行：{INSTALL_HINT}"
                )
            self._svc = BuildService()
        return self._svc

    def _import(self, source: str) -> dict[str, Any]:
        from poe2brain.buyer.item_view import parse_item, summarize_item

        svc = self._service()
        stats = svc.load_build(source.strip())
        info = svc.inspect_build(include_item_raw=True)
        raw_stats = info.get("raw_pob_stats") or {}
        gear: dict[str, dict[str, Any]] = {}
        skipped: list[str] = []
        for it in info.get("items") or []:
            key = POB_SLOTS.get(str(it.get("slot")))
            if not key or not it.get("raw"):
                continue
            try:
                summary = summarize_item(parse_item(pob_raw_to_clipboard(it["raw"])))
            except Exception:  # noqa: BLE001 - one odd item shouldn't sink the import
                skipped.append(str(it.get("slot")))
                continue
            summary["name"] = summary.get("name") or it.get("name")
            d = it.get("defences") or {}
            ks = summary["keystats"]
            for k, src in (
                ("armour", "armour"),
                ("evasion", "evasion"),
                ("es_total", "energyShield"),
            ):
                if d.get(src):
                    ks[k] = float(d[src])
            if it.get("dps"):
                ks["dps"] = round(float(it["dps"]), 1)
            gear[key] = summary
        result = {
            "source": source.strip(),
            "imported_at": time.time(),
            "class_name": stats.class_name,
            "ascendancy": stats.ascendancy_name,
            "level": stats.level,
            "main_skill": stats.main_skill,
            "life": stats.life,
            "energy_shield": stats.energy_shield,
            "character": character_from_stats(raw_stats),
            "skipped_slots": skipped,
        }
        self.info = result
        self._store.write(result)
        return {**result, "gear": gear}

    # --- async side --------------------------------------------------------
    async def import_build(self, source: str) -> dict[str, Any]:
        if not source or not source.strip():
            raise ValueError("請貼上 PoB2 分享碼、pobb.in 或 poe.ninja 連結")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._import, source)

    def close(self) -> None:
        if self._svc is not None:
            try:
                self._svc.close()
            except Exception:  # noqa: BLE001
                pass
        self._pool.shutdown(wait=False)
