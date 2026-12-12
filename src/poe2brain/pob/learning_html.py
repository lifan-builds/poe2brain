# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline learning guide. All build data is rendered as escaped text."""

from __future__ import annotations

import re
from collections.abc import Iterable
from html import escape
from typing import Any

from poe2brain.models.builds import DewateredAudit

_STYLE = """
*{box-sizing:border-box}
body{margin:auto;max-width:64rem;padding:2rem 5%;background:#111a20;color:#e5ebe9;
font:1rem/1.55 system-ui,sans-serif;overflow-wrap:anywhere;color-scheme:dark}
h1,summary{font-family:Georgia,serif;color:#ffdd99}
h1{font-size:clamp(2rem,6vw,3.5rem);margin:.25rem 0}
small,h3{color:#92d6c7;letter-spacing:.06em}
small{text-transform:uppercase}
header,details{padding:1.15rem 0;border-bottom:1px solid #435258}
summary{cursor:pointer;font-size:1.45rem}
article{background:#1b292f;padding:1rem;border-radius:.45rem;margin:.65rem 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,16rem),1fr));gap:.65rem}
h3,p{margin:.25rem 0 .55rem}
ul,ol{padding-left:1.35rem;margin:.4rem 0}
li{margin:.35rem 0}
strong,dt{color:#f5dca8}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:.5rem .15rem;border-bottom:1px solid #334349}
th:first-child{text-align:left}
nav{position:sticky;top:0;background:#111a20;padding:.85rem 0}
input,button{font:inherit;padding:.5rem .7rem;border:1px solid #648179;border-radius:.4rem}
input{width:100%;background:#1b292f}
button{background:transparent;cursor:pointer;margin:.25rem .3rem .25rem 0}
button[aria-pressed=true]{color:#0c201e;background:#92d6c7}
footer{font-size:.86rem;padding-top:1rem;color:#b9c5c9}
"""
_SCRIPT = """
const search = document.querySelector('input');
const tabs = document.querySelectorAll('button[data-set]');
const sections = document.querySelectorAll('details');
let weapon = 'all';
function filterGuide() {
  const q = search.value.trim().toLowerCase();
  for (const section of sections) {
    const title = section.querySelector('summary').textContent.toLowerCase();
    let visible = false;
    for (const row of section.querySelectorAll('article')) {
      const inSet = weapon === 'all' || !row.dataset.sets || row.dataset.sets.includes(weapon);
      row.hidden = !inSet || !(title.includes(q) || row.textContent.toLowerCase().includes(q));
      visible ||= !row.hidden;
    }
    section.hidden = !visible;
    if (q && visible) section.open = true;
  }
  document.querySelector('#empty').hidden = !!document.querySelector('details:not([hidden])');
}
search.addEventListener('input', filterGuide);
for (const tab of tabs) tab.addEventListener('click', () => {
  weapon = tab.dataset.set;
  for (const button of tabs) button.setAttribute('aria-pressed', String(button === tab));
  filterGuide();
});
"""


def _text(value: Any) -> str:
    if value is None:
        return "Unavailable"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return escape(str(value))


