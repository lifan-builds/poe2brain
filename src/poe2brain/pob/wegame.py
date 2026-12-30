# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""WeGame PoE2 Helper share client and `<PathOfBuilding2>` XML converter."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import zlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal
from urllib.parse import unquote

import httpx

from poe2brain.config import CN_IMPORT_HELP, USER_AGENT, get_cache_dir
from poe2brain.http import Poe2HttpClient
from poe2brain.i18n import (
    JEWEL_BASE_ZH_TO_EN,
    ZH_TO_EN_ALIASES,
    LocaleCatalog,
    canonical_item_modifier,
    contains_cjk,
    decode_icon_asset_path,
    get_locale_catalog,
    resolve_entity,
    strip_inline_markup,
)
from poe2brain.i18n.resolver import apply_runic_prefix, get_jewel_radius_defaults
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import PassiveTree, try_load_passive_tree
from poe2brain.pob.guide_xml import (
    config_xml,
    gem_xml,
    items_xml,
    passive_allocations,
    serialize_pob2_xml,
    skill_xml,
    tree_xml,
)
from poe2brain.pob.slots import (
    CHARM_SLOTS,
    FLASK_SLOTS,
    INVENTORY_SLOTS,
    WEAPON_SETS,
    weapon_set_for_slot,
)

