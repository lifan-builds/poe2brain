# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    BuildStats,
    VaalLimbAudit,
)
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.hc_audit import _to_zh_locale

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


@lru_cache(maxsize=1)
def _load_lineage_support_index() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_id_lower -> canonical_name, by_name_lower -> canonical_name)` for SQLite
    Lineage Support gems (`max_copies_per_char = 1`).
    """
    by_id: dict[str, str] = {}
    by_name: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT id, name FROM gems "
            "WHERE max_copies_per_char = 1 OR gem_kind = 'lineage_support'"
        )
    for row in rows:
        canonical = str(row["name"] or "").strip()
        if not canonical:
            continue
        gid = str(row["id"] or "").strip().lower()
        if gid:
            by_id[gid] = canonical
        by_name[canonical.lower()] = canonical
    return by_id, by_name


def _detect_duplicate_lineage_supports(
    skills_block: Mapping[str, Any] | None,
) -> list[tuple[str, list[str]]]:
    """Detect PoE2 Lineage Support gems (`max_copies_per_char = 1`) equipped more than once."""
    if not isinstance(skills_block, Mapping):
        return []
    by_id, by_name = _load_lineage_support_index()
    occurrences: dict[str, list[str]] = {}
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        g_idx = grp.get("index")
        grp_label = str(grp.get("mainActiveSkillName") or "").strip()
        if not grp_label:
            for g in grp.get("gems") or []:
                if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport"):
                    grp_label = str(g.get("name") or g.get("nameSpec") or "").strip()
                    if grp_label:
                        break
        if not grp_label:
            grp_label = str(grp.get("label") or f"Group #{g_idx or '?'}").strip()
        loc_tag = f"#{g_idx} {grp_label}" if g_idx is not None else grp_label

        for gem in grp.get("gems") or []:
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            canonical: str | None = None
            for id_key in ("gemId", "gameId", "skillId"):
                raw_id = str(gem.get(id_key) or "").strip().lower()
                if raw_id and raw_id in by_id:
                    canonical = by_id[raw_id]
                    break
            if canonical is None:
                for nm_key in ("name", "nameSpec"):
                    raw_nm = str(gem.get(nm_key) or "").strip().lower()
                    if raw_nm and raw_nm in by_name:
                        canonical = by_name[raw_nm]
                        break
            if canonical is None and gem.get("isLineage"):
                raw_nm = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if raw_nm:
                    canonical = raw_nm
            if canonical is not None:
                occurrences.setdefault(canonical, []).append(loc_tag)

    return [(name, locs) for name, locs in sorted(occurrences.items()) if len(locs) >= 2]


_BONDED_LINE_RE = re.compile(
    r"^\s*(?:\{[^}]+\}\s*)*(?:\[[^\]]*\|)?(?:bonded|羁绊|绑定)(?:\])?\s*[:：]",
    re.IGNORECASE,
)

_CHARM_SLOT_RE = re.compile(r"^charm\s*[1-6]$", re.IGNORECASE)

_UNIQUE_CHARM_NAMES: frozenset[str] = frozenset(
    {
        "arakaali's gift",
        "beira's anguish",
        "the black cat",
        "breath of the mountains",
        "the fall of the axe",
        "for utopia",
        "forsaken bangle",
        "nascent hope",
        "ngamahu's chosen",
        "rite of passage",
        "sanguis heroum",
        "valako's roar",
    }
)

_CHARM_PRESERVE_RE = re.compile(
    r"(?:"
    r"charges?\s+per\s+second|"
    r"gain\s+(?:a\s+|\d+\s+)?charge|"
    r"charges?\s+gained|"
    r"charges?\s+(?:used|per\s+use)|"
    r"(?:power|frenzy|endurance)\s+charge|"
    r"\brage\b|\bonslaught\b|consecrated\s+ground|ignited\s+ground|"
    r"possessed\s+by|unlucky|recouped|energy\s+shield\s+recharge|"
    r"defend\s+with|rarity\s+of\s+items|rare\s+or\s+unique\s+enemy|"
    r"充能|暴击球|狂怒球|耐力球|能量球|怒火|猛攻|奉献地面|点燃地面|附身|不幸|护盾充能|稀有度|稀有或传奇"
    r")",
    re.IGNORECASE,
)

_MUNDANE_CHARM_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Generic EN ailment/defensive triggers on ordinary charms
    re.compile(
        r"^used\s+when\s+you\s+(?:become|start|are\s+affected\s+by)\s+"
        r"(?:a\s+)?(?:frozen|bleeding|poisoned|ignited|shocked|stunned|cursed|slow|chilled|maimed|hindered|blinded)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^used\s+when\s+you\s+take\s+(?:fire|cold|lightning|chaos|elemental|physical)\s+"
        r"damage\s+from\s+a\s+hit\b",
        re.IGNORECASE,
    ),
    # Generic EN Guard / ailment immunity / flat life-mana recovery affixes on charms
    re.compile(r"^(?:also\s+)?grants?\s+\+?\d+(?:\s*[-–]\s*\d+)?\s+guard\b", re.IGNORECASE),
    re.compile(
        r"^(?:you\s+are\s+)?immune\s+to\s+(?:freeze|bleeding|poison|ignite|shock|chill|curses?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^cannot\s+be\s+stunned\b", re.IGNORECASE),
    re.compile(r"^your\s+speed\s+is\s+unaffected\s+by\s+slows?\b", re.IGNORECASE),
    re.compile(
        r"^recover\s+\d+(?:\s*[-–]\s*\d+)?\s+(?:life|mana)\s+when\s+used\b",
        re.IGNORECASE,
    ),
    # Generic CJK defensive/ailment/Guard charm triggers & effects
    re.compile(
        r"^(?:当)?你(?:被|陷入|开始|受到)(?:冰冻|流血|中毒|点燃|感电|晕眩|眩晕|诅咒|减速|冰缓).*时使用"
    ),
    re.compile(r"^(?:当)?你受到(?:火焰|冰霜|闪电|混沌|元素|物理)(?:击中)?伤害时使用"),
    re.compile(
        r"^(?:额外|同时)?(?:获得|提供)\s*\+?\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:护卫|守卫|防卫)"
    ),
    re.compile(r"^免疫(?:冰冻|流血|中毒|点燃|感电|冰缓|诅咒)"),
    re.compile(r"^无法被(?:晕眩|眩晕)"),
    re.compile(r"^使用时(?:恢复|回复)\s*\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:生命|魔力)"),
)


def _is_bonded_modifier_line(line: str) -> bool:
    return bool(_BONDED_LINE_RE.match(str(line or "")))


@lru_cache(maxsize=1)
def _load_bonded_augment_index() -> dict[str, str]:
    """Return `{augment_name_lower: augment_type}` for PoE2 augments carrying Bonded modifiers."""
    index: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT name, augment_type FROM augments "
            "WHERE bonded_effects_json IS NOT NULL "
            "AND bonded_effects_json NOT IN ('', '{}', '[]')"
        )
    for row in rows:
        name = str(row["name"] or "").strip()
        if name:
            index[name.lower()] = str(row["augment_type"] or "").strip()
    return index


def _item_has_fox_idol(item: Mapping[str, Any]) -> bool:
    for rune in item.get("runes") or ():
        r_low = str(rune or "").strip().lower()
        if "fox idol" in r_low or "狐狸雕像" in r_low:
            return True
    for field in ("name", "title", "baseName"):
        v_low = str(item.get(field) or "").strip().lower()
        if "fox idol" in v_low or "狐狸雕像" in v_low:
            return True
    raw_low = str(item.get("raw") or "").lower()
    return (
        "idols socketed in this item gain the benefits of their bonded modifiers" in raw_low
        or "fox idol" in raw_low
        or "狐狸雕像" in raw_low
    )


def _has_shaman_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
) -> bool:
    """Return True when character-wide Bonded unlock (Shaman Wisdom of the Maji) is active."""
    alloc_asc: set[str] = {n.strip().lower() for n in sust_stats.ascendancy_notables if n}
    alloc_notables: set[str] = {n.strip().lower() for n in sust_stats.notables if n}
    if isinstance(tree_info, Mapping):
        for node in tree_info.get("ascendancyNodes") or ():
            if not isinstance(node, Mapping):
                continue
            nm = str(node.get("name") or "").strip().lower()
            if nm:
                alloc_asc.add(nm)
            for sd in node.get("stats") or ():
                if "gain the benefits of bonded modifiers" in str(sd).lower():
                    return True
    if "wisdom of the maji" in alloc_asc or "wisdom of the maji" in alloc_notables:
        return True
    asc_name = (sust_stats.ascendancy_name or "").strip().lower()
    return asc_name in ("shaman", "萨满") and not alloc_asc


def _detect_inactive_bonded_items(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
) -> list[str]:
    """Return formatted item labels carrying inactive Bonded runes/idols on non-Shaman builds.

    Idols socketed in the same item as a Fox Idol are active and excluded; other items without
    Fox Idol (or non-Idol Bonded runes on non-Shaman) are flagged.
    """
    if _has_shaman_bonded_unlock(sust_stats, tree_info):
        return []

    bonded_idx = _load_bonded_augment_index()
    unparsed_bonded_slots: set[str] = set()
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        src = str(entry.get("source") or "").strip()
        line_str = str(entry.get("line") or "")
        if src and src != "Custom modifiers" and _is_bonded_modifier_line(line_str):
            unparsed_bonded_slots.add(src)

    flagged: list[str] = []
    seen_slots: set[str] = set()
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        if not slot_nm or slot_nm in seen_slots:
            continue
        has_fox = _item_has_fox_idol(it)
        inactive_runes: list[str] = []
        for rune in it.get("runes") or ():
            r_str = str(rune or "").strip()
            if not r_str:
                continue
            aug_type = bonded_idx.get(r_str.lower())
            if aug_type is None:
                continue
            if has_fox and aug_type.lower() == "idol":
                continue
            inactive_runes.append(r_str)

        has_raw_bonded = not has_fox and (
            slot_nm in unparsed_bonded_slots
            or any(_is_bonded_modifier_line(ln) for ln in str(it.get("raw") or "").splitlines())
        )
        if inactive_runes or has_raw_bonded:
            seen_slots.add(slot_nm)
            title = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            if inactive_runes:
                flagged.append(f"{slot_nm} ({title}: {', '.join(inactive_runes)})")
            else:
                flagged.append(f"{slot_nm} ({title})")
    return flagged


_VAAL_LIMB_SLOTS: frozenset[str] = frozenset({"Arm 1", "Arm 2", "Leg 1", "Leg 2"})
_VAAL_LIMB_SLOT_XML_RE = re.compile(
    r'(<Slot\b[^>]*?\bname="(?:Arm [12]|Leg [12])"[^>]*?\bitemId=")(\d+)(")'
    r'|(<Slot\b[^>]*?\bitemId=")(\d+)("[^>]*?\bname="(?:Arm [12]|Leg [12])")',
    re.IGNORECASE,
)


def _detect_vaal_limbs(items: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Return `[(slot, display_name), ...]` for equipped Vaal Incursion prosthetic limbs."""
    limbs: list[tuple[str, str]] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        item_type = str(it.get("type") or "").strip().lower()
        if slot_nm in _VAAL_LIMB_SLOTS or item_type == "transcendent limb":
            name = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            limbs.append((slot_nm, name))
    return limbs


def _strip_vaal_limbs_from_xml(xml_text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return f"{match.group(1)}0{match.group(3)}"
        return f"{match.group(4)}0{match.group(6)}"

    return _VAAL_LIMB_SLOT_XML_RE.sub(_repl, xml_text)


def _simulate_vaal_limb_death_loss(
    service: BuildService,
    slot: str,
    raw_stats: BuildStats,
    limbs: Sequence[tuple[str, str]],
    *,
    lang: str | None = None,
) -> VaalLimbAudit:
    """Measure DPS/EHP loss when equipped Vaal Incursion limbs are destroyed on death."""
    equipped_labels = [f"{s}: {nm}" for s, nm in limbs]
    dps_loss: float | None = None
    dps_loss_pct: float | None = None
    ehp_loss: float | None = None
    ehp_loss_pct: float | None = None

    try:
        exported = service.bridge.call("export_build_xml", {"slot": slot})
        orig_xml = str(exported.get("xml") or "")
        if orig_xml:
            stripped_xml = _strip_vaal_limbs_from_xml(orig_xml)
            if stripped_xml != orig_xml:
                with service._scratch_slot(slot, prefix="vaallimb", restore_slot=slot) as tmp:
                    service.bridge.call(
                        "load_build_xml",
                        {"slot": tmp, "xml": stripped_xml},
                    )
                    no_limb_stats = service.get_stats(slot=tmp)
                base_dps = raw_stats.effective_dps
                after_dps = no_limb_stats.effective_dps
                dps_loss = round(max(0.0, base_dps - after_dps), 2)
                dps_loss_pct = round((dps_loss / base_dps) * 100.0, 2) if base_dps > 0.0 else 0.0
                base_ehp = raw_stats.total_ehp
                after_ehp = no_limb_stats.total_ehp
                ehp_loss = round(max(0.0, base_ehp - after_ehp), 2)
                ehp_loss_pct = round((ehp_loss / base_ehp) * 100.0, 2) if base_ehp > 0.0 else 0.0
    except (Pob2BridgeError, OSError, ValueError):
        pass

    zh = is_zh_language(lang)
    limb_list_str = ", ".join(equipped_labels)
    if dps_loss is not None and dps_loss_pct is not None:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁"
                f"（失去后预计损失 {dps_loss:,.0f} 秒伤 / -{dps_loss_pct:.1f}%，"
                f"有效生命 -{ehp_loss or 0.0:,.0f} / -{ehp_loss_pct or 0.0:.1f}%）。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                f"permanently destroyed on death (drops DPS by -{dps_loss:,.0f} / "
                f"-{dps_loss_pct:.1f}%, EHP by -{ehp_loss or 0.0:,.0f} / "
                f"-{ehp_loss_pct or 0.0:.1f}%)."
            )
    else:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                "permanently destroyed on death in PoE2."
            )

    return VaalLimbAudit(
        equipped_limbs=equipped_labels,
        limb_count=len(limbs),
        dps_loss_on_death=dps_loss,
        dps_loss_pct=dps_loss_pct,
        ehp_loss_on_death=ehp_loss,
        ehp_loss_pct=ehp_loss_pct,
        summary=summary,
    )


def _has_fox_idol_equipped(items: Sequence[Mapping[str, Any]]) -> bool:
    return any(isinstance(it, Mapping) and _item_has_fox_idol(it) for it in items)


def _has_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """Return True when Bonded rune/idol modifiers are actually active on this build."""
    if _has_fox_idol_equipped(items):
        return True
    return _has_shaman_bonded_unlock(sust_stats, tree_info)


def _is_mundane_charm_unparsed_line(
    source: str,
    item_name: str | None,
    line: str,
    item_by_slot: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Return True for mundane non-unique Charm 1..6 red-text lines that add audit noise."""
    if not _CHARM_SLOT_RE.match(source.strip()):
        return False

    slot_item = item_by_slot.get(source.strip().lower())
    if slot_item is not None and str(slot_item.get("rarity") or "").strip().upper() == "UNIQUE":
        return False

    name_low = str(item_name or "").strip().lower()
    if any(uname in name_low for uname in _UNIQUE_CHARM_NAMES):
        return False

    cleaned = str(line or "").strip()
    if not cleaned:
        return False
    if _CHARM_PRESERVE_RE.search(cleaned):
        return False
    return any(pat.search(cleaned) for pat in _MUNDANE_CHARM_PATTERNS)


def _filter_unparsed_modifiers(
    raw_unparsed: Sequence[Any],
    *,
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Read-only filter silencing inactive non-Shaman Bonded lines and mundane Charm 1..6 noise."""
    bonded_active = _has_bonded_unlock(sust_stats, tree_info, items)
    item_by_slot: dict[str, Mapping[str, Any]] = {
        str(it.get("slot") or "").strip().lower(): it
        for it in items
        if isinstance(it, Mapping) and it.get("slot")
    }
    kept: list[dict[str, Any]] = []
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        source = str(entry.get("source") or "")
        item_name = entry.get("item_name")
        line = str(entry.get("line") or "")
        if not bonded_active and source != "Custom modifiers" and _is_bonded_modifier_line(line):
            continue
        if _is_mundane_charm_unparsed_line(
            source,
            str(item_name) if item_name is not None else None,
            line,
            item_by_slot,
        ):
            continue
        kept.append(dict(entry))
    return kept


def _detect_reverie_constant_life_flask(
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
    *,
    lua_flag: bool = False,
) -> tuple[bool, str | None]:
    """Detect Reverie-style constant non-unique Life Flask mechanic + non-unique Life Flask."""
    has_reverie_mechanic = lua_flag
    non_unique_life_flask: str | None = None

    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        name = str(it.get("name") or "").strip()
        title = str(it.get("title") or "").strip()
        base_name = str(it.get("baseName") or "").strip()
        rarity = str(it.get("rarity") or "").strip().upper()
        raw_low = str(it.get("raw") or "").lower()
        combined_low = f"{name} {title} {base_name}".lower()

        if "non-unique life flasks apply their effects constantly" in raw_low or (
            rarity == "UNIQUE" and ("reverie" in combined_low or "遐想" in combined_low)
        ):
            has_reverie_mechanic = True

        if slot_nm.startswith("Flask") and rarity != "UNIQUE":
            if "life flask" in combined_low or "生命药剂" in combined_low:
                non_unique_life_flask = name or base_name or slot_nm

    if not has_reverie_mechanic:
        for entry in raw_unparsed:
            if not isinstance(entry, Mapping):
                continue
            line_low = str(entry.get("line") or "").lower()
            if "non-unique life flasks apply their effects constantly" in line_low:
                has_reverie_mechanic = True
                break

    if has_reverie_mechanic and non_unique_life_flask is not None:
        return True, non_unique_life_flask
    return False, None


def _find_equipped_herbalism(skills_block: Mapping[str, Any] | None) -> str | None:
    if not isinstance(skills_block, Mapping):
        return None
    for grp in skills_block.get("socketGroups") or ():
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        for gem in grp.get("gems") or ():
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
            if gname.lower().startswith("herbalism"):
                return gname
    return None
