# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from poe2brain.config import (
    CN_IMPORT_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    GameRealm,
    LanguageCode,
    get_gamedata_db_path,
    get_preferred_language,
    require_international,
    set_game_realm,
    set_preferred_language,
)
from poe2brain.mcp import common
from poe2brain.models.knowledge import (
    POE2_STASH_REGEX_MAX_CHARS,
    RegexDomain,
    RelicToolMode,
    TabletBudget,
    TabletToolMode,
)


def poe2_init(
    realm: GameRealm,
    lang: LanguageCode | None = None,
) -> dict[str, Any]:
    """Save realm and language (CLI helper)."""
    resolved_realm = GameRealm(realm)
    set_game_realm(resolved_realm)
    resolved_lang = set_preferred_language(lang) if lang is not None else get_preferred_language()
    return {"game_realm": resolved_realm.value, "language": resolved_lang}


_MAX_BATCH_KNOWLEDGE_QUERIES = 12


def _run_single_knowledge_search(
    query: str,
    *,
    category: str | None,
    limit: int,
    include_unobtainable: bool = False,
) -> dict[str, Any]:
    cat_norm = category.strip().lower() if category else ""
    svc = common.get_knowledge_service()
    if cat_norm in ("companion", "companions", "tameable", "beast", "beasts"):
        return execute_inspect_companion(
            query=query,
            tameable=(cat_norm in ("tameable", "beast", "beasts")),
            limit=limit,
        )
    if cat_norm in ("boss", "bosses"):
        return svc.inspect_boss(query.strip() or None).model_dump(mode="json")
    if cat_norm in ("anoint", "anoints", "instill"):
        return svc.inspect_anoint(query.strip(), offline_prices=True).model_dump(mode="json")
    if cat_norm in ("catalyst", "catalysts"):
        return svc.inspect_catalysts(query.strip() or None).model_dump(mode="json")
    if cat_norm in ("quest", "quests", "campaign_quests"):
        q_low = query.strip().lower()
        q_kind = q_low if q_low in ("all", "spirit", "resist", "skill", "choice") else "all"
        return svc.inspect_quests(kind=q_kind).model_dump(mode="json")
    if cat_norm in ("milestone", "milestones", "progression"):
        stage = query.strip().lower() or "all"
        return svc.inspect_milestones(stage=stage).model_dump(mode="json")
    if cat_norm in ("tree", "passive_tree", "passives_all"):
        return svc.search_passive_tree(query, limit=limit).model_dump(mode="json")
    if cat_norm in ("ascendancy", "ascendancies", "class", "classes"):
        return execute_inspect_ascendancy(name_or_class=query.strip() or None)
    if cat_norm == "mechanic" and query.strip():
        return execute_explain_mechanic(query.strip(), limit=limit)
    records = svc.search(
        query,
        category=category,
        limit=limit,
        include_unobtainable=include_unobtainable,
    )
    payload: dict[str, Any] = {
        "query": query,
        "category": category,
        "count": len(records),
        "results": [r.model_dump(mode="json") for r in records],
    }
    if not include_unobtainable:
        filtered = svc.find_filtered_unobtainable_gems(query, category=category)
        if filtered:
            names = ", ".join(item["name"] for item in filtered[:5])
            payload["filtered_unobtainable"] = filtered
            payload["warning"] = (
                f"[1.0已移除/不可获取] Filtered {len(filtered)} unobtainable gem(s): "
                f"{names} (pass include_unobtainable=True to include historical entries)."
            )
    return payload


