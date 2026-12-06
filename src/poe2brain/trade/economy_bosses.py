# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from poe2brain.models.trade import CurrencyQuote

VARIABLE_ROLL_FLOOR_WARNING = "Floor price only — top meta rolls sell for multiples higher"
TEMPORALIS_NO_HIT_NOTE = "Requires The Last Flame Unique Relic no-hit run"
STANDARD_UNIQUE_QUOTE_NOTE = "Standard liquid unique quote"

ENDGAME_BOSS_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "arbiter_of_ash",
        "name": "Arbiter of Ash (The Burning Monolith)",
        "tickets": [
            ("Faded Crisis Fragment", 1),
            ("Ancient Crisis Fragment", 1),
            ("Weathered Crisis Fragment", 1),
        ],
        "drops": [
            ("Morior Invictus", False, 0.15),
            ("Sacred Flame", False, 0.12),
            ("Prism of Belief", True, 0.05),
            ("Sine Aequo", False, 0.22),
            ("Ab Aeterno", False, 0.24),
            ("Solus Ipse", False, 0.22),
        ],
        "non_unique_drops": [
            ("Fracturing Orb", "pinnacle_currency", 0.02),
            ("Perfect Jeweller's Orb", "pinnacle_currency", 0.05),
            ("Divine Orb", "pinnacle_currency", 0.12),
            ("Greater Jeweller's Orb", "pinnacle_currency", 0.35),
        ],
        "variance": "high",
        "tip": (
            "3 Crisis Fragments required per attempt. Prism of Belief floor price reflects "
            "off-meta skills; +3 meta skill rolls sell for 15–80+ Divine."
        ),
    },
    {
        "id": "xesht_breach",
        "name": "Xesht, We That Are One (Twisted Domain)",
        "tickets": [("Breachstone", 1)],
        "drops": [
            ("Controlled Metamorphosis", True, 0.08),
            ("Hand of Wisdom and Action", False, 0.14),
            ("Skin of the Loyal", False, 0.12),
            ("Choir of the Storm", False, 0.18),
            ("Xoph's Blood", False, 0.24),
            ("Beyond Reach", False, 0.24),
        ],
        "non_unique_drops": [
            ("Refined Sibilant Catalyst", "catalyst", 0.02),
            ("Refined Reaver Catalyst", "catalyst", 0.025),
            ("Refined Necrotic Catalyst", "catalyst", 0.04),
            ("Sibilant Catalyst", "catalyst", 0.60),
            ("Reaver Catalyst", "catalyst", 0.60),
            ("Esh's Catalyst", "catalyst", 0.80),
            ("Xoph's Catalyst", "catalyst", 0.80),
            ("Chayula's Catalyst", "catalyst", 0.70),
            ("Tul's Catalyst", "catalyst", 0.80),
            ("Skittering Catalyst", "catalyst", 0.90),
            ("Flesh Catalyst", "catalyst", 1.20),
            ("Neural Catalyst", "catalyst", 1.20),
            ("Carapace Catalyst", "catalyst", 1.20),
            ("Essence of the Breach", "breach_essence", 0.10),
            ("Breach Splinter", "breach_splinter", 12.0),
        ],
        "variance": "medium",
        "tip": (
            "Consistent mid-variance boss farm; Twisted Domain Breach Catalysts (especially "
            "Sibilant/Reaver & Refined Catalysts) cover most of the Breachstone cost while "
            "Controlled Metamorphosis ring radius drives top-end jackpots."
        ),
    },
    {
        "id": "simulacrum_kosis",
        "name": "Simulacrum (Kosis & Omniphobia)",
        "tickets": [("Simulacrum", 1)],
        "drops": [
            ("Megalomaniac", True, 0.20),
            ("Melting Maelstrom", False, 0.12),
            ("Collapsing Horizon", False, 0.22),
            ("Assailum", False, 0.26),
        ],
        "non_unique_drops": [
            ("Potent Liquid Ferocity", "liquid_emotion", 0.04),
            ("Potent Liquid Contempt", "liquid_emotion", 0.08),
            ("Concentrated Liquid Isolation", "liquid_emotion", 0.18),
            ("Concentrated Liquid Suffering", "liquid_emotion", 0.45),
            ("Concentrated Liquid Fear", "liquid_emotion", 0.65),
            ("Potent Liquid Melancholy", "liquid_emotion", 0.25),
            ("Liquid Envy", "liquid_emotion", 2.50),
            ("Liquid Despair", "liquid_emotion", 2.00),
            ("Liquid Paranoia", "liquid_emotion", 3.00),
            ("Liquid Disgust", "liquid_emotion", 1.50),
            ("Diluted Liquid Greed", "liquid_emotion", 4.00),
            ("Essence of Delirium", "delirium_essence", 0.04),
        ],
        "variance": "high",
        "tip": (
            "15-wave Liquid Emotion & Concentrated/Potent Emotion drops supply the bulk of "
            "baseline Simulacrum EV; 2–3 BIS notable Megalomaniac combos supply the jackpots."
        ),
    },
    {
        "id": "king_in_the_mists",
        "name": "The King in the Mists (Crux of Nothingness / Ritual)",
        "tickets": [("An Audience with the King", 1)],
        "drops": [
            ("From Nothing", True, 0.10),
            ("Ingenuity", False, 0.15),
            ("Pragmatism", False, 0.25),
            ("Beetlebite", False, 0.25),
            ("The Burden of Shadows", False, 0.25),
        ],
        "non_unique_drops": [
            ("Head of the King", "ritual_loot", 0.05),
            ("Omen of Whittling", "ritual_omen", 0.005),
            ("Omen of Light", "ritual_omen", 0.005),
            ("Omen of the Blessed", "ritual_omen", 0.08),
            ("Omen of Chaotic Quantity", "ritual_omen", 0.12),
        ],
        "variance": "low",
        "tip": (
            "Low entry cost in Forbidden Rites; From Nothing keystones near top clusters, "
            "Ritual Omens, and high-roll Ingenuity belts drive upside. In Boss Ritual maps, "
            "kill the map boss first so it respawns in subsequent Ritual altars."
        ),
    },
    {
        "id": "olroth_expedition",
        "name": "Olroth, Origin of the Fall (Expedition Logbook)",
        "tickets": [("Expedition Logbook", 1)],
        "drops": [
            ("Olroth's Resolve", False, 0.08),
            ("Svalinn", False, 0.10),
            ("Heroic Tragedy", True, 0.18),
            ("Keeper of the Arc", False, 0.24),
        ],
        "non_unique_drops": [
            ("Olroth's Crest of the Sun", "expedition_loot", 0.10),
            ("Transcendent Alloy", "verisium_alloy", 0.08),
            ("Expansive Alloy", "verisium_alloy", 0.10),
            ("Mystic Alloy", "verisium_alloy", 0.35),
            ("Liquid Verisium", "verisium_alloy", 1.50),
            ("Runic Alloy", "verisium_alloy", 1.50),
            ("Vorana's Saga", "expedition_loot", 0.08),
            ("Medved's Saga", "expedition_loot", 0.15),
        ],
        "variance": "medium",
        "tip": (
            "Low ticket cost with huge fixed-roll chase drops (Olroth's Resolve, Svalinn) "
            "plus Verisium Alloy, Saga, and Crest side-loot across the Logbook."
        ),
    },
    {
        "id": "sekhema_zarokh",
        "name": "Zarokh, the Temporal (Trial of the Sekhemas)",
        "tickets": [("Djinn Barya", 1)],
        "fallback_tickets": [
            [("Test of Time Barya", 1)],
            [("The Desperate Alliance", 1)],
        ],
        "drops": [
            ("Against the Darkness", True, 0.15),
            ("Sandstorm Visage", False, 0.18),
            ("The Desperate Alliance", False, 0.12),
            ("Temporalis", False, 0.0),
        ],
        "non_unique_drops": [
            ("Grand Spectrum", "vault_jewel", 0.04),
            ("Divine Orb", "vault_currency", 0.15),
            ("Chaos Orb", "vault_currency", 1.50),
            ("Exalted Orb", "vault_currency", 8.00),
            ("Gemcutter's Prism", "vault_currency", 0.50),
        ],
        "variance": "low",
        "tip": (
            "Stack 75%+ Honour Resistance + 120%+ Monster Relic Quantity so Zarokh drops "
            "double Unique Relics (hunting The Last Flame -> Temporalis) alongside "
            "4-floor Vault caches, Against the Darkness, & ascendancy carry income."
        ),
    },
    {
        "id": "trial_of_chaos",
        "name": "The Trialmaster (Trial of Chaos)",
        "tickets": [("Inscribed Ultimatum", 1)],
        "fallback_tickets": [
            [("Deadly Fate", 1), ("Victorious Fate", 1), ("Cowardly Fate", 1)],
        ],
        "drops": [
            ("The Adorned", True, 0.12),
            ("Hateforge", False, 0.08),
            ("Mahuxotl's Machination", False, 0.25),
            ("Glimpse of Chaos", False, 0.25),
            ("Zerphi's Genesis", False, 0.20),
        ],
        "non_unique_drops": [
            ("Xopec's Soul Core of Power", "soul_core", 0.05),
            ("Soul Core of Quipolatl", "soul_core", 0.08),
            ("Tzamoto's Soul Core of Ferocity", "soul_core", 0.08),
            ("Soul Core of Azcapa", "soul_core", 0.10),
            ("Soul Core of Cholotl", "soul_core", 0.15),
            ("Soul Core of Zantipi", "soul_core", 0.15),
            ("Soul Core of Atmohua", "soul_core", 0.25),
            ("Soul Core of Zalatl", "soul_core", 0.35),
            ("Soul Core of Citaqualotl", "soul_core", 0.45),
            ("Soul Core of Tacati", "soul_core", 0.50),
            ("Soul Core of Ticaba", "soul_core", 0.50),
            ("Soul Core of Puhuarte", "soul_core", 0.50),
        ],
        "variance": "medium",
        "tip": (
            "Trialmaster door consumes 1x Deadly, 1x Victorious, and 1x Cowardly Fate "
            "(farmed via 10-room Inscribed Ultimatums with guaranteed Soul Core drops; "
            "high-roll The Adorned drives jackpot EV above floor quotes)."
        ),
    },
)


