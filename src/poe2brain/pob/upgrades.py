# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    BuildSlotComparison,
    BuildStats,
    EquipmentSlotDiff,
    GoldRespecEstimate,
    ItemEvalReport,
    ItemUpgradeDiff,
    SkillGroupDiff,
    SlotStatWeights,
    StatWeightEntry,
    SwapSafety,
)
from poe2brain.models.common import Poe2Model
from poe2brain.models.trade import CraftVsBuyVerdict, TradeListing
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.slots import EQUIPMENT_SLOTS, normalize_slot_name

if TYPE_CHECKING:
    from poe2brain.models.items import ParsedItem, ParsedMod
    from poe2brain.pob.guide_text import GuideTextSpec
    from poe2brain.pob.service import BuildService


# Exact PoE2 GoldRespecPrices.dat (Levels 1..100) from PoB2 Data/Misc.lua.
GOLD_RESPEC_PRICES: tuple[int, ...] = (
    15,
    19,
    25,
    31,
    39,
    46,
    60,
    73,
    85,
    98,
    113,
    128,
    145,
    163,
    182,
    211,
    225,
    241,
    257,
    273,
    290,
    308,
    326,
    344,
    364,
    384,
    404,
    425,
    447,
    470,
    493,
    517,
    542,
    567,
    593,
    620,
    648,
    676,
    706,
    736,
    767,
    799,
    832,
    866,
    900,
    936,
    973,
    1010,
    1049,
    1089,
    1130,
    1172,
    1215,
    1259,
    1304,
    1351,
    1399,
    1448,
    1498,
    1550,
    1603,
    1657,
    1713,
    1770,
    1829,
    1889,
    1950,
    2014,
    2078,
    2145,
    2213,
    2282,
    2354,
    2427,
    2502,
    2578,
    2657,
    2737,
    2820,
    2904,
    3089,
    3281,
    3480,
    3686,
    3899,
    4120,
    4349,
    4585,
    4829,
    5081,
    5509,
    5952,
    6412,
    6889,
    7383,
    7895,
    8425,
    8974,
    9542,
    10129,
)

ASCENDANCY_RESPEC_MULTIPLIER: int = 5
ATLAS_PASSIVE_RESPEC_GOLD: int = 5000


def estimate_poe2_gold_respec(
    level: int,
    *,
    refunded_passives: int = 0,
    refunded_ascendancy: int = 0,
    allocated_new: int = 0,
) -> GoldRespecEstimate:
    """Compute exact PoE2 Gold respec cost (Orbs of Regret do not exist in PoE2)."""
    clamped_lvl = max(1, min(100, int(level)))
    per_passive = GOLD_RESPEC_PRICES[clamped_lvl - 1]
    per_asc = per_passive * ASCENDANCY_RESPEC_MULTIPLIER
    ref_p = max(0, int(refunded_passives))
    ref_a = max(0, int(refunded_ascendancy))
    alloc_n = max(0, int(allocated_new))
    total_gold = ref_p * per_passive + ref_a * per_asc
    note = (
        f"Level {clamped_lvl}: {per_passive:,} Gold/passive refund, "
        f"{per_asc:,} Gold/Ascendancy refund (5x); allocating unspent points costs 0 Gold "
        "(Orbs of Regret do not exist in PoE2)."
    )
    return GoldRespecEstimate(
        character_level=clamped_lvl,
        gold_per_passive_point=per_passive,
        gold_per_ascendancy_point=per_asc,
        refunded_passive_points=ref_p,
        refunded_ascendancy_points=ref_a,
        allocated_new_points=alloc_n,
        total_gold_cost=total_gold,
        atlas_respec_gold_per_point=ATLAS_PASSIVE_RESPEC_GOLD,
        note=note,
    )


class LiveUpgradeCandidate(Poe2Model):
    rank: int
    finishing_plan: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    dps_gain_per_divine: float | None = Field(default=None, exclude_if=lambda v: v is None)
    ehp_gain_per_divine: float | None = Field(default=None, exclude_if=lambda v: v is None)
    pareto_optimal: bool = False
    best_value: bool = False
    listing: TradeListing
    trade_url: str
    upgrade_diff: ItemUpgradeDiff
    raw_full_dps_delta: float | None = None
    raw_total_ehp_delta: float | None = None
    top_off_applied: list[str] = Field(default_factory=list)
    top_off_cost_exalted: float = 0.0
    effective_total_cost_exalted: float | None = None
    dps_gain_per_exalted: float | None = None
    ehp_gain_per_exalted: float | None = None
    warnings: list[str] = Field(default_factory=list)


class LiveSlotUpgradeReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    build_slot: str = "main"
    equipment_slot: str
    metric: str = "FullDPS"
    max_price_exalted: float | None = None
    securable_only: bool = True
    normalize_craft_topoff: bool = True
    query_id: str | None = None
    trade_url: str | None = None
    total_market_matches: int = 0
    slot_weights: SlotStatWeights
    best_under_cap_id: str | None = None
    best_value_id: str | None = None
    candidates: list[LiveUpgradeCandidate] = Field(default_factory=list)
    craft_vs_buy: CraftVsBuyVerdict | None = Field(default=None, exclude_if=lambda v: v is None)
    unfinished: dict[str, Any] | None = Field(default=None, exclude_if=lambda value: value is None)
    warnings: list[str] = Field(default_factory=list)


_RAW_SPIRIT_PROP_RE = re.compile(r"^Spirit:\s*(\d+)", re.IGNORECASE | re.MULTILINE)
_RAW_SPIRIT_MOD_RE = re.compile(r"(?<!-)\+(\d+)\s+to\s+Spirit\b", re.IGNORECASE)
_MANGLED_LABEL_RE = re.compile(r"\?{2,}|\ufffd")


def _extract_item_nameplate(item_text: str | None) -> tuple[str | None, str | None]:
    """Extract `(title, base_name)` from PoB2 or clipboard item text preserving UTF-8."""
    if not item_text:
        return None, None
    lines = [ln.strip() for ln in item_text.replace("\r\n", "\n").splitlines()]
    rarity_idx: int | None = None
    for idx, ln in enumerate(lines):
        if ln.lower().startswith("rarity:"):
            rarity_idx = idx
            break
    if rarity_idx is None:
        return None, None
    nameplate: list[str] = []
    for ln in lines[rarity_idx + 1 :]:
        if not ln:
            continue
        if ln == "--------" or ":" in ln:
            break
        nameplate.append(ln)
        if len(nameplate) >= 2:
            break
    if len(nameplate) >= 2:
        return nameplate[0], nameplate[1]
    if len(nameplate) == 1:
        return nameplate[0], None
    return None, None


def _clean_candidate_label(
    raw_label: Any,
    item_text: str | None,
    *,
    base_name: Any = None,
) -> str | None:
    """Replace Lua ASCII-sanitized `?`-mangled labels with the clean UTF-8 item title."""
    lbl_str = str(raw_label).strip() if raw_label not in (None, "") else None
    if lbl_str and not _MANGLED_LABEL_RE.search(lbl_str):
        return lbl_str
    title, parsed_base = _extract_item_nameplate(item_text)
    base_str = parsed_base
    if not base_str and base_name not in (None, ""):
        cand_base = str(base_name).strip()
        if cand_base and not _MANGLED_LABEL_RE.search(cand_base):
            base_str = cand_base
    if title and base_str and title != base_str:
        return f"{title}, {base_str}"
    if title:
        return title
    if base_str:
        return base_str
    return lbl_str


def _equipped_slot_spirit(
    service: BuildService,
    slot_name: str,
    build_slot: str,
    items: Sequence[Mapping[str, Any]],
) -> int:
    equipped = next(
        (it for it in items if isinstance(it, Mapping) and str(it.get("slot") or "") == slot_name),
        None,
    )
    if equipped is None:
        return 0

    item_names = {
        str(equipped.get(k) or "").strip()
        for k in ("name", "title")
        if str(equipped.get(k) or "").strip()
    }
    slot_tag = f"({slot_name})"
    explain_calc = getattr(service, "explain_calc", None)
    if callable(explain_calc):
        try:
            cb = explain_calc("Spirit", slot=build_slot)
            total = 0.0
            for mod in cb.modifiers:
                if mod.stat_name != "Spirit" or mod.mod_type != "BASE":
                    continue
                if not isinstance(mod.value, (int, float)):
                    continue
                label = mod.source_label.strip()
                if slot_tag in label or label in item_names:
                    total += float(mod.value)
            if total > 0:
                return int(round(total))
        except (OSError, RuntimeError, ValueError):
            pass

    raw_text = str(equipped.get("raw") or "")
    if not raw_text:
        return 0
    prop_match = _RAW_SPIRIT_PROP_RE.search(raw_text)
    prop_val = int(prop_match.group(1)) if prop_match else 0
    mod_sum = sum(int(m.group(1)) for m in _RAW_SPIRIT_MOD_RE.finditer(raw_text))
    return prop_val + mod_sum if prop_val else mod_sum


