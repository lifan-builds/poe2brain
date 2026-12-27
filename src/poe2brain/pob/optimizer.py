# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import (
    DEFAULT_LEAGUE,
    GameRealm,
    get_game_realm,
    require_international,
)
from poe2brain.models.builds import (
    CalcBreakdownReport,
    CalcModProvenanceRow,
    CalcSourceTotal,
    CalcStatMatch,
    CurrentSupportImpact,
    MegalomaniacCombo,
    MegalomaniacSearchReport,
    RadiusJewelCandidate,
    RadiusJewelRankingReport,
    RuneOptimizationReport,
    RuneSocketRecommendation,
    SlotRuneCandidate,
    SlotStatWeights,
    SupportGemCandidate,
    SupportGemRankingReport,
)
from poe2brain.models.common import Poe2Model
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.slots import WEAPON_SLOTS, weapon_set_for_slot, weapon_slots_for_set
from poe2brain.pob.stats import _elemental_resistances, _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


AnointSsfTier = Literal["farmable_delirium", "concentrated_high_tier", "endgame_simulacrum"]

LIQUID_EMOTION_BY_RECIPE_TOKEN: dict[str, tuple[str, AnointSsfTier]] = {
    "Ire": ("Diluted Liquid Ire", "farmable_delirium"),
    "Guilt": ("Diluted Liquid Guilt", "farmable_delirium"),
    "Greed": ("Diluted Liquid Greed", "farmable_delirium"),
    "Paranoia": ("Liquid Paranoia", "farmable_delirium"),
    "Envy": ("Liquid Envy", "farmable_delirium"),
    "Disgust": ("Liquid Disgust", "farmable_delirium"),
    "Despair": ("Liquid Despair", "farmable_delirium"),
    "Fear": ("Concentrated Liquid Fear", "concentrated_high_tier"),
    "Suffering": ("Concentrated Liquid Suffering", "concentrated_high_tier"),
    "Isolation": ("Concentrated Liquid Isolation", "concentrated_high_tier"),
    "Melancholy": ("Potent Liquid Melancholy", "endgame_simulacrum"),
    "Ferocity": ("Potent Liquid Ferocity", "endgame_simulacrum"),
    "Contempt": ("Potent Liquid Contempt", "endgame_simulacrum"),
}


def _resolve_anoint_emotions(
    raw_recipe: Sequence[Any] | None,
) -> tuple[list[str], AnointSsfTier | None]:
    if not raw_recipe:
        return [], None
    emotions: list[str] = []
    tier_rank = 0
    rank_to_tier: dict[int, AnointSsfTier] = {
        1: "farmable_delirium",
        2: "concentrated_high_tier",
        3: "endgame_simulacrum",
    }
    tier_to_rank: dict[AnointSsfTier, int] = {
        "farmable_delirium": 1,
        "concentrated_high_tier": 2,
        "endgame_simulacrum": 3,
    }
    for tok in raw_recipe:
        key = str(tok).strip()
        if not key:
            continue
        mapped = LIQUID_EMOTION_BY_RECIPE_TOKEN.get(key)
        if mapped is not None:
            emotions.append(mapped[0])
            tier_rank = max(tier_rank, tier_to_rank[mapped[1]])
        else:
            emotions.append(key if "Liquid" in key else f"Liquid {key}")
            tier_rank = max(tier_rank, 1)
    return emotions, rank_to_tier.get(tier_rank)


class PassiveNodeUpgrade(Poe2Model):
    node_id: int
    string_id: str | None = None
    name: str
    node_type: str = "Notable"
    stats: list[str] = Field(default_factory=list)
    path_dist: int | None = None
    path_node_ids: list[int] = Field(default_factory=list)
    single_node_delta: float = 0.0
    single_node_pct: float = 0.0
    full_path_delta: float = 0.0
    full_path_pct: float = 0.0
    per_point_delta: float = 0.0
    per_point_pct: float = 0.0
    anoint_emotions: list[str] = Field(default_factory=list)
    ssf_anoint_tier: AnointSsfTier | None = None
    respec_gold_if_swapped: int | None = None
    condition_notes: list[str] = Field(default_factory=list)


class PassiveTreeSearchReport(Poe2Model):
    slot: str = "main"
    query: str
    resolved_query: str
    matches: list[PassiveNodeUpgrade] = Field(default_factory=list)
    planned_notables: list[str] = Field(default_factory=list)
    planned_path_node_ids: list[int] = Field(default_factory=list)
    points_used: int = 0
    dps_delta: float = 0.0
    ehp_delta: float = 0.0


def _rewrite_item_runes(raw_text: str, keep_locked: Sequence[str], new_runes: Sequence[str]) -> str:
    """Rewrite overwriteable `Rune:` lines on PoB2 item text while preserving locked runes."""
    final_runes = [*keep_locked, *new_runes]
    out_lines: list[str] = []
    inserted = False
    for ln in raw_text.splitlines():
        stripped = ln.strip()
        if stripped.startswith("Rune:"):
            if not inserted:
                out_lines.extend(f"Rune: {rn}" for rn in final_runes)
                inserted = True
            continue
        if stripped.startswith("{enchant}{rune}"):
            continue
        out_lines.append(ln)
        if not inserted and stripped.startswith("Sockets:"):
            out_lines.extend(f"Rune: {rn}" for rn in final_runes)
            inserted = True
    return "\n".join(out_lines)


_ALLOCATES_RE = re.compile(r"(?im)^(?:\{[^}]+\})*Allocates\s+(.+?)\s*$")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PER_DENOM_RE = re.compile(r"\bper\s+\d+(?:\.\d+)?\b")
_UP_TO_PCT_RE = re.compile(r"\bup\s+to\s+(\d+(?:\.\d+)?)\s*%")
_PLUS_LEVEL_RE = re.compile(r"\+\s*(\d+)\s+to\s+level\s+of")
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
_FAST_ANOINT_OFFENCE_STATS = frozenset({"FullDPS", "EffectiveDPS", "CombinedDPS", "TotalDPS"})
_FAST_ANOINT_DEFENCE_STATS = frozenset({"TotalEHP", "Life", "EnergyShield", "Armour", "Evasion"})
_FAST_ANOINT_SUPPORTED_STATS = _FAST_ANOINT_OFFENCE_STATS | _FAST_ANOINT_DEFENCE_STATS

_LOG = logging.getLogger(__name__)
_HIT_RECENTLY_RE = re.compile(
    r"if you(?:'ve| have) hit (?:an enemy |a cursed enemy )?recently", re.IGNORECASE
)
_MINION_HIT_RECENTLY_NOTE = (
    "PoB2 counts 'Hit Recently' as active because the measured minion skill hits. "
    "In game it needs your own hits."
)
# PoB2 config options that say the player hits: each one also sets "Hit Recently".
_PLAYER_HIT_CONFIG = (
    "conditionHitRecently",
    "conditionHitSpellRecently",
    "conditionHitMeleeRecently",
    "conditionHitProjectileRecently",
)
_ANOINT_BATCH_SIZE = 50

_WEAPON_LINE_GATES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("with bows", "bow skills", "bow attacks", "from equipped quiver", "quiver"),
        ("bow", "quiver"),
    ),
    (("with crossbows", "crossbow", "bolts", "reload"), ("crossbow",)),
    (("with maces", "mace", "hammers"), ("mace", "hammer")),
    (("with quarterstaves", "quarterstaff"), ("quarterstaff", "warstaff")),
    (("with spears", "spear"), ("spear",)),
    (("with flails", "flail"), ("flail",)),
    (("with swords", "sword"), ("sword",)),
    (("with axes", "axe"), ("axe",)),
    (("with daggers", "dagger"), ("dagger",)),
    (("with claws", "claw"), ("claw",)),
    (("with wands", "wand"), ("wand",)),
    (("with staves", "staff"), ("staff",)),
    (("with sceptres", "sceptre"), ("sceptre",)),
    (("with shields", "shield", "raised shield", "block"), ("shield", "buckler")),
    (("with foci", "equipped focus"), ("focus",)),
    (("while shapeshifted", "bear form", "wolf form", "wyvern form", "talisman"), ("talisman",)),
)

_PURE_SPELL_HINTS = (
    "spark",
    "comet",
    "lightning bolt",
    "arc",
    "ball lightning",
    "frostbolt",
    "fireball",
    "eye of winter",
    "essence drain",
    "contagion",
    "hexblast",
    "flameblast",
    "ember fusillade",
    "ice nova",
    "cold snap",
    "detonate dead",
    "bone cage",
    "bonestorm",
    "dark effigy",
    "orb of storms",
    "mana tempest",
    "cast on ",
)


def _score_anoint_node(
    stats_lines: Sequence[str],
    *,
    stat: str,
    weapon_hay: str,
    skill_hay: str,
    cfg_input: Mapping[str, Any],
    is_attack: bool,
    is_spell: bool,
    is_minion: bool,
    is_crit: bool,
    has_mark: bool,
    has_curse: bool,
    has_herald: bool,
    has_flask: bool,
    has_totem: bool,
    is_es_heavy: bool,
) -> float:
    if not stats_lines:
        return 0.0
    is_defence = stat in _FAST_ANOINT_DEFENCE_STATS
    total = 0.0
    cond_moving = bool(cfg_input.get("conditionMoving"))
    cond_ignited = bool(cfg_input.get("conditionEnemyIgnited"))
    cond_chilled = bool(
        cfg_input.get("conditionEnemyChilled") or cfg_input.get("conditionEnemyFrozen")
    )
    cond_shocked = bool(cfg_input.get("conditionEnemyShocked"))
    cond_bleeding = bool(cfg_input.get("conditionEnemyBleeding"))
    cond_blinded = bool(cfg_input.get("conditionEnemyBlinded"))
    has_rage = float(cfg_input.get("multiplierRage") or 0) > 0 or "rage" in skill_hay

    for raw_ln in stats_lines:
        ln = raw_ln.lower().strip()
        if not ln:
            continue
        # Gate weapon-specific lines when the build does not equip that weapon class
        gated_out = False
        for line_toks, req_weapons in _WEAPON_LINE_GATES:
            if any(tok in ln for tok in line_toks):
                if not any(w in weapon_hay for w in req_weapons):
                    gated_out = True
                break
        if gated_out:
            continue
        if (
            "minion" in ln or "companion" in ln or "offering" in ln or "skeletal" in ln
        ) and not is_minion:
            continue
        if ("totem" in ln or "ballista" in ln) and not has_totem:
            continue
        if ("trap" in ln or "mine" in ln) and ("trap" not in skill_hay and "mine" not in skill_hay):
            continue
        if ("mark" in ln and "marked" not in ln and "enemies you mark" in ln) and not has_mark:
            continue
        if "marked" in ln and not has_mark:
            continue
        if ("curse" in ln or "cursed" in ln or "hex" in ln) and not has_curse:
            continue
        if "herald" in ln and not has_herald:
            continue

        cleaned_ln = _PER_DENOM_RE.sub("", ln)
        up_to_m = _UP_TO_PCT_RE.search(ln)
        pct_nums = [float(x) for x in _PCT_RE.findall(cleaned_ln)]
        if up_to_m:
            mag = min(float(up_to_m.group(1)), 40.0)
        elif pct_nums:
            mag = max(pct_nums)
        else:
            lvl_m = _PLUS_LEVEL_RE.search(ln)
            if lvl_m:
                mag = float(lvl_m.group(1))
            else:
                nums = [float(x) for x in _NUM_RE.findall(cleaned_ln)]
                mag = min(max(nums), 50.0) if nums else 10.0

        if is_defence:
            if stat == "EnergyShield" or (stat == "TotalEHP" and is_es_heavy):
                if "maximum energy shield" in ln or "energy shield" in ln:
                    total += mag * 2.5
            if stat == "Life" or (stat == "TotalEHP" and not is_es_heavy):
                if "maximum life" in ln:
                    total += mag * 2.5
            if "evasion" in ln and (stat in ("TotalEHP", "Evasion")):
                total += mag * 1.4
            if "armour" in ln and (stat in ("TotalEHP", "Armour")):
                total += mag * 1.4
            if "deflect" in ln or "maximum" in ln and "resistance" in ln:
                total += mag * 3.0
            if "elemental resistances" in ln or "chaos resistance" in ln:
                total += mag * 1.6
            if "damage taken" in ln and ("less" in ln or "reduced" in ln or "taken from" in ln):
                total += mag * 2.5
            continue

        # Offence scoring
        if not is_attack and (
            "attack damage" in ln or "attack speed" in ln or "with attacks" in ln
        ):
            continue
        if not is_spell and ("spell damage" in ln or "cast speed" in ln or "with spells" in ln):
            continue
        if "while moving" in ln and not cond_moving:
            continue
        if "against ignited" in ln and not cond_ignited:
            continue
        if ("against chilled" in ln or "against frozen" in ln) and not cond_chilled:
            continue
        if "against shocked" in ln and not cond_shocked:
            continue
        if "against bleeding" in ln and not cond_bleeding:
            continue
        if "against blinded" in ln and not cond_blinded:
            continue
        if "flask effect" in ln and not has_flask:
            continue
        if "rage" in ln and not has_rage:
            continue
        if "low life" in ln or ("on full life" in ln and "damage" not in ln):
            continue
        # Skip purely conditional/niche lines unless active
        if any(
            niche in ln
            for niche in (
                "recently",
                "immobilised",
                "heavy stunned",
                "against stunned",
                "on full life",
                "against demons",
                "against humanoids",
                "against constructs",
                "against beasts",
                "parrying",
                "invocation",
                "empowered attacks",
                "per combo",
                "pinned",
                "electrocute",
                "dazed",
                "parried",
                "armour break",
                "broken armour",
                "after spending",
                "for each different",
                "while surrounded",
                "while dual wielding",
                "while you have a charm",
                "if you've dealt",
            )
        ):
            # Keep crit recently when configured, discount other rare conditions
            if not ("crit" in ln and bool(cfg_input.get("conditionCritRecently"))):
                mag *= 0.25

        line_pts = 0.0
        if "take " in ln and "increased damage" in ln:
            line_pts = max(line_pts, mag * 6.5)
        if (
            "more damage" in ln
            or "more attack" in ln
            or "more spell" in ln
            or "more critical" in ln
        ):
            line_pts = max(line_pts, mag * 5.5)
        if "as extra" in ln and "damage" in ln:
            line_pts = max(line_pts, mag * 4.5)
        if "penetrates" in ln or ("ignore" in ln and "resistance" in ln):
            line_pts = max(line_pts, mag * 2.2)
        if _PLUS_LEVEL_RE.search(ln):
            line_pts = max(line_pts, mag * 50.0)
        if "lucky" in ln and ("damage" in ln or "critical" in ln):
            line_pts = max(line_pts, 65.0)
        if "attack speed" in ln or "cast speed" in ln or "skill speed" in ln:
            if "reduced" not in ln and "less" not in ln:
                line_pts = max(line_pts, mag * 4.2)
        if "critical damage bonus" in ln or "critical strike multiplier" in ln:
            line_pts = max(line_pts, mag * (1.6 if is_crit else 0.4))
        if "critical hit chance" in ln or "critical strike chance" in ln:
            line_pts = max(line_pts, mag * (1.15 if is_crit else 0.35))
        if (
            "increased" in ln
            and "damage" in ln
            and "taken" not in ln
            and "critical damage" not in ln
            and "ailment" not in ln
            and "duration" not in ln
        ):
            mult = 1.15
            if any(
                k in ln
                for k in (
                    "against ignited",
                    "while moving",
                    "within 2m",
                    "projectiles",
                    "attack damage",
                    "spell damage",
                    "elemental damage",
                    "hit",
                )
            ):
                mult = 1.4
            line_pts = max(line_pts, mag * mult)
        if "flammability" in ln and cond_ignited:
            line_pts = max(line_pts, mag * 0.2)
        if "accuracy rating" in ln and is_attack and "reduced" not in ln:
            line_pts = max(line_pts, mag * 0.35)
        if "reduced" in ln and any(
            k in ln for k in ("attack speed", "cast speed", "damage", "critical")
        ):
            line_pts -= mag * 1.2
        total += line_pts
    return total