WEGAME_POE2_API_BASE = "https://www.wegame.com.cn/api/v1/wegame.pallas.poe2.Profile"
_WEGAME_SHARE_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?wegame\.com\.cn/helper/poe2/(?:\?[^#]*)?#/share/([A-Za-z0-9_%~.=+-]+)",
    re.IGNORECASE,
)


def _default_jewel_slots() -> tuple[int, ...]:
    tree = try_load_passive_tree()
    return tree.jewel_slots if tree is not None else ()


# Default jewel slot IDs dynamically derived from `PassiveTree`.
DEFAULT_JEWEL_SLOTS: tuple[int, ...] = _default_jewel_slots()


def wegame_share_code(url_or_code: str) -> str | None:
    """Extract a validated public share token from a WeGame PoE2 Helper share URL."""
    raw = (url_or_code or "").strip()
    match = _WEGAME_SHARE_RE.match(raw)
    if not match:
        return None
    token = unquote(match.group(1).split("?", 1)[0].split("&", 1)[0]).strip()
    if re.fullmatch(r"[A-Za-z0-9_=-]{16,256}", token):
        return token
    return None


def _wegame_cache_path(share_code: str) -> Any:
    digest = hashlib.sha256(share_code.encode("utf-8")).hexdigest()[:20]
    return get_cache_dir() / "http" / f"wegame_poe2_share_{digest}.json"


def _post_wegame_json(
    http: Poe2HttpClient,
    endpoint: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    # WeGame sometimes returns a temporary business error in an HTTP 200.
    # Spend the endpoint's original timeout across all attempts and sleeps.
    deadline = time.monotonic() + http.timeout
    for delay in (0, 0.5, 1, 1.5):
        if delay:
            if time.monotonic() + delay >= deadline:
                break
            time.sleep(delay)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        resp = http.sync_client.post(
            f"{WEGAME_POE2_API_BASE}/{endpoint}",
            json=dict(payload),
            timeout=remaining,
            headers={
                "Content-Type": "application/json",
                "Origin": "https://www.wegame.com.cn",
                "Referer": "https://www.wegame.com.cn/helper/poe2/",
                "User-Agent": USER_AGENT,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected WeGame {endpoint} payload.")
        res = data.get("result")
        if not isinstance(res, dict) or res.get("error_code") in (None, 0, "0"):
            return data
        if resp.status_code == 200 and res["error_code"] in (8000014, "8000014"):
            continue
        msg = res.get("error_message") or res["error_code"]
        raise ValueError(f"WeGame 角色分享链接已失效或不可读 ({endpoint}: {msg})。{CN_IMPORT_HELP}")
    raise ValueError(f"WeGame 服务暂时不可用 ({endpoint}: 8000014)，请稍后重试。")


def fetch_wegame_bundle(
    share_code_or_url: str,
    *,
    http_client: Poe2HttpClient | None = None,
    force_refresh: bool = False,
    ttl_seconds: int = 600,
) -> dict[str, Any]:
    """Fetch public read-only WeGame PoE2 Helper character share payloads (zero cookies/auth)."""
    share_code = wegame_share_code(share_code_or_url) or (
        share_code_or_url.strip()
        if re.fullmatch(r"[A-Za-z0-9_=-]{16,256}", share_code_or_url.strip())
        else None
    )
    if not share_code:
        raise ValueError(CN_IMPORT_HELP)

    cache_file = _wegame_cache_path(share_code)
    if not force_refresh and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if time.time() - float(cached.get("fetched_at") or 0) <= ttl_seconds:
                return dict(cached["bundle"])
        except (OSError, ValueError, KeyError, TypeError):
            cache_file.unlink(missing_ok=True)

    owns_client = http_client is None
    http = http_client or Poe2HttpClient()
    try:
        base_req: dict[str, Any] = {
            "share_code": share_code,
            "area": 0,
            "from_src": "poe2_helper",
        }
        role_info = _post_wegame_json(http, "GetRoleInfo", base_req)
        role_id = (
            (role_info.get("role") or {}) if isinstance(role_info.get("role"), dict) else {}
        ).get("role_id")
        if not role_id:
            raise ValueError(f"WeGame 分享链接未返回有效角色信息。{CN_IMPORT_HELP}")

        detail_req = {**base_req, "role_id": role_id}
        talent_tree = _post_wegame_json(http, "GetTalentTree", detail_req)
        equipments = _post_wegame_json(http, "GetEquipments", detail_req)
        skills = _post_wegame_json(http, "GetSkills", detail_req)
        try:
            jewels = _post_wegame_json(http, "GetJewels", detail_req)
        except (httpx.HTTPError, ValueError):
            jewels = {}
        try:
            role_profile = _post_wegame_json(http, "GetRoleProfile", detail_req)
        except (httpx.HTTPError, ValueError):
            role_profile = {}

        bundle: dict[str, Any] = {
            "shareCode": share_code,
            "roleInfo": role_info,
            "roleProfile": role_profile,
            "talentTree": talent_tree,
            "equipments": equipments,
            "skills": skills,
            "jewels": jewels,
        }
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({"fetched_at": time.time(), "bundle": bundle}, ensure_ascii=False),
            encoding="utf-8",
        )
        return bundle
    finally:
        if owns_client:
            http.close()


_FALLBACK_1_0_GEM_RENAMES: dict[str, str] = {
    "shockburst shards": "Galvanic Shards",
    "galvanic rounds": "Shockburst Rounds",
    "projected mirage": "Mirage Archer",
    "malignant growth": "Accelerated Growth II",
    "find weakness": "Ambush",
    "measured ammo conservation": "Ammo Conservation III",
    "master's will": "Bidding III",
    "surprise attack": "Blind I",
    "blinding potency": "Blind II",
    "pure brutality": "Brutality III",
    "ancestral crescendo": "Crescendo III",
    "elemental conflux": "Elemental Armament III",
    "charged sparks": "Empowered Sparks I",
    "polar sparks": "Empowered Sparks I",
    "inferno": "Eternal Flame III",
    "fresh clip": "Fresh Clip I",
    "rapid clip": "Fresh Clip II",
    "charge inhibitor": "Inhibitor",
    "tectonic ground": "Jagged Ground II",
    "burst nova": "Nova Projectiles II",
    "overamplification": "Overcharge",
    "pin": "Pin I",
    "pervasive profanity": "Profanity II",
    "phasing": "Projectile Acceleration II",
    "heavy projectiles i": "Projectile Deceleration I",
    "heavy projectiles ii": "Projectile Deceleration II",
    "frantic rapid attacks": "Rapid Attacks III",
    "subjugation": "Refraction III",
    "remnant resonance": "Remnant Potency II",
    "relentless stun": "Stun III",
    "acute affliction": "Swift Affliction III",
    "thrill of the kill i": "Thrill of the Kill",
    "seismic upheaval": "Upheaval II",
}


def _get_1_0_gem_reverse_rename_map() -> dict[str, str]:
    try:
        from poe2brain.knowledge.patch_deltas import get_1_0_reverse_rename_map

        loaded = get_1_0_reverse_rename_map("gem")
        if loaded:
            return loaded
    except (ImportError, OSError, ValueError):
        return dict(_FALLBACK_1_0_GEM_RENAMES)
    return dict(_FALLBACK_1_0_GEM_RENAMES)


def _resolve_class_and_ascendancy(
    raw_class: str,
    catalog: LocaleCatalog,
    tree: PassiveTree | None = None,
    unmodeled_1_0: list[str] | None = None,
) -> tuple[str, str]:
    cleaned = strip_inline_markup(raw_class).strip()
    if not cleaned:
        return "Witch", ""
    en_candidate = (
        catalog.zh_to_en_by_category["ascendancy"].get(cleaned)
        or catalog.zh_to_en_by_category["class"].get(cleaned)
        or ZH_TO_EN_ALIASES.get(cleaned)
        or cleaned
    )
    en_candidate = re.sub(r"^The\s+", "", en_candidate, flags=re.IGNORECASE)
    norm = re.sub(r"[\s_-]+", "", en_candidate).lower()

    if tree is not None:
        for cls_name in tree.classes:
            if re.sub(r"[\s_-]+", "", cls_name).lower() == norm:
                return cls_name, ""
        for asc_name, asc_info in tree.ascendancies.items():
            if re.sub(r"[\s_-]+", "", asc_name).lower() == norm:
                return asc_info.class_name, asc_name

    else:
        class_name = catalog.en_by_category_lower["class"].get(en_candidate.lower())
        if class_name:
            return class_name, ""

    if unmodeled_1_0 is not None:
        unmodeled_1_0.append(f"class:{cleaned} -> fallback:Witch")
    return "Witch", ""


_SLOT_ITEM_CLASS_FALLBACKS: dict[str, str] = {
    "Amulet": "Amulet",
    "Ring": "Ring",
    "Ring2": "Ring",
    "Belt": "Belt",
    "Helm": "Helmet",
    "BodyArmour": "Body Armour",
    "Gloves": "Gloves",
    "Boots": "Boots",
}

_KEYWORD_ITEM_CLASS_FALLBACKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("咒符", "护符"), "UtilityFlask"),
    (("魔力",), "ManaFlask"),
    (("生命",), "LifeFlask"),
    (("法器",), "Focus"),
    (("圆盾", "targe"), "Targe"),
    (("塔盾", "tower shield"), "Tower Shield"),
    (("纹章盾", "crest shield"), "Crest Shield"),
    (("轻盾", "buckler"), "Buckler"),
    (("盾", "格挡"), "Tower Shield"),
    (("盾", "格挡"), "Shield"),
    (("双手剑", "巨剑", "two hand sword", "greatsword", "claymore"), "Two Hand Sword"),
    (("单手剑", "细剑", "one hand sword", "sword", "rapier", "sabre"), "One Hand Sword"),
    (("匕首", "dagger", "stiletto", "poignard", "kris"), "Dagger"),
    (("陷阱", "trap"), "Trap"),
    (("箭袋",), "Quiver"),
    (("战矛", "长矛", "bladed spear"), "Spear"),
    (("战弩", "十字弓", "弩"), "Crossbow"),
    (("弓",), "Bow"),
    (("细杖", "节杖"), "Warstaff"),
    (("长杖",), "Staff"),
    (("权杖",), "Sceptre"),
    (("法杖",), "Wand"),
)

_PROXY_BASE_1_0_BY_CLASS: dict[str, str] = {
    "Tower Shield": "Splintered Tower Shield",
    "Crest Shield": "Blazon Crest Shield",
    "Targe": "Hardwood Targe",
    "Buckler": "Leather Buckler",
    "One Hand Sword": "Shortsword",
    "Two Hand Sword": "Iron Greatsword",
    "Dagger": "Glass Shank",
    "Trap": "Clay Trap",
}


def _infer_base_from_item_class(
    raw_eq: Mapping[str, Any], raw_base_zh: str, catalog: LocaleCatalog
) -> str | None:
    """Pick the class-default base when the zh base name is unknown but its class is evident."""
    if base := catalog.default_base_by_class.get(raw_base_zh):
        return base
    if raw_base_zh.strip().lower() == "bladed spear":
        return "Sword Spear"
    prop_txt = " ".join(
        strip_inline_markup(str(p.get("name") or ""))
        for p in (raw_eq.get("properties") or [])
        if isinstance(p, dict)
    )
    combined = f"{raw_base_zh} {prop_txt}"
    combined_low = combined.lower()
    for keywords, item_class in _KEYWORD_ITEM_CLASS_FALLBACKS:
        if any(kw in combined_low for kw in keywords):
            if base := catalog.default_base_by_class.get(item_class):
                return base
            if proxy := _PROXY_BASE_1_0_BY_CLASS.get(item_class):
                return proxy
    inv = str(raw_eq.get("inventoryId") or "")
    item_class = _SLOT_ITEM_CLASS_FALLBACKS.get(inv, "")
    return catalog.default_base_by_class.get(item_class) if item_class else None


def _resolve_equipment_identity(
    raw_eq: Mapping[str, Any],
    catalog: LocaleCatalog,
    base_gaps: list[str] | None = None,
) -> tuple[str, str, str]:
    """Return `(rarity_upper, english_or_display_title, canonical_english_base)`."""
    raw_name_zh = strip_inline_markup(str(raw_eq.get("name") or "")).strip()
    raw_base_zh = strip_inline_markup(
        str(raw_eq.get("baseType") or raw_eq.get("typeLine") or "")
    ).strip()
    frame_type = int(raw_eq.get("frameType") or 0)
    frame_id = str(raw_eq.get("frameTypeId") or raw_eq.get("rarity") or "").lower()
    ilvl = int(raw_eq.get("ilvl") or 82)
    icon_url = str(raw_eq.get("icon") or "") or None
    f_path, _ = decode_icon_asset_path(icon_url)

    is_unique = (
        frame_type in {3, 9, 14}
        or frame_id in {"unique", "relic", "foil"}
        or bool(f_path and "/Uniques/" in f_path)
        or raw_name_zh in catalog.zh_to_unique
    )

    if is_unique:
        en_unique = resolve_entity(raw_name_zh, category="unique", icon_url=icon_url)
        if en_unique and en_unique in catalog.uniques_by_name:
            base_en = apply_runic_prefix(raw_base_zh, catalog.uniques_by_name[en_unique], catalog)
            return "UNIQUE", en_unique, base_en

    base_en = resolve_entity(raw_base_zh, category="base_item", icon_url=icon_url, ilvl=ilvl)
    if not base_en:
        inferred = _infer_base_from_item_class(raw_eq, raw_base_zh, catalog)
        if base_gaps is not None:
            gap = f"→{inferred}（按类别近似）" if inferred else "（无法识别）"
            base_gaps.append(raw_base_zh + gap)
        base_en = inferred or raw_base_zh

    if is_unique:
        rarity = "UNIQUE"
    elif frame_type in {2, 13} or frame_id == "rare":
        rarity = "RARE"
    elif frame_type == 1 or frame_id == "magic":
        rarity = "MAGIC"
    else:
        rarity = "NORMAL"

    title = raw_name_zh or base_en
    return rarity, title, base_en


def _extract_mod_lines(entries: Any, *, prefix_tag: str = "") -> list[str]:
    if not isinstance(entries, list):
        return []
    out: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            raw = entry
            flags: Mapping[str, Any] = {}
        elif isinstance(entry, Mapping):
            raw = str(entry.get("description") or "")
            flags = entry.get("flags") if isinstance(entry.get("flags"), Mapping) else {}
        else:
            continue
        if not raw.strip():
            continue
        dyn_tag = prefix_tag
        if not dyn_tag:
            if flags.get("fractured"):
                dyn_tag = "{fractured}"
            elif flags.get("desecrated"):
                dyn_tag = "{desecrated}"
            elif flags.get("crafted"):
                dyn_tag = "{crafted}"
        translated = canonical_item_modifier(raw.strip())
        for sub in translated.splitlines():
            clean_sub = sub.strip()
            if clean_sub:
                out.append(
                    f"{dyn_tag}{clean_sub}"
                    if dyn_tag and not clean_sub.startswith("{")
                    else clean_sub
                )
    return out


def _is_socketed_jewel(si: Mapping[str, Any]) -> bool:
    base = strip_inline_markup(
        str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
    )
    if base in JEWEL_BASE_ZH_TO_EN or base in {"Diamond", "Emerald", "Ruby", "Sapphire"}:
        return True
    props = " ".join(
        strip_inline_markup(str(p.get("name") or ""))
        for p in (si.get("properties") or [])
        if isinstance(p, dict)
    )
    return "珠宝" in base or "Jewel" in base or "珠宝" in props or "Jewel" in props


def _is_granted_skill_socket(si: Mapping[str, Any], catalog: LocaleCatalog | None = None) -> bool:
    if si.get("explicitMods") or si.get("implicitMods"):
        return False
    base = strip_inline_markup(
        str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
    ).strip()
    icon_url = str(si.get("icon") or "") or None
    if catalog is not None and resolve_entity(base, category="augment", icon_url=icon_url):
        return False
    if re.search(
        r"Rune|Idol|Soul Core|符文|神像|雕像|魔像|灵核|灵魂核心|灵魂之核", base, re.IGNORECASE
    ):
        return False
    return not _is_socketed_jewel(si)


@dataclass(frozen=True, slots=True)
class _TriggeredSkill:
    name: str
    skill_id: str
    item_skill_id: str


@cache
def _triggered_skills() -> dict[str, _TriggeredSkill]:
    """Engine effects without a socketable PoB gem, including 1.0 client-only gem IDs."""
    with GamedataDB() as db:
        rows = db.query_all(
            """
            SELECT s.name, g.name, s.skill_id, a.skill_id
            FROM skill_effect_types s
            LEFT JOIN gems g ON g.id = 'Metadata/Items/Gems/SkillGem'
                || substr(s.skill_id, 1, length(s.skill_id) - length('Player'))
            LEFT JOIN gem_granted_effects a ON a.gem_name = s.name
                AND a.effect_order = 0 AND NOT a.is_support_gem
            WHERE s.skill_id LIKE 'Triggered%Player' AND NOT s.is_support
              AND NOT EXISTS (SELECT 1 FROM gem_granted_effects e WHERE e.skill_id = s.skill_id)
            """
        )
    return {
        # A real active with the same name (Ice Fragments) wins for item grants.
        name.lower(): _TriggeredSkill(effect, skill_id, active or skill_id)
        for effect, client, skill_id, active in rows
        for name in (effect, client)
        if name
    }


@cache
def _option_grants() -> dict[int, set[str]]:
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT node_id, options_json FROM passive_nodes "
            "WHERE is_ascendancy AND is_multiple_choice AND options_json LIKE '%Grants Skill:%'"
        )
    grants: dict[int, set[str]] = {}
    for parent, options in rows:
        for option in json.loads(options).values():
            names = {
                line.removeprefix("Grants Skill: ").casefold()
                for line in option["stats"]
                if line.startswith("Grants Skill: ")
            }
            grants.setdefault(int(parent), set()).update(names)
            grants[int(option["id"])] = names
    return grants