def _to_item_upgrade_diff(
    raw: Mapping[str, Any],
    *,
    item_text: str | None = None,
    price_exalted: float | None = None,
) -> ItemUpgradeDiff:
    before = raw.get("before") or {}
    after = raw.get("after") or {}
    delta = raw.get("delta") or {}
    pct = raw.get("pctChange") or {}

    full_before = float(before["EffectiveDPS"])
    full_after = float(after["EffectiveDPS"])
    full_delta = full_after - full_before
    full_pct = float(pct["EffectiveDPS"])

    ehp_delta = float(delta.get("TotalEHP") or 0.0)
    dps_per_ex: float | None = None
    ehp_per_ex: float | None = None
    if price_exalted is not None and price_exalted > 0:
        dps_per_ex = round(full_delta / price_exalted, 4)
        ehp_per_ex = round(ehp_delta / price_exalted, 4)

    warnings = [str(w) for w in (raw.get("warnings") or []) if str(w).strip()]
    sp_before_raw = before.get("SpiritUnreserved")
    spirit_unreserved_before: int | None = (
        int(round(float(sp_before_raw))) if sp_before_raw is not None else None
    )
    sp_after_raw = after.get("SpiritUnreserved")
    spirit_unreserved_after: int | None = (
        int(round(float(sp_after_raw))) if sp_after_raw is not None else None
    )
    spirit_already_overflowing = (
        spirit_unreserved_before is not None and spirit_unreserved_before < 0
    )
    if spirit_unreserved_after is not None:
        if spirit_unreserved_before is not None:
            breaks_spirit = (spirit_unreserved_after < 0) and (
                spirit_unreserved_before >= 0 or spirit_unreserved_after < spirit_unreserved_before
            )
        else:
            breaks_spirit = spirit_unreserved_after < 0
    else:
        breaks_spirit = any("insufficient spirit" in w.lower() for w in warnings)

    uncaps_resists = False
    saw_any_resist = False
    for elem in ("Fire", "Cold", "Lightning"):
        b_miss = before.get(f"Missing{elem}Resist")
        a_miss = after.get(f"Missing{elem}Resist")
        if b_miss is not None and a_miss is not None:
            saw_any_resist = True
            if float(a_miss) > 0.0 and float(a_miss) > float(b_miss):
                uncaps_resists = True
                break
        else:
            b_res = before.get(f"{elem}Resist")
            a_res = after.get(f"{elem}Resist")
            if a_res is not None:
                saw_any_resist = True
                if float(a_res) < 75.0 and (b_res is None or float(a_res) < float(b_res)):
                    uncaps_resists = True
                    break
    if not saw_any_resist:
        uncaps_resists = any("resistance uncapped" in w.lower() for w in warnings)

    breaks_attrs = any("unmet " in w.lower() and "requirement" in w.lower() for w in warnings)
    for attr_key, attr_label in (
        ("Str", "Strength"),
        ("Dex", "Dexterity"),
        ("Int", "Intelligence"),
    ):
        a_have = after.get(attr_key)
        a_req = after.get(f"Req{attr_key}")
        if a_have is None or a_req is None:
            continue
        a_have_i = int(round(float(a_have)))
        a_req_i = int(round(float(a_req)))
        a_def = max(0, a_req_i - a_have_i)
        b_have = before.get(attr_key)
        b_req = before.get(f"Req{attr_key}")
        if b_have is not None and b_req is not None:
            b_def = max(0, int(round(float(b_req))) - int(round(float(b_have))))
        else:
            b_def = 0
        if a_def > 0 and (b_def == 0 or a_def > b_def):
            breaks_attrs = True
            if not any("unmet " in w.lower() and attr_label.lower() in w.lower() for w in warnings):
                warnings.append(
                    f"Unmet build {attr_label} requirement after swap "
                    f"({a_req_i} required, {a_have_i} available)"
                )

    granted = raw.get("grantedSkill") if isinstance(raw.get("grantedSkill"), dict) else {}
    lost_skill = raw.get("mainSkillLost")
    loses_main_skill = isinstance(lost_skill, str) and bool(lost_skill)

    is_brick = breaks_spirit or uncaps_resists or breaks_attrs or loses_main_skill

    cand_info = raw.get("candidate") or {}
    raw_label = raw.get("label") or cand_info.get("name") or raw.get("id")
    label = _clean_candidate_label(
        raw_label,
        item_text,
        base_name=cand_info.get("baseName"),
    )

    return ItemUpgradeDiff(
        equipment_slot=str(raw.get("targetSlot") or "Unknown"),
        candidate_label=label,
        candidate_item_text=item_text,
        price_exalted=price_exalted,
        full_dps_before=full_before,
        full_dps_after=full_after,
        full_dps_delta=full_delta,
        full_dps_pct=full_pct,
        total_dps_before=float(before.get("TotalDPS") or 0.0),
        total_dps_after=float(after.get("TotalDPS") or 0.0),
        total_dps_pct=float(pct.get("TotalDPS") or 0.0),
        total_ehp_before=float(before.get("TotalEHP") or 0.0),
        total_ehp_after=float(after.get("TotalEHP") or 0.0),
        total_ehp_delta=ehp_delta,
        total_ehp_pct=float(pct.get("TotalEHP") or 0.0),
        life_delta=float(delta.get("Life") or 0.0),
        es_delta=float(delta.get("EnergyShield") or 0.0),
        mana_delta=float(delta.get("Mana") or 0.0),
        spirit_unreserved_delta=int(round(float(delta.get("SpiritUnreserved") or 0.0))),
        spirit_unreserved_after=spirit_unreserved_after,
        spirit_already_overflowing=spirit_already_overflowing,
        breaks_spirit=breaks_spirit,
        breaks_attrs=breaks_attrs,
        uncaps_resists=uncaps_resists,
        is_brick=is_brick,
        phys_max_hit_delta=float(delta.get("PhysicalMaximumHitTaken") or 0.0),
        elemental_max_hit_delta=float(delta.get("ElementalMaximumHitTaken") or 0.0),
        chaos_max_hit_delta=float(delta.get("ChaosMaximumHitTaken") or 0.0),
        resist_deltas={
            "fire": float(delta.get("FireResist") or 0.0),
            "cold": float(delta.get("ColdResist") or 0.0),
            "lightning": float(delta.get("LightningResist") or 0.0),
            "chaos": float(delta.get("ChaosResist") or 0.0),
        },
        granted_skill=granted.get("name") if granted else None,
        granted_skill_level_before=_opt_int(granted.get("levelBefore")) if granted else None,
        granted_skill_level_after=_opt_int(granted.get("levelAfter")) if granted else None,
        loses_main_skill=loses_main_skill,
        dps_per_exalted=dps_per_ex,
        ehp_per_exalted=ehp_per_ex,
        warnings=warnings,
    )


def _opt_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _classify_topoff_slot_profile(
    equipment_slot: str,
    base_type: str,
) -> tuple[int, str | None, str | None]:
    """Return `(max_artificer_sockets, quality_currency, greater_iron_rune_mod_line)`."""
    low_slot = equipment_slot.strip().lower()
    low_base = base_type.strip().lower()

    if any(
        tok in low_slot or tok in low_base
        for tok in ("ring", "amulet", "belt", "quiver", "flask", "charm", "jewel", "sceptre")
    ):
        return 0, None, None

    if "body" in low_slot:
        return 2, "Armourer's Scrap", "18% increased Armour, Evasion and Energy Shield"

    if any(tok in low_slot for tok in ("helmet", "gloves", "boots")) or any(
        tok in low_base for tok in ("shield", "buckler", "focus", "targe", "crest")
    ):
        return 1, "Armourer's Scrap", "18% increased Armour, Evasion and Energy Shield"

    if "quarterstaff" in low_base or any(
        tok in low_base
        for tok in (
            "bow",
            "crossbow",
            "greathammer",
            "greatmace",
            "two hand",
            "maul",
            "greatsword",
            "longsword",
            "greataxe",
            "poleaxe",
        )
    ):
        return 2, "Blacksmith's Whetstone", "18% increased Physical Damage"

    if "staff" in low_base:
        return 2, None, "50% increased Spell Damage"

    if "wand" in low_base:
        return 1, None, "50% increased Spell Damage"

    if "weapon" in low_slot or any(
        tok in low_base
        for tok in ("mace", "spear", "sword", "axe", "dagger", "claw", "flail", "talon")
    ):
        return 1, "Blacksmith's Whetstone", "18% increased Physical Damage"

    return 0, None, None


def _synthesize_topoff_pob_item_text(
    pob_text: str,
    *,
    equipment_slot: str,
    base_type: str,
    corrupted: bool,
) -> tuple[str, list[str], dict[str, int]]:
    """Virtually top off an uncorrupted (or empty-socket corrupted) PoB2 item with
    `Quality: 20` and `Greater Iron Rune` sockets so raw market listings compete fairly
    against pre-qualitied/pre-socketed listings.
    """
    if not pob_text.strip():
        return pob_text, [], {}

    max_sockets, qual_currency, rune_mod_line = _classify_topoff_slot_profile(
        equipment_slot, base_type
    )
    if max_sockets == 0 and qual_currency is None:
        return pob_text, [], {}

    lines = pob_text.splitlines()
    cur_quality = 0
    quality_line_idx: int | None = None
    cur_sockets = 0
    sockets_line_idx: int | None = None
    implicits_line_idx: int | None = None
    implicits_count = 0
    rune_spec_indices: list[int] = []
    rune_mod_count = 0

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("Quality:"):
            quality_line_idx = idx
            m_q = re.search(r"\d+", stripped)
            if m_q:
                cur_quality = int(m_q.group(0))
        elif stripped.startswith("Sockets:"):
            sockets_line_idx = idx
            cur_sockets = stripped.split(":", 1)[1].count("S")
        elif stripped.startswith("Rune:"):
            rune_spec_indices.append(idx)
        elif stripped.startswith("Implicits:"):
            implicits_line_idx = idx
            m_imp = re.search(r"\d+", stripped)
            if m_imp:
                implicits_count = int(m_imp.group(0))
        elif stripped.startswith("{rune}"):
            rune_mod_count += 1

    existing_filled_runes = max(len(rune_spec_indices), rune_mod_count)
    applied: list[str] = []
    materials: dict[str, int] = {}
    out_lines = list(lines)

    header_insert_idx = (
        implicits_line_idx if implicits_line_idx is not None else min(3, len(out_lines))
    )

    if not corrupted and qual_currency is not None and cur_quality < 20:
        qual_needed = 20 - cur_quality
        if quality_line_idx is not None:
            out_lines[quality_line_idx] = "Quality: 20"
        else:
            out_lines.insert(header_insert_idx, "Quality: 20")
            header_insert_idx += 1
            if sockets_line_idx is not None and sockets_line_idx >= header_insert_idx - 1:
                sockets_line_idx += 1
            if implicits_line_idx is not None:
                implicits_line_idx += 1
            rune_spec_indices = [
                ri + 1 if ri >= header_insert_idx - 1 else ri for ri in rune_spec_indices
            ]
        materials[qual_currency] = qual_needed
        applied.append(f"Quality {cur_quality}% -> 20% ({qual_needed}x {qual_currency})")

    target_sockets = cur_sockets if corrupted else max(cur_sockets, max_sockets)
    artificers_needed = 0 if corrupted else max(0, target_sockets - cur_sockets)
    empty_rune_slots = max(0, target_sockets - existing_filled_runes) if rune_mod_line else 0

    if artificers_needed > 0:
        materials["Artificer's Orb"] = artificers_needed
        applied.append(f"+{artificers_needed}x Artificer's Orb")

    if empty_rune_slots > 0 and rune_mod_line:
        sock_line = "Sockets: " + " ".join(["S"] * target_sockets)
        if sockets_line_idx is not None:
            out_lines[sockets_line_idx] = sock_line
            rune_insert_at = (
                rune_spec_indices[-1] + 1 if rune_spec_indices else sockets_line_idx + 1
            )
        else:
            ins_at = implicits_line_idx if implicits_line_idx is not None else header_insert_idx
            out_lines.insert(ins_at, sock_line)
            if implicits_line_idx is not None:
                implicits_line_idx += 1
            rune_insert_at = ins_at + 1

        if rune_mod_count > 0 and not rune_spec_indices and implicits_line_idx is not None:
            out_lines[implicits_line_idx] = f"Implicits: {implicits_count + empty_rune_slots}"
            for _ in range(empty_rune_slots):
                out_lines.insert(implicits_line_idx + 1, f"{{rune}}{rune_mod_line}")
        else:
            for _ in range(empty_rune_slots):
                out_lines.insert(rune_insert_at, "Rune: Greater Iron Rune")
                rune_insert_at += 1

        materials["Greater Iron Rune"] = empty_rune_slots
        applied.append(f"+{empty_rune_slots}x Greater Iron Rune ({rune_mod_line})")

    return "\n".join(out_lines), applied, materials


