# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from poe2brain.pob.bridge import Pob2Bridge


class PobOperations:
    """Shared CLI and daemon operations with lazy loading of the full build service."""

    def __init__(self, bridge: Pob2Bridge) -> None:
        self.bridge = bridge
        self._full_svc: Any = None
        self._scoped_dewatered_stats: dict[str, Any] | None = None

    def _full(self) -> Any:
        if self._full_svc is None:
            from poe2brain.pob.service import BuildService

            self._full_svc = BuildService(bridge=self.bridge, owns_bridge=False)
        return self._full_svc

    def get_stats(self, slot: str = "main") -> Any:
        from poe2brain.pob.stats import _to_build_stats

        summary = self.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
        return _to_build_stats(
            summary.get("stats") or {},
            character=summary.get("character"),
            skills=summary.get("skills"),
            tree=summary.get("tree"),
            config=summary.get("config"),
            items=summary.get("items"),
        )

    def inspect_build(
        self, slot: str = "main", *, include_item_raw: bool = False
    ) -> dict[str, Any]:
        from poe2brain.pob.stats import _to_build_stats

        raw = self.bridge.call(
            "get_build_summary",
            {"slot": slot, "includeItemRaw": include_item_raw},
        )
        typed_stats = _to_build_stats(
            raw.get("stats") or {},
            character=raw.get("character"),
            skills=raw.get("skills"),
            tree=raw.get("tree"),
            config=raw.get("config"),
            items=raw.get("items"),
        )
        return {
            "slot": raw.get("slot", slot),
            "rev": raw.get("rev", 1),
            "character": raw.get("character") or {},
            "stats": typed_stats,
            "raw_pob_stats": raw.get("stats") or {},
            "skills": raw.get("skills") or {},
            "tree": raw.get("tree") or {},
            "items": raw.get("items") or [],
            "config": raw.get("config") or {},
        }

    def export_build(
        self,
        slot: str = "main",
        *,
        fmt: str = "code",
        name: str | None = None,
        author: str | None = None,
    ) -> str:
        if fmt == "xml":
            return str(self.bridge.call("export_build_xml", {"slot": slot})["xml"])
        if fmt == "code":
            return str(self.bridge.call("export_build_code", {"slot": slot})["code"])
        return str(self._full().export_build(slot=slot, fmt=fmt, name=name, author=author))

    def diff_item(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.upgrades import diff_item as _diff_item

        return _diff_item(self, *args, **kwargs)

    def explain_calc(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import explain_calc as _explain_calc

        return _explain_calc(self, *args, **kwargs)

    def optimize_rune_sockets(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import optimize_rune_sockets as _opt_runes

        return _opt_runes(self, *args, **kwargs)

    def rank_radius_jewels(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_radius_jewels as _rank_rj

        return _rank_rj(self, *args, **kwargs)

    def rank_passive_upgrades(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_passive_upgrades as _rank_nodes

        return _rank_nodes(self, *args, **kwargs)

    def search_passive_tree(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import search_passive_tree as _search_tree

        return _search_tree(self, *args, **kwargs)

    def diff_passive_nodes(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import diff_passive_nodes as _diff_nodes

        return _diff_nodes(self, *args, **kwargs)

    def optimize_spirit(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations as _opt_spirit

        return _opt_spirit(self, *args, **kwargs)

    def ablate_build(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.ablate import ablate_build as _ablate

        return _ablate(self, *args, **kwargs)

    def what_if(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import what_if as _what_if

        return _what_if(self, *args, **kwargs)

    def _verify_expectation(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import verify_expectation as _verify

        return _verify(self, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._full(), name)
