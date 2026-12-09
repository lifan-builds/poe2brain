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


DASH_TO_POB = {v: k for k, v in POB_SLOTS.items()}
_LEAD_TAGS = re.compile(r"^((?:\{[^}]*\})*)(.*)$")


def pob_text_for(item: Any) -> str:
    """Clipboard item (any client language) -> English PoB2 item text."""
    from poe2brain.buyer import zh_stats
    from poe2brain.trade.item_parser import parsed_item_to_pob2_text

    text = parsed_item_to_pob2_text(item)
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if i in (1, 2) and zh_stats.is_cjk(ln):
            en = zh_stats.item_name_to_english(ln)
            # Random rare names have no English form; PoB2 can't show CJK, so name it plainly.
            if not en or zh_stats.is_cjk(en):
                en = "Game Item" if i == 1 else ln
            out.append(en)
            continue
        m = _LEAD_TAGS.match(ln)
        tags, body = (m.group(1), m.group(2)) if m else ("", ln)
        if body and zh_stats.is_cjk(body) and ":" not in body[:12]:
            en = zh_stats.to_english(body)
            if en:
                sign = body.strip()[:1]
                if sign in "+-" and not en.startswith(("+", "-")):
                    en = sign + en
                body = en
        out.append(tags + body)
    return "\n".join(out) + "\n"


def _keystats_with_pob(summary: dict[str, Any], it: dict[str, Any]) -> None:
    d = it.get("defences") or {}
    ks = summary["keystats"]
    for k, src in (("armour", "armour"), ("evasion", "evasion"), ("es_total", "energyShield")):
        if d.get(src):
            ks[k] = float(d[src])
    if it.get("dps"):
        ks["dps"] = round(float(it["dps"]), 1)