def drop_pricing_note(drop_name: str, *, is_variable_roll: bool) -> str:
    if is_variable_roll:
        return VARIABLE_ROLL_FLOOR_WARNING
    if drop_name == "Temporalis":
        return TEMPORALIS_NO_HIT_NOTE
    return STANDARD_UNIQUE_QUOTE_NOTE


def _price_ticket_set(
    ticket_list: Sequence[tuple[str, int]],
    *,
    div_ex: float,
    get_price_fn: Callable[[str], CurrencyQuote | None],
    trade_floor_price_fn: Callable[[str], CurrencyQuote | None] | None = None,
) -> tuple[list[dict[str, Any]], float, bool]:
    ticket_rows: list[dict[str, Any]] = []
    entry_ex = 0.0
    entry_priced = True
    for t_name, qty in ticket_list:
        q = get_price_fn(t_name)
        price_src = q.source if q is not None else None
        if (q is None or q.exalted <= 0) and trade_floor_price_fn is not None:
            q = trade_floor_price_fn(t_name)
            if q is not None:
                price_src = q.source or "trade2_floor"
        unit_ex = round(q.exalted, 2) if (q and q.exalted > 0) else None
        if unit_ex is None:
            entry_priced = False
        else:
            entry_ex += unit_ex * qty
        ticket_rows.append(
            {
                "name": t_name,
                "quantity": qty,
                "unit_exalted": unit_ex,
                "unit_divine": round(unit_ex / div_ex, 3) if unit_ex is not None else None,
                "source": price_src,
            }
        )
    return ticket_rows, entry_ex, entry_priced