@lru_cache(maxsize=1)
def _load_sqlite_anoint_recipes() -> tuple[dict[int, list[str]], dict[str, list[str]]]:
    """Load bundled PoE2 1.0 Delirium anoint recipes from SQLite (`by_id`, `by_name_low`)."""
    by_id: dict[int, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    try:
        from poe2brain.knowledge.db import GamedataDB

        with GamedataDB(auto_sync=False) as db:
            rows = db.query_all(
                "SELECT node_id, name, emotion_1, emotion_2, emotion_3 FROM anoints"
            )
    except Exception:
        return by_id, by_name
    for r in rows:
        recipe = [str(r[k]).strip() for k in ("emotion_1", "emotion_2", "emotion_3") if r[k]]
        if not recipe:
            continue
        raw_nid = str(r["node_id"] or "").strip()
        if raw_nid.isdigit():
            by_id[int(raw_nid)] = recipe
        nm = str(r["name"] or "").strip().lower()
        if nm:
            by_name.setdefault(nm, recipe)
    return by_id, by_name


def _minions_lead_damage(raw_stats: Mapping[str, Any]) -> bool:
    """True when minions deal most of the ranked damage.

    With Full DPS that is their share of all included skills, otherwise the selected skill decides.
    """
    full_dps = float(raw_stats.get("FullDPS") or 0.0)
    if full_dps > 0:
        return float(raw_stats.get("MinionFullDPS") or 0.0) > full_dps / 2
    minion_dps = float(raw_stats.get("MinionSkillDPS") or 0.0)
    return minion_dps > float(raw_stats.get("PlayerSkillDPS") or 0.0)


class _AnointMeasurementError(Pob2BridgeError):
    """PoB2 left anoints unmeasured, so an empty ranking would not mean "no gain"."""


def _note_minion_hit_conditions(
    nodes: Sequence[PassiveNodeUpgrade], summary: Mapping[str, Any]
) -> None:
    """Mark bonuses PoB2 enables because the minion skill hits, not the player.

    `summary` is the `get_build_summary` response of the ranked build.
    """
    stats = summary.get("stats") or {}
    if not _minions_lead_damage(stats) or stats.get("PlayerSkillDPS"):
        return
    cfg_input = (summary.get("config") or {}).get("input") or {}
    if isinstance(cfg_input, Mapping) and any(cfg_input.get(k) for k in _PLAYER_HIT_CONFIG):
        return
    for node in nodes:
        if any(_HIT_RECENTLY_RE.search(line) for line in node.stats):
            node.condition_notes.append(_MINION_HIT_RECENTLY_NOTE)


def _measure_anoint_candidates(
    service: BuildService,
    slot: str,
    *,
    eff_stat: str,
    selected_keys: Sequence[tuple[str, ...]],
    probe_node_ids: Sequence[int],
    base_val: float,
    top_n: int,
) -> list[tuple[tuple[str, ...], float, float]]:
    """Gain and percentage of each pre-filtered candidate that raises the stat."""
    eval_pairs: list[tuple[tuple[str, ...], float, float]] = []
    used_fast_rpc = False
    try:
        fast_wrapper = service.bridge.call(
            "call_batch",
            {
                "calls": [
                    {
                        "method": "rank_anoint_candidates",
                        "params": {
                            "slot": slot,
                            "stat": eff_stat,
                            "nodeIds": probe_node_ids,
                            "topN": top_n,
                        },
                    }
                ]
            },
            timeout=max(service.bridge.request_timeout, 60.0),
        )
        wrapper_results = fast_wrapper.get("results") or []
        first_item = wrapper_results[0] if wrapper_results else None
        fast_batch = (
            first_item.get("result")
            if isinstance(first_item, Mapping) and first_item.get("ok")
            else None
        )
        fast_rows = fast_batch.get("results") if isinstance(fast_batch, Mapping) else None
        if isinstance(fast_rows, list) and len(fast_rows) == len(selected_keys):
            used_fast_rpc = True
            for skey, row in zip(selected_keys, fast_rows, strict=False):
                if not isinstance(row, Mapping) or not row.get("ok"):
                    continue
                delta_val = float(row.get("delta") or 0.0)
                if delta_val <= 0.001:
                    continue
                pct_val = (
                    float(row["pct"])
                    if row.get("pct") is not None
                    else ((delta_val / base_val * 100.0) if base_val > 0 else 0.0)
                )
                eval_pairs.append((skey, delta_val, pct_val))
    except Exception:
        used_fast_rpc = False

    if not used_fast_rpc:
        calls = [
            {
                "method": "diff_passive_nodes",
                "params": {"slot": slot, "addNodeIds": [nid]},
            }
            for nid in probe_node_ids
        ]
        batch_res = service.bridge.call(
            "call_batch",
            {"calls": calls},
            timeout=max(service.bridge.request_timeout, 60.0),
        )
        results = batch_res.get("results") or []
        for skey, item in zip(selected_keys, results, strict=False):
            if not isinstance(item, Mapping) or not item.get("ok"):
                continue
            res = item.get("result") or {}
            delta_map = res.get("delta") or {}
            pct_map = res.get("pctChange") or {}
            delta_val = float(delta_map.get(eff_stat, delta_map.get("EffectiveDPS", 0.0)) or 0.0)
            if delta_val <= 0.001:
                continue
            pct_val = (
                float(pct_map[eff_stat])
                if eff_stat in pct_map and pct_map[eff_stat] is not None
                else ((delta_val / base_val * 100.0) if base_val > 0 else 0.0)
            )
            eval_pairs.append((skey, delta_val, pct_val))
    return eval_pairs


def _measure_every_anoint(
    service: BuildService,
    slot: str,
    *,
    stat: str,
    node_ids: Sequence[int],
    base_val: float,
    top_n: int,
) -> dict[int, tuple[float, float]]:
    """Gain and percentage of every anoint that raises `stat`, by node id.

    Small batches keep each call far below the bridge and daemon time limits. A lost connection is
    an error, not a retry: PoB2 restarts with an empty build, whose values would look like results.
    """

    def _call(calls: list[dict[str, Any]]) -> list[Any]:
        try:
            response = service.bridge.call(
                "call_batch",
                {"calls": calls},
                timeout=max(service.bridge.request_timeout, 60.0),
                retry_on_crash=False,
            )
        except (Pob2BridgeError, OSError) as exc:
            raise _AnointMeasurementError(
                f"PoB2 stopped after {done} of {len(node_ids)} anoints: {exc}",
                code=getattr(exc, "code", None),
                timed_out=getattr(exc, "timed_out", False),
            ) from exc
        results = response.get("results") or []
        if len(results) != len(calls):
            raise _AnointMeasurementError(f"PoB2 answered {len(results)} of {len(calls)} calls")
        return results

    def _check_build(measured_base: Any) -> None:
        if not math.isclose(float(measured_base or 0.0), base_val, rel_tol=1e-6):
            raise _AnointMeasurementError(
                f"The build in slot {slot!r} changed while its anoints were measured; run it again"
            )

    done = 0
    gains: dict[int, tuple[float, float]] = {}
    failed: list[int] = []

    def _record(nid: int, delta: Any) -> None:
        gain = float(delta or 0.0)
        if gain > 0.001:
            gains[nid] = (gain, gain / base_val * 100.0 if base_val > 0 else 0.0)

    for start in range(0, len(node_ids), _ANOINT_BATCH_SIZE):
        batch = list(node_ids[start : start + _ANOINT_BATCH_SIZE])
        params = {"slot": slot, "stat": stat, "nodeIds": batch, "topN": top_n, "exact": True}
        reply = _call([{"method": "rank_anoint_candidates", "params": params}])[0]
        if not reply.get("ok"):
            raise _AnointMeasurementError(f"PoB2 could not rank anoints: {reply.get('error')}")
        _check_build(reply["result"].get("baseValue"))
        rows = {row.get("nodeId"): row for row in reply["result"].get("results") or []}
        for nid in batch:
            row = rows.get(nid) or {}
            if row.get("ok"):
                _record(nid, row.get("delta"))
            else:
                failed.append(nid)
        done += len(batch)

    unmeasured = 0
    for start in range(0, len(failed), _ANOINT_BATCH_SIZE):
        batch = failed[start : start + _ANOINT_BATCH_SIZE]
        replies = _call(
            [
                {"method": "diff_passive_nodes", "params": {"slot": slot, "addNodeIds": [nid]}}
                for nid in batch
            ]
        )
        for nid, reply in zip(batch, replies, strict=True):
            if not reply.get("ok"):
                unmeasured += 1
                continue
            diff = reply["result"]
            _check_build((diff.get("before") or {}).get(stat))
            _record(nid, diff["delta"].get(stat))
    if unmeasured:
        # A shared daemon restarts a crashed PoB2 by itself: then the build is gone, not the anoint.
        reply = _call([{"method": "get_build_summary", "params": {"slot": slot}}])[0]
        _check_build(reply["result"]["stats"].get(stat) if reply.get("ok") else None)
        message = f"PoB2 could not measure {unmeasured} of {len(node_ids)} anoints"
        if not gains:
            raise _AnointMeasurementError(message)
        _LOG.warning("%s; the ranking leaves them out", message)
    return gains


def _rank_anoints_fast(
    service: BuildService,
    slot: str,
    *,
    stat: str,
    top_n: int,
) -> list[PassiveNodeUpgrade] | None:
    """Batch-verify unallocated anointable notables in PoB2.

    Player damage and defence pre-filter the candidates by their text first. That estimate cannot
    tell what reaches minions, so when they lead the damage every candidate is measured.
    """
    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": True})
    base_stats_raw = summary.get("stats") or {}
    stats = _to_build_stats(
        base_stats_raw,
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
        config=summary.get("config"),
    )
    eff_stat = stat
    if eff_stat in ("FullDPS", "EffectiveDPS") or (
        # Minions leave the player's own CombinedDPS and TotalDPS at 0.
        eff_stat in _FAST_ANOINT_OFFENCE_STATS
        and not base_stats_raw.get(eff_stat)
        and _minions_lead_damage(base_stats_raw)
    ):
        full_val = float(base_stats_raw.get("FullDPS") or 0.0)
        eff_stat = "FullDPS" if full_val > 0 else "EffectiveDPS"
    base_val = float(base_stats_raw.get(eff_stat) or 0.0)
    if base_val <= 0 and eff_stat in _FAST_ANOINT_OFFENCE_STATS:
        base_val = stats.effective_dps

    sn = service.bridge.call(
        "search_nodes",
        {
            "slot": slot,
            "query": "",
            "nodeType": "Notable",
            "limit": 2000,
            "skipPaths": True,
            "anointableOnly": True,
        },
    )
    raw_nodes = sn.get("nodes") or []
    if not raw_nodes:
        # Upstream PoB2 TreeData/1_0/tree.lua omits Delirium `recipe` tables prior to .datc64
        # export; hydrate unallocated non-ascendancy notables from bundled 1.0 SQLite `anoints`.
        by_id, by_name = _load_sqlite_anoint_recipes()
        if by_id or by_name:
            sn_all = service.bridge.call(
                "search_nodes",
                {
                    "slot": slot,
                    "query": "",
                    "nodeType": "Notable",
                    "limit": 2000,
                    "skipPaths": True,
                    "anointableOnly": False,
                },
            )
            hydrated: list[dict[str, Any]] = []
            for nd in sn_all.get("nodes") or ():
                if not isinstance(nd, Mapping):
                    continue
                if nd.get("allocated") or nd.get("ascendancyName"):
                    continue
                nid_val = nd.get("id")
                nid_int = int(nid_val) if isinstance(nid_val, int) else None
                nm_low = str(nd.get("name") or "").strip().lower()
                recipe = (
                    by_id.get(nid_int) if nid_int is not None else None
                ) or by_name.get(nm_low)
                if recipe:
                    hydrated.append({**nd, "recipe": list(recipe)})
            raw_nodes = hydrated
    if not raw_nodes:
        return None

    # Exclude notables already granted via item enchant (`Allocates <Notable>`)
    granted_names: set[str] = set()
    weapon_parts: list[str] = []
    has_flask = False
    for it in summary.get("items") or []:
        if not isinstance(it, Mapping):
            continue
        s_name = str(it.get("slot") or "")
        if s_name in (
            "Weapon 1",
            "Weapon 2",
            "Weapon 1 Swap",
            "Weapon 2 Swap",
            "Weapon 1 Set 3",
            "Weapon 2 Set 3",
        ):
            weapon_parts.append(str(it.get("type") or "").lower())
            weapon_parts.append(str(it.get("baseName") or "").lower())
        if s_name.startswith("Flask"):
            has_flask = True
        raw_txt = str(it.get("raw") or "")
        for m in _ALLOCATES_RE.finditer(raw_txt):
            granted_names.add(m.group(1).strip().lower())

    weapon_hay = " ".join(weapon_parts)
    skills_info = summary.get("skills") or {}
    skill_parts = [
        str(stats.main_skill or ""),
        *[str(s) for s in stats.active_skills],
        str(skills_info.get("mainSkillName") or ""),
    ]
    for grp in skills_info.get("socketGroups") or skills_info.get("groups") or []:
        if isinstance(grp, Mapping):
            skill_parts.append(str(grp.get("label") or ""))
            for g in grp.get("gems") or []:
                if isinstance(g, Mapping) and g.get("name"):
                    skill_parts.append(str(g["name"]))
    skill_hay = " ".join(skill_parts).lower()
    cfg_input = (summary.get("config") or {}).get("input") or {}
    if not isinstance(cfg_input, Mapping):
        cfg_input = {}

    is_minion = stats.effective_dps_source == "minion" or any(
        k in skill_hay
        for k in ("spectre", "skeleton", "zombie", "minion", "companion", "raging spirit")
    )
    measure_all = eff_stat in _FAST_ANOINT_OFFENCE_STATS and _minions_lead_damage(base_stats_raw)
    if top_n > 30 and not measure_all:
        return None
    has_spell_weapon = any(w in weapon_hay for w in ("wand", "staff", "sceptre", "focus"))
    has_attack_weapon = any(
        w in weapon_hay
        for w in (
            "bow",
            "quiver",
            "crossbow",
            "mace",
            "quarterstaff",
            "warstaff",
            "spear",
            "sword",
            "axe",
            "dagger",
            "claw",
            "flail",
            "talisman",
        )
    )
    main_low = (stats.main_skill or "").lower()
    looks_pure_spell = any(sp in main_low for sp in _PURE_SPELL_HINTS)
    is_spell = looks_pure_spell or has_spell_weapon or ("cast on" in skill_hay)
    is_attack = (has_attack_weapon and not looks_pure_spell) or (not is_spell)
    if not has_attack_weapon and not has_spell_weapon:
        is_attack = True
        is_spell = True
    is_crit = stats.crit_chance >= 8.0 or stats.crit_multiplier > 2.0
    has_mark = "mark" in skill_hay
    has_curse = any(
        k in skill_hay
        for k in (
            "curse",
            "hex",
            "blasphemy",
            "conductivity",
            "flammability",
            "hypothermia",
            "despair",
            "enfeeble",
            "temporal chains",
            "elemental weakness",
            "vulnerability",
        )
    )
    has_herald = "herald" in skill_hay
    has_totem = "totem" in skill_hay or "ballista" in skill_hay
    is_es_heavy = stats.energy_shield > stats.life * 1.1

    # Deduplicate by exact stats tuple (same optimization as Lua singleCache[modKey])
    by_stat_key: dict[tuple[str, ...], list[Mapping[str, Any]]] = {}
    scored_keys: list[tuple[float, tuple[str, ...]]] = []
    for node in raw_nodes:
        if not isinstance(node, Mapping):
            continue
        if node.get("allocated") or node.get("ascendancyName"):
            continue
        recipe = node.get("recipe")
        if not isinstance(recipe, list) or not recipe:
            continue
        nm = str(node.get("name") or "")
        if nm.lower() in granted_names:
            continue
        st_lines = [str(s) for s in (node.get("stats") or []) if s]
        if not st_lines:
            continue
        skey = tuple(st_lines)
        if measure_all:
            # Equal text can still differ in effect, e.g. inside a jewel's radius.
            skey += (str(node["id"]),)
        if skey not in by_stat_key:
            sc = _score_anoint_node(
                st_lines,
                stat=stat,
                weapon_hay=weapon_hay,
                skill_hay=skill_hay,
                cfg_input=cfg_input,
                is_attack=is_attack,
                is_spell=is_spell,
                is_minion=is_minion,
                is_crit=is_crit,
                has_mark=has_mark,
                has_curse=has_curse,
                has_herald=has_herald,
                has_flask=has_flask,
                has_totem=has_totem,
                is_es_heavy=is_es_heavy,
            )
            by_stat_key[skey] = [node]
            if sc > 0.0 or measure_all:
                scored_keys.append((sc, skey))
        else:
            by_stat_key[skey].append(node)

    if not scored_keys:
        return None

    scored_keys.sort(key=lambda x: -x[0])
    probe_limit = (
        len(scored_keys) if measure_all else min(max(top_n * 6, 40), 45, len(scored_keys))
    )
    selected_keys = [skey for _, skey in scored_keys[:probe_limit]]
    probe_node_ids = [int(by_stat_key[skey][0]["id"]) for skey in selected_keys]

    if measure_all:
        gains = _measure_every_anoint(
            service, slot, stat=eff_stat, node_ids=probe_node_ids, base_val=base_val, top_n=top_n
        )
        eval_pairs = [
            (skey, *gains[nid])
            for skey, nid in zip(selected_keys, probe_node_ids, strict=True)
            if nid in gains
        ]
    else:
        eval_pairs = _measure_anoint_candidates(
            service,
            slot,
            eff_stat=eff_stat,
            selected_keys=selected_keys,
            probe_node_ids=probe_node_ids,
            base_val=base_val,
            top_n=top_n,
        )

    upgrades: list[PassiveNodeUpgrade] = []
    for skey, delta_val, pct_val in eval_pairs:
        for node in by_stat_key[skey]:
            p_dist = int(node["pathDist"]) if isinstance(node.get("pathDist"), int) else None
            emotions, ssf_tier = _resolve_anoint_emotions(node.get("recipe"))
            eff_dist = p_dist if (p_dist is not None and 0 < p_dist < 1000) else 1
            per_pt = (delta_val / eff_dist) if (p_dist is not None and p_dist < 1000) else 0.0
            per_pt_pct = (per_pt / base_val * 100.0) if base_val > 0 else 0.0
            upgrades.append(
                PassiveNodeUpgrade(
                    node_id=int(node["id"]),
                    string_id=str(node["stringId"]) if node.get("stringId") else None,
                    name=str(node.get("name") or ""),
                    node_type=str(node.get("type") or "Notable"),
                    stats=[str(s) for s in (node.get("stats") or [])],
                    path_dist=p_dist,
                    path_node_ids=[],
                    single_node_delta=delta_val,
                    single_node_pct=pct_val,
                    full_path_delta=delta_val,
                    full_path_pct=pct_val,
                    per_point_delta=per_pt,
                    per_point_pct=per_pt_pct,
                    anoint_emotions=emotions,
                    ssf_anoint_tier=ssf_tier,
                    respec_gold_if_swapped=None,
                )
            )

    if not upgrades:
        return [] if measure_all else None
    upgrades.sort(key=lambda u: (-u.single_node_delta, u.node_id))
    _note_minion_hit_conditions(upgrades[:top_n], summary)
    return upgrades[:top_n]


def _pob2_epoch(service: BuildService) -> Any:
    """Changes when the PoB2 process that holds the builds restarts, also inside the daemon."""
    bridge = service.bridge
    epoch = getattr(bridge, "state_epoch", None)
    if getattr(bridge, "socket_path", None) is None:
        return epoch
    try:
        return epoch, bridge.call("summary_cache_stats").get("stateEpoch")
    except Pob2BridgeError:  # connected without a daemon, or the daemon is gone
        return epoch, None


def ranked_dps_source(service: BuildService, slot: str) -> str | None:
    """Whose damage a finished ranking used; None when PoB2 cannot say it any more."""
    try:
        return service.get_stats(slot=slot).effective_dps_source
    except Pob2BridgeError as exc:
        _LOG.warning("Could not read the DPS source of the ranking: %s", exc)
        return None


def rank_passive_upgrades(
    service: BuildService,
    slot: str = "main",
    *,
    mode: Literal["perPoint", "total", "anoint"] = "perPoint",
    stat: str = "FullDPS",
    max_path_dist: int = 8,
    top_n: int = 15,
    include_keystones: bool = False,
) -> list[PassiveNodeUpgrade]:
    epoch = _pob2_epoch(service) if mode == "anoint" else None

    def check_same_pob2() -> None:
        # After a crash PoB2 restarts with an empty `main` build, which would be ranked instead.
        if mode == "anoint" and _pob2_epoch(service) != epoch:
            raise Pob2BridgeError("PoB2 restarted during the anoint ranking; load the build again")

    # No keystone has an anoint recipe, so include_keystones changes nothing for anoints.
    if mode == "anoint" and stat in _FAST_ANOINT_SUPPORTED_STATS:
        try:
            fast_res = _rank_anoints_fast(service, slot=slot, stat=stat, top_n=top_n)
            if fast_res is not None:
                check_same_pob2()
                return fast_res
        except _AnointMeasurementError as exc:
            raise Pob2BridgeError(str(exc), code=exc.code, timed_out=exc.timed_out) from exc
        except (Pob2BridgeError, OSError, ValueError, KeyError):
            check_same_pob2()

    res = service.bridge.call(
        "rank_passive_notables",
        {
            "slot": slot,
            "sortBy": mode,
            "stat": stat,
            "maxPathDist": max_path_dist,
            "topN": top_n,
            "includeKeystones": include_keystones,
        },
        timeout=max(service.bridge.request_timeout, 120.0),
    )
    check_same_pob2()
    from poe2brain.pob.upgrades import estimate_poe2_gold_respec

    cur_level = service.get_stats(slot=slot).level
    gold_per_pt = estimate_poe2_gold_respec(cur_level).gold_per_passive_point
    out: list[PassiveNodeUpgrade] = []
    for row in res.get("notables") or []:
        if not isinstance(row, Mapping):
            continue
        p_dist = int(row["pathDist"]) if isinstance(row.get("pathDist"), int) else None
        emotions, ssf_tier = _resolve_anoint_emotions(row.get("recipe"))
        respec_swap_gold = (
            (p_dist * gold_per_pt) if (mode != "anoint" and p_dist is not None) else None
        )
        out.append(
            PassiveNodeUpgrade(
                node_id=int(row["nodeId"]),
                string_id=str(row["stringId"]) if row.get("stringId") else None,
                name=str(row.get("name") or ""),
                node_type=str(row.get("type") or "Notable"),
                stats=[str(s) for s in (row.get("stats") or [])],
                path_dist=p_dist,
                path_node_ids=[int(pid) for pid in (row.get("pathNodeIds") or [])],
                single_node_delta=float(row.get("singleNodeDelta") or 0.0),
                single_node_pct=float(row.get("singleNodePct") or 0.0),
                full_path_delta=float(row.get("fullPathDelta") or 0.0),
                full_path_pct=float(row.get("fullPathPct") or 0.0),
                per_point_delta=float(row.get("perPointDelta") or 0.0),
                per_point_pct=float(row.get("perPointPct") or 0.0),
                anoint_emotions=emotions,
                ssf_anoint_tier=ssf_tier,
                respec_gold_if_swapped=respec_swap_gold,
            )
        )
    if any(_HIT_RECENTLY_RE.search(line) for node in out for line in node.stats):
        try:
            summary = service.bridge.call("get_build_summary", {"slot": slot})
            _note_minion_hit_conditions(out, summary)
        except Pob2BridgeError as exc:
            # The ranking is complete; only its explanation is missing.
            _LOG.warning("Could not check which hits enable 'Hit Recently': %s", exc)
    return out


def search_passive_tree(
    service: BuildService,
    query: str,
    *,
    slot: str = "main",
    max_path_dist: int = 30,
    top_n: int = 12,
    budget_points: int = 0,
) -> PassiveTreeSearchReport:
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    resolved_q = translate_zh_query(query.strip())
    res = service.bridge.call(
        "search_passive_tree",
        {
            "slot": slot,
            "query": resolved_q,
            "maxPathDist": max_path_dist,
            "topN": top_n,
            "budgetPoints": budget_points,
        },
        timeout=max(service.bridge.request_timeout, 90.0),
    )
    from poe2brain.pob.upgrades import estimate_poe2_gold_respec

    cur_level = service.get_stats(slot=slot).level
    gold_per_pt = estimate_poe2_gold_respec(cur_level).gold_per_passive_point
    matches: list[PassiveNodeUpgrade] = []
    for row in res.get("matches") or []:
        if not isinstance(row, Mapping):
            continue
        p_dist = int(row["pathDist"]) if isinstance(row.get("pathDist"), int) else None
        emotions, ssf_tier = _resolve_anoint_emotions(row.get("recipe"))
        matches.append(
            PassiveNodeUpgrade(
                node_id=int(row["nodeId"]),
                string_id=str(row["stringId"]) if row.get("stringId") else None,
                name=str(row["name"] or ""),
                node_type=str(row.get("type") or "Notable"),
                stats=[str(s) for s in (row.get("stats") or [])],
                path_dist=p_dist,
                path_node_ids=[int(pid) for pid in (row.get("pathNodeIds") or [])],
                single_node_delta=float(row.get("singleNodeDelta") or 0.0),
                single_node_pct=float(row.get("singleNodePct") or 0.0),
                full_path_delta=float(row.get("fullPathDelta") or 0.0),
                full_path_pct=float(row.get("fullPathPct") or 0.0),
                per_point_delta=float(row.get("perPointDelta") or 0.0),
                per_point_pct=float(row.get("perPointPct") or 0.0),
                anoint_emotions=emotions,
                ssf_anoint_tier=ssf_tier,
                respec_gold_if_swapped=(p_dist * gold_per_pt) if p_dist is not None else None,
            )
        )
    return PassiveTreeSearchReport(
        slot=slot,
        query=query,
        resolved_query=resolved_q,
        matches=matches,
        planned_notables=[str(x) for x in (res.get("plannedNotables") or [])],
        planned_path_node_ids=[int(x) for x in (res.get("plannedPathNodeIds") or [])],
        points_used=int(res.get("pointsUsed") or 0),
        dps_delta=round(float(res.get("dpsDelta") or 0.0), 2),
        ehp_delta=round(float(res.get("ehpDelta") or 0.0), 2),
    )


def diff_passive_nodes(
    service: BuildService,
    *,
    add_node_ids: Sequence[int] | None = None,
    remove_node_ids: Sequence[int] | None = None,
    slot: str = "main",
    include_path: bool = False,
    include_dependents: bool = False,
    extra_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "slot": slot,
        "addNodeIds": [int(n) for n in (add_node_ids or [])],
        "removeNodeIds": [int(n) for n in (remove_node_ids or [])],
        "includePath": include_path,
        "includeDependents": include_dependents,
    }
    if extra_fields:
        payload["extraFields"] = [str(f) for f in extra_fields if f]
    return dict(service.bridge.call("diff_passive_nodes", payload))


def explain_calc(
    service: BuildService,
    query: str,
    *,
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
) -> CalcBreakdownReport:
    """Return full PoB2 calculation breakdown & modifier provenance (`BASE`/`INC`/`MORE`/`FLAG`)
    for any stat or damage/defense mechanic on `slot`.
    """
    params: dict[str, Any] = {
        "slot": slot,
        "query": query,
        "limit": max_mods,
    }
    if skill_group is not None:
        params["skillGroup"] = int(skill_group)

    res = service.bridge.call("calc_breakdown", params)
    breakdown_by_key: dict[str, Mapping[str, Any]] = {
        str(fb.get("key")): fb
        for fb in (res.get("formulaBreakdowns") or [])
        if isinstance(fb, Mapping) and fb.get("key")
    }
    matched_map: dict[str, CalcStatMatch] = {}
    for mo in res.get("matchedOutputs") or []:
        if not isinstance(mo, Mapping) or not mo.get("key"):
            continue
        k = str(mo["key"])
        fb = breakdown_by_key.get(k, {})
        matched_map[k] = CalcStatMatch(
            key=k,
            value=mo.get("value"),
            lines=[str(ln) for ln in (fb.get("lines") or [])],
            slots=[dict(s) for s in (fb.get("slots") or []) if isinstance(s, Mapping)],
            reservations=[
                dict(r) for r in (fb.get("reservations") or []) if isinstance(r, Mapping)
            ],
        )
    for k, fb in breakdown_by_key.items():
        if k not in matched_map:
            matched_map[k] = CalcStatMatch(
                key=k,
                value=fb.get("outputValue"),
                lines=[str(ln) for ln in (fb.get("lines") or [])],
                slots=[dict(s) for s in (fb.get("slots") or []) if isinstance(s, Mapping)],
                reservations=[
                    dict(r) for r in (fb.get("reservations") or []) if isinstance(r, Mapping)
                ],
            )

    src_totals: list[CalcSourceTotal] = []
    raw_src_totals = res.get("sourceTotals")
    if isinstance(raw_src_totals, Mapping):
        for s_type, bucket in sorted(raw_src_totals.items()):
            if not isinstance(bucket, Mapping):
                continue
            src_totals.append(
                CalcSourceTotal(
                    source_type=str(s_type),
                    base_total=round(float(bucket.get("BASE") or 0.0), 4),
                    inc_total=round(float(bucket.get("INC") or 0.0), 2),
                    more_pct=round(float(bucket.get("MORE_PCT") or 0.0), 2),
                    mod_count=int(bucket.get("count") or 0),
                )
            )

    mods = [
        CalcModProvenanceRow(
            stat_name=str(row.get("statName") or ""),
            mod_type=str(row.get("modType") or "BASE"),
            value=row.get("value"),
            source_type=str(row.get("sourceType") or "Other"),
            source_label=str(row.get("sourceLabel") or ""),
            flags=str(row.get("flags") or ""),
        )
        for row in (res.get("modifiers") or [])
        if isinstance(row, Mapping)
    ]
    return CalcBreakdownReport(
        slot=str(res.get("slot") or slot),
        query=str(res.get("query") or query),
        skill_group=int(res.get("skillGroup") or 1),
        active_skill_name=str(res.get("activeSkillName") or "None"),
        matched_stats=list(matched_map.values()),
        modifier_count_total=int(res.get("modifierCountTotal") or len(mods)),
        source_totals=src_totals,
        modifiers=mods,
        warnings=[str(w) for w in (res.get("warnings") or [])],
    )


def rank_support_gems(
    service: BuildService,
    *,
    slot: str = "main",
    group_index: int | None = None,
    replace_gem_slot: int | None = None,
    replace_gem: str | None = None,
    best_swap: bool = False,
    dewater: bool = False,
    max_tier: int | None = None,
    include_lineage: bool = True,
    exclude_lineage_conflicts: bool = False,
    top_n: int = 15,
    check_support: str | None = None,
    check_only: bool = False,
) -> SupportGemRankingReport:
    """Rank every compatible PoE2 Support Gem (Tier I-III + Lineage) for `group_index`,
    returning DPS/EHP deltas alongside Mana sustain, Spirit reservation, and Lineage conflicts.
    """
    norm_group_index = (
        int(group_index) if group_index is not None and int(group_index) >= 1 else None
    )
    norm_replace_slot = (
        int(replace_gem_slot)
        if replace_gem_slot is not None and int(replace_gem_slot) >= 1
        else None
    )
    norm_max_tier = int(max_tier) if max_tier is not None and int(max_tier) >= 1 else None
    params: dict[str, Any] = {
        "slot": slot,
        "includeLineage": include_lineage,
        "excludeLineageConflicts": exclude_lineage_conflicts,
        "bestSwap": best_swap,
        "dewater": dewater,
        "rankByDps": True,
        "topN": top_n if top_n and top_n >= 1 else 15,
    }
    if check_only:
        if not (check_support or "").strip():
            raise ValueError("check_only requires --check-support (check_support)")
        params["checkOnly"] = True
        params["rankByDps"] = False
    if check_support is not None:
        raw_check = check_support.strip()
        if raw_check and not raw_check.isascii():
            from poe2brain.i18n.resolver import resolve_entity

            resolved_check = resolve_entity(raw_check, category="skill")
            if resolved_check:
                raw_check = resolved_check
        params["checkSupport"] = raw_check
    if norm_group_index is not None:
        params["groupIndex"] = norm_group_index
    if norm_replace_slot is not None:
        params["gemSlot"] = norm_replace_slot
    if replace_gem and str(replace_gem).strip():
        raw_replace = str(replace_gem).strip()
        if not raw_replace.isascii():
            from poe2brain.i18n.resolver import resolve_entity

            resolved_replace = resolve_entity(raw_replace, category="skill")
            if resolved_replace:
                raw_replace = resolved_replace
        params["replaceGem"] = raw_replace
    if norm_max_tier is not None:
        params["maxTier"] = norm_max_tier

    sync_overlay = getattr(service, "_sync_bridge_patch_overlay", None)
    if callable(sync_overlay):
        sync_overlay()

    from poe2brain.pob.audit_patch_rules import _POB2_1_0_REMOVED_SUPPORTS

    params["excludeGems"] = sorted(_POB2_1_0_REMOVED_SUPPORTS)

    timeout_s = max(service.bridge.request_timeout, 120.0)
    res = service.bridge.call("list_valid_supports", params, timeout=timeout_s)

    cands: list[SupportGemCandidate] = []
    for row in res.get("supports") or []:
        if not isinstance(row, Mapping):
            continue
        tier_val = row.get("supportTier")
        sp_before = int(row.get("spiritUnreservedBefore") or 0)
        cands.append(
            SupportGemCandidate(
                gem_id=str(row.get("gemId") or ""),
                name=str(row.get("name") or ""),
                gem_family=str(row["gemFamily"]) if row.get("gemFamily") else None,
                support_tier=int(tier_val) if isinstance(tier_val, (int, float)) else None,
                is_lineage=bool(row.get("isLineage")),
                lineage_conflict_skill=(
                    str(row["lineageConflictSkill"])
                    if row.get("lineageConflictSkill")
                    else None
                ),
                replaces_gem=str(row["replacesGem"]) if row.get("replacesGem") else None,
                already_socketed=bool(row.get("alreadySocketed")),
                dps_before=float(row.get("dpsBefore") or 0.0),
                dps_after=float(row.get("dpsAfter") or 0.0),
                dps_delta=float(row.get("dpsDelta") or 0.0),
                dps_pct=float(row.get("dpsPct") or 0.0),
                ehp_delta=float(row.get("ehpDelta") or 0.0),
                mana_cost_before=float(row.get("manaCostBefore") or 0.0),
                mana_cost_after=float(row.get("manaCostAfter") or 0.0),
                mana_sustainable_after=bool(row.get("manaSustainableAfter", True)),
                spirit_unreserved_before=sp_before,
                spirit_unreserved_after=int(row.get("spiritUnreservedAfter") or 0),
                spirit_already_overflowing=bool(
                    row.get("spiritAlreadyOverflowing", sp_before < 0)
                ),
                spirit_overflow=bool(row.get("spiritOverflow")),
                attributes_met_after=bool(row.get("attributesMetAfter", True)),
            )
        )
    current_supports = [
        str(g.get("name"))
        for g in (res.get("socketedGems") or [])
        if isinstance(g, Mapping) and g.get("isSupport") and g.get("name")
    ]
    current_support_impacts: list[CurrentSupportImpact] = []
    for imp in res.get("currentSupportImpacts") or []:
        if not isinstance(imp, Mapping) or not imp.get("name"):
            continue
        current_support_impacts.append(
            CurrentSupportImpact(
                support_slot=int(imp.get("supportSlot") or 0),
                name=str(imp.get("name") or ""),
                dps_before=float(imp.get("dpsBefore") or 0.0),
                dps_without=float(imp.get("dpsWithout") or 0.0),
                dps_loss_pct=float(imp.get("dpsLossPct") or 0.0),
                dps_contribution_pct=float(imp.get("dpsContributionPct") or 0.0),
                is_weakest=bool(imp.get("isWeakest")),
            )
        )
    supports_full = bool(res.get("supportsFull", len(current_supports) >= 5))
    hypothetical_extra = bool(
        res.get(
            "hypotheticalExtraSocket",
            supports_full and replace_gem_slot is None and not replace_gem and not best_swap,
        )
    )
    warnings = [str(w) for w in (res.get("warnings") or [])]
    if any(
        name.strip().casefold() == "escalating poison"
        for name in [check_support or "", *current_supports, *(c.name for c in cands)]
    ):
        warnings.append(
            "Escalating Poison shortens poison duration but allows another stack. "
            "A single-stack PoB2 delta can be negative. Set a sustainable poison stack "
            "count before comparing DPS."
        )
    return SupportGemRankingReport(
        support_check=res.get("supportCheck"),
        slot=slot,
        group_index=int(res.get("groupIndex") or (norm_group_index or 1)),
        replace_gem_slot=(
            int(res["replacedSupportSlot"])
            if isinstance(res.get("replacedSupportSlot"), (int, float))
            else norm_replace_slot
        ),
        active_skill_label=str(res.get("activeSkillName") or ""),
        current_supports=current_supports,
        current_support_impacts=current_support_impacts,
        max_support_sockets=5,
        supports_full=supports_full,
        hypothetical_extra_socket=hypothetical_extra,
        best_swap=best_swap,
        dewatered=dewater,
        max_tier=norm_max_tier,
        include_lineage=include_lineage,
        baseline_verified=(
            bool(res["baselineVerified"]) if res.get("baselineVerified") is not None else None
        ),
        total_valid=int(res.get("totalValid") or res.get("count") or len(cands)),
        candidates=cands,
        warnings=warnings,
    )


def rank_radius_jewels(
    service: BuildService,
    jewel_name: str = "Controlled Metamorphosis",
    *,
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> RadiusJewelRankingReport:
    """Rank every Passive Tree jewel socket x radius ring for a PoE2 radius jewel
    (`Controlled Metamorphosis`, `Against the Darkness`, or `Ancient Potent Liquid Melancholy`).
    """
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    sync_overlay = getattr(service, "_sync_bridge_patch_overlay", None)
    if callable(sync_overlay):
        sync_overlay()

    resolved_jewel = translate_zh_query(jewel_name.strip())
    j_low = resolved_jewel.lower()
    if j_low in ("from nothing", "prism of belief"):
        raise ValueError(
            f"{resolved_jewel!r} depends on its rolled keystone or +Skill modifier. "
            "Paste the exact jewel item text (Ctrl+C) into `poe2_pob_eval_item` "
            "(or `poe2 pob eval-item --equip-slot 'Jewel 1' --item-text ...`) to measure it "
            "in PoB2, or inspect its mechanics via `poe2_inspect_unique`."
        )
    res = service.bridge.call(
        "rank_radius_jewel_sockets",
        {
            "slot": slot,
            "jewelName": resolved_jewel,
            "stat": stat,
            "maxPathDist": max_path_dist,
            "topN": top_n,
        },
        timeout=max(service.bridge.request_timeout, 120.0),
    )
    cands: list[RadiusJewelCandidate] = []
    for idx, row in enumerate(res.get("candidates") or [], start=1):
        if not isinstance(row, Mapping):
            continue
        cands.append(
            RadiusJewelCandidate(
                rank=idx,
                jewel_name=str(row.get("jewelName") or jewel_name),
                socket_node_id=int(row.get("socketNodeId") or 0),
                socket_name=str(row.get("socketName") or "Jewel Socket"),
                socket_allocated=bool(row.get("socketAllocated")),
                socket_path_dist=int(row.get("socketPathDist") or 0),
                ring_index=int(row.get("ringIndex") or 1),
                ring_label=str(row.get("ringLabel") or ""),
                allocated_notables_in_radius=int(row.get("allocatedNotablesInRadius") or 0),
                allocated_smalls_in_radius=int(row.get("allocatedSmallsInRadius") or 0),
                ring_notables=[str(n) for n in (row.get("ringNotables") or [])],
                nearby_unallocated_notables=[
                    str(n) for n in (row.get("nearbyUnallocatedNotables") or [])
                ],
                total_points_spent=int(row.get("totalPointsSpent") or 1),
                normal_points_saved=int(row.get("normalPointsSaved") or 0),
                stat=str(row.get("stat") or stat),
                before=float(row.get("before") or 0.0),
                after=float(row.get("after") or 0.0),
                delta=float(row.get("delta") or 0.0),
                pct=float(row.get("pct") or 0.0),
                per_point_delta=float(row.get("perPointDelta") or 0.0),
                per_point_pct=float(row.get("perPointPct") or 0.0),
            )
        )
    return RadiusJewelRankingReport(
        slot=str(res.get("slot") or slot),
        jewel_name=str(res.get("jewelName") or jewel_name),
        stat=str(res.get("stat") or stat),
        base_value=float(res.get("baseValue") or 0.0),
        measurement="example_jewel_swap" if res.get("sampleRolls") else "passive_allocation",
        sample_rolls=res.get("sampleRolls") or [],
        candidates=cands,
    )


def find_megalomaniac_upgrades(
    service: BuildService,
    slot: str = "main",
    *,
    stat: str = "FullDPS",
    top_notables: int = 20,
    top_combos: int = 10,
    min_match_count: int = 2,
    max_exalted: float | None = None,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
) -> MegalomaniacSearchReport:
    """Rank unallocated Notables for a Megalomaniac Jewel and compile a Trade2 search."""
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.link_builder import build_prefilled_trade_url
    from poe2brain.trade.stat_matcher import validate_trade_budget

    validate_trade_budget(max_exalted)
    require_international("Megalomaniac trade search")
    ranked = service.rank_passive_upgrades(
        slot=slot,
        mode="anoint",
        stat=stat,
        top_n=max(top_notables, 25),
    )
    positive = [n for n in ranked if n.single_node_delta > 0]
    picked = positive[:top_notables]

    # Resolve `Allocates <Notable>` official Trade2 explicit stat IDs
    bundle = get_default_bundle()
    explicit_map = bundle.official_stats_by_domain.get("explicit") or {}
    enchant_map = bundle.official_stats_by_domain.get("enchant") or {}

    stat_filters: list[dict[str, Any]] = []
    top_notable_rows: list[dict[str, Any]] = []
    for n in picked:
        alloc_text = f"Allocates {n.name}"
        stat_ids = explicit_map.get(alloc_text) or enchant_map.get(alloc_text) or []
        stat_id = stat_ids[0] if stat_ids else None
        if stat_id:
            stat_filters.append({"id": stat_id})
        top_notable_rows.append(
            {
                "name": n.name,
                "node_id": n.node_id,
                "single_node_delta": round(n.single_node_delta, 2),
                "single_node_pct": round(n.single_node_pct, 2),
                "stats": n.stats[:3],
                "trade2_stat_id": stat_id,
                "condition_notes": n.condition_notes,
            }
        )

    pool_for_combos = picked[: min(12, len(picked))]
    combos_2: list[MegalomaniacCombo] = []
    for i in range(len(pool_for_combos)):
        for j in range(i + 1, len(pool_for_combos)):
            a, b = pool_for_combos[i], pool_for_combos[j]
            combos_2.append(
                MegalomaniacCombo(
                    notables=[a.name, b.name],
                    combined_delta=round(a.single_node_delta + b.single_node_delta, 2),
                    combined_pct=round(a.single_node_pct + b.single_node_pct, 2),
                    note="Additive estimate of two independent unallocated Notables.",
                )
            )
    combos_2.sort(key=lambda c: c.combined_delta, reverse=True)

    combos_3: list[MegalomaniacCombo] = []
    top_triple = picked[: min(8, len(picked))]
    for i in range(len(top_triple)):
        for j in range(i + 1, len(top_triple)):
            for k in range(j + 1, len(top_triple)):
                a, b, c = top_triple[i], top_triple[j], top_triple[k]
                combos_3.append(
                    MegalomaniacCombo(
                        notables=[a.name, b.name, c.name],
                        combined_delta=round(
                            a.single_node_delta + b.single_node_delta + c.single_node_delta, 2
                        ),
                        combined_pct=round(
                            a.single_node_pct + b.single_node_pct + c.single_node_pct, 2
                        ),
                        note="3-notable chase Megalomaniac combination.",
                    )
                )
    combos_3.sort(key=lambda c: c.combined_delta, reverse=True)

    trade_filters: dict[str, Any] = {}
    if max_exalted is not None:
        trade_filters["trade_filters"] = {
            "filters": {
                "price": {"max": max_exalted},
            }
        }
    # Unauth GGG trade2 allows up to 35 filters cleanly in a single `count` group
    capped_filters = stat_filters[:30]
    trade2_query: dict[str, Any] = {
        "query": {
            "status": {"option": "securable" if securable_only else "available"},
            "name": "Megalomaniac",
            "type": "Diamond",
            "stats": (
                [
                    {
                        "type": "count",
                        "value": {"min": max(1, min(min_match_count, len(capped_filters)))},
                        "filters": capped_filters,
                    }
                ]
                if capped_filters
                else []
            ),
            **({"filters": trade_filters} if trade_filters else {}),
        },
        "sort": {"price": "asc"},
    }
    trade_url = build_prefilled_trade_url(league, trade2_query)

    return MegalomaniacSearchReport(
        slot_name=slot,
        stat=stat,
        league=league,
        top_notables=top_notable_rows,
        top_2_notable_combos=combos_2[:top_combos],
        top_3_notable_combos=combos_3[: min(top_combos, 6)],
        matched_trade2_stat_count=len(capped_filters),
        trade2_query=trade2_query,
        trade_url=trade_url,
        usage_note=(
            f"Open trade_url to list live Megalomaniac Diamonds matching at least "
            f"{min_match_count} of your build's top {len(capped_filters)} unallocated "
            f"{stat} Notables; paste promising hits into `poe2 pob eval-item --equip-slot "
            '"Jewel 1"` to verify exact synergistic DPS/EHP.'
        ),
    )


_RUNE_EQUIP_SLOT_ALIASES: dict[str, str] = {
    "body armour": "Body Armour",
    "body armor": "Body Armour",
    "body": "Body Armour",
    "chest": "Body Armour",
    "helmet": "Helmet",
    "helm": "Helmet",
    "gloves": "Gloves",
    "boots": "Boots",
    "weapon 1": "Weapon 1",
    "weapon1": "Weapon 1",
    "weapon 2": "Weapon 2",
    "weapon2": "Weapon 2",
    "weapon 1 swap": "Weapon 1 Swap",
    "weapon1 swap": "Weapon 1 Swap",
    "weapon 2 swap": "Weapon 2 Swap",
    "weapon2 swap": "Weapon 2 Swap",
    "weapon 1 set 3": "Weapon 1 Set 3",
    "weapon1 set 3": "Weapon 1 Set 3",
    "weapon 2 set 3": "Weapon 2 Set 3",
    "weapon2 set 3": "Weapon 2 Set 3",
}

_ARMOUR_BASE_CANDIDATES: tuple[str, ...] = (
    "Greater Iron Rune",
    "Greater Body Rune",
    "Greater Mind Rune",
    "Greater Desert Rune",
    "Greater Glacial Rune",
    "Greater Storm Rune",
    "Soul Core of Tacati",
    "Soul Core of Citaqualotl",
    "Soul Core of Cholotl",
)

_SLOT_SPECIFIC_CANDIDATES: dict[str, tuple[str, ...]] = {
    "Body Armour": ("Idol of Eramir", "Idol of Maxarius", "Greater Ward Rune"),
    "Helmet": ("Soul Core of Zalatl", "Soul Core of Tzamoto", "Idol of Alira"),
    "Gloves": (
        "Soul Core of Azcapa",
        "Soul Core of Puhuarte",
        "Idol of Kraityn",
        "Idol of Sirrius",
    ),
    "Boots": ("Soul Core of Quipolatl", "Idol of Oak", "Idol of Yeena"),
}

_SHIELD_FOCUS_CANDIDATES: tuple[str, ...] = (
    "Idol of Greust",
    "Idol of Silk",
    "Greater Ward Rune",
)

_MARTIAL_WEAPON_CANDIDATES: tuple[str, ...] = (
    "Greater Iron Rune",
    "Greater Storm Rune",
    "Greater Desert Rune",
    "Greater Glacial Rune",
    "Soul Core of Azcapa",
    "Soul Core of Ticaba",
    "Soul Core of Puhuarte",
    "Soul Core of Quipolatl",
    "Soul Core of Citaqualotl",
)

_CASTER_WEAPON_CANDIDATES: tuple[str, ...] = (
    "Greater Iron Rune",
    "Greater Storm Rune",
    "Greater Desert Rune",
    "Greater Glacial Rune",
    "Greater Mind Rune",
    "Greater Body Rune",
    "Greater Resolve Rune",
)

_SCEPTRE_CANDIDATES: tuple[str, ...] = (
    "Idol of Eramir",
    "Idol of Maxarius",
    "Idol of Alira",
    "Idol of Kraityn",
    "Idol of Oak",
    "Idol of Sirrius",
    "Greater Resolve Rune",
    "Greater Adept Rune",
)


def _normalize_rune_equip_slot(equip_slot: str) -> str:
    key = re.sub(r"\s+", " ", equip_slot.strip().lower())
    canon = _RUNE_EQUIP_SLOT_ALIASES.get(key)
    if canon is None:
        valid = ", ".join(
            (
                "Body Armour",
                "Helmet",
                "Gloves",
                "Boots",
                "Weapon 1",
                "Weapon 2",
                "Weapon 1 Swap",
                "Weapon 2 Swap",
                "Weapon 1 Set 3",
                "Weapon 2 Set 3",
            )
        )
        raise ValueError(f"Unsupported equip_slot {equip_slot!r}; expected one of: {valid}.")
    return canon


_RUNE_ELE_SPECS: tuple[tuple[str, str], ...] = (
    ("fire", "Greater Desert Rune"),
    ("cold", "Greater Glacial Rune"),
    ("lightning", "Greater Storm Rune"),
)
_RUNE_CHAOS_NAME = "Soul Core of Tacati"
_RUNE_RES_SINGLE_RE = re.compile(
    r"(?<!-)\+(\d+)%\s+to\s+(Fire|Cold|Lightning|Chaos)\s+Resistance\b",
    re.IGNORECASE,
)


class _RuneAugmentCatalog:
    """Lightweight SQLite augment lookup for optimize_rune_sockets."""

    __slots__ = ("_db", "_cache")

    def __init__(self, db: Any) -> None:
        self._db = db
        self._cache: dict[str, tuple[dict[str, list[str]], bool, int | None]] = {}

    def lookup(self, aug_name: str) -> tuple[dict[str, list[str]], bool, int | None]:
        if aug_name not in self._cache:
            q_norm = aug_name.strip().replace("\u2019", "'")
            eff_map: dict[str, list[str]] = {}
            overwritable = True
            limit = None
            if q_norm:
                row = self._db.query_one(
                    """
                    SELECT slot_effects_json, is_socket_bound, limit_count
                    FROM augments
                    WHERE is_live_poe2 = 1
                      AND name NOT LIKE '[DNT%'
                      AND lower(name) = lower(?)
                    LIMIT 1
                    """,
                    (q_norm,),
                )
                if row is not None:
                    raw_eff = json.loads(row["slot_effects_json"] or "{}")
                    eff_map = {str(k): [str(x) for x in v] for k, v in raw_eff.items()}
                    overwritable = not bool(row["is_socket_bound"])
                    limit = row["limit_count"]
            self._cache[aug_name] = (eff_map, overwritable, limit)
        return self._cache[aug_name]

    def slot_effect_line(
        self,
        aug_name: str,
        slot_keys: tuple[str, ...],
        *,
        fallback: str = "",
    ) -> tuple[str, bool]:
        eff_map, overwritable, _ = self.lookup(aug_name)
        aliases = {
            "All": ("All", "All Equipment"),
            "Shield": ("Shield", "Shields", "Other Shields", "Parrying Shields"),
            "Wand or Staff": (
                "Wand or Staff",
                "Caster Weapon",
                "Martial Weapon, Wand or Staff",
                "Weapon",
            ),
            "Martial Weapon": ("Martial Weapon", "Martial Weapon, Wand or Staff", "Weapon"),
            "Weapon": (
                "Weapon",
                "Martial Weapon",
                "Wand or Staff",
                "Caster Weapon",
                "Martial Weapon, Wand or Staff",
            ),
        }
        for sk in slot_keys:
            for cand_key in aliases.get(sk, (sk,)):
                vals = eff_map.get(cand_key)
                if vals:
                    return str(vals[0]), overwritable
        return fallback, overwritable

    def ele_resist_specs(self) -> list[tuple[str, str, float, str]]:
        specs: list[tuple[str, str, float, str]] = []
        for elem_key, rune_name in _RUNE_ELE_SPECS:
            line, _overw = self.slot_effect_line(rune_name, ("Armour", "All"))
            gain = 0.0
            for m in _RUNE_RES_SINGLE_RE.finditer(line):
                if m.group(2).lower() == elem_key:
                    gain += float(m.group(1))
            if gain > 0.0 and line:
                specs.append((elem_key, rune_name, gain, line))
        return specs

    def chaos_resist_spec(self) -> tuple[str, float, str]:
        line, _overw = self.slot_effect_line(_RUNE_CHAOS_NAME, ("Armour", "All"))
        gain = 0.0
        for m in _RUNE_RES_SINGLE_RE.finditer(line):
            if m.group(2).lower() == "chaos":
                gain += float(m.group(1))
        return _RUNE_CHAOS_NAME, gain, line


def _plan_rune_sockets(
    service: BuildService,
    slot: str = "main",
    *,
    objective: Literal["balanced", "dps", "ehp", "spirit", "rarity"] = "balanced",
    max_budget_exalted: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    equip_slot: str | None = None,
    rewrite_item_runes: Callable[[str, Sequence[str], Sequence[str]], str] | None = None,
) -> tuple[
    RuneOptimizationReport,
    dict[str, str],
    dict[str, str] | None,
    Mapping[str, Any] | None,
    Mapping[str, Any],
]:
    """Plan socket replacements separately from the full-build PoB verification."""
    from poe2brain.knowledge.db import GamedataDB

    sync_overlay = getattr(service, "_sync_bridge_patch_overlay", None)
    if callable(sync_overlay):
        sync_overlay(slot=slot)

    target_equip_slot = _normalize_rune_equip_slot(equip_slot) if equip_slot is not None else None
    rewrite_fn = rewrite_item_runes or _rewrite_item_runes

    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": True})
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
        config=summary.get("config"),
    )
    items = summary.get("items") or []

    armour_slots = {"Body Armour", "Helmet", "Gloves", "Boots"}
    target_set = weapon_set_for_slot(target_equip_slot) if target_equip_slot else None
    weapon_set = target_set or stats.weapon_set or stats.item_tab_weapon_set or 1
    weapon_slots = weapon_slots_for_set(weapon_set)

    with GamedataDB() as db:
        aug_catalog = _RuneAugmentCatalog(db)
        ele_rune_specs = aug_catalog.ele_resist_specs()
        chaos_rune_name, chaos_rune_gain, chaos_rune_line = aug_catalog.chaos_resist_spec()

        # Catalog available overwriteable sockets (skip locked Socket-bound augments!)
        slot_entries: list[tuple[str, str, str, int]] = []
        raw_by_slot: dict[str, str] = {}
        item_type_by_slot: dict[str, str] = {}
        locked_by_slot: dict[str, list[str]] = {}
        equipped_runes_by_slot: dict[str, list[str]] = {}
        all_equipped_runes_by_slot: dict[str, list[str]] = {}
        locked_notes: list[str] = []
        armour_socks = 0
        weapon_socks = 0
        matched_target_item = False
        for it in items:
            if not isinstance(it, Mapping):
                continue
            s_name_all = str(it.get("slot") or "")
            if s_name_all:
                all_equipped_runes_by_slot[s_name_all] = [
                    str(r) for r in (it.get("runes") or []) if r
                ]
        for it in items:
            if not isinstance(it, Mapping):
                continue
            s_name = str(it.get("slot") or "")
            if target_equip_slot is not None and s_name != target_equip_slot:
                continue
            matched_target_item = True
            raw_s_cnt = int(it.get("runeSockets") or 0)
            if raw_s_cnt <= 0:
                continue
            item_type = str(it.get("type") or "").lower()
            item_type_by_slot[s_name] = item_type
            item_title = str(it.get("name") or it.get("baseName") or s_name)
            equipped_runes = [str(r) for r in (it.get("runes") or []) if r]
            equipped_runes_by_slot[s_name] = equipped_runes
            locked_names = [r for r in equipped_runes if not aug_catalog.lookup(r)[1]]
            s_cnt = max(0, raw_s_cnt - len(locked_names))
            if locked_names:
                locked_by_slot[s_name] = locked_names
                locked_notes.append(
                    f"Locked socket-bound augment(s) preserved on {item_title} ({s_name}): "
                    f"{', '.join(locked_names)} ({len(locked_names)}/{raw_s_cnt} socket(s) "
                    "cannot be overwritten)."
                )
            if s_cnt <= 0:
                continue
            if it.get("raw"):
                raw_by_slot[s_name] = str(it["raw"])
            if s_name in armour_slots:
                cat: Literal["armour", "weapon", "shield", "focus", "other"] = "armour"
                armour_socks += s_cnt
            elif s_name in weapon_slots:
                if any(k in item_type for k in ("shield", "targe", "buckler")):
                    cat = "shield"
                    armour_socks += s_cnt
                elif "focus" in item_type:
                    cat = "focus"
                    armour_socks += s_cnt
                else:
                    cat = "weapon"
                    weapon_socks += s_cnt
            else:
                continue
            slot_entries.append((s_name, item_title, cat, s_cnt))

        # Default fallback socket budget if PoB2 item metadata had 0 explicit sockets listed
        # (full-build mode only; single-slot mode reports exact slot availability).
        if not slot_entries and not locked_notes and target_equip_slot is None:
            main_hand = WEAPON_SLOTS[weapon_set][0]
            slot_entries = [
                ("Body Armour", "Body Armour (2 sockets)", "armour", 2),
                ("Helmet", "Helmet (1 socket)", "armour", 1),
                ("Gloves", "Gloves (1 socket)", "armour", 1),
                ("Boots", "Boots (1 socket)", "armour", 1),
                (main_hand, f"{main_hand} (2 sockets)", "weapon", 2),
            ]
            armour_socks = 5
            weapon_socks = 2

        res_deficits = {
            **{rn.lower(): gap for rn, (_, gap) in _elemental_resistances(stats).items()},
            "chaos": (0.0 if stats.chaos_immune else round(max(0.0, 60.0 - stats.chaos_resist), 1)),
        }

        cn = get_game_realm() == GameRealm.CN
        if cn and max_budget_exalted is not None:
            require_international("Rune budget pricing")
        offline_prices = offline_prices or cn
        price_cache: dict[str, float | None] = {}
        econ = None if offline_prices else service._economy_service
        if not offline_prices and econ is None:
            try:
                from poe2brain.trade.economy import EconomyService

                service._economy_service = EconomyService(client=service.http_client)
                econ = service._economy_service
            except Exception:
                econ = None

        def _quote_ex(aug_name: str) -> float | None:
            if aug_name in price_cache:
                return price_cache[aug_name]
            val: float | None = None
            if econ is not None:
                try:
                    q = econ.get_price(aug_name, league=league)
                    if q is not None and q.exalted > 0:
                        val = round(float(q.exalted), 2)
                except Exception:
                    val = None
            price_cache[aug_name] = val
            return val

        # Allocate Armour sockets: 1) cap Fire/Cold/Lightning -> 2) Chaos -> 3) objective
        remaining_deficits = dict(res_deficits)
        recs: list[RuneSocketRecommendation] = []
        custom_mod_lines: list[str] = []
        running_cost = 0.0
        notes: list[str] = list(locked_notes)

        socket_counts = Counter(
            name.strip().casefold()
            for runes in all_equipped_runes_by_slot.values()
            for name in runes
        )
        for name, count in socket_counts.items():
            limit = aug_catalog.lookup(name)[2]
            if limit and count > limit:
                notes.append(f"{name} is Limited to {limit} across all sockets (found {count}).")
        body_runes = [
            rn.strip().lower() for rn in all_equipped_runes_by_slot.get("Body Armour", ())
        ]
        if "fox idol" in body_runes:
            notes.append(
                "PoE2 1.0.0: Fox Idol no longer grants benefits of its own Bonded Modifier "
                "(+5% Skill Quality) when socketed into Body Armour "
                "(source: https://pathofexile2.com/community/post/683)."
            )

        is_es_heavy = stats.energy_shield > stats.life * 1.1
        is_caster = any(
            k in " ".join(stats.active_skills).lower()
            for k in ("spark", "comet", "arc", "ball", "orb", "nova", "curse", "totem", "minion")
        )

        def _can_afford(unit_ex: float | None) -> bool:
            if max_budget_exalted is None or unit_ex is None:
                return True
            return (running_cost + unit_ex) <= max_budget_exalted

        for s_name, item_title, cat, s_cnt in slot_entries:
            free_socks = s_cnt
            slot_allocs: dict[tuple[str, str, str], int] = {}

            if cat in ("armour", "shield", "focus"):
                for res_key, r_name, gain_pct, mod_line in ele_rune_specs:
                    while free_socks > 0 and remaining_deficits[res_key] > 0:
                        u_cost = _quote_ex(r_name)
                        if not _can_afford(u_cost):
                            break
                        slot_allocs[(r_name, mod_line, f"Cap {res_key.title()} Resistance")] = (
                            slot_allocs.get(
                                (r_name, mod_line, f"Cap {res_key.title()} Resistance"), 0
                            )
                            + 1
                        )
                        remaining_deficits[res_key] = max(
                            0.0, remaining_deficits[res_key] - gain_pct
                        )
                        custom_mod_lines.append(mod_line)
                        if u_cost is not None:
                            running_cost += u_cost
                        free_socks -= 1

                while (
                    free_socks > 0 and remaining_deficits["chaos"] >= 10.0 and chaos_rune_gain > 0.0
                ):
                    u_cost = _quote_ex(chaos_rune_name)
                    if not _can_afford(u_cost):
                        break
                    slot_allocs[
                        (chaos_rune_name, chaos_rune_line, "Mitigate Chaos 2x ES / Poison hits")
                    ] = (
                        slot_allocs.get(
                            (
                                chaos_rune_name,
                                chaos_rune_line,
                                "Mitigate Chaos 2x ES / Poison hits",
                            ),
                            0,
                        )
                        + 1
                    )
                    remaining_deficits["chaos"] = max(
                        0.0, remaining_deficits["chaos"] - chaos_rune_gain
                    )
                    custom_mod_lines.append(chaos_rune_line)
                    if u_cost is not None:
                        running_cost += u_cost
                    free_socks -= 1

                while free_socks > 0:
                    if objective == "rarity" and s_name == "Gloves":
                        r_name = "Soul Core of Azcapa"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Gloves",))
                        purpose = "Scale Gloves Gold / farm utility"
                    elif objective == "dps" and s_name == "Helmet" and is_caster:
                        r_name = "Soul Core of Zalatl"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Helmet",))
                        purpose = "Scale Caster / Archmage Max Mana"
                    elif is_es_heavy:
                        r_name = "Greater Iron Rune"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Armour",))
                        purpose = "Scale global Energy Shield / Defences"
                    else:
                        r_name = "Greater Body Rune"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Armour",))
                        purpose = "Scale Maximum Life EHP"
                    u_cost = _quote_ex(r_name)
                    if not _can_afford(u_cost):
                        r_name = "Greater Body Rune" if not is_es_heavy else "Greater Iron Rune"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Armour",))
                        u_cost = _quote_ex(r_name)
                    slot_allocs[(r_name, mod_line, purpose)] = (
                        slot_allocs.get((r_name, mod_line, purpose), 0) + 1
                    )
                    custom_mod_lines.append(mod_line)
                    if u_cost is not None:
                        running_cost += u_cost
                    free_socks -= 1

            elif cat == "weapon":
                is_wand_or_staff = bool(
                    re.search(r"\b(?:wand|staff|sceptre)\b", item_title, re.I)
                ) or (is_caster and "quarterstaff" not in item_title.lower())
                while free_socks > 0:
                    if (
                        objective == "spirit" or stats.spirit_unreserved < 0
                    ) and not is_wand_or_staff:
                        r_name = "Soul Core of Azcapa"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Martial Weapon",))
                        purpose = "Add Martial Weapon Spirit headroom"
                    elif is_wand_or_staff:
                        r_name = "Greater Iron Rune"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Wand or Staff",))
                        if "30% increased spell damage" in mod_line.lower():
                            mod_line = "50% increased Spell Damage (1.0 Greater Iron Rune)"
                        purpose = "Scale Wand/Staff Spell Damage"
                    else:
                        r_name = "Greater Iron Rune"
                        mod_line, _ = aug_catalog.slot_effect_line(r_name, ("Martial Weapon",))
                        purpose = "Scale Martial Weapon Physical DPS"
                    u_cost = _quote_ex(r_name)
                    slot_allocs[(r_name, mod_line, purpose)] = (
                        slot_allocs.get((r_name, mod_line, purpose), 0) + 1
                    )
                    custom_mod_lines.append(mod_line)
                    if u_cost is not None:
                        running_cost += u_cost
                    free_socks -= 1

            for (r_name, mod_line, purpose), cnt in slot_allocs.items():
                u_cost = _quote_ex(r_name)
                _, overwritable = aug_catalog.slot_effect_line(
                    r_name, ("Armour", "Martial Weapon", "Wand or Staff"), fallback=mod_line
                )
                recs.append(
                    RuneSocketRecommendation(
                        equipment_slot=s_name,
                        item_name=item_title,
                        socket_category=cat,
                        sockets_allocated=cnt,
                        augment_name=r_name,
                        effect_summary=mod_line,
                        purpose=purpose,
                        unit_cost_exalted=u_cost,
                        total_cost_exalted=round(u_cost * cnt, 2) if u_cost is not None else None,
                        can_overwrite_in_socket=overwritable,
                    )
                )

        slot_candidates: list[SlotRuneCandidate] = []
        single_slot_batch_after: dict[str, Mapping[str, Any]] = {}
        if target_equip_slot is not None and not slot_entries:
            if not matched_target_item:
                notes.append(f"No item equipped in {target_equip_slot}.")
            elif not locked_notes:
                notes.append(f"No overwriteable rune sockets available on {target_equip_slot}.")
        elif target_equip_slot is not None and slot_entries and target_equip_slot in raw_by_slot:
            t_slot, t_title, t_cat, t_socks = slot_entries[0]
            t_type = item_type_by_slot.get(t_slot, "")
            if t_cat == "armour":
                slot_keys: tuple[str, ...] = (t_slot, "Armour", "All")
                cand_pool: list[str] = [
                    *_ARMOUR_BASE_CANDIDATES,
                    *_SLOT_SPECIFIC_CANDIDATES.get(t_slot, ()),
                ]
            elif t_cat in ("shield", "focus"):
                slot_keys = ("Shield" if t_cat == "shield" else "Focus", "Armour", "All")
                cand_pool = [*_ARMOUR_BASE_CANDIDATES, *_SHIELD_FOCUS_CANDIDATES]
            else:
                if "sceptre" in t_type or "sceptre" in t_title.lower():
                    slot_keys = ("Sceptre", "All")
                    cand_pool = list(_SCEPTRE_CANDIDATES)
                elif re.search(r"\b(?:wand|staff)\b", f"{t_type} {t_title}", re.I):
                    slot_keys = ("Wand or Staff", "All")
                    cand_pool = list(_CASTER_WEAPON_CANDIDATES)
                else:
                    slot_keys = ("Martial Weapon", "All")
                    cand_pool = list(_MARTIAL_WEAPON_CANDIDATES)
            for rec in recs:
                if rec.augment_name not in cand_pool:
                    cand_pool.append(rec.augment_name)

            cand_pool = [
                c
                for c in cand_pool
                if "vision rune" not in c.lower()
                and not (t_slot == "Body Armour" and c.strip().lower() == "fox idol")
            ]

            batch_items: list[dict[str, Any]] = []
            cand_meta: dict[str, tuple[str, bool, float | None, int]] = {}
            cur_equipped_runes = equipped_runes_by_slot.get(t_slot, [])
            cur_locked_runes = locked_by_slot.get(t_slot, [])
            occupied = socket_counts.copy()
            occupied.subtract(r.strip().casefold() for r in cur_equipped_runes)
            occupied.update(r.strip().casefold() for r in cur_locked_runes)
            noop_cands: list[str] = []
            for cand_name in dict.fromkeys(cand_pool):
                limit = aug_catalog.lookup(cand_name)[2]
                available = limit - occupied[cand_name.casefold()] if limit else t_socks
                if available <= 0:
                    notes.append(f"Excluded {cand_name} (Limited to {limit}, already socketed).")
                    continue
                eff_line, overwritable = aug_catalog.slot_effect_line(cand_name, slot_keys)
                if not eff_line or not overwritable:
                    continue
                if (
                    cand_name == "Greater Iron Rune"
                    and "Wand or Staff" in slot_keys
                    and "30% increased spell damage" in eff_line.lower()
                ):
                    eff_line = "50% increased Spell Damage (1.0 Greater Iron Rune)"
                cand_fill = min(available, t_socks)
                if limit:
                    eff_line = f"{eff_line} (Limit {limit})"
                u_cost = _quote_ex(cand_name)
                if (
                    max_budget_exalted is not None
                    and u_cost is not None
                    and (u_cost * cand_fill) > max_budget_exalted
                ):
                    continue
                cand_meta[cand_name] = (eff_line, overwritable, u_cost, cand_fill)
                if cand_fill < t_socks:
                    filler_rune = "Greater Iron Rune"
                    new_slot_runes = [cand_name] * cand_fill + [filler_rune] * (t_socks - cand_fill)
                else:
                    new_slot_runes = [cand_name] * cand_fill
                proposed_runes = [*cur_locked_runes, *new_slot_runes]
                if proposed_runes == cur_equipped_runes:
                    noop_cands.append(cand_name)
                    if isinstance(summary.get("stats"), Mapping):
                        single_slot_batch_after[cand_name] = summary["stats"]
                    continue
                batch_items.append(
                    {
                        "id": cand_name,
                        "label": cand_name,
                        "targetSlot": t_slot,
                        "itemText": rewrite_fn(
                            raw_by_slot[t_slot],
                            cur_locked_runes,
                            new_slot_runes,
                        ),
                    }
                )
            for c_name in noop_cands:
                eff_line, overwritable, u_cost, cand_fill = cand_meta[c_name]
                slot_candidates.append(
                    SlotRuneCandidate(
                        rank=1,
                        equipment_slot=t_slot,
                        augment_name=c_name,
                        effect_summary=eff_line,
                        sockets_filled=cand_fill,
                        dps_delta=0.0,
                        dps_pct=0.0,
                        ehp_delta=0.0,
                        ehp_pct=0.0,
                        spirit_delta=0,
                        unit_cost_exalted=u_cost,
                        total_cost_exalted=(
                            round(u_cost * cand_fill, 2) if u_cost is not None else None
                        ),
                        can_overwrite_in_socket=overwritable,
                    )
                )
            if batch_items or slot_candidates:
                try:
                    batch_rows: list[Any] = []
                    if batch_items:
                        batch_res = service.bridge.call(
                            "diff_items_batch",
                            {
                                "slot": slot,
                                "items": batch_items,
                                "omitBefore": True,
                                "skipWarnings": True,
                            },
                        )
                        batch_rows = list(batch_res.get("results") or [])
                    for row in batch_rows:
                        if not isinstance(row, Mapping) or not row.get("ok"):
                            continue
                        c_name = str(row.get("id") or row.get("label") or "")
                        if c_name not in cand_meta:
                            continue
                        eff_line, overwritable, u_cost, cand_fill = cand_meta[c_name]
                        delta_map = row.get("delta") or {}
                        pct_map = row.get("pctChange") or {}
                        after_map = row.get("after") or {}
                        if isinstance(after_map, Mapping):
                            single_slot_batch_after[c_name] = after_map
                        slot_candidates.append(
                            SlotRuneCandidate(
                                rank=1,
                                equipment_slot=t_slot,
                                augment_name=c_name,
                                effect_summary=eff_line,
                                sockets_filled=cand_fill,
                                dps_delta=round(float(delta_map.get("EffectiveDPS") or 0.0), 2),
                                dps_pct=round(float(pct_map.get("EffectiveDPS") or 0.0), 3),
                                ehp_delta=round(float(delta_map.get("TotalEHP") or 0.0), 2),
                                ehp_pct=round(float(pct_map.get("TotalEHP") or 0.0), 3),
                                spirit_delta=int(
                                    round(float(delta_map.get("SpiritUnreserved") or 0.0))
                                ),
                                unit_cost_exalted=u_cost,
                                total_cost_exalted=(
                                    round(u_cost * cand_fill, 2) if u_cost is not None else None
                                ),
                                can_overwrite_in_socket=overwritable,
                            )
                        )
                    if objective == "dps":
                        slot_candidates.sort(
                            key=lambda c: (c.dps_pct, c.ehp_pct, c.dps_delta), reverse=True
                        )
                    elif objective == "ehp":
                        slot_candidates.sort(
                            key=lambda c: (c.ehp_pct, c.dps_pct, c.ehp_delta), reverse=True
                        )
                    elif objective == "spirit":
                        slot_candidates.sort(
                            key=lambda c: (c.spirit_delta, c.dps_pct + c.ehp_pct), reverse=True
                        )
                    elif objective == "rarity":
                        slot_candidates.sort(
                            key=lambda c: (
                                (
                                    1
                                    if any(
                                        tok in c.effect_summary.lower()
                                        for tok in ("rarity", "gold")
                                    )
                                    else 0
                                ),
                                c.dps_pct + c.ehp_pct,
                            ),
                            reverse=True,
                        )
                    else:
                        slot_candidates.sort(
                            key=lambda c: (c.dps_pct + c.ehp_pct, c.dps_pct, c.ehp_pct),
                            reverse=True,
                        )
                    for rank_idx, cand in enumerate(slot_candidates, start=1):
                        cand.rank = rank_idx
                except Exception as exc:
                    notes.append(f"Single-slot rune ranking skipped: {exc}")

    new_runes_by_slot: dict[str, list[str]] = {}
    for rec in recs:
        new_runes_by_slot.setdefault(rec.equipment_slot, []).extend(
            [rec.augment_name] * rec.sockets_allocated
        )
    modified_equip = {
        s_nm: rewrite_fn(raw_by_slot[s_nm], locked_by_slot.get(s_nm, []), r_names)
        for s_nm, r_names in new_runes_by_slot.items()
        if s_nm in raw_by_slot
    }
    fallback_cfg = (
        {
            "customMods": "\n".join(
                "18% increased Global Defences"
                if "increased Armour, Evasion and Energy Shield" in ln
                else ln
                for ln in custom_mod_lines
            )
        }
        if not modified_equip and custom_mod_lines
        else None
    )
    reused_single_after: Mapping[str, Any] | None = None
    if (
        target_equip_slot is not None
        and len(recs) == 1
        and recs[0].equipment_slot == target_equip_slot
        and recs[0].augment_name in single_slot_batch_after
    ):
        reused_single_after = single_slot_batch_after[recs[0].augment_name]

    if any(v > 0 for v in remaining_deficits.values()):
        uncapped = ", ".join(
            f"{k.title()} (-{v:.0f}%)" for k, v in remaining_deficits.items() if v > 0
        )
        notes.append(
            f"Remaining resist gaps after socket cap ({uncapped}): add 1 Ring/Boots resist "
            "roll or Artificer's Orb sockets on un-socketed gear."
        )
    notes.append(
        "In PoE2 1.0.0, standard Runes & Soul Cores can be freely overwritten in sockets; "
        "Socket-Bound Runes (Aldur's Legacy, Astrid's Creativity) cannot be overwritten or "
        "socketed into Martial Artist Runic Meridian Tattoos; Vision Runes are no longer "
        "obtainable; Soul Core of Quipolatl is Limited to 1."
    )

    priced_recs = [r for r in recs if r.total_cost_exalted is not None]
    est_total_cost: float | None = (
        round(running_cost, 2) if (recs and len(priced_recs) == len(recs)) else None
    )
    if recs and est_total_cost is None:
        notes.append(
            "Rune cost estimate unavailable (offline mode or unquoted augments; omitted rather "
            "than defaulting missing prices to 0.0)."
        )

    if cn:
        notes.append("国服符文价格未接入；推荐基于本地 PoB2 配装。")
    report = RuneOptimizationReport(
        slot_name=slot,
        equip_slot=target_equip_slot,
        objective=objective,
        league=None if cn else league,
        total_available_sockets=armour_socks + weapon_socks,
        armour_sockets=armour_socks,
        weapon_sockets=weapon_socks,
        resist_deficits_before=res_deficits,
        recommendations=recs,
        slot_candidates=slot_candidates,
        estimated_total_cost_exalted=est_total_cost,
        notes=notes,
    )
    return report, modified_equip, fallback_cfg, reused_single_after, summary


def optimize_rune_sockets(
    service: BuildService,
    slot: str = "main",
    *,
    objective: Literal["balanced", "dps", "ehp", "spirit", "rarity"] = "balanced",
    max_budget_exalted: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    equip_slot: str | None = None,
    rewrite_item_runes: Callable[[str, Sequence[str], Sequence[str]], str] | None = None,
) -> RuneOptimizationReport:
    """Solve Resist Tetris & optimal Armour/Weapon Rune/Soul Core socket allocation in PoB2."""
    report, modified_equip, fallback_cfg, reused_single_after, summary = _plan_rune_sockets(
        service,
        slot,
        objective=objective,
        max_budget_exalted=max_budget_exalted,
        league=league,
        offline_prices=offline_prices,
        equip_slot=equip_slot,
        rewrite_item_runes=rewrite_item_runes,
    )
    stats = _to_build_stats(
        summary["stats"],
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
        config=summary.get("config"),
    )
    # Verify exact NET DPS/EHP/Resist outcome inside PoB2 by replacing overwriteable
    # Rune lines on equipped gear (preserving locked Socket-bound runes).
    dps_delta = 0.0
    ehp_delta = 0.0
    res_after = {
        "fire": round(stats.fire_resist, 1),
        "cold": round(stats.cold_resist, 1),
        "lightning": round(stats.lightning_resist, 1),
        "chaos": round(stats.chaos_resist, 1),
    }
    if reused_single_after is not None:
        after = _to_build_stats(
            reused_single_after,
            character=summary.get("character"),
            skills=summary.get("skills"),
            tree=summary.get("tree"),
            config=summary.get("config"),
        )
        dps_delta = after.effective_dps - stats.effective_dps
        ehp_delta = after.total_ehp - stats.total_ehp
        res_after = {
            "fire": round(after.fire_resist, 1),
            "cold": round(after.cold_resist, 1),
            "lightning": round(after.lightning_resist, 1),
            "chaos": round(after.chaos_resist, 1),
        }
    elif modified_equip or fallback_cfg:
        try:
            after = None
            if modified_equip and not fallback_cfg:
                # Equip all rewritten items in a single Lua refresh + CoW restore call
                # (avoids scratch slot clone + N sequential equip_item calls + switch/delete).
                mb_res = service.bridge.call(
                    "measure_budget_combination",
                    {
                        "slot": slot,
                        "items": [
                            {
                                "slot": equipment_slot,
                                "itemText": item_text,
                                "requiredLevel": 0,
                            }
                            for equipment_slot, item_text in modified_equip.items()
                        ],
                    },
                )
                if not mb_res.get("rejection") and mb_res.get("stats"):
                    after = _to_build_stats(
                        mb_res["stats"],
                        character=mb_res.get("character"),
                        skills=mb_res.get("skills"),
                        tree=mb_res.get("tree"),
                        config=summary.get("config"),
                    )
            if after is None:
                with service._scratch_slot(slot, prefix="runes", restore_slot=slot) as rune_slot:
                    for equipment_slot, item_text in modified_equip.items():
                        service.bridge.call(
                            "equip_item",
                            {
                                "slot": rune_slot,
                                "targetSlot": equipment_slot,
                                "itemText": item_text,
                            },
                        )
                    if fallback_cfg:
                        service.bridge.call(
                            "set_config", {"slot": rune_slot, "values": fallback_cfg}
                        )
                    after = service.get_stats(slot=rune_slot)
            dps_delta = after.effective_dps - stats.effective_dps
            ehp_delta = after.total_ehp - stats.total_ehp
            res_after = {
                "fire": round(after.fire_resist, 1),
                "cold": round(after.cold_resist, 1),
                "lightning": round(after.lightning_resist, 1),
                "chaos": round(after.chaos_resist, 1),
            }
        except Exception as exc:
            report.notes.append(f"PoB2 delta verification skipped: {exc}")

    report.pob_verified_dps_delta = round(dps_delta, 2)
    report.pob_verified_ehp_delta = round(ehp_delta, 2)
    report.pob_verified_resists_after = res_after
    return report


def build_trade2_weighted_filter(
    slot_weights: SlotStatWeights,
    *,
    league: str = DEFAULT_LEAGUE,
    securable_only: bool = True,
    max_weighted_stats: int = 10,
) -> dict[str, Any]:
    """Compile a real PoE2 Trade2 `type: "weight"` weighted-sum query and clickable `trade_url`.

    Preserves slot/type/trade/equipment/req filters from PoB2 while replacing the broken
    flat `type: "count"` / `sort: price desc` payload with normalized marginal weights,
    a calibrated minimum weighted-sum threshold, descending weight under a cap,
    `status: {"option": "securable"}`, and a prefilled `trade_url`.
    """
    from copy import deepcopy

    from poe2brain.trade.link_builder import build_prefilled_trade_url
    from poe2brain.trade.ranking import budget_sort

    existing = slot_weights.trade2_weighted_filter
    raw_query = (
        existing.get("query")
        if isinstance(existing, Mapping) and isinstance(existing.get("query"), Mapping)
        else None
    )
    if raw_query is None and not slot_weights.weights:
        return {}

    raw_filters = (
        dict(raw_query.get("filters") or {})
        if isinstance(raw_query, Mapping) and isinstance(raw_query.get("filters"), Mapping)
        else {}
    )
    clean_filters = {
        k: deepcopy(v)
        for k, v in raw_filters.items()
        if k
        in ("type_filters", "trade_filters", "equipment_filters", "req_filters", "misc_filters")
    }

    positive_entries = []
    seen_ids: set[str] = set()
    for entry in slot_weights.weights:
        if entry.weight <= 0 or not entry.stat_id or entry.stat_id in seen_ids:
            continue
        seen_ids.add(entry.stat_id)
        positive_entries.append(entry)
        if len(positive_entries) >= max(1, max_weighted_stats):
            break

    weight_filters: list[dict[str, Any]] = []
    calibrated_min_sum = 0.0
    if positive_entries:
        mid_rolls: list[float] = []
        raw_contribs: list[float] = []
        for entry in positive_entries:
            if (
                entry.roll_min is not None
                and entry.roll_max is not None
                and float(entry.roll_max) > 0.0
            ):
                mid = (max(0.0, float(entry.roll_min)) + float(entry.roll_max)) / 2.0
            else:
                mid = 1.0
            mid_rolls.append(mid)
            raw_contribs.append(float(entry.weight) * mid)

        top_contrib = max(raw_contribs)
        scale = (100.0 / top_contrib) if top_contrib > 0.0 else 1.0

        scaled_contribs: list[float] = []
        for entry, mid in zip(positive_entries, mid_rolls, strict=True):
            norm_w = max(0.001, round(float(entry.weight) * scale, 3))
            weight_filters.append({"id": entry.stat_id, "value": {"weight": norm_w}})
            scaled_contribs.append(norm_w * mid)

        ordered_contribs = sorted(scaled_contribs, reverse=True)
        if len(ordered_contribs) >= 3:
            calibrated_min_sum = round(
                min(sum(ordered_contribs[:3]) * 0.55, ordered_contribs[0] * 1.45), 1
            )
        elif len(ordered_contribs) == 2:
            calibrated_min_sum = round(sum(ordered_contribs[:2]) * 0.55, 1)
        else:
            calibrated_min_sum = round(ordered_contribs[0] * 0.65, 1)
        calibrated_min_sum = max(1.0, calibrated_min_sum)

    status_option = "securable" if securable_only else "available"
    trade2_body: dict[str, Any] = {
        "query": {
            "status": {"option": status_option},
            "filters": clean_filters,
            "stats": (
                [
                    {
                        "type": "weight",
                        "value": {"min": calibrated_min_sum},
                        "filters": weight_filters,
                    }
                ]
                if weight_filters
                else []
            ),
        },
    }
    trade2_body["sort"] = budget_sort(trade2_body["query"])
    trade_url = build_prefilled_trade_url(league, trade2_body)

    return {
        **trade2_body,
        "trade_url": trade_url,
    }