class BuildLink:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pob2")
        self._svc: Any = None
        self._store = _Store(app_dir() / "build.json")
        self.info: dict[str, Any] = self._store.read({}) or {}
        self._loaded = False
        self._class_cache: list[dict[str, Any]] | None = None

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

    def _swap_in_gear(self, gear: dict[str, dict[str, Any]]) -> list[str]:
        """Replace the build's equipped items with the player's own (empty slots emptied)."""
        svc = self._service()
        for pob_slot, key in POB_SLOTS.items():
            if not (gear.get(key) or {}).get("pob_text"):
                try:
                    svc.unequip_item(pob_slot)
                except Exception:  # noqa: BLE001 - slot already empty
                    pass
        return self._equip_all(gear)

    def _import(self, source: str, keep_gear: dict[str, Any] | None = None) -> dict[str, Any]:
        from poe2brain.buyer.item_view import parse_item, summarize_item

        svc = self._service()
        stats = svc.load_build(source.strip())
        if keep_gear is not None:
            # Tree + gems from the code, gear from the game.
            failed = self._swap_in_gear(keep_gear)
            stats = svc.get_stats()
            raw_stats = svc.inspect_build().get("raw_pob_stats") or {}
            result = {
                "mode": "import",
                "keep_gear": True,
                "source": source.strip(),
                "imported_at": time.time(),
                "class_name": stats.class_name,
                "ascendancy": _asc(stats.ascendancy_name),
                "level": stats.level,
                "main_skill": stats.main_skill,
                "life": stats.life,
                "energy_shield": stats.energy_shield,
                "character": character_from_stats(raw_stats),
                "skipped_slots": failed,
            }
            self.info = result
            self._store.write(result)
            self._loaded = True
            return {**result, "gear": None}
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
            summary["pob_text"] = it["raw"]
            _keystats_with_pob(summary, it)
            gear[key] = summary
        result = {
            "mode": "import",
            "source": source.strip(),
            "imported_at": time.time(),
            "class_name": stats.class_name,
            "ascendancy": _asc(stats.ascendancy_name),
            "level": stats.level,
            "main_skill": stats.main_skill,
            "life": stats.life,
            "energy_shield": stats.energy_shield,
            "character": character_from_stats(raw_stats),
            "skipped_slots": skipped,
        }
        self.info = result
        self._store.write(result)
        self._loaded = True
        return {**result, "gear": gear}

    def _summary(self) -> dict[str, Any]:
        svc = self._service()
        stats = svc.get_stats()
        raw = svc.inspect_build().get("raw_pob_stats") or {}
        return {
            "class_name": stats.class_name,
            "ascendancy": _asc(stats.ascendancy_name),
            "level": stats.level,
            "main_skill": stats.main_skill,
            "life": stats.life,
            "energy_shield": stats.energy_shield,
            "pob_res": character_from_stats(raw),
        }

    def _equip_all(self, gear: dict[str, dict[str, Any]]) -> list[str]:
        svc = self._service()
        failed = []
        for key, g in gear.items():
            pob_slot = DASH_TO_POB.get(key)
            if pob_slot and g.get("pob_text"):
                try:
                    svc.equip_item(g["pob_text"], target_slot=pob_slot)
                except Exception:  # noqa: BLE001
                    failed.append(key)
        return failed

    def _new(self, class_name: str, ascendancy: str | None, level: int, gear: dict) -> dict:
        svc = self._service()
        svc.create_character(class_name, ascendancy or None, level=level)
        failed = self._equip_all(gear)
        self.info = {
            "mode": "game",
            "imported_at": time.time(),
            **self._summary(),
            "skipped_slots": failed,
        }
        self._store.write(self.info)
        self._loaded = True
        return self.info

    def _ensure_loaded(self, gear: dict) -> None:
        """PoB2 state lives in memory; rebuild it after a dashboard restart."""
        if self._loaded or not self.info.get("mode"):
            return
        svc = self._service()
        if self.info["mode"] == "import" and self.info.get("source"):
            svc.load_build(self.info["source"])
            if self.info.get("keep_gear"):
                self._swap_in_gear(gear)
                self._loaded = True
                return
        else:
            svc.create_character(
                self.info.get("class_name") or "Warrior",
                self.info.get("ascendancy"),
                level=int(self.info.get("level") or 1),
            )
        self._equip_all(gear)
        self._loaded = True

    def _equip(self, slot_key: str, pob_text: str, gear: dict) -> dict[str, Any]:
        pob_slot = DASH_TO_POB.get(slot_key)
        if not pob_slot or not self.info.get("mode"):
            return self.info
        self._ensure_loaded(gear)
        self._service().equip_item(pob_text, target_slot=pob_slot)
        self.info = {**self.info, **self._summary()}
        self._store.write(self.info)
        return self.info

    def _export(self, gear: dict) -> str:
        if not self.info.get("mode"):
            raise ValueError("還沒有流派：先匯入或建立人物")
        self._ensure_loaded(gear)
        return str(self._service().export_build(fmt="code"))

    def _export_xml(self, gear: dict) -> str:
        if not self.info.get("mode"):
            raise ValueError("還沒有人物")
        self._ensure_loaded(gear)
        return str(self._service().export_build(fmt="xml"))

    def _source_xml(self, source: str) -> str:
        """Any build source PoB2 understands (pobb.in, poe.ninja, Mobalytics...) -> XML,
        loaded into a scratch slot so the player's own build stays untouched."""
        svc = self._service()
        svc.load_build(source.strip(), slot="guide_target")
        try:
            return str(svc.export_build(slot="guide_target", fmt="xml"))
        finally:
            try:
                svc.delete_slot("guide_target")
            except Exception:  # noqa: BLE001
                pass

    def _classes(self) -> list[dict[str, Any]]:
        if self._class_cache is None:
            self._class_cache = self._service().list_classes()
        return self._class_cache

    # --- async side --------------------------------------------------------
    async def import_build(
        self, source: str, keep_gear: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not source or not source.strip():
            raise ValueError("請貼上 PoB2 分享碼、pobb.in 或 poe.ninja 連結")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._import, source, keep_gear)

    async def _run(self, fn: Any, *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    async def new_character(self, class_name: str, ascendancy: str | None, level: int, gear: dict):
        if not class_name:
            raise ValueError("請選職業")
        return await self._run(self._new, class_name, ascendancy, max(1, min(100, level)), gear)

    async def equip(self, slot_key: str, pob_text: str, gear: dict) -> dict[str, Any]:
        return await self._run(self._equip, slot_key, pob_text, gear)

    async def export_code(self, gear: dict) -> str:
        return await self._run(self._export, gear)

    async def export_xml(self, gear: dict) -> str:
        return await self._run(self._export_xml, gear)

    async def source_xml(self, source: str) -> str:
        return await self._run(self._source_xml, source)

    async def classes(self) -> list[dict[str, Any]]:
        return await self._run(self._classes)

    def close(self) -> None:
        if self._svc is not None:
            try:
                self._svc.close()
            except Exception:  # noqa: BLE001
                pass
        self._pool.shutdown(wait=False)


def _asc(name: object) -> str:
    """PoB2 writes the string "None" for a character without an ascendancy yet."""
    s = str(name or "").strip()
    return "" if s.lower() in ("none", "nil") else s