def calculate_boss_ev(
    league: str,
    *,
    divine_exalted: float,
    get_price_fn: Callable[[str], CurrencyQuote | None],
    encounter: str | None = None,
    boss_specs: Sequence[Mapping[str, Any]] = ENDGAME_BOSS_SPECS,
    trade_floor_price_fn: Callable[[str], CurrencyQuote | None] | None = None,
) -> dict[str, Any]:
    """Compare live PoE2 Pinnacle Boss & Trial entry costs against drop-weighted unique EV."""
    div_ex = max(1.0, float(divine_exalted or 450.0))
    enc_filter = (encounter or "").strip().lower()
    encounters_out: list[dict[str, Any]] = []

    for spec in boss_specs:
        if (
            enc_filter
            and enc_filter not in spec["id"]
            and enc_filter not in spec["name"].lower()
        ):
            continue

        # 1. Try primary ticket list (economy quote, then optional live Trade2 floor)
        ticket_rows, entry_ex, entry_priced = _price_ticket_set(
            spec["tickets"],
            div_ex=div_ex,
            get_price_fn=get_price_fn,
            trade_floor_price_fn=trade_floor_price_fn,
        )
        # 2. If primary tickets could not be priced, try configured fallback ticket sets
        #    (e.g. Trialmaster 3-Fate door set or Test of Time Barya / Desperate Alliance).
        if not entry_priced:
            for fb_tickets in spec.get("fallback_tickets") or ():
                fb_rows, fb_ex, fb_priced = _price_ticket_set(
                    fb_tickets,
                    div_ex=div_ex,
                    get_price_fn=get_price_fn,
                    trade_floor_price_fn=None,
                )
                if fb_priced and fb_ex > 0:
                    ticket_rows, entry_ex, entry_priced = fb_rows, fb_ex, True
                    break

        drop_rows: list[dict[str, Any]] = []
        best_fixed_ex = 0.0
        best_fixed_name: str | None = None
        unique_ev_sum_ex = 0.0
        priced_unique_ev_drops = 0

        for drop_entry in spec["drops"]:
            if len(drop_entry) >= 3:
                d_name = str(drop_entry[0])
                is_var = bool(drop_entry[1])
                drop_prob = float(drop_entry[2])
            else:
                d_name, is_var = str(drop_entry[0]), bool(drop_entry[1])
                drop_prob = (
                    0.0
                    if d_name == "Temporalis"
                    else round(1.0 / max(1, len(spec["drops"])), 3)
                )

            q = get_price_fn(d_name)
            d_ex = round(q.exalted, 2) if (q and q.exalted > 0) else None
            if d_ex is not None and d_name != "Temporalis" and d_ex > best_fixed_ex:
                best_fixed_ex = d_ex
                best_fixed_name = d_name
            exp_contrib: float | None = None
            if d_ex is not None and drop_prob > 0:
                exp_contrib = round(d_ex * drop_prob, 2)
                unique_ev_sum_ex += d_ex * drop_prob
                priced_unique_ev_drops += 1
            elif d_ex is not None:
                exp_contrib = 0.0

            drop_rows.append(
                {
                    "name": d_name,
                    "exalted": d_ex,
                    "divine": round(d_ex / div_ex, 3) if d_ex is not None else None,
                    "drop_rate": round(drop_prob, 4),
                    "expected_exalted": exp_contrib,
                    "is_variable_roll": is_var,
                    "pricing_note": drop_pricing_note(d_name, is_variable_roll=is_var),
                }
            )

        non_unique_rows: list[dict[str, Any]] = []
        non_unique_ev_sum_ex = 0.0
        priced_non_unique_drops = 0

        for nu_entry in spec.get("non_unique_drops") or ():
            nu_name = str(nu_entry[0])
            nu_cat = str(nu_entry[1])
            expected_qty = float(nu_entry[2])

            q = get_price_fn(nu_name)
            nu_ex = round(q.exalted, 2) if (q and q.exalted > 0) else None
            nu_exp: float | None = None
            if nu_ex is not None and expected_qty > 0:
                nu_exp = round(nu_ex * expected_qty, 2)
                non_unique_ev_sum_ex += nu_ex * expected_qty
                priced_non_unique_drops += 1
            elif nu_ex is not None:
                nu_exp = 0.0

            non_unique_rows.append(
                {
                    "name": nu_name,
                    "category": nu_cat,
                    "exalted": nu_ex,
                    "divine": round(nu_ex / div_ex, 3) if nu_ex is not None else None,
                    "expected_qty": round(expected_qty, 4),
                    "expected_exalted": nu_exp,
                }
            )

        unique_ev_ex = round(unique_ev_sum_ex, 2) if priced_unique_ev_drops > 0 else None
        unique_ev_div = round(unique_ev_ex / div_ex, 3) if unique_ev_ex is not None else None
        non_unique_ev_ex = round(non_unique_ev_sum_ex, 2)
        non_unique_ev_div = round(non_unique_ev_ex / div_ex, 3)

        if priced_unique_ev_drops > 0 or priced_non_unique_drops > 0:
            expected_drop_ev_ex: float | None = round(
                (unique_ev_sum_ex if priced_unique_ev_drops > 0 else 0.0) + non_unique_ev_sum_ex,
                2,
            )
        else:
            expected_drop_ev_ex = None

        expected_drop_ev_div = (
            round(expected_drop_ev_ex / div_ex, 3) if expected_drop_ev_ex is not None else None
        )
        net_ev_ex = (
            round(expected_drop_ev_ex - entry_ex, 2)
            if (expected_drop_ev_ex is not None and entry_priced)
            else None
        )
        net_ev_div = round(net_ev_ex / div_ex, 3) if net_ev_ex is not None else None
        roi_pct = (
            round((net_ev_ex / entry_ex) * 100.0, 2)
            if (net_ev_ex is not None and entry_ex > 0)
            else None
        )

        breakeven_runs = (
            round(best_fixed_ex / entry_ex, 1)
            if (entry_priced and entry_ex > 0 and best_fixed_ex > 0)
            else None
        )
        drop_ev_basis = (
            "empirical_unique_plus_non_unique"
            if priced_non_unique_drops > 0
            else "empirical_floor_weighted"
        )
        encounters_out.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "entry_tickets": ticket_rows,
                "entry_cost_exalted": round(entry_ex, 2) if entry_priced else None,
                "entry_cost_divine": round(entry_ex / div_ex, 3) if entry_priced else None,
                "chase_drops": drop_rows,
                "non_unique_drops": non_unique_rows,
                "unique_ev_ex": unique_ev_ex,
                "unique_ev_divine": unique_ev_div,
                "non_unique_ev_ex": non_unique_ev_ex,
                "non_unique_ev_divine": non_unique_ev_div,
                "expected_drop_ev_ex": expected_drop_ev_ex,
                "expected_drop_ev_divine": expected_drop_ev_div,
                "net_ev_ex": net_ev_ex,
                "net_ev_divine": net_ev_div,
                "roi_pct": roi_pct,
                "drop_ev_basis": drop_ev_basis,
                "top_standard_drop": best_fixed_name,
                "top_standard_drop_divine": (
                    round(best_fixed_ex / div_ex, 2) if best_fixed_ex > 0 else None
                ),
                "jackpot_to_ticket_ratio": breakeven_runs,
                "variance": spec["variance"],
                "strategy_tip": spec["tip"],
            }
        )

    encounters_out.sort(
        key=lambda e: (
            e["jackpot_to_ticket_ratio"] is not None,
            e["jackpot_to_ticket_ratio"] or 0.0,
        ),
        reverse=True,
    )
    return {
        "league": league,
        "divine_exalted": round(div_ex, 2),
        "encounters": encounters_out,
    }
