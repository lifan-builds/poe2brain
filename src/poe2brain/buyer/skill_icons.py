# SPDX-License-Identifier: GPL-3.0-only
"""In-game skill icons for gems (the round icons of the game's skill panel).

PoB2's skill data names each skill's icon (``Art/2DArt/SkillIcons/...dds``); its gem list
maps each gem to the skill it grants. Read from the PoB2 install when there is one, else
from the copy shipped in ``data/skill_icons.json`` (made by ``build_map``).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

_LOG = logging.getLogger(__name__)
_DATA = Path(__file__).with_name("data") / "skill_icons.json"

_SKILL = re.compile(r'^skills\["([^"]+)"\]\s*=\s*\{', re.M)
_ICON = re.compile(r'^\ticon\s*=\s*"([^"]+)"', re.M)
_GEM = re.compile(r'^\t\["([^"]+)"\]\s*=\s*\{(.*?)^\t\},', re.M | re.S)
_FIELD = re.compile(r'^\t\t(name|gameId|grantedEffectId)\s*=\s*"([^"]*)"', re.M)


def build_map(pob_src: Path) -> dict[str, str]:
    """{gem name lower / gem id / skill id: icon path without extension}."""
    icons: dict[str, str] = {}
    for f in sorted((pob_src / "Data" / "Skills").glob("*.lua")):
        text = f.read_text(encoding="utf-8", errors="replace")
        starts = [(m.start(), m.group(1)) for m in _SKILL.finditer(text)]
        for i, (pos, sid) in enumerate(starts):
            end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
            m = _ICON.search(text, pos, end)
            if m:
                icons[sid] = re.sub(r"\.dds$", "", m.group(1))
    out: dict[str, str] = dict(icons)
    gems = pob_src / "Data" / "Gems.lua"
    if gems.is_file():
        for m in _GEM.finditer(gems.read_text(encoding="utf-8", errors="replace")):
            fields = dict(_FIELD.findall(m.group(2)))
            icon = icons.get(fields.get("grantedEffectId", ""))
            if not icon:
                continue
            out[m.group(1)] = icon
            if fields.get("gameId"):
                out[fields["gameId"]] = icon
            if fields.get("name"):
                out.setdefault(fields["name"].lower(), icon)
    return out


@lru_cache(maxsize=1)
def _map() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        out.update(json.loads(_DATA.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass
    try:
        from poe2brain.config import get_pob2_paths

        src = get_pob2_paths().src_dir
        if (src / "Data" / "Skills").is_dir():
            out.update(build_map(src))
    except Exception:  # noqa: BLE001
        _LOG.debug("skill icons from PoB2 failed", exc_info=True)
    return out


def icon_for(name: str = "", gem_id: str = "", skill_id: str = "") -> str:
    m = _map()
    for k in (skill_id, gem_id, gem_id.replace("/Gem/", "/Gems/"), name.lower()):
        if k and k in m:
            return m[k]
    base = re.sub(r"\s+[IVX]+$", "", name).lower()
    return m.get(base, "")