def estimate_gold_respec_cost(
    service: BuildService,
    level: int | None = None,
    *,
    refunded_passives: int = 0,
    refunded_ascendancy: int = 0,
    allocated_new: int = 0,
    slot: str = "main",
) -> GoldRespecEstimate:
    eff_level = level if level is not None else service.get_stats(slot=slot).level
    return estimate_poe2_gold_respec(
        eff_level,
        refunded_passives=refunded_passives,
        refunded_ascendancy=refunded_ascendancy,
        allocated_new=allocated_new,
    )


def _clean_item_title(it: Mapping[str, Any]) -> str:
    raw_nm = str(it.get("title") or it.get("name") or "").strip()
    base_nm = str(it.get("baseName") or "").strip()
    if raw_nm and base_nm and raw_nm.endswith(f", {base_nm}"):
        return raw_nm[: -(len(base_nm) + 2)].strip()
    return raw_nm or base_nm


def _swap_safety(
    current: BuildStats,
    target: BuildStats,
    removed: set[int],
    ascendancy: set[int],
    added: set[int],
) -> SwapSafety:
    actions = []
    passive = sorted(removed - ascendancy)
    asc = sorted(removed & ascendancy)
    refund = None
    if not current.class_name or current.class_name != target.class_name:
        actions.append("Check base class. Refunds cannot change it.")
    else:
        refund = estimate_poe2_gold_respec(
            current.level,
            refunded_passives=len(passive),
            refunded_ascendancy=len(asc),
            allocated_new=len(added),
        )
        if current.ascendancy_name != target.ascendancy_name:
            actions.append("Check trial eligibility before changing ascendancy.")
    if target.level > current.level:
        actions.append(f"Target is level {target.level}. Check gear, gems and point budget first.")
    balance = target.spirit_unreserved if target.spirit_calculated else None
    if balance is None:
        actions.append("Verify Spirit in the target weapon set.")
    elif balance < 0:
        actions.append(f"Free {-balance} Spirit or gain it before enabling reservations.")
    gaps = {}
    for attr in ("str", "dex", "int"):
        total, req = attr + "_total", "req_" + attr
        name = attr.title()
        if not {total, req} <= target.model_fields_set:
            gaps[name] = None
            actions.append(f"Verify {name} requirements.")
        else:
            gaps[name] = max(0, getattr(target, req) - getattr(target, total))
            if gaps[name]:
                actions.append(f"Gain {gaps[name]} {name} before switching.")
    return SwapSafety(
        refund_now=refund,
        refund_passive_ids=passive,
        refund_ascendancy_ids=asc,
        target_weapon_set=target.weapon_set,
        spirit_balance=balance,
        spirit_reserved=target.spirit_reserved if target.spirit_calculated else None,
        attribute_shortfalls=gaps,
        actions=actions,
    )