def poe2_search_knowledge(
    query: str = "",
    category: str | None = None,
    limit: int = 12,
    queries: list[str] | None = None,
    patch_feed: bool = False,
    since: str | None = None,
    source: Literal["sqlite", "wiki"] = "sqlite",
    include_unobtainable: bool = False,
) -> dict[str, Any]:
    """Search synced PoE2 gamedata (mechanics, gems, uniques, bases, tree, bosses) or wiki."""

    def _search(term: str, count: int) -> dict[str, Any]:
        if patch_feed:
            from poe2brain.knowledge.patch_feed import execute_patch_feed

            return execute_patch_feed(term, since=since, limit=count)
        return _run_single_knowledge_search(
            term,
            category=category,
            limit=count,
            include_unobtainable=include_unobtainable,
        )

    def _run() -> dict[str, Any]:
        if source == "wiki":
            from poe2brain.knowledge.community import execute_community_wiki

            if queries is not None or category:
                raise ValueError("Wiki lookup takes a single query without a category.")
            return execute_community_wiki(query)
        if queries is not None:
            cleaned = [str(q).strip() for q in queries if str(q).strip()]
            if not cleaned:
                raise ValueError("Provide at least one non-empty query in `queries`.")
            per_limit = max(1, min(int(limit), 6))
            items = [_search(q, per_limit) for q in cleaned[:_MAX_BATCH_KNOWLEDGE_QUERIES]]
            return {
                "batch": True,
                "category": category,
                "count": len(items),
                "truncated": len(cleaned) > _MAX_BATCH_KNOWLEDGE_QUERIES,
                "queries": items,
            }
        return _search(query, limit)

    return common._safe_tool_call(_run)