def _parse_wegame_granted_skills(
    raw_eq: Mapping[str, Any],
    catalog: LocaleCatalog,
) -> list[tuple[str, int | None, str]]:
    """Parse WeGame `grantedSkills` entries into `(en_skill_name, level, pob_implicit_line)`."""
    out: list[tuple[str, int | None, str]] = []
    for entry in raw_eq.get("grantedSkills") or []:
        if not isinstance(entry, Mapping):
            continue
        vals = entry.get("values")
        raw_val = (
            strip_inline_markup(str(vals[0][0])).strip()
            if isinstance(vals, list) and vals and vals[0]
            else ""
        )
        if not raw_val:
            continue
        lvl: int | None = None
        raw_skill = raw_val
        m_lvl = re.match(r"^(?:等级|Level)\s*(\d+)\s+(.+)$", raw_val, re.IGNORECASE)
        if m_lvl:
            lvl = int(m_lvl.group(1))
            raw_skill = m_lvl.group(2).strip()
        norm_zh = re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", raw_skill)
        en_skill = (
            catalog.gem_zh_to_en.get(norm_zh)
            or catalog.gem_zh_to_en.get(raw_skill)
            or ZH_TO_EN_ALIASES.get(norm_zh)
            or ZH_TO_EN_ALIASES.get(raw_skill)
            or (raw_skill if not contains_cjk(raw_skill) else None)
        )
        if not en_skill:
            continue
        en_skill = en_skill.removesuffix(" Support").strip()
        trigger = _triggered_skills().get(en_skill.lower())
        name = trigger.name if trigger else en_skill
        line = f"Grants Skill: Level {lvl} {name}" if lvl is not None else f"Grants Skill: {name}"
        out.append((name, lvl, line))
    return out


def _gem_properties(props: Any) -> Iterator[tuple[str, str]]:
    for prop in props or []:
        if not isinstance(prop, Mapping):
            continue
        pname = strip_inline_markup(str(prop.get("name") or "")).strip()
        vals = prop.get("values")
        val0 = (
            strip_inline_markup(str(vals[0][0]))
            if isinstance(vals, list) and vals and vals[0]
            else ""
        )
        if val0:
            yield pname, val0


def _extract_gem_level_quality_reservation(
    props: Any,
) -> tuple[int, int, int, int | None]:
    """Return `(base_level, corrupt_level, base_quality, spirit_flat)`."""
    eff_level = 20
    base_gem_level: int | None = None
    corrupt_level = 0
    support_level_bonus = 0
    eff_quality = 0
    support_quality_bonus = 0
    spirit_flat: int | None = None

    for pname, val0 in _gem_properties(props):
        if pname in {"等级", "Level"}:
            m = re.search(r"\d+", val0)
            if m:
                eff_level = int(m.group(0))
        elif pname in {"品质", "Quality"}:
            m = re.search(r"\d+", val0)
            if m:
                eff_quality = int(m.group(0))
        elif (
            pname in {"保留", "额外保留", "Reservation", "Additional Reservation"}
            and ("精魂" in val0 or "Spirit" in val0)
            and "%" not in val0
        ):
            m_flat = re.search(r"\d+", val0)
            if m_flat:
                spirit_flat = int(m_flat.group(0))
        elif not pname:
            m_base = re.search(
                r"(?:技能石等级.*?(\d+)|(\d+)\s*Levels?\s*from\s*Gem)", val0, re.IGNORECASE
            )
            if m_base:
                base_gem_level = int(m_base.group(1) or m_base.group(2))
                continue
            m_cor = re.search(
                r"(?:由腐化\s*([+-]?\d+)\s*等级|([+-]?\d+)\s*Levels?\s*from\s*Corruption)",
                val0,
                re.IGNORECASE,
            )
            if m_cor:
                corrupt_level = int(m_cor.group(1) or m_cor.group(2))
                continue
            m_sup_lvl = re.search(r"由(?:辅助宝石|装备|全局词缀)增加\s*(\d+)\s*等级", val0)
            if m_sup_lvl:
                support_level_bonus += int(m_sup_lvl.group(1))
                continue
            m_sup_q = re.search(r"由(?:辅助宝石|装备)增加\s*(\d+)%\s*品质", val0)
            if m_sup_q:
                support_quality_bonus += int(m_sup_q.group(1))

    final_base_level = (
        base_gem_level
        if base_gem_level is not None
        else max(1, min(40, eff_level - corrupt_level - support_level_bonus))
    )
    final_quality = max(0, min(40, eff_quality - support_quality_bonus))
    return final_base_level, corrupt_level, final_quality, spirit_flat


def _note_text(value: str) -> str:
    # Remove XML controls, PoB colour codes and rich links before serializing.
    plain = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]", " ", value)
    plain = re.sub(r"\^x[\da-fA-F]{6}|\^\d", "", plain)
    return strip_inline_markup(re.sub(r"\]\([^)]*\)", "]", plain))


def _gem_label(gem: Mapping[str, Any]) -> str:
    label = gem.get("baseType") or gem.get("typeLine") or gem.get("name") or ""
    return _note_text(str(label)).replace("|", "｜")[:160]


def _gem_note(gem: Mapping[str, Any]) -> str:
    return _note_text(str(gem.get("note") or ""))[:512]


def _skill_link_note(group: list[Mapping[str, Any]]) -> str:
    """Keep the actual displayed L/Q, without the simulator's defaults or adjustments."""
    link = []
    for gem in group:
        parts = [_gem_label(gem) or "?"]
        for key, value in _gem_properties(gem.get("properties")):
            match = re.search(r"\d+", value)
            if match and key in {"Level", "等级"}:
                parts.append(f"L{match[0]}")
            elif match and key in {"Quality", "品质"}:
                parts.append(f"Q{match[0]}%")
        if note := _gem_note(gem):
            parts.append(f"({note})")
        link.append(" ".join(parts))
    return " — ".join(link)


def _resolve_gem_entry(
    raw_gem: Mapping[str, Any],
    catalog: LocaleCatalog,
    *,
    rename_map: Mapping[str, str],
    renamed_gems_1_0: list[str] | None = None,
) -> tuple[str, str, bool, str | None] | None:
    """Return `(gem_id, english_name_spec, is_support, spectre_id)`."""
    raw_label = _gem_label(raw_gem)
    if not raw_label:
        return None
    is_sup = bool(raw_gem.get("support"))

    # Handle Companion / Spectre monster skills
    for prefix_re, is_companion in (
        (re.compile(r"^(?:伴侣|驯兽|Companion)\s*[:：]\s*(.+)$", re.IGNORECASE), True),
        (re.compile(r"^(?:幽魂|缚灵|Spectre)\s*[:：]\s*(.+)$", re.IGNORECASE), False),
    ):
        m_mon = prefix_re.match(raw_label)
        if m_mon:
            mon_raw = m_mon.group(1).strip()
            mon_en = ZH_TO_EN_ALIASES.get(mon_raw) or mon_raw
            spec_hit = catalog.spectres.get(mon_en.lower())
            gid = (
                "Metadata/Items/Gems/SkillGemSummonBeast"
                if is_companion
                else "Metadata/Items/Gems/SkillGemSummonSpectre"
            )
            label_prefix = "Companion" if is_companion else "Spectre"
            if spec_hit:
                return gid, f"{label_prefix}: {spec_hit[1]}", False, spec_hit[0]
            return gid, f"{label_prefix}: {mon_en}", False, None

    # Retain exact support readings before trying the legacy CN/TW suffixes.
    stem = re.sub(r"\s*(?:辅助|輔助|（[辅輔]）|\([辅輔]\))$", "", raw_label)
    norm_zh = re.sub(r"(?<=[\u3400-\u9fff])([IVX]+)$", r" \1", stem)
    if stem != raw_label:
        is_sup = True
    en_name = (
        (catalog.support_zh_to_en.get(raw_label) if is_sup else None)
        or (catalog.support_zh_to_en.get(norm_zh) if is_sup else None)
        or catalog.gem_zh_to_en.get(norm_zh)
        or catalog.gem_zh_to_en.get(raw_label)
        or ZH_TO_EN_ALIASES.get(norm_zh)
        or (raw_label if not contains_cjk(raw_label) else None)
    )
    if not en_name:
        return None

    low = en_name.replace("\u2019", "'").lower().removesuffix(" support").strip()
    if stem != raw_label and low not in catalog.support_gems_by_en:
        return None
    if is_sup:
        gid = catalog.support_gems_by_en.get(low) or catalog.active_gems_by_en.get(low)
    else:
        gid = catalog.active_gems_by_en.get(low) or catalog.support_gems_by_en.get(low)

    resolved_name = en_name.removesuffix(" Support")
    is_synthetic_1_0_gid = bool(gid) and not str(gid).startswith("Metadata/")
    if not gid or is_synthetic_1_0_gid or (low == "elemental conflux" and is_sup):
        mapped = rename_map.get(low)
        if mapped and (low != "elemental conflux" or is_sup):
            mapped_low = mapped.lower().strip()
            mapped_gid = (
                (
                    catalog.support_gems_by_en.get(mapped_low)
                    or catalog.active_gems_by_en.get(mapped_low)
                )
                if is_sup
                else (
                    catalog.active_gems_by_en.get(mapped_low)
                    or catalog.support_gems_by_en.get(mapped_low)
                )
            )
            if not mapped_gid and mapped_low == "empowered sparks ii":
                mapped = "Empowered Sparks I"
                mapped_gid = catalog.support_gems_by_en.get("empowered sparks i")
            if mapped_gid:
                if renamed_gems_1_0 is not None:
                    renamed_gems_1_0.append(f"{resolved_name} -> {mapped}")
                return mapped_gid, mapped, is_sup, None

    if not gid and not is_sup and (trigger := _triggered_skills().get(low)):
        gid = trigger.skill_id
    if not gid:
        return None
    return gid, resolved_name, is_sup, None