def compare_slots(
    service: BuildService,
    slot_a: str,
    slot_b: str,
    *,
    dewater: bool = False,
) -> BuildSlotComparison:
    """Compare two loaded PoB2 slots (e.g. early league vs current) across stats, gear,
    skills/supports, passives/keystones, and exact PoE2 Gold respec cost.
    """
    insp_a = service.inspect_build(slot_a, include_item_raw=True)
    insp_b = service.inspect_build(slot_b, include_item_raw=True)

    stats_a: BuildStats = insp_a["stats"]
    stats_b: BuildStats = insp_b["stats"]
    if dewater:
        stats_a = service.audit_build(slot_a, apply_dewater=False).sustainable_pinnacle_stats
        stats_b = service.audit_build(slot_b, apply_dewater=False).sustainable_pinnacle_stats

    eff_a = stats_a.full_dps if stats_a.full_dps > 0 else stats_a.effective_dps
    eff_b = stats_b.full_dps if stats_b.full_dps > 0 else stats_b.effective_dps
    eff_delta = round(eff_b - eff_a, 2)
    eff_pct = round((eff_delta / eff_a) * 100.0, 2) if eff_a > 0 else (100.0 if eff_b > 0 else 0.0)

    ehp_a = stats_a.total_ehp
    ehp_b = stats_b.total_ehp
    ehp_delta = round(ehp_b - ehp_a, 2)
    ehp_pct = round((ehp_delta / ehp_a) * 100.0, 2) if ehp_a > 0 else (100.0 if ehp_b > 0 else 0.0)

    stat_deltas = {
        "life": round(stats_b.life - stats_a.life, 2),
        "energy_shield": round(stats_b.energy_shield - stats_a.energy_shield, 2),
        "mana": round(stats_b.mana - stats_a.mana, 2),
        "mana_regen": round(stats_b.mana_regen - stats_a.mana_regen, 2),
        "spirit_total": float(stats_b.spirit_total - stats_a.spirit_total),
        "spirit_unreserved": float(stats_b.spirit_unreserved - stats_a.spirit_unreserved),
        "phys_max_hit": round(stats_b.phys_max_hit - stats_a.phys_max_hit, 2),
        "fire_max_hit": round(stats_b.fire_max_hit - stats_a.fire_max_hit, 2),
        "cold_max_hit": round(stats_b.cold_max_hit - stats_a.cold_max_hit, 2),
        "lightning_max_hit": round(stats_b.lightning_max_hit - stats_a.lightning_max_hit, 2),
        "chaos_max_hit": round(stats_b.chaos_max_hit - stats_a.chaos_max_hit, 2),
        "armour": round(stats_b.armour - stats_a.armour, 2),
        "evasion": round(stats_b.evasion - stats_a.evasion, 2),
        "evade_chance": round(stats_b.evade_chance - stats_a.evade_chance, 2),
        "deflect_chance": round(stats_b.deflect_chance - stats_a.deflect_chance, 2),
        "effective_block_chance": round(
            stats_b.effective_block_chance - stats_a.effective_block_chance, 2
        ),
    }

    items_a = {
        str(it["slot"]): it for it in insp_a["items"] if isinstance(it, Mapping) and it.get("slot")
    }
    items_b = {
        str(it["slot"]): it for it in insp_b["items"] if isinstance(it, Mapping) and it.get("slot")
    }
    all_eq_slots = list(dict.fromkeys([*items_a.keys(), *items_b.keys()]))

    def _item_lines(item: Mapping[str, Any]) -> list[str]:
        return [line for line in item["raw"].splitlines() if not line.startswith("Unique ID:")]

    uniques_a = {
        _clean_item_title(it)
        for it in items_a.values()
        if str(it.get("rarity") or "").upper() == "UNIQUE" and _clean_item_title(it)
    }
    uniques_b = {
        _clean_item_title(it)
        for it in items_b.values()
        if str(it.get("rarity") or "").upper() == "UNIQUE" and _clean_item_title(it)
    }
    added_uniques = sorted(uniques_b - uniques_a)
    removed_uniques = sorted(uniques_a - uniques_b)

    equipment_changes: list[EquipmentSlotDiff] = []
    for eq_slot in all_eq_slots:
        ia = items_a.get(eq_slot)
        ib = items_b.get(eq_slot)
        if ia is None and ib is not None:
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    after_name=str(ib.get("name") or "") or None,
                    after_base=str(ib.get("baseName") or "") or None,
                    after_rarity=str(ib.get("rarity") or "") or None,
                    change_type="added",
                )
            )
        elif ia is not None and ib is None:
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    before_name=str(ia.get("name") or "") or None,
                    before_base=str(ia.get("baseName") or "") or None,
                    before_rarity=str(ia.get("rarity") or "") or None,
                    change_type="removed",
                )
            )
        elif ia is not None and ib is not None:
            sig_a = (ia.get("name"), ia.get("baseName"), ia.get("rarity"))
            sig_b = (ib.get("name"), ib.get("baseName"), ib.get("rarity"))
            change_type: Literal["replaced", "modified", "unchanged"] = "replaced"
            if sig_a == sig_b:
                change_type = "modified" if _item_lines(ia) != _item_lines(ib) else "unchanged"
            equipment_changes.append(
                EquipmentSlotDiff(
                    equipment_slot=eq_slot,
                    before_name=str(ia.get("name") or "") or None,
                    before_base=str(ia.get("baseName") or "") or None,
                    before_rarity=str(ia.get("rarity") or "") or None,
                    after_name=str(ib.get("name") or "") or None,
                    after_base=str(ib.get("baseName") or "") or None,
                    after_rarity=str(ib.get("rarity") or "") or None,
                    change_type=change_type,
                )
            )

    def _index_skill_groups(
        skills_blk: Mapping[str, Any],
    ) -> dict[str, tuple[int | None, set[str]]]:
        out_map: dict[str, tuple[int | None, set[str]]] = {}
        for grp in skills_blk.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            gems = [
                g
                for g in (grp.get("gems") or [])
                if isinstance(g, Mapping) and g.get("enabled", True)
            ]
            act_name = grp.get("mainActiveSkillName")
            act_lvl: int | None = None
            supps: set[str] = set()
            for g in gems:
                g_nm = str(g.get("name") or "").strip()
                if not g_nm:
                    continue
                if g.get("isSupport"):
                    supps.add(g_nm)
                elif act_lvl is None:
                    if not act_name:
                        act_name = g_nm
                    act_lvl = int(g.get("level") or 1)
            if isinstance(act_name, str) and act_name:
                prev = out_map.get(act_name)
                if prev is None:
                    out_map[act_name] = (act_lvl, supps)
                else:
                    out_map[act_name] = (
                        max(act_lvl or 0, prev[0] or 0) or None,
                        prev[1] | supps,
                    )
        return out_map

    sk_a = _index_skill_groups(insp_a["skills"])
    sk_b = _index_skill_groups(insp_b["skills"])
    added_skills = sorted(set(sk_b) - set(sk_a))
    removed_skills = sorted(set(sk_a) - set(sk_b))
    skill_changes: list[SkillGroupDiff] = []
    for sk_nm in dict.fromkeys([*sk_a.keys(), *sk_b.keys()]):
        if sk_nm in sk_b and sk_nm not in sk_a:
            lvl_b, sup_b = sk_b[sk_nm]
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="added",
                    added_supports=sorted(sup_b),
                    level_after=lvl_b,
                )
            )
        elif sk_nm in sk_a and sk_nm not in sk_b:
            lvl_a, sup_a = sk_a[sk_nm]
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="removed",
                    removed_supports=sorted(sup_a),
                    level_before=lvl_a,
                )
            )
        else:
            lvl_a, sup_a = sk_a[sk_nm]
            lvl_b, sup_b = sk_b[sk_nm]
            add_s = sorted(sup_b - sup_a)
            rem_s = sorted(sup_a - sup_b)
            changed = bool(add_s or rem_s or lvl_a != lvl_b)
            skill_changes.append(
                SkillGroupDiff(
                    active_skill=sk_nm,
                    change_type="modified" if changed else "unchanged",
                    added_supports=add_s,
                    removed_supports=rem_s,
                    level_before=lvl_a,
                    level_after=lvl_b,
                )
            )

    tree_a = insp_a["tree"]
    tree_b = insp_b["tree"]
    ks_a = {
        str(n["name"])
        for n in (tree_a.get("keystones") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    ks_b = {
        str(n["name"])
        for n in (tree_b.get("keystones") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    not_a = {
        str(n["name"])
        for n in (tree_a.get("notables") or [])
        if isinstance(n, Mapping) and n.get("name")
    }
    not_b = {
        str(n["name"])
        for n in (tree_b.get("notables") or [])
        if isinstance(n, Mapping) and n.get("name")
    }

    asc_map_a = {
        int(n["id"]): str(n.get("name") or "")
        for n in (tree_a.get("ascendancyNodes") or [])
        if isinstance(n, Mapping)
        and isinstance(n.get("id"), int)
        and n.get("type") != "AscendClassStart"
    }
    asc_map_b = {
        int(n["id"]): str(n.get("name") or "")
        for n in (tree_b.get("ascendancyNodes") or [])
        if isinstance(n, Mapping)
        and isinstance(n.get("id"), int)
        and n.get("type") != "AscendClassStart"
    }
    asc_names_a = {nm for nm in asc_map_a.values() if nm}
    asc_names_b = {nm for nm in asc_map_b.values() if nm}

    alloc_ids_a = {int(nid) for nid in (tree_a.get("allocatedNodeIds") or []) if int(nid) < 65536}
    alloc_ids_b = {int(nid) for nid in (tree_b.get("allocatedNodeIds") or []) if int(nid) < 65536}
    removed_ids = alloc_ids_a - alloc_ids_b - set(tree_a.get("nonRefundableNodeIds") or [])
    added_ids = alloc_ids_b - alloc_ids_a - set(tree_b.get("nonRefundableNodeIds") or [])
    refunded_asc = len(removed_ids & set(asc_map_a.keys()))
    refunded_passives = max(0, len(removed_ids) - refunded_asc)

    respec_est = estimate_poe2_gold_respec(
        max(stats_a.level, stats_b.level),
        refunded_passives=refunded_passives,
        refunded_ascendancy=refunded_asc,
        allocated_new=len(added_ids),
    )

    from poe2brain.pob.audit_session import gem_swap_warnings

    safety = _swap_safety(stats_a, stats_b, removed_ids, set(asc_map_a), added_ids)
    safety.actions.extend(gem_swap_warnings(insp_a, insp_b))
    return BuildSlotComparison(
        slot_a=slot_a,
        slot_b=slot_b,
        dewatered=dewater,
        stats_a=stats_a,
        stats_b=stats_b,
        level_delta=stats_b.level - stats_a.level,
        effective_dps_before=round(eff_a, 2),
        effective_dps_after=round(eff_b, 2),
        effective_dps_delta=eff_delta,
        effective_dps_pct=eff_pct,
        total_ehp_before=round(ehp_a, 2),
        total_ehp_after=round(ehp_b, 2),
        total_ehp_delta=ehp_delta,
        total_ehp_pct=ehp_pct,
        stat_deltas=stat_deltas,
        added_uniques=added_uniques,
        removed_uniques=removed_uniques,
        equipment_changes=equipment_changes,
        added_skills=added_skills,
        removed_skills=removed_skills,
        skill_changes=skill_changes,
        added_keystones=sorted(ks_b - ks_a),
        removed_keystones=sorted(ks_a - ks_b),
        added_notables=sorted(not_b - not_a),
        removed_notables=sorted(not_a - not_b),
        added_ascendancy_nodes=sorted(asc_names_b - asc_names_a),
        removed_ascendancy_nodes=sorted(asc_names_a - asc_names_b),
        passive_nodes_added_count=len(added_ids),
        passive_nodes_removed_count=len(removed_ids),
        respec_estimate=respec_est,
        swap_safety=safety,
    )


def _parse_pob_item_mods(text: str) -> ParsedItem | None:
    """Translate PoB's counted implicit block and inline domains to clipboard sections."""
    from poe2brain.trade.item_parser import parse_clipboard_item

    marker = re.search(r"(?m)^Implicits:\s*(\d+)\s*$", text)
    if not marker:
        return None
    header = text[: marker.start()].splitlines()
    sections = [line for line in header if ":" not in line or line.startswith("Rarity:")]
    for line in header:
        if line.startswith("Item Level:"):
            sections.extend(["--------", line])
    sections.extend(["--------", "{ Explicit Modifier }"])
    for index, line in enumerate(text[marker.end() :].strip().splitlines()):
        if line in {"Corrupted", "Twice Corrupted", "Sanctified", "Mirrored"}:
            sections.extend(["--------", line])
            continue
        domain = "implicit" if index < int(marker[1]) else ""
        while tag := re.match(r"^\{([^{}]+)\}\s*", line):
            if tag[1] in {"implicit", "enchant", "rune", "fractured", "crafted", "desecrated"}:
                domain = tag[1]
            line = line[tag.end() :]
        sections.append(f"{line} ({domain})" if domain else line)
    return parse_clipboard_item("\n".join(sections))


def _mod_fit(mod: ParsedMod) -> dict[str, Any]:
    # The parser may select the nearest SQLite row even when no tier fits.
    matches = len(mod.values) == len(mod.roll_ranges) and all(
        bounds.min <= value <= bounds.max
        for value, bounds in zip(mod.values, mod.roll_ranges, strict=True)
    )
    return {
        "text": mod.raw_text,
        "affix_side": mod.affix_side,
        "values": mod.values,
        "display_tier": mod.display_tier if matches else None,
        "roll_ranges": [r.model_dump() for r in mod.roll_ranges]
        if matches and mod.roll_ranges
        else None,
        "roll_min": mod.roll_min if matches else None,
        "roll_max": mod.roll_max if matches else None,
        "roll_percentile": mod.roll_percentile if matches else None,
        "max_roll": mod.max_roll if matches else None,
    }


def _item_fit(diff: ItemUpgradeDiff, item: ParsedItem | None) -> dict[str, Any]:
    """Mixed DPS/EHP changes are sidegrades. A broken requirement or a lost main skill
    overrides gains."""
    changes = {"DPS": diff.full_dps_pct, "EHP": diff.total_ehp_pct}
    driver = max(changes, key=lambda key: abs(changes[key]))
    low, high = min(changes.values()), max(changes.values())
    if diff.is_brick or (high <= 0 and low < 0):
        verdict = "downgrade"
    elif low >= 0 and high > 0:
        verdict = "upgrade"
    else:
        verdict = "sidegrade"

    mods = []
    known_sides = True
    for mod in item.mods if item else ():
        if mod.domain in {"explicit", "fractured", "crafted", "desecrated"} and not mod.affix_side:
            known_sides = False
        mods.append(_mod_fit(mod))
    return {
        "mod_count": len(mods) if item else None,
        "prefix_count": item.prefix_count if item and known_sides else None,
        "suffix_count": item.suffix_count if item and known_sides else None,
        "open_prefixes": item.open_prefixes if item and known_sides else None,
        "open_suffixes": item.open_suffixes if item and known_sides else None,
        "mods": mods,
        "verdict": verdict,
        "primary_driver": driver if changes[driver] else None,
        "driver_pct": changes[driver],
    }


def eval_item(
    service: BuildService,
    item_text: str,
    *,
    target_slot: str | None = None,
    slot: str = "main",
    label: str | None = None,
    price_exalted: float | None = None,
) -> ItemEvalReport:
    from poe2brain.pob.cn import normalize_item_text_for_pob2
    from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

    pob_item_text = normalize_item_text_for_pob2(item_text)
    if "--------" in pob_item_text or pob_item_text.lstrip().startswith("Item Class:"):
        parsed = parse_clipboard_item(pob_item_text)
        pob_item_text = parsed_item_to_pob2_text(parsed)
    else:
        parsed = _parse_pob_item_mods(pob_item_text)
    params: dict[str, Any] = {"slot": slot, "itemText": pob_item_text}
    if target_slot is not None:
        params["targetSlot"] = target_slot
    if label is not None:
        params["label"] = label
    raw = service.bridge.call("diff_item", params)
    report = _to_item_upgrade_diff(raw, item_text=pob_item_text, price_exalted=price_exalted)
    report.item_fit = _item_fit(report, parsed)
    return report


diff_item = eval_item


_RESISTS = ("FireResist", "ColdResist", "LightningResist", "ChaosResist")
_RANK_METRICS = ("CombinedDPS", "TotalEHP", *_RESISTS)
_ATTRIBUTES = ("Str", "Dex", "Int")


def _balanced_gain(dps_pct: float, ehp_pct: float, resist_bonus: float) -> float:
    """Signed gain using the upgrade auditor's balanced slot weights."""
    return 0.65 * dps_pct + 0.50 * ehp_pct + 0.30 * resist_bonus


def _unique_categories(slot: str) -> tuple[str, ...]:
    if slot not in EQUIPMENT_SLOTS or slot == "Chakra":
        raise ValueError(f"Unsupported unique equipment slot {slot!r}")
    if slot.startswith("Weapon 1"):
        return (
            "axe",
            "bow",
            "claw",
            "crossbow",
            "dagger",
            "flail",
            "mace",
            "sceptre",
            "spear",
            "staff",
            "sword",
            "talisman",
            "wand",
            "warstaff",
        )
    if slot.startswith("Weapon 2"):
        return ("shield", "quiver", "focii", "sceptre", "wand", "sword", "mace", "axe", "dagger")
    if slot == "Body Armour":
        return ("body armour", "body")
    return (slot.split()[0].lower(),)


def _resist_caps(stats: Mapping[str, Any]) -> dict[str, float | None]:
    # PoB reports effective resistance and the gap to this build's current maximum.
    return {
        key: stats[key] + stats["Missing" + key]
        if stats[key] is not None and stats["Missing" + key] is not None
        else None
        for key in _RESISTS
    }


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def execute_rank_uniques(
    service: BuildService,
    *,
    slot: str,
    rank_uniques_slot: str,
    metric: str = "CombinedDPS",
    limit: int = 10,
) -> dict[str, Any]:
    """Rank SQLite live uniques using PoB's own templates and item swap calculator."""
    equipment = normalize_slot_name(rank_uniques_slot)
    categories = _unique_categories(equipment)
    if metric not in _RANK_METRICS:
        raise ValueError(f"Choose a metric from {', '.join(_RANK_METRICS)}")
    if limit < 1:
        raise ValueError("limit must be positive")
    placeholders = ",".join("?" for _ in categories)
    with GamedataDB(auto_sync=False) as db:
        candidates = db.query_all(
            "SELECT name, base_type FROM uniques WHERE is_live_poe2 = 1 "
            f"AND slot_category IN ({placeholders}) "
            "ORDER BY slot_category IN ('shield','quiver','focii') DESC, name ASC, base_type ASC",
            categories,
        )
    fields = [
        *_RANK_METRICS,
        *("Missing" + key for key in _RESISTS),
        *_ATTRIBUTES,
        *("Req" + key for key in _ATTRIBUTES),
    ]
    candidate_specs = [
        {
            "name": str(row["name"]),
            "baseType": str(row["base_type"] or ""),
            "key": f"{row['name']}|{row['base_type'] or ''}",
        }
        for row in candidates
    ]
    batch = service.bridge.call(
        "eval_uniques",
        {
            "slot": slot,
            "targetSlot": equipment,
            "fields": fields,
            "candidates": candidate_specs,
            "names": [spec["name"] for spec in candidate_specs],
        },
    )
    before = batch["before"]
    before_caps = _resist_caps(before)
    ranked, unmodeled = [], []
    results_map = batch["results"]
    for candidate, spec in zip(candidates, candidate_specs, strict=True):
        row = dict(candidate)
        result = results_map.get(spec["key"]) or results_map.get(spec["name"])
        if result is None:
            unmodeled.append({**row, "delta": None, "reason": "missing_result"})
            continue
        if "error" in result:
            unmodeled.append({**row, "delta": None, "reason": result["error"]})
            continue
        after = result["after"]
        caps = _resist_caps(after)
        delta: dict[str, float | None] = {}
        for key in _RANK_METRICS:
            b_val = _finite_float(before.get(key))
            a_val = _finite_float(after.get(key))
            diff = (a_val - b_val) if (b_val is not None and a_val is not None) else None
            delta[key] = diff if (diff is not None and math.isfinite(diff)) else None
        for key, cap in caps.items():
            base_cap = before_caps[key]
            c_val = _finite_float(cap)
            bc_val = _finite_float(base_cap)
            c_diff = (c_val - bc_val) if (c_val is not None and bc_val is not None) else None
            delta[key + "Max"] = c_diff if (c_diff is not None and math.isfinite(c_diff)) else None
        row.update(
            delta=delta,
            resist_caps=caps,
            attribute_violations={
                attr: after["Req" + attr] - after[attr]
                for attr in _ATTRIBUTES
                if after["Req" + attr] is not None
                and after[attr] is not None
                and after["Req" + attr] > after[attr]
            },
        )
        metric_val = _finite_float(delta.get(metric))
        if metric_val is None:
            unmodeled.append({**row, "reason": "missing_metric"})
        else:
            ranked.append(row)

    def _rank_sort_key(row: Mapping[str, Any]) -> tuple[float, float, str, str]:
        d_metric = _finite_float(row["delta"].get(metric))
        d_ehp = _finite_float(row["delta"].get("TotalEHP"))
        return (
            -(d_metric if d_metric is not None else float("-inf")),
            -(d_ehp if d_ehp is not None else float("-inf")),
            str(row.get("name") or ""),
            str(row.get("base_type") or ""),
        )

    ranked.sort(key=_rank_sort_key)
    return {
        "slot": slot,
        "equipment_slot": equipment,
        "metric": metric,
        "candidate_count": len(candidates),
        "before_stats": before,
        "ranked": ranked[:limit],
        "unmodeled": unmodeled,
    }


def diff_items_batch(
    service: BuildService,
    items: Sequence[Mapping[str, Any] | str],
    *,
    target_slot: str | None = None,
    slot: str = "main",
) -> list[ItemUpgradeDiff]:
    from poe2brain.pob.cn import normalize_item_text_for_pob2

    normalized: list[dict[str, Any]] = []
    prices_by_idx: dict[int, float | None] = {}
    texts_by_idx: dict[int, str] = {}

    for idx, entry in enumerate(items, start=1):
        if isinstance(entry, str):
            item_txt = normalize_item_text_for_pob2(entry)
            req: dict[str, Any] = {"id": str(idx), "itemText": item_txt}
            if target_slot is not None:
                req["targetSlot"] = target_slot
            prices_by_idx[idx] = None
            texts_by_idx[idx] = item_txt
        else:
            raw_txt = str(
                entry.get("itemText") or entry.get("item_text") or entry.get("pob_item_text") or ""
            )
            item_txt = normalize_item_text_for_pob2(raw_txt)
            req = {
                "id": str(entry.get("id") or idx),
                "itemText": item_txt,
            }
            lbl = entry.get("label") or entry.get("candidate_label")
            if lbl is not None:
                req["label"] = str(lbl)
            tslot = entry.get("targetSlot") or entry.get("target_slot") or target_slot
            if tslot is not None:
                req["targetSlot"] = str(tslot)
            raw_price = entry.get("price_exalted")
            prices_by_idx[idx] = float(raw_price) if raw_price is not None else None
            texts_by_idx[idx] = item_txt
        normalized.append(req)

    res = service.bridge.call("diff_items_batch", {"slot": slot, "items": normalized})
    diffs: list[ItemUpgradeDiff] = []
    for idx, r in enumerate(res.get("results") or [], start=1):
        if not isinstance(r, Mapping) or not r.get("ok"):
            continue
        diffs.append(
            _to_item_upgrade_diff(
                r,
                item_text=texts_by_idx.get(idx),
                price_exalted=prices_by_idx.get(idx),
            )
        )
    return diffs


def slot_resistance_floors(
    service: BuildService, target_slot: str, *, build_slot: str
) -> dict[str, int]:
    """Resistance needed from a replacement to preserve this build's effective resistances."""
    floors = service.bridge.call(
        "slot_resistance_floors", {"slot": build_slot, "targetSlot": target_slot}
    )
    return {element: amount for element, amount in floors.items() if amount > 0}


def compute_slot_trade_weights(
    service: BuildService,
    slot_name: str,
    *,
    build_slot: str = "main",
    metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    max_price_exalted: float | None = None,
    securable_only: bool = True,
    min_rune_sockets: int = 0,
    top_n: int = 35,
) -> SlotStatWeights:
    from poe2brain.trade.stat_matcher import validate_trade_budget
    from poe2brain.trade.upgrade_queries import slot_power_sort

    validate_trade_budget(max_price_exalted)
    if metric == "FullDPS":
        stat_weights = [{"stat": "FullDPS", "weightMult": 1.0}]
    elif metric == "TotalEHP":
        stat_weights = [{"stat": "TotalEHP", "weightMult": 1.0}]
    elif metric == "balanced":
        stat_weights = [
            {"stat": "FullDPS", "weightMult": 1.0},
            {"stat": "TotalEHP", "weightMult": 0.6},
        ]
    else:
        raise ValueError(f"Unsupported metric {metric!r} (expected FullDPS, TotalEHP, balanced)")

    params: dict[str, Any] = {
        "slot": build_slot,
        "targetSlot": slot_name,
        "statWeights": stat_weights,
        "statusOption": "securable" if securable_only else "available",
        "sockets": min_rune_sockets,
        "topN": top_n,
    }
    if max_price_exalted is not None:
        params["maxPrice"] = max_price_exalted

    res = service.bridge.call("slot_stat_weights", params)

    entries: list[StatWeightEntry] = []
    count_filters: list[dict[str, Any]] = []
    raw_weights = [w for w in (res.get("weights") or []) if isinstance(w, Mapping)]
    for w in raw_weights:
        wt = float(w.get("weight") or 0.0)
        mean_diff = float(w.get("meanStatDiff") or 0.0)
        stat_id = str(w["tradeModId"])
        entries.append(
            StatWeightEntry(
                stat_id=stat_id,
                stat_label=str(w.get("text") or stat_id),
                weight=round(wt, 4),
                roll_min=w.get("rollMin"),
                roll_max=w.get("rollMax"),
                dps_per_unit=round(w["dpsPerUnit"], 3),
                ehp_per_unit=round(w["ehpPerUnit"], 3),
            )
        )
        if wt > 0 and len(count_filters) < 8:
            midpoint = abs(mean_diff / wt) if abs(wt) > 1e-6 else 1.0
            min_roll = max(1, int(round(midpoint * 0.55)))
            count_filters.append({"id": stat_id, "value": {"min": min_roll}})

    # Note: GGG's unauthenticated trade2 API rejects `type: "weight"` (complexity >= 54
    # requires POESESSID login), whereas `type: "count"` with PoB2-derived midpoint min
    # thresholds succeeds with HTTP 200 unauthenticated and feeds real candidates into
    # PoB2's exact GetMiscCalculator() ranker.
    raw_payload = res.get("trade2Payload")
    raw_query = (
        dict(raw_payload["query"])
        if isinstance(raw_payload, Mapping) and isinstance(raw_payload.get("query"), Mapping)
        else {}
    )
    raw_filters = dict(raw_query.get("filters") or {})
    clean_filters = {
        k: v
        for k, v in raw_filters.items()
        if k in ("type_filters", "trade_filters", "equipment_filters", "req_filters")
    }
    min_count = 3 if len(count_filters) >= 5 else (2 if len(count_filters) >= 2 else 1)
    if max_price_exalted is not None:
        clean_filters["misc_filters"] = {"filters": {"corrupted": {"option": "false"}}}
    unauth_trade2_payload: dict[str, Any] = (
        {
            "query": {
                "status": {"option": params["statusOption"]},
                "filters": clean_filters,
                "stats": (
                    [
                        {
                            "type": "count",
                            "value": {"min": min_count},
                            "filters": count_filters,
                        }
                    ]
                    if count_filters
                    else []
                ),
            },
        }
        if raw_query
        else {}
    )

    if unauth_trade2_payload:
        unauth_trade2_payload["sort"] = slot_power_sort(
            unauth_trade2_payload["query"], metric, res.get("equippedPhysicalDps")
        )
    return SlotStatWeights(
        equipment_slot=slot_name,
        objective=metric,
        equipped_physical_dps=res.get("equippedPhysicalDps"),
        equipped_elemental_dps=res.get("equippedElementalDps"),
        equipped_total_dps=res.get("equippedTotalDps"),
        main_hit_damage_type=res.get("mainHitDamageType"),
        weights=entries,
        trade2_weighted_filter=unauth_trade2_payload,
    )


def find_live_slot_upgrades(
    service: BuildService,
    slot_name: str,
    *,
    build_slot: str = "main",
    metric: Literal["FullDPS", "TotalEHP", "balanced"] = "FullDPS",
    league: str = DEFAULT_LEAGUE,
    max_price_exalted: float | None = None,
    min_spirit: int = 0,
    stat_filters: Sequence[str] | None = None,
    securable_only: bool = True,
    min_rune_sockets: int = 0,
    candidate_limit: int = 10,
    sort_by_value: bool = False,
    sort: str | None = None,
    normalize_craft_topoff: bool = True,
    include_unfinished: bool = False,
    include_semi_finished: bool = False,
    pob_lock: Any | None = None,
) -> LiveSlotUpgradeReport:
    from poe2brain.trade.ranking import frontier
    from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH
    from poe2brain.trade.upgrade_queries import (
        compare_unfinished_upgrades,
        search_upgrade_listings,
        targeted_upgrade_queries,
        upgrade_sort,
    )

    lock_ctx = pob_lock if pob_lock is not None else nullcontext()
    report_warnings: list[str] = []
    with lock_ctx:
        slot_weights = service.compute_slot_trade_weights(
            slot_name,
            build_slot=build_slot,
            metric=metric,
            league=league,
            max_price_exalted=max_price_exalted,
            securable_only=securable_only,
            min_rune_sockets=min_rune_sockets,
        )
        payload = slot_weights.trade2_weighted_filter
        if not payload or not payload.get("query"):
            raise Pob2BridgeError(
                f"PoB2 could not generate a weighted trade2 query for slot {slot_name!r}"
            )
        inspected = service.inspect_build(build_slot, include_item_raw=True)
        stats: BuildStats = inspected["stats"]
        level = stats.level
        if stats.unresolved_equipment_slots:
            report_warnings.append(
                f"Partial build warning: unresolved equipment slots "
                f"({', '.join(stats.unresolved_equipment_slots)}) are empty in PoB2 — "
                "upgrade DPS/EHP and resistance/Spirit deltas may be skewed until those slots "
                "have valid item text."
            )
        if min_spirit == 0 and (stats.spirit_calculated or stats.spirit_reserved > 0):
            equipped_slot_spirit = _equipped_slot_spirit(
                service, slot_name, build_slot, inspected.get("items") or []
            )
            if equipped_slot_spirit > 0:
                inferred_spirit = max(0, equipped_slot_spirit - stats.spirit_unreserved)
                if inferred_spirit > 0:
                    min_spirit = inferred_spirit
                    report_warnings.append(
                        f"Auto-inferred min_spirit={min_spirit} for {slot_name} "
                        f"(equipped item supplies +{equipped_slot_spirit} Spirit with "
                        f"{stats.spirit_unreserved:+d} unreserved)."
                    )
    filters = payload["query"]["filters"]
    filters.setdefault("req_filters", {"filters": {}})["filters"]["lvl"] = {"max": level}
    required_stats = []
    if min_spirit > 0 or stat_filters:
        from poe2brain.trade.stat_matcher import build_natural_trade_query

        category = filters["type_filters"]["filters"]["category"]["option"]
        required = build_natural_trade_query(
            category=category,
            stat_constraints=stat_filters,
            min_spirit_prop=min_spirit or None,
        )["query"]
        required_stats = [group for group in required["stats"] if group["filters"]]
        properties = required["filters"].get("equipment_filters")
        if properties:
            equipment = filters.setdefault("equipment_filters", {"filters": {}})
            equipment["filters"].update(properties["filters"])
    if sort is not None:
        payload["sort"] = upgrade_sort(payload["query"], sort)
    elif max_price_exalted is not None:
        equipment = filters.get("equipment_filters", {}).get("filters", {})
        for panel in ("pdps", "edps", "dps", "ev", "es", "ar"):
            if "min" in equipment.get(panel, {}):
                payload["sort"] = {panel: "desc"}
                break
    # A panel search must include strong bases even without the suggested affixes.
    # Required player filters are appended below and still apply to every search.
    if set(payload.get("sort", {})) & {"pdps", "edps", "dps", "ev", "es", "ar"}:
        payload["query"]["stats"] = []
    queries = [("broad", payload)]
    if sort is None:
        queries.extend(targeted_upgrade_queries(slot_weights))
    if required_stats:
        constrained = []
        for strategy, body in queries:
            query = body["query"]
            if len(query["stats"]) + len(required_stats) > 3:
                # The public market accepts three stat groups. Keep all user requirements.
                if strategy != "broad":
                    continue
                query["stats"] = []
                strategy = "requested_affixes"
                body["sort"] = {"stat." + required_stats[0]["filters"][0]["id"]: "desc"}
            query["stats"].extend(required_stats)
            constrained.append((strategy, body))
        queries = constrained

    if include_semi_finished:
        include_unfinished = sort_by_value = True
    if include_unfinished and stat_filters and required_stats:
        from copy import deepcopy

        targets = deepcopy(payload)
        targets["query"]["stats"] = required_stats
        targets["sort"] = {"price": "asc"}
        queries.append(("requested_affixes", targets))

    pages, url_by_id, fetched, _ = search_upgrade_listings(
        service._trade_client,
        queries,
        league=league,
        securable_only=securable_only,
        fetch_limit=max(TRADE2_MAX_FETCH_BATCH, candidate_limit),
    )
    market = pages[0][2]
    listings = [
        item
        for item in fetched
        if item.listing_id in url_by_id
        and item.price_exalted > 0
        and (not securable_only or item.is_instant_buyout)
        and (
            max_price_exalted is None
            or (not item.corrupted and item.price_exalted <= max_price_exalted)
        )
        and (item.required_level is None or item.required_level <= level)
    ]
    unfinished = None
    craft_by_id = {}
    verdict = None
    divine_rate = None
    if include_unfinished:
        unfinished = compare_unfinished_upgrades(
            service._trade_client,
            queries[-1],
            pages[-1][2].trade_url,
            [row for row in listings if row.listing_id in pages[-1][2].result],
            league=league,
            securable_only=securable_only,
            max_price=max_price_exalted,
            level=level,
            include_semi_finished=include_semi_finished,
        )
        if include_semi_finished:
            verdict = CraftVsBuyVerdict.model_validate(unfinished["craft_vs_buy"])
            divine_rate = unfinished["divine_exalted"]
            for row in unfinished["comparisons"]:
                if not row.get("expected_item_text") or row["within_budget"] is False:
                    continue
                craft_by_id.setdefault(row["listing_id"], row)
            listings = [lst for lst in listings if lst.listing_id not in craft_by_id]
            for lid, row in craft_by_id.items():
                listings.append(TradeListing.model_validate(row["listing"]))
                url_by_id[lid] = row["trade_url"]
    if not listings:
        return LiveSlotUpgradeReport(
            league=league,
            build_slot=build_slot,
            equipment_slot=slot_name,
            metric=metric,
            max_price_exalted=max_price_exalted,
            securable_only=securable_only,
            normalize_craft_topoff=normalize_craft_topoff,
            query_id=market.id,
            trade_url=market.trade_url,
            total_market_matches=market.total,
            slot_weights=slot_weights,
            candidates=[],
            craft_vs_buy=verdict,
            unfinished=unfinished,
            warnings=report_warnings,
        )

    batch_inputs: list[dict[str, Any]] = []
    listings_by_id: dict[str, TradeListing] = {}
    topoff_meta_by_id: dict[str, tuple[str, list[str], float]] = {}
    topoff_warnings: dict[str, str] = {}
    unit_price_cache: dict[str, float | None] = {}

    for idx, lst in enumerate(listings, start=1):
        lid = lst.listing_id or f"cand_{idx}"
        listings_by_id[lid] = lst
        cand_label = f"{lst.item_name + ' ' if lst.item_name else ''}{lst.base_type}".strip()
        craft = craft_by_id.get(lid)
        raw_txt = craft["expected_item_text"] if craft else lst.pob_item_text or ""
        batch_inputs.append(
            {
                "id": lid,
                "label": cand_label,
                "targetSlot": slot_name,
                "itemText": raw_txt,
            }
        )
        if craft or not normalize_craft_topoff:
            continue
        top_txt, top_applied, materials = _synthesize_topoff_pob_item_text(
            raw_txt,
            equipment_slot=slot_name,
            base_type=lst.base_type,
            corrupted=lst.corrupted,
        )
        if not materials:
            continue
        total_cost = 0.0
        for currency, amount in materials.items():
            if currency not in unit_price_cache:
                unit_price_cache[currency] = service._resolve_currency_to_exalted(
                    currency, 1.0, league
                )
            unit_price = unit_price_cache[currency]
            if unit_price is None:
                topoff_warnings[lid] = f"Top-off skipped: No market quote for {currency}."
                break
            total_cost += unit_price * amount
        else:
            topoff_meta_by_id[lid] = (top_txt, top_applied, total_cost)
            batch_inputs.append(
                {
                    "id": f"__topoff__{lid}",
                    "label": f"{cand_label} (20% Qual + Runes)",
                    "targetSlot": slot_name,
                    "itemText": top_txt,
                }
            )

    with lock_ctx:
        raw_batch = service.bridge.call(
            "diff_items_batch",
            {"slot": build_slot, "items": batch_inputs},
        )
    results_by_id: dict[str, Mapping[str, Any]] = {}
    for raw_res in raw_batch.get("results") or []:
        if isinstance(raw_res, Mapping) and raw_res.get("ok") and raw_res.get("id"):
            results_by_id[str(raw_res["id"])] = raw_res

    def objective_gain(diff: ItemUpgradeDiff) -> float:
        if metric == "TotalEHP":
            return diff.total_ehp_delta
        if metric == "balanced":
            return diff.full_dps_pct + 0.6 * diff.total_ehp_pct
        return diff.full_dps_delta

    scored: list[tuple[float, LiveUpgradeCandidate]] = []
    for lid, lst in listings_by_id.items():
        raw_res = results_by_id.get(lid)
        if raw_res is None:
            continue
        craft = craft_by_id.get(lid)
        base_price = craft["expected_total_exalted"] if craft else lst.price_exalted
        raw_diff = _to_item_upgrade_diff(
            raw_res,
            item_text=craft["expected_item_text"] if craft else lst.pob_item_text,
            price_exalted=base_price,
        )
        diff_model = raw_diff
        raw_gain = objective_gain(raw_diff)
        score = raw_gain / base_price if sort_by_value else raw_gain
        effective_price_ex = base_price
        top_applied: list[str] = []
        top_cost = 0.0
        top_res = results_by_id.get(f"__topoff__{lid}")
        if top_res is not None:
            top_txt, materials, material_cost = topoff_meta_by_id[lid]
            all_in = round(base_price + material_cost, 4)
            if max_price_exalted is None or all_in <= max_price_exalted:
                top_diff = _to_item_upgrade_diff(top_res, item_text=top_txt, price_exalted=all_in)
                top_gain = objective_gain(top_diff)
                top_score = top_gain / all_in if sort_by_value else top_gain
                if (
                    (not top_diff.is_brick or raw_diff.is_brick)
                    and top_gain > raw_gain
                    and top_score > score
                ):
                    diff_model = top_diff
                    score = top_score
                    effective_price_ex = all_in
                    top_applied = materials
                    top_cost = material_cost
        warns = list(diff_model.warnings)
        if lid in topoff_warnings:
            warns.append(topoff_warnings[lid])

        scored.append(
            (
                score,
                LiveUpgradeCandidate(
                    rank=0,
                    listing=lst,
                    finishing_plan=craft["options"][0] if craft else None,
                    dps_gain_per_divine=(
                        diff_model.full_dps_delta * divine_rate / effective_price_ex
                        if divine_rate
                        else None
                    ),
                    ehp_gain_per_divine=(
                        diff_model.total_ehp_delta * divine_rate / effective_price_ex
                        if divine_rate
                        else None
                    ),
                    trade_url=url_by_id[lid],
                    upgrade_diff=diff_model,
                    raw_full_dps_delta=round(raw_diff.full_dps_delta, 2),
                    raw_total_ehp_delta=round(raw_diff.total_ehp_delta, 2),
                    top_off_applied=top_applied,
                    top_off_cost_exalted=top_cost,
                    effective_total_cost_exalted=effective_price_ex,
                    dps_gain_per_exalted=diff_model.dps_per_exalted,
                    ehp_gain_per_exalted=diff_model.ehp_per_exalted,
                    warnings=warns,
                ),
            )
        )

    secondary = "full_dps_delta" if metric == "TotalEHP" else "total_ehp_delta"
    scored.sort(
        key=lambda pair: (
            pair[1].upgrade_diff.is_brick,
            -pair[0] if pair[0] > 0 else -objective_gain(pair[1].upgrade_diff),
            pair[1].effective_total_cost_exalted,
            -getattr(pair[1].upgrade_diff, secondary),
        )
    )
    # Use the same secondary tie-breaks as the displayed rows, before slicing to the limit.
    gains = [
        (c.listing.listing_id, objective_gain(c.upgrade_diff), c.effective_total_cost_exalted)
        for _, c in scored
        if not c.upgrade_diff.is_brick
        and c.effective_total_cost_exalted
        and objective_gain(c.upgrade_diff) > 0
    ]
    efficient = frontier(gains)
    best = max(gains, key=lambda p: (p[1], -p[2]), default=None)
    value = max(gains, key=lambda p: (p[1] / p[2], -p[2]), default=None)
    for _, candidate in scored:
        candidate.pareto_optimal = candidate.listing.listing_id in efficient
        candidate.best_value = bool(value and value[0] == candidate.listing.listing_id)

    ranked_candidates: list[LiveUpgradeCandidate] = []
    for rank, (_, cand) in enumerate(scored[:candidate_limit], start=1):
        cand.rank = rank
        ranked_candidates.append(cand)

    return LiveSlotUpgradeReport(
        league=league,
        build_slot=build_slot,
        equipment_slot=slot_name,
        metric=metric,
        max_price_exalted=max_price_exalted,
        securable_only=securable_only,
        normalize_craft_topoff=normalize_craft_topoff,
        query_id=market.id,
        trade_url=market.trade_url,
        total_market_matches=market.total,
        slot_weights=slot_weights,
        candidates=ranked_candidates,
        craft_vs_buy=verdict,
        best_under_cap_id=best[0] if best else None,
        best_value_id=value[0] if value else None,
        unfinished=unfinished,
        warnings=report_warnings,
    )


_TARGET_STAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Life", re.compile(r"(?:to maximum life|% increased maximum life)", re.IGNORECASE)),
    (
        "Energy Shield",
        re.compile(r"(?:to maximum energy shield|% increased.*energy shield)", re.IGNORECASE),
    ),
    ("Fire Resist", re.compile(r"to (?:fire|all elemental) resistance", re.IGNORECASE)),
    ("Cold Resist", re.compile(r"to (?:cold|all elemental) resistance", re.IGNORECASE)),
    ("Lightning Resist", re.compile(r"to (?:lightning|all elemental) resistance", re.IGNORECASE)),
    ("Chaos Resist", re.compile(r"to chaos resistance", re.IGNORECASE)),
    ("Spirit", re.compile(r"(?:to spirit|spirit)", re.IGNORECASE)),
    ("Movement Speed", re.compile(r"increased movement speed", re.IGNORECASE)),
    ("+Gem Level", re.compile(r"\+\d+\s+to level of .*skills", re.IGNORECASE)),
    ("Crit Chance", re.compile(r"critical (?:hit|strike) chance", re.IGNORECASE)),
    ("Crit Damage", re.compile(r"critical (?:damage bonus|strike multiplier)", re.IGNORECASE)),
    ("Attack/Cast Speed", re.compile(r"increased (?:attack|cast|skill) speed", re.IGNORECASE)),
    (
        "Damage Scaling",
        re.compile(
            r"(?:increased|more|adds .* to .*) "
            r"(?:spell|physical|elemental|fire|cold|lightning|chaos|attack) damage",
            re.IGNORECASE,
        ),
    ),
    (
        "Attributes",
        re.compile(r"to (?:strength|dexterity|intelligence|all attributes)", re.IGNORECASE),
    ),
    (
        "Armour/Evasion",
        re.compile(
            r"(?:to armour|to evasion rating|% increased (?:armour|evasion))",
            re.IGNORECASE,
        ),
    ),
)


def _extract_item_stat_families(raw_text: str) -> list[str]:
    """Extract normalized target stat families from a PoB2 item raw block."""
    if not raw_text:
        return []
    # Skip header lines up to Implicits / separator so base names don't false-match
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    body_start = 0
    for idx, ln in enumerate(lines):
        if ln.startswith("Implicits:") or ln.startswith("--------"):
            body_start = idx + 1
    body = "\n".join(lines[body_start:]) if body_start < len(lines) else raw_text
    found: list[str] = []
    for label, pat in _TARGET_STAT_PATTERNS:
        if pat.search(body):
            found.append(label)
    return found


def build_target_checklist(
    service: BuildService,
    slot_a: str,
    slot_b: str | GuideTextSpec,
    *,
    dewater: bool = False,
) -> dict[str, Any]:
    """Build a Guide-vs-Character checklist comparing `slot_a` (current) against `slot_b` (target).

    Surfaces:
    - `hard_warnings` FIRST (uncapped resists, unmet attributes, negative Spirit on `slot_a`),
    - `slot_stat_coverage` ("3/4 target stats" + missing stat families per slot),
    - `config_diff` (side-by-side config option attribution between `slot_a` and `slot_b`),
    - `mutation_roi` (ranked single-slot PoB2 DPS/EHP delta swapping `slot_b`'s item onto `slot_a`).
    """
    insp_a = service.inspect_build(slot_a, include_item_raw=True)
    stats_a: BuildStats = insp_a["stats"]
    if dewater:
        stats_a = service.audit_build(slot_a, apply_dewater=False).sustainable_pinnacle_stats

    # 1. Hard warnings FIRST (current character defects before tuning DPS)
    hard_warnings: list[dict[str, Any]] = []
    for elem, cur_val, cap in (
        ("Fire", stats_a.fire_resist, 75.0),
        ("Cold", stats_a.cold_resist, 75.0),
        ("Lightning", stats_a.lightning_resist, 75.0),
    ):
        if cur_val < cap:
            hard_warnings.append(
                {
                    "severity": "critical",
                    "code": f"uncapped_{elem.lower()}_res",
                    "message": (
                        f"{elem} Resistance is {cur_val:.0f}% "
                        f"(missing {cap - cur_val:.0f}% to 75% cap)."
                    ),
                }
            )
    if stats_a.chaos_resist < 0.0:
        hard_warnings.append(
            {
                "severity": "high",
                "code": "negative_chaos_res",
                "message": f"Chaos Resistance is {stats_a.chaos_resist:.0f}% (< 0%).",
            }
        )
    if not stats_a.attributes_met:
        hard_warnings.append(
            {
                "severity": "critical",
                "code": "unmet_attributes",
                "message": (
                    f"Attribute requirements unmet on {slot_a} "
                    f"(Str {stats_a.str_total}/{stats_a.req_str}, "
                    f"Dex {stats_a.dex_total}/{stats_a.req_dex}, "
                    f"Int {stats_a.int_total}/{stats_a.req_int})."
                ),
            }
        )
    if stats_a.spirit_calculated and stats_a.spirit_unreserved < 0:
        hard_warnings.append(
            {
                "severity": "critical",
                "code": "negative_spirit",
                "message": f"Spirit over-reserved ({stats_a.spirit_unreserved:+d} unreserved).",
            }
        )

    current = {
        "current_slot": slot_a,
        "hard_warnings": hard_warnings,
        "current_dps": round(stats_a.full_dps or stats_a.effective_dps, 2),
        "current_ehp": round(stats_a.total_ehp, 2),
    }
    if isinstance(slot_b, dict):
        build = insp_a["stats"]
        present = {
            "gem": {
                gem["name"]
                for group in insp_a["skills"]["socketGroups"]
                if group["enabled"]
                for gem in group["gems"]
                if gem["enabled"]
            },
            "unique": {
                _clean_item_title(item) for item in insp_a["items"] if item["rarity"] == "UNIQUE"
            },
            "keystone": set(build.keystones),
            "notable": set(build.notables + build.ascendancy_notables),
            "ascendancy": {build.ascendancy_name},
        }
        return {
            **current,
            "target_slot": None,
            "target_dps": None,
            "target_ehp": None,
            "slot_stat_coverage": None,
            "config_diff": None,
            "mutation_roi": None,
            "requirements": [
                {**req, "met": req["name"] in present[req["kind"]]}
                for req in slot_b["requirements"]
            ],
            "ambiguous_lines": slot_b["ambiguous_lines"],
        }

    insp_b = service.inspect_build(slot_b, include_item_raw=True)
    stats_b: BuildStats = insp_b["stats"]
    if dewater:
        stats_b = service.audit_build(slot_b, apply_dewater=False).sustainable_pinnacle_stats

    # 2. Per-slot target stat coverage
    items_a = {
        str(it["slot"]): it
        for it in (insp_a.get("items") or ())
        if isinstance(it, Mapping) and it.get("slot")
    }
    items_b = {
        str(it["slot"]): it
        for it in (insp_b.get("items") or ())
        if isinstance(it, Mapping) and it.get("slot")
    }
    slot_stat_coverage: list[dict[str, Any]] = []
    batch_candidates: list[dict[str, Any]] = []

    for eq_slot, ib in items_b.items():
        if eq_slot.startswith("Flask") or eq_slot.startswith("Charm"):
            continue
        raw_b = str(ib.get("raw") or "").strip()
        ia = items_a.get(eq_slot)
        raw_a = str(ia.get("raw") or "").strip() if ia else ""
        target_fams = _extract_item_stat_families(raw_b)
        cur_fams = set(_extract_item_stat_families(raw_a))
        matched = [f for f in target_fams if f in cur_fams]
        missing = [f for f in target_fams if f not in cur_fams]
        name_a = str(ia.get("name") or ia.get("baseName") or "") if ia else None
        name_b = str(ib.get("name") or ib.get("baseName") or "") or None
        same_item = bool(ia and raw_a and raw_a == raw_b)
        slot_stat_coverage.append(
            {
                "equipment_slot": eq_slot,
                "current_item": name_a,
                "target_item": name_b,
                "matched_count": len(matched),
                "target_count": len(target_fams),
                "coverage": f"{len(matched)}/{len(target_fams)} target stats",
                "matched_stats": matched,
                "missing_stats": missing,
                "same_item": same_item,
            }
        )
        if raw_b and not same_item:
            batch_candidates.append(
                {
                    "id": eq_slot,
                    "label": f"{eq_slot}: {name_b or eq_slot}",
                    "targetSlot": eq_slot,
                    "itemText": raw_b,
                }
            )

    # 3. Config diff attribution (which slot sets each active flag)
    raw_cfg_a = insp_a.get("config") if isinstance(insp_a.get("config"), Mapping) else {}
    raw_cfg_b = insp_b.get("config") if isinstance(insp_b.get("config"), Mapping) else {}
    cfg_a = raw_cfg_a.get("input") if isinstance(raw_cfg_a.get("input"), Mapping) else raw_cfg_a
    cfg_b = raw_cfg_b.get("input") if isinstance(raw_cfg_b.get("input"), Mapping) else raw_cfg_b
    config_diff: list[dict[str, Any]] = []
    for k in sorted(set(cfg_a.keys()) | set(cfg_b.keys())):
        va = cfg_a.get(k)
        vb = cfg_b.get(k)
        if va != vb:
            set_by = (
                "both_differ"
                if (va is not None and vb is not None)
                else (slot_b if vb is not None else slot_a)
            )
            config_diff.append(
                {
                    "option": str(k),
                    "slot_a_value": va,
                    "slot_b_value": vb,
                    "set_by": set_by,
                }
            )

    # 4. Ranked single-slot mutation ROI (1 batched non-destructive Lua eval on slot_a)
    mutation_roi: list[dict[str, Any]] = []
    if batch_candidates:
        try:
            batch_res = service.bridge.call(
                "diff_items_batch",
                {
                    "slot": slot_a,
                    "items": batch_candidates,
                    "sortBy": "FullDPS",
                },
            )
            for row in batch_res.get("results") or ():
                if not isinstance(row, Mapping) or not row.get("ok"):
                    continue
                eq_slot = str(row.get("id") or row.get("targetSlot") or "")
                deltas = row.get("delta") if isinstance(row.get("delta"), Mapping) else {}
                pcts = row.get("pctChange") if isinstance(row.get("pctChange"), Mapping) else {}
                dps_d = float(
                    deltas.get("FullDPS")
                    or deltas.get("EffectiveDPS")
                    or deltas.get("TotalDPS")
                    or 0.0
                )
                dps_p = float(
                    pcts.get("FullDPS") or pcts.get("EffectiveDPS") or pcts.get("TotalDPS") or 0.0
                )
                ehp_d = float(deltas.get("TotalEHP") or 0.0)
                ehp_p = float(pcts.get("TotalEHP") or 0.0)
                ia = items_a.get(eq_slot)
                ib = items_b.get(eq_slot)
                cur_nm = str(ia.get("name") or ia.get("baseName") or "") if ia else None
                tgt_nm = str(ib.get("name") or ib.get("baseName") or "") if ib else None
                mutation_roi.append(
                    {
                        "equipment_slot": eq_slot,
                        "current_item": cur_nm,
                        "target_item": tgt_nm,
                        "dps_delta": round(dps_d, 2),
                        "dps_delta_pct": round(dps_p, 2),
                        "ehp_delta": round(ehp_d, 2),
                        "ehp_delta_pct": round(ehp_p, 2),
                        "warnings": list(row.get("warnings") or ()),
                    }
                )
            mutation_roi.sort(
                key=lambda r: (
                    -float(r["dps_delta_pct"]),
                    -float(r["ehp_delta_pct"]),
                    r["equipment_slot"],
                )
            )
            for idx, row in enumerate(mutation_roi, start=1):
                row["rank"] = idx
        except Exception:
            mutation_roi = []

    return {
        **current,
        "target_slot": slot_b,
        "slot_stat_coverage": slot_stat_coverage,
        "config_diff": config_diff,
        "mutation_roi": mutation_roi,
        "target_dps": round(stats_b.full_dps or stats_b.effective_dps, 2),
        "target_ehp": round(stats_b.total_ehp, 2),
    }