def _list(lines: Iterable[str], *, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    entries = "".join(f"<li>{escape(line)}</li>" for line in lines)
    return f"<{tag}>{entries}</{tag}>" if entries else "<p>None reported</p>"


def _card(title: str, content: str, *, sets: str = "") -> str:
    return f'<article data-sets="{escape(sets)}"><h3>{escape(title)}</h3>{content}</article>'


def _section(title: str, body: str) -> str:
    return f"<details open><summary>{escape(title)}</summary>{body}</details>"


def _combat(audit: DewateredAudit, groups: list[dict[str, Any]]) -> str:
    primary = audit.sustainable_pinnacle_stats.main_skill
    reserved = {r.group_index for r in audit.spirit_reservations if r.enabled}
    links = []
    sets = set()
    for group in groups:
        if not group["enabled"]:
            continue
        gems = [gem for gem in group["gems"] if gem["enabled"]]
        active = [g["name"] for g in gems if not g["isSupport"]]
        if not active:
            continue
        name = group["mainActiveSkillName"] or active[0]
        if group["index"] in reserved:
            order, role = 0, "Maintain"
        elif name == primary:
            order, role = 2, "Primary damage"
        else:
            order, role = 1, "Setup or utility"
        membership = [n for n in (1, 2, 3) if group[f"weaponSet{n}"]]
        sets.update(membership)
        label = ", ".join(map(str, membership))
        chain = " → ".join(f"{g['name']} (Lv {g['level']})" for g in gems)
        links.append((order, _card(f"{role} · Weapon set {label}", escape(chain), sets=label)))
    buttons = '<button data-set="all" aria-pressed="true">All sets</button>'
    buttons += "".join(
        f'<button data-set="{n}" aria-pressed="false">Set {n}</button>' for n in sorted(sets)
    )
    telemetry = audit.active_skill_telemetry
    trigger = ""
    if telemetry and telemetry.triggered_by:
        trigger = f"<p>{_text(primary)} triggers from {_text(telemetry.triggered_by)}.</p>"
    return (
        "<p>Inferred sequence from enabled links and reservations. Check trigger conditions "
        "before using a skill manually.</p>"
        + trigger
        + buttons
        + (
            "".join(card for _, card in sorted(links, key=lambda link: link[0]))
            or _card("Enabled links", "None reported")
        )
    )


def _defenses(audit: DewateredAudit) -> str:
    if audit.defense_layers is None:
        return _card("PoB2 defenses", "Unavailable")
    layers = audit.defense_layers.model_dump()
    hits = layers["mitigation"].pop("max_hits")
    note = layers["avoidance"].pop("deflection_note")
    cards = []
    for layer, fields in layers.items():
        lines = []
        for key, value in fields.items():
            label = key.replace("_", " ").capitalize().replace("Es ", "ES ")
            if isinstance(value, list):
                value = ", ".join(value) or "None"
            if key == "charms_disabled_by" and value is None:
                continue
            unit = ""
            if value is not None:
                if (
                    "chance" in key
                    or "resist" in key
                    or key in {"deflect_effect", "physical_damage_reduction"}
                ):
                    unit = "%"
                elif key == "es_recharge_delay":
                    unit = " s"
                elif layer == "recovery" and isinstance(value, float):
                    unit = "/s"
            lines.append(f"<p>{escape(label)} · {_text(value)}{unit}</p>")
        cards.append(_card(layer.title(), "".join(lines)))
    return (
        '<div class="grid">'
        + "".join(cards)
        + "</div>"
        + _card("Deflection", escape(note))
        + _card("Max Hits", " · ".join(f"{escape(k.title())} {_text(v)}" for k, v in hits.items()))
    )


def _passives(audit: DewateredAudit, tree: dict[str, Any]) -> str:
    stats = audit.sustainable_pinnacle_stats
    nodes = [
        node
        for category in ("keystones", "ascendancyNodes", "notables")
        for node in tree[category]
        if node["stats"]
    ]
    effects = []
    for buff, sources in audit.buff_provenance.items():
        label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", buff)
        term = label.removesuffix("s").casefold()
        related = [
            node["name"] for node in nodes if any(term in line.casefold() for line in node["stats"])
        ]
        effect = f"{label} from {', '.join(sources)}"
        if related:
            effect += f" · Related passives — {', '.join(related)}"
        effects.append(effect)
    descriptions = (f"{node['name']} — {' / '.join(node['stats'])}" for node in nodes)
    spirit = stats.spirit_unreserved if stats.spirit_calculated else None
    resources = (
        f"<p>Mana cost {_text(stats.mana_cost)} · Unreserved {_text(stats.mana_unreserved)} · "
        f"Net mana {_text(stats.mana_net_sustain)}/s · Free Spirit {_text(spirit)}</p>"
        + _list(f"{k} margin {v:+d}" for k, v in audit.attribute_margins.items())
    )
    return (
        _card("Key passives and their effects", _list(descriptions))
        + _card("Buff synergies and sources", _list(effects))
        + _card("Resource constraints", resources)
        + _card("Anti-synergies and audit warnings", _list(audit.warnings))
    )


def _gear(gear: list[tuple[str, str, list[dict[str, Any]]]]) -> str:
    cards = []
    for slot, name, mods in gear:
        lines = []
        for mod in mods:
            tier = mod["display_tier"]
            grade = f"T{tier}" if tier is not None else "Tier unavailable"
            side = mod["affix_side"] or "Side unavailable"
            lines.append(f"{side} · {grade} — {mod['text']}")
        cards.append(_card(f"{slot} · {name}", _list(lines) if lines else "No graded affixes"))
    return "".join(cards) or _card("Equipment", "None reported")


def render_learning_html(
    audit: DewateredAudit,
    summary: dict[str, Any],
    gear: list[tuple[str, str, list[dict[str, Any]]]],
    pack: dict[str, Any],
) -> str:
    """Render a complete guide without I/O or any external assets."""
    raw = audit.raw_stats
    stats = audit.sustainable_pinnacle_stats
    title = f"{_text(stats.main_skill)} · Build learning guide"
    metrics = "".join(
        f"<tr><th>{label}</th><td>{_text(before)}</td><td>{_text(after)}</td></tr>"
        for label, before, after in (
            ("DPS", raw.effective_dps, stats.effective_dps),
            ("EHP", raw.total_ehp, stats.total_ehp),
        )
    )
    mechanics = [
        *audit.unmodeled_1_0_elements,
        *(f"{m.skill_or_item} — {m.reason}" for m in audit.unmodeled_mechanics),
        *stats.import_warnings,
    ]
    unresolved = [f"{m.item_name or m.source} — {m.line}" for m in audit.unparsed_modifiers]
    severity = ("critical", "high", "medium", "info")
    risks = sorted(audit.hc_rip_risks, key=lambda r: severity.index(r.severity))
    fixes = [f"{r.severity.upper()} · {r.title} — {r.mitigation}" for r in risks if r.mitigation]
    milestones = []
    for stage in pack["milestones"]:
        cap = stage["max_supports"]
        supports = f"Up to {cap} supports" if cap is not None else "Full links"
        label = stage["label"].split(" (Lv ")[0]
        milestones.append(
            f"{label} · Level {stage['target_level']} · {stage['passive_count']} passives"
            f" + {stage['ascendancy_passive_count']} ascendancy · {supports}"
        )
    sections = [
        _section(
            "Combat sequence and enabled skill links",
            _combat(audit, summary["skills"]["socketGroups"]),
        ),
        _section("Three layers of defense", _defenses(audit)),
        _section("Passive synergies and constraints", _passives(audit, summary["tree"])),
        _section(
            "Calculation limits",
            _card("Unmodeled 1.0 mechanics", _list(mechanics))
            + _card("Unresolved modifiers", _list(unresolved)),
        ),
        _section("Equipped gear · Item Fit", _gear(gear)),
        _section(
            "Prioritized audit fixes",
            _card("Survival", _list(fixes, ordered=True))
            + _card("Build bottlenecks", _list(audit.bottlenecks, ordered=True)),
        ),
        _section("Leveling milestones", _card("Act 1 → Endgame", _list(milestones, ordered=True))),
    ]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{_STYLE}</style></head>
<body><header><small>PoE2 · 1.0 · Build learning guide</small>
<h1>{_text(stats.main_skill)}</h1>
<p>{_text(stats.class_name)} · {_text(stats.ascendancy_name)} · Level {stats.level}</p>
<table><thead><tr><th>PoB2</th><th>Raw</th><th>Sustainable Pinnacle</th></tr></thead>
<tbody>{metrics}</tbody></table></header>
<nav><input type="search" aria-label="Search guide" placeholder="Search this guide"></nav>
<main>{"".join(sections)}<p id="empty" hidden>No matching entries</p></main>
<footer>Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)</footer>
<script>{_SCRIPT}</script></body></html>"""