def execute_explain_mechanic(
    topic: str = "",
    *,
    limit: int = 4,
    compact: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    svc = common.get_knowledge_service()
    clean_topic = topic.strip() if topic else ""
    if verify:
        report = svc.verify_mechanics(
            topic=clean_topic or None,
            limit=limit if clean_topic else 0,
        ).model_dump(mode="json")
        if clean_topic:
            expl = svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(
                mode="json"
            )
            report["facts"] = expl["facts"]
            report["keywords"] = expl["keywords"]
            report["trap_warnings"] = expl["trap_warnings"]
        return report
    return svc.explain_mechanic(clean_topic, limit=limit, compact=compact).model_dump(mode="json")


def execute_inspect_companion(
    *,
    query: str | None = None,
    tameable: bool = False,
    category: str | None = None,
    max_spirit: int | None = None,
    max_spirit_pct: float | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    """Search PoE2 Spectres & Tame Beast companions from verified SQLite gamedata."""
    return (
        common.get_knowledge_service()
        .inspect_companion(
            query,
            tameable=tameable,
            category=category,
            max_spirit=max_spirit,
            max_spirit_pct=max_spirit_pct,
            limit=limit,
        )
        .model_dump(mode="json")
    )


def execute_inspect_ascendancy(
    *,
    name_or_class: str | None = None,
    class_filter: str | None = None,
    blind: bool = False,
    diff_from: str | None = None,
) -> dict[str, Any]:
    meta = common.get_meta_service()
    if name_or_class is not None and name_or_class.strip():
        return meta.inspect_ascendancy(
            name_or_class.strip(),
            blind=blind,
            diff_from=diff_from,
        ).model_dump(mode="json")
    if class_filter is not None and class_filter.strip():
        if diff_from:
            return meta.inspect_ascendancy(
                class_filter.strip(),
                blind=blind,
                diff_from=diff_from,
            ).model_dump(mode="json")
        ascs = meta.list_ascendancies(class_name=class_filter.strip(), blind=blind)
        return {
            "mode": "list",
            "patch": POE2_PATCH,
            "class_filter": class_filter.strip(),
            "blind": blind,
            "count": len(ascs),
            "ascendancies": [a.model_dump(mode="json") for a in ascs],
        }
    classes = meta.list_classes(blind=blind)
    ascs = meta.list_ascendancies(blind=blind)
    return {
        "mode": "list",
        "patch": POE2_PATCH,
        "blind": blind,
        "class_count": len(classes),
        "count": len(ascs),
        "classes": [c.model_dump(mode="json") for c in classes],
        "ascendancies": [a.model_dump(mode="json") for a in ascs],
    }


def execute_meta_ladder(
    *,
    league: str = DEFAULT_LEAGUE,
    top_n: int = 200,
    include_economy_signals: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    require_international("Ladder", CN_IMPORT_HELP)
    report = common.get_meta_service().get_ladder_meta(
        league=league,
        top_n=top_n,
        include_economy_signals=include_economy_signals,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


def poe2_meta_ladder(
    league: str = DEFAULT_LEAGUE,
    top_n: int = 200,
    include_economy_signals: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Ladder ascendancy shares and live economy demand signals."""
    return common._safe_tool_call(
        lambda: execute_meta_ladder(
            league=league,
            top_n=top_n,
            include_economy_signals=include_economy_signals,
            force_refresh=force_refresh,
        )
    )


def _quote_cli_arg(value: str) -> str:
    cleaned = " ".join(str(value).split()).replace('"', '\\"')
    return f'"{cleaned}"'


def _build_combo_pob2_verify(
    hypothesis: dict[str, Any],
    entities_by_eid: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Generate concise, runnable `pob2` ground + what-if verification snippets."""
    core_entities = [
        entities_by_eid[eid] for eid in hypothesis.get("core_eids", ()) if eid in entities_by_eid
    ]
    core_names = [str(e.get("name") or "").strip() for e in core_entities if e.get("name")]
    tags = set(hypothesis.get("mechanism_tags") or ())

    ground_terms = core_names[:3] or [str(eid) for eid in hypothesis.get("core_eids", ())[:2]]
    ground_flags = " ".join(f"-q {_quote_cli_arg(t)}" for t in ground_terms)
    ground_cmd = f"pob2 ground {ground_flags} --json"

    kinds = {str(e.get("kind") or "").lower() for e in core_entities}
    if any(t.startswith("M2.") for t in tags):
        what_if_cmd = "pob2 what-if equip --weapon-swap true --json"
    elif "M4.alt_quality_breakpoint" in tags:
        what_if_cmd = "pob2 what-if skill --gem-group 1 --gem-index 1 --gem-quality 23 --json"
    elif "unique" in kinds:
        uniq = next(
            (e for e in core_entities if str(e.get("kind") or "").lower() == "unique"),
            None,
        )
        u_name = str(uniq["name"]) if uniq else core_names[0]
        slot = str((uniq or {}).get("class_or_slot") or "Weapon 1")
        what_if_cmd = (
            f"pob2 item db {_quote_cli_arg(u_name)} --json && "
            f"pob2 what-if equip --slot {_quote_cli_arg(slot)} --item-file unique.txt --json"
        )
    elif kinds & {"keystone", "notable", "passive", "ascendancy"}:
        node = next(
            (
                e
                for e in core_entities
                if str(e.get("kind") or "").lower()
                in {"keystone", "notable", "passive", "ascendancy"}
            ),
            None,
        )
        n_name = str(node["name"]) if node else core_names[0]
        what_if_cmd = (
            f"pob2 data tree -q {_quote_cli_arg(n_name)} --json && "
            "pob2 what-if tree --tree-node <node_id> --json"
        )
    else:
        what_if_cmd = "pob2 what-if skill --main-socket-group 1 --json"

    return {"ground": ground_cmd, "what_if": what_if_cmd}


def _build_structural_pob2_verify(detector: str, row: dict[str, Any]) -> dict[str, str]:
    name = str(row.get("name") or "").strip() or detector
    ground_cmd = f"pob2 ground -q {_quote_cli_arg(name)} --json"
    if detector == "quality_breakpoints":
        next_q = 23
        hits = row.get("hits") or []
        if hits and isinstance(hits[0], dict):
            bps = hits[0].get("breakpoints") or []
            if bps and isinstance(bps[0], dict) and bps[0].get("next_breakpoint_quality"):
                next_q = int(bps[0]["next_breakpoint_quality"])
        what_if_cmd = (
            f"pob2 what-if skill --gem-group 1 --gem-index 1 --gem-quality {next_q} --json"
        )
    elif detector == "curse_count_scaler":
        what_if_cmd = "pob2 what-if config --set enemyIsCursed=true --json"
    else:
        what_if_cmd = "pob2 what-if skill --main-socket-group 1 --json"
    return {"ground": ground_cmd, "what_if": what_if_cmd}


def execute_discover_combos(
    *,
    mode: Literal["combos", "structural"] = "combos",
    top_k: int = 20,
    query: str | None = None,
) -> dict[str, Any]:
    db_path = get_gamedata_db_path()
    if mode == "structural":
        from poe2brain.discovery.generators.structural import scan_sqlite

        data = scan_sqlite(db_path)
        if query and query.strip():
            q = query.strip().lower()
            data = {
                k: [r for r in rows if q in str(r).lower()]
                for k, rows in data.items()
            }
        enriched: dict[str, list[dict[str, Any]]] = {}
        for det_name, rows in data.items():
            enriched[det_name] = [
                {**r, "pob2_verify": _build_structural_pob2_verify(det_name, r)}
                if isinstance(r, dict)
                else r
                for r in rows
            ]
        return {"mode": "structural", "patch": POE2_PATCH, "detectors": enriched}

    from poe2brain.discovery.generators import discover
    from poe2brain.discovery.snapshot import build_live_snapshot

    snap = build_live_snapshot(db_path, use_pob2=False)
    entities_by_eid = {e["eid"]: e for e in snap["entities"]}
    names = {eid: e["name"] for eid, e in entities_by_eid.items()}
    doc = discover(snap, top_k=None if (query and query.strip()) else top_k, use_pob2=False)
    hypotheses = doc["hypotheses"]
    if query and query.strip():
        q = query.strip().lower()
        hypotheses = [
            h
            for h in hypotheses
            if any(
                q in names.get(eid, eid).lower()
                for eid in (*h["core_eids"], *h["support_eids"])
            )
            or any(q in tag.lower() for tag in h.get("mechanism_tags", ()))
        ][:top_k]
    doc = {
        **doc,
        "hypotheses": [
            {**h, "pob2_verify": _build_combo_pob2_verify(h, entities_by_eid)}
            for h in hypotheses
        ],
    }
    doc["entity_names"] = {
        eid: names[eid]
        for h in doc["hypotheses"]
        for eid in (*h["core_eids"], *h["support_eids"])
        if eid in names
    }
    doc["mode"] = "combos"
    doc["patch"] = POE2_PATCH
    return doc


def poe2_discover_combos(
    mode: Literal["combos", "structural"] = "combos",
    top_k: int = 20,
    query: str | None = None,
) -> dict[str, Any]:
    """Discover mechanic interaction combos (MIG M1-M5) or structural SQLite anomalies."""
    return common._safe_tool_call(
        lambda: execute_discover_combos(mode=mode, top_k=top_k, query=query)
    )


def execute_regex(
    *,
    domain: RegexDomain = "auto",
    preset: str | None = None,
    must_match: Sequence[str] | str | None = None,
    any_match: Sequence[str] | str | None = None,
    exclude: Sequence[str] | str | None = None,
    item_class: Sequence[str] | str | None = None,
    base_name: Sequence[str] | str | None = None,
    rarity: Sequence[str] | str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_req_level: int | None = None,
    max_req_level: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_sockets: int | None = None,
    corrupted: bool | None = None,
    unidentified: bool | None = None,
    fractured: bool | None = None,
    desecrated: bool | None = None,
    mirrored: bool | None = None,
    sanctified: bool | None = None,
    exceptional: bool | None = None,
    min_tier: int | None = None,
    max_tier: int | None = None,
    min_revives: int | None = None,
    max_revives: int | None = None,
    min_waystone_drop: int | None = None,
    min_pack_size: int | None = None,
    min_item_rarity: int | None = None,
    min_monster_rarity: int | None = None,
    min_monster_effectiveness: int | None = None,
    delirious: bool | None = None,
    min_delirious: int | None = None,
    min_uses: int | None = None,
    max_uses: int | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    avoid_hazards: bool = False,
    archetypes: Sequence[str] | str | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Sequence[str] | str | None = None,
    list_presets: bool = False,
) -> dict[str, Any]:
    test_list: list[str] | None = None
    if isinstance(test_items, str):
        if test_items.strip():
            test_list = [test_items.strip()]
    elif test_items:
        test_list = [str(x).strip() for x in test_items if str(x).strip()]

    from poe2brain.knowledge.regex import build_poe2_regex

    result = build_poe2_regex(
        domain=domain,
        preset=preset,
        must_match=common._coerce_csv_or_list(must_match) or None,
        any_match=common._coerce_csv_or_list(any_match) or None,
        exclude=common._coerce_csv_or_list(exclude) or None,
        item_class=common._coerce_csv_or_list(item_class) or None,
        base_name=common._coerce_csv_or_list(base_name) or None,
        rarity=common._coerce_csv_or_list(rarity) or None,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
        min_req_level=min_req_level,
        max_req_level=max_req_level,
        min_quality=min_quality,
        max_quality=max_quality,
        min_sockets=min_sockets,
        corrupted=corrupted,
        unidentified=unidentified,
        fractured=fractured,
        desecrated=desecrated,
        mirrored=mirrored,
        sanctified=sanctified,
        exceptional=exceptional,
        min_tier=min_tier,
        max_tier=max_tier,
        min_revives=min_revives,
        max_revives=max_revives,
        min_waystone_drop=min_waystone_drop,
        min_pack_size=min_pack_size,
        min_item_rarity=min_item_rarity,
        min_monster_rarity=min_monster_rarity,
        min_monster_effectiveness=min_monster_effectiveness,
        delirious=delirious,
        min_delirious=min_delirious,
        min_uses=min_uses,
        max_uses=max_uses,
        min_gem_level=min_gem_level,
        max_gem_level=max_gem_level,
        avoid_hazards=avoid_hazards,
        archetypes=common._coerce_csv_or_list(archetypes) or None,
        include_dangerous=include_dangerous,
        max_chars=max_chars,
        round_down_10=round_down_10,
        test_items=test_list,
        list_presets=list_presets,
        db=common.get_knowledge_service().db,
    )
    return result.model_dump(mode="json", exclude_none=True)


def execute_tablet_plan(
    *,
    mode: TabletToolMode = "plan",
    goal: str = "currency",
    slots: int = 3,
    budget: TabletBudget = "mid",
    avoid_mechanics: list[str] | str | None = None,
    tablet: str | None = None,
    item_text: str | None = None,
    tablets: list[str] | str | None = None,
    want: list[str] | str | None = None,
    avoid: list[str] | str | None = None,
    preset: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    from poe2brain.knowledge.tablet import run_tablet_tool

    report = run_tablet_tool(
        mode=mode,
        goal=goal,
        slots=slots,
        budget=budget,
        avoid_mechanics=avoid_mechanics,
        tablet=tablet,
        item_text=item_text,
        tablets=tablets,
        want=want,
        avoid=avoid,
        preset=preset,
        max_chars=max_chars,
        db_path=common.get_knowledge_service().db.db_path,
    )
    return report.model_dump(mode="json")


def execute_relic_plan(
    *,
    mode: RelicToolMode = "plan",
    goal: str = "honour_cap",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: str | Sequence[str] | Sequence[tuple[int, int]] | None = None,
    honour_res_cap: float = 75.0,
    item_text: str | None = None,
    relic: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    from poe2brain.knowledge.relic import run_relic_tool

    report = run_relic_tool(
        mode=mode,
        goal=goal,
        altar=altar,
        cols=cols,
        rows=rows,
        blocked_cells=blocked_cells,
        honour_res_cap=honour_res_cap,
        item_text=item_text,
        relic=relic,
        max_chars=max_chars,
        db_path=common.get_knowledge_service().db.db_path,
    )
    return report.model_dump(mode="json")