@dataclass(frozen=True, slots=True)
class _WeGameQuestPassive:
    hash_id: int
    kind: Literal["fixed", "choice"]
    passive_id: str
    name: str
    config_var: str
    options_hint: str = ""


# PoE2 1.0 hidden campaign quest reward passive hashes emitted in WeGame `GetTalentTree.hashes`
# PoB2 0.27+ uses these same IDs in the native passive tree.
_WEGAME_QUEST_PASSIVES: tuple[_WeGameQuestPassive, ...] = (
    _WeGameQuestPassive(
        34570,
        "fixed",
        "QuestFlagRewardPassiveCroneDropUsed",
        "Head of the Winter Wolf",
        "questAct 1ClearfellBeira",
    ),
    _WeGameQuestPassive(
        46213,
        "fixed",
        "QuestFlagRewardPassiveSpiritDraught1Used",
        "Gembloom Skull",
        "questAct 1FreythornKing In The Mists",
    ),
    _WeGameQuestPassive(
        17386,
        "fixed",
        "QuestFlagRewardPassiveManorGargoyleUsed",
        "Candlemass' Essence",
        "questAct 1Ogham ManorCandlemass",
    ),
    _WeGameQuestPassive(
        49308,
        "fixed",
        "QuestFlagRewardPassiveKinarhaShrineActivated",
        "Sisters of Garukhan",
        "questAct 2Spires of DesharSisters of Garukhan Shrine",
    ),
    _WeGameQuestPassive(
        14354,
        "fixed",
        "QuestFlagRewardPassiveSpiritDraught2Used",
        "Gemrot Skull",
        "questAct 3Azak BogIgnagduk",
    ),
    _WeGameQuestPassive(
        49123,
        "fixed",
        "QuestFlagRewardPassiveSoulCoreConsumableUsed",
        "The Flame Core",
        "questAct 3Jiquani's MachinariumBlackjaw",
    ),
    _WeGameQuestPassive(
        9654,
        "fixed",
        "QuestFlagRewardPassiveNavaliCorpseActivated",
        "Eye of Hinekora",
        "questAct 4Eye of HinekoraSilent Hall",
    ),
    _WeGameQuestPassive(
        48343,
        "fixed",
        "QuestFlagRewardPassiveWaterWheelVial-TitansHeadUsed",
        "Mysterious Vial",
        "questInterlude 2Khari CrossingMolten Shrine",
    ),
    _WeGameQuestPassive(
        55625,
        "fixed",
        "QuestFlagRewardPassiveGemcrustSkullUsed",
        "Gemcrust Skull",
        "questInterlude 3Kriar VillageLythara",
    ),
    _WeGameQuestPassive(
        22820,
        "choice",
        "QuestFlagRewardPassiveMedallion",
        "Clan Relics",
        "questAct 2Valley of the TitansMedallion",
        "+1 Charm Slot + 30% Charm Charges / Duration",
    ),
    _WeGameQuestPassive(
        52660,
        "choice",
        "QuestFlagRewardPassiveSnakeLadyPotion_",
        "Venom Draught",
        "questAct 3Venom CryptsVenom Draught",
        "25% Stun Threshold / 30% Ailment Threshold / 25% Mana Regen",
    ),
    _WeGameQuestPassive(
        61963,
        "choice",
        "QuestFlagRewardPassiveAct4Totem",
        "Karui Lesson",
        "questAct 4Eye of HinekoraTribal Medicine",
        "30% Global Defences / Armour-to-Ele + Deflection + ES Recharge",
    ),
    _WeGameQuestPassive(
        30762,
        "choice",
        "QuestFlagRewardPassiveTattoo1_",
        "Tattoo of Tawhoa",
        "questAct 4Halls Of The DeadTawhoa's Test",
        "+5 Dex / +5% Lightning Res",
    ),
    _WeGameQuestPassive(
        61559,
        "choice",
        "QuestFlagRewardPassiveTattoo2",
        "Tattoo of Tasalio",
        "questAct 4Halls Of The DeadTasalio's Test",
        "+5 Int / +5% Cold Res",
    ),
    _WeGameQuestPassive(
        7855,
        "choice",
        "QuestFlagRewardPassiveTattoo3",
        "Tattoo of Ngamahu",
        "questAct 4Halls Of The DeadNgamahu's Test",
        "+5 Str / +5% Fire Res",
    ),
    _WeGameQuestPassive(
        64768,
        "choice",
        "QuestFlagRewardPassiveJusticeScaleActive",
        "Goddess of Justice",
        "questAct 4Abandoned PrisonGoddess of Justice",
        "30% Life / Mana Flask Recovery",
    ),
)

_WEGAME_QUEST_PASSIVES_BY_HASH: dict[int, _WeGameQuestPassive] = {
    entry.hash_id: entry for entry in _WEGAME_QUEST_PASSIVES
}


