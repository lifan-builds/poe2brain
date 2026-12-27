# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import Field

from poe2brain.config import (
    CN_IMPORT_HELP,
    DEFAULT_LEAGUE,
    POE2_PATCH,
    GameRealm,
    LanguageCode,
    get_preferred_language,
    require_international,
    set_game_realm,
    set_preferred_language,
)
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_search_knowledge as poe2_search_knowledge
from poe2brain.mcp.core_tools import poe2_status as poe2_status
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
    """Save realm and language."""
    resolved_realm = GameRealm(realm)
    set_game_realm(resolved_realm)
    resolved_lang = set_preferred_language(lang) if lang is not None else get_preferred_language()
    return {"game_realm": resolved_realm.value, "language": resolved_lang}


def poe2_notes(
    action: Literal["read", "write"] = "read",
    character: str | None = None,
    file: str | None = None,
    content: str | None = None,
    mode: Literal["append", "replace"] = "append",
    fields: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Player notes: rules.md, notes.md, characters/<name>.md. Read all (character: its full
    text), or write one file; replace with content="" resets it.
    Character fields tools read (trade_account, league, stage, pob_build, budget, guide):
    set them with character + fields, never as free text."""

    def _run() -> dict[str, Any]:
        from poe2brain.notes import CHARACTERS_DIR, read_notes, write_notes

        if action == "write":
            if bool(file) == bool(character) or (content is None and not fields):
                raise ValueError("write needs file or character (not both), and content or fields.")
            target = file or f"{CHARACTERS_DIR}/{character}.md"
            return write_notes(target, content, mode=mode, fields=fields)
        if file is not None or content is not None or fields:
            raise ValueError("Nothing was saved: writing needs action='write'.")
        return read_notes(character)

    # The player's own words stay as they are, and a finished save needs no game database.
    return common._safe_tool_call(_run, include_runtime_notices=False, localize=False)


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
    if cat_norm in ("sleeper", "sleepers"):
        sub_cat = query.strip().lower()
        eff_cat = sub_cat if sub_cat in ("all", "skills", "combos", "uniques") else "all"
        return execute_scan_sleepers(category=eff_cat, limit=limit)
    if cat_norm in ("tree", "passive_tree", "passives_all"):
        return svc.search_passive_tree(query, limit=limit).model_dump(mode="json")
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


def poe2_explain_mechanic(
    topic: str = "",
    limit: int = 4,
    compact: bool = False,
    verify: bool = False,
    topics: list[str] | None = None,
) -> dict[str, Any]:
    """Live rules, formulas and PoE1 traps."""

    def _run() -> dict[str, Any]:
        if topics is not None:
            cleaned = [str(t).strip() for t in topics if str(t).strip()]
            if not cleaned:
                raise ValueError("Provide at least one non-empty topic in `topics`.")
            per_limit = max(1, min(int(limit), 3))
            items = [
                {
                    "topic": t,
                    **execute_explain_mechanic(
                        t,
                        limit=per_limit,
                        compact=compact,
                        verify=verify,
                    ),
                }
                for t in cleaned[:_MAX_BATCH_KNOWLEDGE_QUERIES]
            ]
            return {
                "batch": True,
                "count": len(items),
                "truncated": len(cleaned) > _MAX_BATCH_KNOWLEDGE_QUERIES,
                "topics": items,
            }
        return execute_explain_mechanic(topic, limit=limit, compact=compact, verify=verify)

    return common._safe_tool_call(_run)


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


def poe2_inspect_gem(name: str, include_unobtainable: bool = False) -> dict[str, Any]:
    """Gem stats and variants."""
    return common._safe_tool_call(
        lambda: (
            common.get_knowledge_service()
            .inspect_gem(name, include_unobtainable=include_unobtainable)
            .model_dump(mode="json")
        )
    )


def poe2_inspect_base(name: str, ilvl: int = 82) -> dict[str, Any]:
    """Implicits and T1 affixes."""
    return common._safe_tool_call(
        lambda: (
            common.get_knowledge_service()
            .inspect_base_item(name, ilvl=ilvl)
            .model_dump(mode="json")
        )
    )


def poe2_inspect_unique(name: str) -> dict[str, Any]:
    """Mods and chanceability."""
    return common._safe_tool_call(
        lambda: common.get_knowledge_service().inspect_unique(name).model_dump(mode="json")
    )


def poe2_inspect_augment(query: str, limit: int = 8) -> dict[str, Any]:
    """Runes, cores, idols and recipes."""

    def _run() -> dict[str, Any]:
        svc = common.get_knowledge_service()
        augments = svc.inspect_augment(query, limit=limit)
        recipes = svc.search_runeforge(query, limit=limit)
        return {
            "query": query,
            "augments": [a.model_dump(mode="json") for a in augments],
            "runeforge_recipes": [r.model_dump(mode="json") for r in recipes],
        }

    return common._safe_tool_call(_run)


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


def poe2_inspect_ascendancy(
    name_or_class: str | None = None,
    class_filter: str | None = None,
    blind: bool = False,
    diff_from: str | None = None,
) -> dict[str, Any]:
    """Classes, notables and choices."""
    return common._safe_tool_call(
        lambda: execute_inspect_ascendancy(
            name_or_class=name_or_class,
            class_filter=class_filter,
            blind=blind,
            diff_from=diff_from,
        )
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
    slot: str | None = None,
    from_build: bool = False,
    equip_slot: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Sequence[str] | str | None = None,
    list_presets: bool = False,
) -> dict[str, Any]:
    build_payload: dict[str, Any] | None = None
    clean_slot = slot.strip() if (slot and slot.strip()) else None
    if from_build:
        clean_slot = clean_slot or "main"
    if clean_slot:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=clean_slot, require_existing=True)
        insp = svc.inspect_build(slot=clean_slot)
        if from_build:
            from poe2brain.knowledge.regex.vendor import build_vendor_regex

            return build_vendor_regex(
                svc,
                insp,
                common.get_knowledge_service().db,
                slot=clean_slot,
                equip_slot=equip_slot,
                max_chars=max_chars,
                test_items=[test_items] if isinstance(test_items, str) else test_items,
            )
        build_payload = {
            **(insp.get("raw_pob_stats") or {}),
            **insp["stats"].model_dump(mode="json"),
        }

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
        build=build_payload,
        include_dangerous=include_dangerous,
        max_chars=max_chars,
        round_down_10=round_down_10,
        test_items=test_list,
        list_presets=list_presets,
        db=common.get_knowledge_service().db,
    )
    out = result.model_dump(mode="json", exclude_none=True)
    if clean_slot is not None:
        out["slot"] = clean_slot
    return out


def poe2_meta_ladder(
    league: str = DEFAULT_LEAGUE,
    top_n: int = 200,
    include_economy_signals: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Ladder shares and demand."""
    return common._safe_tool_call(
        lambda: execute_meta_ladder(
            league=league,
            top_n=top_n,
            include_economy_signals=include_economy_signals,
            force_refresh=force_refresh,
        )
    )


def poe2_regex(
    domain: RegexDomain = "auto",
    preset: str | None = None,
    must_match: Annotated[
        list[str] | str | None,
        Field(description="AND names, bounds (ms >= 30), tiers (t1 chaos resistance) or re:..."),
    ] = None,
    any_match: Annotated[list[str] | str | None, Field(description="OR clauses")] = None,
    exclude: Annotated[list[str] | str | None, Field(description="NOT clauses")] = None,
    item_class: Annotated[list[str] | str | None, Field(description="Classes or slots")] = None,
    base_name: Annotated[list[str] | str | None, Field(description="Base names.")] = None,
    rarity: Annotated[
        list[str] | str | None,
        Field(description="normal|magic|rare|unique"),
    ] = None,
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
    archetypes: Annotated[
        list[str] | str | None,
        Field(description="Hazard archetypes: es_ci|mana_heavy|leech|crit|evasion."),
    ] = None,
    slot: str | None = None,
    from_build: bool = False,
    equip_slot: str | None = None,
    include_dangerous: bool = False,
    max_chars: int = POE2_STASH_REGEX_MAX_CHARS,
    round_down_10: bool = False,
    test_items: Annotated[list[str] | str | None, Field(description="Ctrl+C tooltips")] = None,
    list_presets: bool = False,
) -> dict[str, Any]:
    """Stash regex or 50-char vendor regex from_build."""
    return common._safe_tool_call(
        lambda: execute_regex(
            domain=domain,
            preset=preset,
            must_match=must_match,
            any_match=any_match,
            exclude=exclude,
            item_class=item_class,
            base_name=base_name,
            rarity=rarity,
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
            archetypes=archetypes,
            slot=slot,
            from_build=from_build,
            equip_slot=equip_slot,
            include_dangerous=include_dangerous,
            max_chars=max_chars,
            round_down_10=round_down_10,
            test_items=test_items,
            list_presets=list_presets,
        )
    )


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


def poe2_tablet_plan(
    mode: TabletToolMode | Literal["atlas"] = "plan",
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
    subtree: str | None = None,
    mechanics: list[str] | None = None,
    targets: list[str | int] | None = None,
    points: int | None = None,
) -> dict[str, Any]:
    """Tablets or Atlas routes and biomes."""
    if mode == "atlas":
        from poe2brain.knowledge.atlas import execute_atlas, load_atlas_nodes

        return common._safe_tool_call(
            lambda: execute_atlas(
                load_atlas_nodes(common.get_knowledge_service().db),
                subtree=subtree,
                mechanics=mechanics or (),
                targets=targets or (),
                points=points,
            )
        )

    return common._safe_tool_call(
        lambda: execute_tablet_plan(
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
        )
    )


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


def poe2_relic_plan(
    mode: RelicToolMode = "plan",
    goal: str = "honour_cap",
    altar: str = "full",
    cols: int | None = None,
    rows: int | None = None,
    blocked_cells: str | Sequence[str] | None = None,
    honour_res_cap: float = 75.0,
    item_text: str | None = None,
    relic: str | None = None,
    max_chars: int = 50,
) -> dict[str, Any]:
    """Pack, inspect or filter Sekhemas relics."""
    return common._safe_tool_call(
        lambda: execute_relic_plan(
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
        )
    )


def execute_scan_sleepers(
    *,
    category: Literal["all", "skills", "combos", "uniques"] = "all",
    limit: int = 10,
) -> dict[str, Any]:
    return (
        common.get_knowledge_service()
        .scan_sleepers(category=category, limit=limit)
        .model_dump(mode="json")
    )


def poe2_scan_sleepers(
    category: Literal["all", "skills", "combos", "uniques"] = "all",
    limit: int = 10,
) -> dict[str, Any]:
    """Scan patch-delta and gamedata combo sleepers."""
    return common._safe_tool_call(lambda: execute_scan_sleepers(category=category, limit=limit))