def _extract_override_stat_lines(override: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Extract translated English lines and untranslated CJK lines from a quest `skill_override`."""
    translated: list[str] = []
    untranslated: list[str] = []
    seen_low: set[str] = set()

    for raw_st in override.get("stats") or []:
        text = strip_inline_markup(str(raw_st)).strip()
        if not text:
            continue
        en = canonical_item_modifier(text).strip()
        if not en:
            continue
        if contains_cjk(en):
            untranslated.append(en)
        elif en.lower() not in seen_low:
            seen_low.add(en.lower())
            translated.append(en)

    for attr_field, attr_name in (
        ("grantedStrength", "Strength"),
        ("grantedDexterity", "Dexterity"),
        ("grantedIntelligence", "Intelligence"),
    ):
        raw_val = override.get(attr_field)
        if isinstance(raw_val, (int, float)) and raw_val > 0:
            val_int = int(round(raw_val))
            line = f"+{val_int} to {attr_name}"
            if not any(attr_name.lower() in existing for existing in seen_low):
                seen_low.add(line.lower())
                translated.append(line)

    return translated, untranslated


def _extract_wegame_quest_passives(
    raw_hashes: Sequence[int],
    set_nodes: Mapping[int, Sequence[int]],
    raw_skill_overrides: Mapping[Any, Any] | None,
) -> tuple[
    list[int],
    dict[int, list[int]],
    set[str],
    dict[str, list[str]],
    list[_WeGameQuestPassive],
    list[str],
]:
    """Strip PoE2 1.0 hidden campaign quest hashes from WeGame tree payloads and extract rewards."""
    overrides = raw_skill_overrides if isinstance(raw_skill_overrides, Mapping) else {}
    confirmed_fixed_vars: set[str] = set()
    choice_override_stats: dict[str, list[str]] = {}
    present_choice_quests: list[_WeGameQuestPassive] = []
    seen_choice_hashes: set[int] = set()
    untranslated_choice_lines: list[str] = []

    def _record_quest(entry: _WeGameQuestPassive) -> None:
        if entry.kind == "fixed":
            confirmed_fixed_vars.add(entry.config_var)
            return
        if entry.hash_id in seen_choice_hashes:
            return
        seen_choice_hashes.add(entry.hash_id)
        present_choice_quests.append(entry)
        ov = overrides.get(str(entry.hash_id))
        if not isinstance(ov, Mapping):
            ov = overrides.get(entry.hash_id)
        if isinstance(ov, Mapping):
            tr_lines, bad_lines = _extract_override_stat_lines(ov)
            if tr_lines:
                choice_override_stats[entry.config_var] = tr_lines
            untranslated_choice_lines.extend(bad_lines)

    filtered_hashes: list[int] = []
    for h in raw_hashes:
        if quest := _WEGAME_QUEST_PASSIVES_BY_HASH.get(h):
            _record_quest(quest)
        else:
            filtered_hashes.append(h)

    filtered_sets: dict[int, list[int]] = {}
    for ws, ids in set_nodes.items():
        kept: list[int] = []
        for h in ids:
            if quest := _WEGAME_QUEST_PASSIVES_BY_HASH.get(h):
                _record_quest(quest)
            else:
                kept.append(h)
        filtered_sets[ws] = kept

    return (
        filtered_hashes,
        filtered_sets,
        confirmed_fixed_vars,
        choice_override_stats,
        present_choice_quests,
        untranslated_choice_lines,
    )


def _quest_config_inputs(
    raw_quest_stats: list[str],
    quests: list[dict[str, Any]],
    *,
    confirmed_vars: set[str] | None = None,
    choice_override_stats: Mapping[str, Sequence[str]] | None = None,
) -> tuple[list[tuple[str, str, str]], int | None]:
    """Match WeGame `quest_stats` and 1.0 quest hashes into PoB2 `<Config>` inputs."""
    confirmed = set(confirmed_vars) if confirmed_vars else set()
    choice_overrides = choice_override_stats or {}

    def _stat_key_val(line: str) -> tuple[str, float]:
        clean = strip_inline_markup(line).strip()
        en = canonical_item_modifier(clean).strip()
        m_num = re.search(r"[+-]?\d+(?:\.\d+)?", en)
        val = abs(float(m_num.group(0))) if m_num else 1.0
        tpl = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", en.lower())
        tpl = re.sub(r"\bglobal\s+", "", tpl)
        tpl = re.sub(r"\s+", " ", tpl).strip()
        return tpl, val

    totals: dict[str, float] = {}
    broken_faces: int | None = None
    for q_raw in raw_quest_stats:
        key, val = _stat_key_val(str(q_raw))
        if "broken boss faces" in key:
            broken_faces = int(round(val))
        else:
            totals[key] = totals.get(key, 0.0) + val

    def _consume(lines: Sequence[str]) -> bool:
        req = [_stat_key_val(ln) for ln in lines if ln.strip()]
        if not req:
            return False
        for k, v in req:
            avail = totals.get(k, 0.0)
            alt_k = k.removeprefix("+") if k.startswith("+") else f"+{k}"
            if avail + totals.get(alt_k, 0.0) + 1e-6 < v:
                return False
        for k, v in req:
            if totals.get(k, 0.0) >= v - 1e-6:
                totals[k] -= v
            else:
                alt_k = k.removeprefix("+") if k.startswith("+") else f"+{k}"
                totals[alt_k] = max(0.0, totals.get(alt_k, 0.0) - v)
        return True

    # Partition single-line integer permanent quests into stacked groups (e.g. Spirit quests
    # across Acts 1-6 summed into one WeGame line) vs non-stacked fixed rewards.
    stacked_all: dict[str, list[tuple[str, int]]] = {}
    for q in quests:
        if q.get("kind") != "permanent_stat":
            continue
        parts = [s.strip() for s in str(q.get("stat_text") or "").split(";") if s.strip()]
        if len(parts) != 1:
            continue
        qk, qv = _stat_key_val(parts[0])
        base_k = qk.removeprefix("+")
        int_v = int(round(qv))
        if int_v > 0 and abs(qv - int_v) < 1e-6:
            stacked_all.setdefault(base_k, []).append((str(q["var"]), int_v))

    stacked_var_set: set[str] = {
        q_var
        for group in stacked_all.values()
        if len(group) >= 2
        for q_var, _q_val in group
    }

    # For non-stacked confirmed fixed rewards (e.g. Act 1 +10% Cold Res), deduct ONLY when the
    # full fixed amount is present in `totals` so un-echoed 1.0 hashes never wipe smaller choice
    # rewards sharing the same normalized stat key (e.g. Act 4 Tattoo +5% Cold Res).
    for q in quests:
        var = str(q.get("var") or "")
        if q.get("kind") == "permanent_stat" and var in confirmed and var not in stacked_var_set:
            _consume([s.strip() for s in str(q.get("stat_text") or "").split(";")])

    resolved_stacked_vars: set[str] = set()
    for base_k, group_quests in stacked_all.items():
        if len(group_quests) < 2:
            continue
        total_avail = int(round(totals.get(base_k, 0.0) + totals.get(f"+{base_k}", 0.0)))
        if total_avail <= 0:
            continue
        confirmed_vals = [q_val for q_var, q_val in group_quests if q_var in confirmed]
        unconfirmed_quests = [
            (q_var, q_val) for q_var, q_val in group_quests if q_var not in confirmed
        ]

        # Reachable sums of confirmed quests that may have been echoed into `quest_stats`.
        echoed_sums: set[int] = {0}
        for c_val in confirmed_vals:
            echoed_sums |= {s + c_val for s in echoed_sums if s + c_val <= total_avail}

        # DP over unconfirmed quests in campaign order: prefer fewer quests, then earlier acts.
        dp: dict[int, tuple[int, ...]] = {0: ()}
        for q_idx, (_q_var, q_val) in enumerate(unconfirmed_quests):
            if q_val <= 0 or q_val > total_avail:
                continue
            updates: dict[int, tuple[int, ...]] = {}
            for cur_sum, cur_pick in dp.items():
                nxt_sum = cur_sum + q_val
                if nxt_sum > total_avail:
                    continue
                cand = (*cur_pick, q_idx)
                prev = dp.get(nxt_sum)
                if prev is None or (len(cand), cand) < (len(prev), prev):
                    prev_upd = updates.get(nxt_sum)
                    if prev_upd is None or (len(cand), cand) < (len(prev_upd), prev_upd):
                        updates[nxt_sum] = cand
            dp.update(updates)

        # Attribute `total_avail` to echoed confirmed quests first (largest valid `echo_sum`)
        # so hybrid `hashes` + `quest_stats` payloads cannot double-match identical-stat quests.
        chosen_idxs: tuple[int, ...] | None = None
        for echo_sum in sorted(echoed_sums, reverse=True):
            rem = total_avail - echo_sum
            if rem in dp:
                chosen_idxs = dp[rem]
                break
        if chosen_idxs is not None:
            for q_idx in chosen_idxs:
                resolved_stacked_vars.add(unconfirmed_quests[q_idx][0])
            totals.pop(base_k, None)
            totals.pop(f"+{base_k}", None)

    def _match_override_option(ov_lines: Sequence[str], option_parts: Sequence[str]) -> bool:
        ov_bag: dict[str, float] = {}
        for ln in ov_lines:
            if not ln.strip():
                continue
            ok, ov_val = _stat_key_val(ln)
            base_ok = ok.removeprefix("+")
            ov_bag[base_ok] = ov_bag.get(base_ok, 0.0) + ov_val
        req = [_stat_key_val(p) for p in option_parts if p.strip()]
        if not req:
            return False
        for k, v in req:
            if ov_bag.get(k.removeprefix("+"), 0.0) + 1e-6 < v:
                return False
        return True

    inputs: list[tuple[str, str, str]] = []
    for q in quests:
        var = q["var"]
        if q["kind"] == "permanent_stat":
            if var in confirmed or var in resolved_stacked_vars:
                matched = True
            elif var in stacked_var_set:
                matched = False
            else:
                matched = _consume([s.strip() for s in q["stat_text"].split(";")])
            inputs.append((var, "boolean", "true" if matched else "false"))
        elif q["kind"] == "choice":
            chosen: str | None = None
            ov_lines = choice_overrides.get(var)
            if ov_lines:
                for opt in q["options"]:
                    parts = [p.strip() for p in str(opt).split(";") if p.strip()]
                    if _match_override_option(ov_lines, parts):
                        chosen = "\n\t".join(parts)
                        _consume(parts)
                        break
            if chosen is None:
                for opt in q["options"]:
                    parts = [p.strip() for p in str(opt).split(";") if p.strip()]
                    if _consume(parts):
                        chosen = "\n\t".join(parts)
                        break
            if chosen:
                inputs.append((var, "string", chosen))
    return inputs, broken_faces


def wegame_bundle_to_pob2_xml(
    bundle: Mapping[str, Any],
    *,
    notes: list[str] | None = None,
) -> tuple[str, str]:
    """Convert a WeGame PoE2 Helper share bundle into canonical `<PathOfBuilding2>` XML."""
    catalog = get_locale_catalog()
    tree = try_load_passive_tree()
    role = (
        ((bundle.get("roleInfo") or {}).get("role") or {})
        if isinstance(bundle.get("roleInfo"), Mapping)
        else {}
    )
    char_name = strip_inline_markup(str(role.get("name") or "")).strip() or "CN Character"
    level = max(1, min(100, int(role.get("level") or 90)))
    unmodeled_1_0: list[str] = []
    renamed_gems_1_0: list[str] = []
    class_name, ascendancy = _resolve_class_and_ascendancy(
        str(role.get("class_name") or ""), catalog, tree=tree, unmodeled_1_0=unmodeled_1_0
    )

    cls_info = tree.get_class(class_name) if tree is not None else None
    cls_idx = cls_info.class_index if cls_info is not None else 0
    cls_internal = cls_info.class_id if cls_info is not None else 0
    asc_info = tree.get_ascendancy(ascendancy) if (tree is not None and ascendancy) else None
    asc_id = asc_info.ascendancy_id if asc_info is not None else 0
    asc_internal = (asc_info.internal_id or "") if asc_info is not None else ""
    tree_version = tree.tree_version if tree is not None else ""
    jewel_slots = tree.jewel_slots if tree is not None else DEFAULT_JEWEL_SLOTS

    tt = (
        ((bundle.get("talentTree") or {}).get("talent_tree") or {})
        if isinstance(bundle.get("talentTree"), Mapping)
        else {}
    )
    raw_hashes = [int(h) for h in (tt.get("hashes") or []) if isinstance(h, (int, float))]
    specs = tt.get("specialisations") if isinstance(tt.get("specialisations"), Mapping) else {}
    set_nodes = {
        ws: [int(h) for h in specs.get(f"set{ws}") or [] if isinstance(h, (int, float))]
        for ws in WEAPON_SETS
    }
    raw_skill_overrides = (
        tt.get("skill_overrides") if isinstance(tt.get("skill_overrides"), Mapping) else {}
    )
    (
        tree_hashes,
        set_nodes,
        confirmed_quest_vars,
        choice_override_stats,
        present_choice_quests,
        untranslated_choice_overrides,
    ) = _extract_wegame_quest_passives(raw_hashes, set_nodes, raw_skill_overrides)
    all_tree_nodes, set_nodes = passive_allocations(tree, tree_hashes, set_nodes, unmodeled_1_0)

    str_nodes: list[str] = []
    dex_nodes: list[str] = []
    int_nodes: list[str] = []
    custom_override_mods: list[str] = []
    for raw_nid, ov in raw_skill_overrides.items():
        if not isinstance(ov, Mapping):
            continue
        nid_str = str(raw_nid).strip()
        if not nid_str.isdigit():
            continue
        if int(nid_str) in _WEGAME_QUEST_PASSIVES_BY_HASH:
            continue
        if tree is not None and tree.nodes and int(nid_str) not in tree.nodes:
            continue
        ov_id = str(ov.get("id") or "").lower()
        if (ov.get("grantedStrength") or 0) > 0 or "generic_attribute_strength" in ov_id:
            str_nodes.append(nid_str)
        elif (ov.get("grantedDexterity") or 0) > 0 or "generic_attribute_dexterity" in ov_id:
            dex_nodes.append(nid_str)
        elif (ov.get("grantedIntelligence") or 0) > 0 or "generic_attribute_intelligence" in ov_id:
            int_nodes.append(nid_str)
        else:
            for st in ov.get("stats") or []:
                tr = canonical_item_modifier(str(st))
                if tr and not contains_cjk(tr):
                    custom_override_mods.append(tr)

    item_records: list[tuple[int, str]] = []
    slot_bindings: list[tuple[str, int]] = []
    tree_socket_bindings: list[tuple[int, int]] = []
    next_item_id = 1

    used_flasks: set[str] = set()
    used_charms: set[str] = set()
    weapon_spirit = dict.fromkeys(WEAPON_SETS, 0)
    shared_spirit = 0
    triggers = _triggered_skills()
    granted_skill_sources: dict[str, list[tuple[int, str, str, int | None]]] = {}

    base_gaps: list[str] = []
    raw_equips = (bundle.get("equipments") or {}).get("equipments") or []
    for raw_eq in raw_equips:
        if not isinstance(raw_eq, Mapping):
            continue
        inv_id = str(raw_eq.get("inventoryId") or "")
        if inv_id == "Chakra":
            raw_aug = strip_inline_markup(
                str(raw_eq.get("baseType") or raw_eq.get("typeLine") or raw_eq.get("name") or "")
            ).strip()
            aug_icon = str(raw_eq.get("icon") or "") or None
            aug_en = resolve_entity(raw_aug, category="augment", icon_url=aug_icon) or raw_aug
            if aug_en:
                cid = next_item_id
                next_item_id += 1
                item_records.append((cid, f"Rarity: MAGIC\n{aug_en}\nImplicits: 0"))
                slot_bindings.append(("Chakra", cid))
            continue

        rarity, title, base_en = _resolve_equipment_identity(raw_eq, catalog, base_gaps)

        slot_name: str | None = None
        if inv_id == "Flask":
            x_idx = raw_eq.get("x")
            is_charm = "Charm" in base_en
            if isinstance(x_idx, int) and x_idx > 1:
                cand = f"Charm {x_idx - 1}"
                if cand not in used_charms:
                    used_charms.add(cand)
                    slot_name = cand
            elif isinstance(x_idx, int) and x_idx in (0, 1) and not is_charm:
                cand = f"Flask {x_idx + 1}"
                if cand not in used_flasks:
                    used_flasks.add(cand)
                    slot_name = cand
            if not slot_name:
                pool = CHARM_SLOTS if is_charm else FLASK_SLOTS
                used = used_charms if is_charm else used_flasks
                slot_name = next((c for c in pool if c not in used), None)
                if slot_name:
                    used.add(slot_name)
        else:
            slot_name = INVENTORY_SLOTS.get(inv_id.lower())
        if not slot_name:
            continue

        quality = 0
        defence_headers: list[str] = []
        spirit_prop = 0
        for prop in raw_eq.get("properties") or []:
            if not isinstance(prop, Mapping):
                continue
            pname = strip_inline_markup(str(prop.get("name") or "")).strip()
            vals = prop.get("values")
            val0 = (
                strip_inline_markup(str(vals[0][0]))
                if isinstance(vals, list) and vals and vals[0]
                else ""
            )
            if not val0:
                continue
            m_num = re.search(r"\d+", val0)
            if not m_num:
                continue
            n_val = int(m_num.group(0))
            if pname in {"品质", "Quality"}:
                quality = n_val
            elif pname in {"护甲", "护甲值", "Armour"} and n_val > 0:
                defence_headers.append(f"Armour: {n_val}")
            elif pname in {"闪避", "闪避值", "Evasion", "Evasion Rating"} and n_val > 0:
                defence_headers.append(f"Evasion: {n_val}")
            elif pname in {"能量护盾", "Energy Shield"} and n_val > 0:
                defence_headers.append(f"Energy Shield: {n_val}")
            elif pname in {"符文结界", "符文結界", "符文保護", "Runic Ward"} and n_val > 0:
                defence_headers.append(f"Runic Ward: {n_val}")
            elif pname in {"结界", "結界", "Ward"} and n_val > 0:
                defence_headers.append(f"Ward: {n_val}")
            elif (pname in {"精魂", "Spirit"} or prop.get("type") == 25) and n_val > 0:
                spirit_prop = n_val

        ws = weapon_set_for_slot(slot_name)
        if ws:
            weapon_spirit[ws] += spirit_prop
        else:
            shared_spirit += spirit_prop

        rune_names: list[str] = []
        eq_jewel_idx = 0
        for si in raw_eq.get("socketedItems") or []:
            if not isinstance(si, Mapping) or _is_granted_skill_socket(si, catalog):
                continue
            if _is_socketed_jewel(si):
                eq_jewel_idx += 1
                j_rar, j_title, j_base = _resolve_equipment_identity(si, catalog, base_gaps)
                j_imp = _extract_mod_lines(si.get("implicitMods"))
                j_exp = _extract_mod_lines(si.get("explicitMods"))
                j_lines = [
                    f"Rarity: {j_rar}",
                    j_title,
                    j_base if j_base in {"Diamond", "Emerald", "Ruby", "Sapphire"} else "Diamond",
                    f"Implicits: {len(j_imp)}",
                    *j_imp,
                    *j_exp,
                ]
                jid = next_item_id
                next_item_id += 1
                item_records.append((jid, "\n".join(j_lines)))
                slot_bindings.append((f"{slot_name} Jewel Socket {eq_jewel_idx}", jid))
            else:
                raw_aug = strip_inline_markup(
                    str(si.get("baseType") or si.get("typeLine") or si.get("name") or "")
                ).strip()
                aug_icon = str(si.get("icon") or "") or None
                if raw_aug or aug_icon:
                    aug_en = (
                        resolve_entity(raw_aug, category="augment", icon_url=aug_icon) or raw_aug
                    )
                    if aug_en:
                        rune_names.append(aug_en)

        raw_sockets = raw_eq.get("sockets") if isinstance(raw_eq.get("sockets"), list) else []
        non_jewel_sockets = sum(
            1 for s in raw_sockets if isinstance(s, Mapping) and s.get("type") != "jewel"
        )
        sock_count = max(non_jewel_sockets, len(rune_names))

        rune_mod_lines = _extract_mod_lines(raw_eq.get("runeMods"), prefix_tag="{enchant}{rune}")
        enchant_lines = _extract_mod_lines(raw_eq.get("enchantMods"), prefix_tag="{enchant}")
        eq_granted_skills = _parse_wegame_granted_skills(raw_eq, catalog)
        # The structured entry has the level. Drop only duplicate text for the same grant.
        structured = {name.lower() for name, _, _ in eq_granted_skills}
        implicit_lines = []
        for line in _extract_mod_lines(raw_eq.get("implicitMods")):
            if structured and (match := re.fullmatch(r"Grants Skill: (?:Level \d+ )?(.+)", line)):
                key = match[1].lower()
                if (triggers[key].name.lower() if key in triggers else key) in structured:
                    continue
            implicit_lines.append(line)
        implicit_lines.extend(dict.fromkeys(line for _, _, line in eq_granted_skills))
        all_implicits = [*rune_mod_lines, *enchant_lines, *implicit_lines]

        explicit_lines = [
            *_extract_mod_lines(raw_eq.get("fracturedMods"), prefix_tag="{fractured}"),
            *_extract_mod_lines(raw_eq.get("explicitMods")),
            *_extract_mod_lines(raw_eq.get("craftedMods"), prefix_tag="{crafted}"),
        ]

        ilvl = int(raw_eq.get("ilvl") or 0)
        item_lines = [f"Rarity: {rarity}", title, base_en, *defence_headers]
        if ilvl > 0:
            item_lines.append(f"Item Level: {ilvl}")
        if quality > 0:
            item_lines.append(f"Quality: {quality}")
        if sock_count > 0:
            item_lines.append("Sockets: " + " ".join(["S"] * sock_count))
            for r_idx in range(sock_count):
                r_nm = rune_names[r_idx] if r_idx < len(rune_names) else "None"
                item_lines.append(f"Rune: {r_nm}")
        item_lines.append(f"Implicits: {len(all_implicits)}")
        item_lines.extend(all_implicits)
        item_lines.extend(explicit_lines)
        if raw_eq.get("doubleCorrupted"):
            item_lines.append("Twice Corrupted")
        elif raw_eq.get("corrupted"):
            item_lines.append("Corrupted")

        item_id = next_item_id
        next_item_id += 1
        item_records.append((item_id, "\n".join(item_lines)))
        slot_bindings.append((slot_name, item_id))
        item_display_name = (
            f"{title}, {base_en}"
            if rarity not in {"NORMAL", "MAGIC"} and title != base_en
            else title
        )
        for en_sk, g_lvl, _grant_line in eq_granted_skills:
            granted_skill_sources.setdefault(en_sk.lower(), []).append(
                (item_id, slot_name, item_display_name, g_lvl)
            )

    raw_jewel_payload = (
        (bundle.get("jewels") or {}).get("jewel_data")
        if isinstance(bundle.get("jewels"), Mapping)
        else None
    )
    if isinstance(raw_jewel_payload, str) and raw_jewel_payload.strip():
        try:
            raw_jewel_list = json.loads(raw_jewel_payload)
        except json.JSONDecodeError:
            raw_jewel_list = []
    elif isinstance(raw_jewel_payload, list):
        raw_jewel_list = raw_jewel_payload
    else:
        raw_jewel_list = []

    unique_jewel_radii, base_jewel_radii = get_jewel_radius_defaults()
    allocated_set = set(all_tree_nodes)
    used_tree_sockets: set[int] = set()
    for slot_entry in raw_jewel_list:
        if not isinstance(slot_entry, Mapping) or not isinstance(slot_entry.get("jewel"), Mapping):
            continue
        jw = slot_entry["jewel"]
        raw_j_title = strip_inline_markup(
            str(jw.get("display_name") or jw.get("name") or "Jewel")
        ).strip()
        raw_j_base = strip_inline_markup(str(jw.get("name") or "Jewel")).strip()
        j_rar_num = int(jw.get("rarity") or 2)
        j_icon = str(jw.get("icon") or "") or None

        j_rarity = "UNIQUE" if j_rar_num in {3, 9, 14} else ("RARE" if j_rar_num == 2 else "MAGIC")
        j_title = raw_j_title
        if j_rarity == "UNIQUE":
            en_j = resolve_entity(raw_j_title, category="unique", icon_url=j_icon)
            if en_j:
                j_title = en_j
        j_base = resolve_entity(raw_j_base, category="base_item") or "Diamond"

        j_implicits: list[str] = []
        j_explicits: list[str] = []
        radius_header: str | None = None
        for md in jw.get("mod_descriptions") or []:
            if not isinstance(md, Mapping):
                continue
            md_type = int(md.get("type") or 0)
            for raw_val in md.get("values") or []:
                tr = canonical_item_modifier(str(raw_val))
                for ln in tr.splitlines():
                    clean_ln = ln.strip()
                    if not clean_ln:
                        continue
                    m_rad = re.fullmatch(
                        r"Upgrades radius to (Small|Medium|Large|Very Large)",
                        clean_ln,
                        re.IGNORECASE,
                    )
                    if m_rad:
                        radius_header = m_rad.group(1)
                    if md_type == 3:
                        j_implicits.append(
                            f"{{enchant}}{clean_ln}" if not clean_ln.startswith("{") else clean_ln
                        )
                    elif md_type == 2:
                        j_explicits.append(
                            f"{{desecrated}}{clean_ln}"
                            if not clean_ln.startswith("{")
                            else clean_ln
                        )
                    else:
                        j_explicits.append(clean_ln)

        if j_title == "Megalomaniac" and not j_explicits and not j_implicits and notes is not None:
            notes.append("WeGame 未返回妄想症（Megalomaniac）的天赋词缀，请在 PoB2 中手动补全。")
        if not radius_header:
            radius_header = unique_jewel_radii.get(j_title) or base_jewel_radii.get(j_base)

        j_lines = [f"Rarity: {j_rarity}", j_title, j_base]
        if int(jw.get("level") or 0) > 0:
            j_lines.append(f"Item Level: {int(jw['level'])}")
        if radius_header:
            j_lines.append(f"Radius: {radius_header}")
        j_lines.append(f"Implicits: {len(j_implicits)}")
        j_lines.extend(j_implicits)
        j_lines.extend(j_explicits)

        jid = next_item_id
        next_item_id += 1
        item_records.append((jid, "\n".join(j_lines)))

        m_sock = re.search(r"PassiveJewel_(\d+)", str(slot_entry.get("socket_id") or ""))
        sock_idx = int(m_sock.group(1)) if m_sock else -1
        target_nid: int | None = None
        if 0 <= sock_idx < len(jewel_slots):
            cand_nid = jewel_slots[sock_idx]
            if cand_nid not in used_tree_sockets:
                target_nid = cand_nid
                if cand_nid not in allocated_set:
                    all_tree_nodes.append(cand_nid)
                    allocated_set.add(cand_nid)
        if target_nid is not None:
            used_tree_sockets.add(target_nid)
            tree_socket_bindings.append((target_nid, jid))
        elif notes is not None:
            notes.append(f"珠宝 {j_title} 的插槽缺失或重复，已保存在物品栏，请手动镶嵌。")

    profile_skills = (
        ((bundle.get("roleProfile") or {}).get("skills") or [])
        if isinstance(bundle.get("roleProfile"), Mapping)
        else []
    )
    profile_rank: dict[str, int] = {}
    sorted_prof = sorted(
        [
            s
            for s in profile_skills
            if isinstance(s, Mapping) and s.get("name") and float(s.get("total_dps") or 0) > 0
        ],
        key=lambda s: float(s.get("total_dps") or 0),
        reverse=True,
    )
    for rank_i, s_entry in enumerate(sorted_prof):
        raw_p = re.sub(r"_player$", "", str(s_entry["name"]).lower())
        norm_p = re.sub(r"[^a-z0-9]", "", raw_p)
        if norm_p and norm_p not in profile_rank:
            profile_rank[norm_p] = max(15, 80 - rank_i * 15)

    spectre_ids: list[str] = []
    skill_groups_xml: list[str] = []
    seen_bare_actives: set[str] = set()
    option_grants = _option_grants()
    option_names = {name for nid in all_tree_nodes for name in option_grants.get(nid, ())}
    seen_options: set[tuple[Any, ...]] = set()
    best_group_idx = 1
    best_group_score = -10_000
    main_grant_set = None
    demanded_spirit = 0

    raw_skills = (bundle.get("skills") or {}).get("skills") or []
    unresolved_links: dict[str, None] = {}
    rename_map = _get_1_0_gem_reverse_rename_map()
    for raw_sk in raw_skills:
        if not isinstance(raw_sk, Mapping):
            continue
        sub_raw = [g for g in (raw_sk.get("socketedItems") or []) if isinstance(g, Mapping)]
        group = [raw_sk, *sub_raw]
        primary = _resolve_gem_entry(
            raw_sk, catalog, rename_map=rename_map, renamed_gems_1_0=renamed_gems_1_0
        )
        if not primary:
            if unrec := _gem_label(raw_sk):
                unmodeled_1_0.append(f"unknown_gem:{unrec}")
            if unrec or sub_raw:
                unresolved_links[_skill_link_note(group)] = None
            continue
        trigger = None if primary[2] else triggers.get(primary[1].lower())
        is_item_granted = raw_sk.get("inventoryId") is None or trigger is not None
        matched_grant: tuple[int, str, str] | None = None
        if is_item_granted:
            primary_b_lvl, _, _, _ = _extract_gem_level_quality_reservation(
                raw_sk.get("properties")
            )
            grant_name = trigger.name if trigger else primary[1]
            cands = granted_skill_sources.get(grant_name.lower())
            if cands:
                pick_i = next(
                    (i for i, (_, _, _, gl) in enumerate(cands) if gl == primary_b_lvl),
                    0,
                )
                g_iid, g_slot, g_name, _ = cands.pop(pick_i)
                matched_grant = (g_iid, g_slot, g_name)
        option = not matched_grant and primary[1].casefold() in option_names
        if not sub_raw and not matched_grant and not option:
            if primary[0] in seen_bare_actives:
                continue
            seen_bare_actives.add(primary[0])

        weapon_set = weapon_set_for_slot(matched_grant[1]) if matched_grant else None
        if option:
            raw_set = str(raw_sk.get("weaponSet") or raw_sk.get("weapon_set") or "")
            weapon_set = int(raw_set) if raw_set in ("1", "2", "3") else None
        links: list[tuple[str, int, int, int]] = []

        gem_xml_rows: list[str] = []
        active_names_in_group: list[str] = []
        incomplete = False
        for g_pos, g_obj in enumerate(group):
            resolved = (
                primary
                if g_pos == 0
                else _resolve_gem_entry(
                    g_obj, catalog, rename_map=rename_map, renamed_gems_1_0=renamed_gems_1_0
                )
            )
            if not resolved:
                incomplete = True
                if unrec_sub := _gem_label(g_obj):
                    unmodeled_1_0.append(f"unknown_gem:{unrec_sub}")
                continue
            gid, name_spec, is_sup, spec_id = resolved
            b_lvl, c_lvl, qual, sp_flat = _extract_gem_level_quality_reservation(
                g_obj.get("properties")
            )
            if g_pos == 0 and sp_flat and not is_item_granted:
                demanded_spirit += sp_flat
            if spec_id and spec_id not in spectre_ids:
                spectre_ids.append(spec_id)
            if not is_sup:
                active_names_in_group.append(name_spec)

            if option and g_pos:
                links.append((gid, b_lvl, c_lvl, qual))
            effect = None if is_sup else triggers.get(name_spec.lower())
            skill_id = ""
            if effect:
                name_spec = effect.name
                skill_id = effect.item_skill_id if g_pos == 0 and matched_grant else effect.skill_id
            gem_xml_rows.append(
                gem_xml(
                    name_spec,
                    b_lvl,
                    qual,
                    gem_id="" if effect else gid,
                    skill_id=skill_id,
                    enable_global=not effect,
                    corrupted=bool(g_obj.get("corrupted")) or bool(c_lvl),
                    corrupt_level=c_lvl,
                    minion=spec_id,
                    note=_gem_note(g_obj),
                )
            )

        if incomplete:
            unresolved_links[_skill_link_note(group)] = None

        if option and not incomplete:
            key = (
                primary[0],
                weapon_set,
                raw_sk.get("slot") or raw_sk.get("inventoryId"),
                tuple(sorted(links)),
            )
            if key in seen_options:
                continue
            seen_options.add(key)

        # Pick best active skill index within this socket group (e.g. Comet inside Meta trigger)
        main_active_idx = 1
        group_prof_bonus = 0
        for a_i, a_nm in enumerate(active_names_in_group, start=1):
            norm_a = re.sub(r"[^a-z0-9]", "", a_nm.lower())
            p_score = profile_rank.get(norm_a, 0)
            a_kind = catalog.gem_kind_by_en.get(a_nm.lower(), "active")
            if p_score > group_prof_bonus:
                group_prof_bonus = p_score
                main_active_idx = a_i
            elif group_prof_bonus == 0 and a_i > 1 and a_kind == "active":
                first_kind = catalog.gem_kind_by_en.get(active_names_in_group[0].lower(), "active")
                if first_kind in {"meta", "spirit"}:
                    main_active_idx = a_i

        chosen_active = (
            active_names_in_group[main_active_idx - 1] if active_names_in_group else primary[1]
        )
        chosen_kind = catalog.gem_kind_by_en.get(chosen_active.lower(), "active")
        is_utility = bool(
            re.search(
                r"\b(?:mark|curse|blink|shield|banner|conflux|remnants)\b",
                chosen_active,
                re.IGNORECASE,
            )
        )
        g_score = (
            (100 if chosen_kind == "active" else -30)
            + (-45 if is_utility else 0)
            + group_prof_bonus
            + len(gem_xml_rows) * 8
        )
        cur_group_idx = len(skill_groups_xml) + 1
        if g_score > best_group_score:
            best_group_score = g_score
            best_group_idx = cur_group_idx
            main_grant_set = weapon_set if matched_grant else None

        source = None
        slot = None
        if matched_grant:
            g_iid, slot, g_name = matched_grant
            source = f"Item:{g_iid}:{g_name}"
        skill_groups_xml.append(
            skill_xml(
                gem_xml_rows,
                main_active=main_active_idx,
                source=source,
                slot=slot,
                weapon_set=weapon_set,
            )
        )

    active_ws = main_grant_set or 1
    if not main_grant_set and demanded_spirit > 100 + shared_spirit + weapon_spirit[1]:
        active_ws = max(WEAPON_SETS, key=weapon_spirit.__getitem__)

    raw_quests = [str(q) for q in (tt.get("quest_stats") or []) if str(q).strip()]
    quest_inputs, broken_faces = _quest_config_inputs(
        raw_quests,
        catalog.quests,
        confirmed_vars=confirmed_quest_vars,
        choice_override_stats=choice_override_stats,
    )
    resolved_choice_vars = {var for var, typ, _val in quest_inputs if typ == "string"}
    for var, ov_lines in choice_override_stats.items():
        if var not in resolved_choice_vars:
            custom_override_mods.extend(ov_lines)
    unresolved_choice_quests = [
        q
        for q in present_choice_quests
        if q.config_var not in resolved_choice_vars and q.config_var not in choice_override_stats
    ]

    if custom_override_mods:
        quest_inputs.append(("customMods", "string", "\n".join(custom_override_mods)))
    author_notes = []
    if isinstance(bundle.get("notes"), str):
        author_notes.extend(_note_text(line) for line in bundle["notes"].splitlines())
    if unresolved_links:
        author_notes.extend(("WeGame 未完整导入的技能连接", *unresolved_links))
    if unresolved_choice_quests:
        labels = ", ".join(q.name for q in unresolved_choice_quests)
        author_notes.append(
            f"WeGame 未返回以下剧情多选奖励的具体选项（请在 PoB2 配置页核对）：{labels}"
        )
    if untranslated_choice_overrides:
        author_notes.append(
            "WeGame 剧情多选奖励存在未翻译词缀（请核对配置页）："
            + " / ".join(dict.fromkeys(untranslated_choice_overrides))
        )
    text = "\n".join(author_notes)
    xml = serialize_pob2_xml(
        level=level,
        class_name=class_name,
        ascendancy=ascendancy,
        character_name=char_name,
        main_group=best_group_idx,
        spectres=spectre_ids,
        config=config_xml(quest_inputs, broken_faces),
        # talent_tree.quest_stats supplies the rewards. Missing stats give no proof of completion.
        preserve_quest_rewards=True,
        items=items_xml(item_records, slot_bindings, active_ws),
        skills=skill_groups_xml,
        tree=tree_xml(
            version=tree_version,
            class_id=cls_idx,
            ascendancy_id=asc_id,
            class_internal=str(cls_internal),
            ascendancy_internal=asc_internal,
            nodes=all_tree_nodes,
            weapon_sets=set_nodes,
            sockets=tree_socket_bindings,
            attributes=(str_nodes, dex_nodes, int_nodes),
        ),
        unmodeled=unmodeled_1_0,
        renamed_gems=renamed_gems_1_0,
        author_notes=text if len(text) <= 8192 else text[:8191] + "…",
    )

    if notes is not None:
        notes.append(
            "已直接从 WeGame 公开角色分享读取装备、天赋、珠宝与技能。"
            "游戏公开接口不返回持续精魂技能的右键开关状态，默认全部开启；若未保留精魂为负，请关闭备用的持续增益。"
        )
        if base_gaps:
            notes.append(
                "以下装备底材未能精确匹配，基底隐式词缀可能不准确：" + "、".join(base_gaps)
            )
        if unmodeled_1_0:
            notes.append(
                "包含本地 PoB2 暂未原生建模的 1.0 元素（已自动安全回退）："
                + "、".join(dict.fromkeys(unmodeled_1_0))
            )
        if unresolved_choice_quests:
            labels = "、".join(q.name for q in unresolved_choice_quests)
            notes.append(
                "WeGame 未返回以下剧情多选奖励的具体选择"
                f"（未自动猜测，请在 PoB2 Config 页核对）：{labels}。"
            )
        if untranslated_choice_overrides:
            notes.append(
                "以下剧情多选奖励词缀未能自动翻译，请在 PoB2 Config 页核对："
                + "、".join(dict.fromkeys(untranslated_choice_overrides))
            )
    return xml, char_name


def wegame_bundle_to_pob2_code(
    bundle: Mapping[str, Any],
    *,
    notes: list[str] | None = None,
) -> tuple[str, str]:
    xml_str, char_name = wegame_bundle_to_pob2_xml(bundle, notes=notes)
    code = base64.urlsafe_b64encode(zlib.compress(xml_str.encode("utf-8"))).decode("ascii")
    return code, char_name
